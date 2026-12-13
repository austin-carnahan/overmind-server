"""Request updates: posts in the channel when a request is ready, gets stuck or fails, written by this
code (no model runs). Every Seerr request counts, whether it was made in Seerr or by Kerrigan.

  python -m overmind_desk.updates            what the next run would post (changes nothing)
  python -m overmind_desk.updates --apply    post it and remember it (the timer runs this)

Posts go out as Kerrigan's bot, through OpenClaw, so replying to one is a reply to her: the desk runs
`sudo -u openclaw /usr/local/bin/kerrigan-desk-post` with the text on stdin (sudoers allows exactly
that). State: <state_dir>/updates.json, what's been posted for each request. With no state file the run
is a first run: it records what's there and posts nothing, except that requests from the last three days
still get their stuck checks.

A post that fails is retried next run, and the run exits 1, so systemd shows the unit as failed. The admin
is also pinged in the channel through the pinned post's webhook (not OpenClaw, which is what failed), once
a day while it lasts. Design: design-notes/kerrigan-discord-desk.md, "Request updates"."""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .desk_requests import RequestLog, desk_user
from .fixes import EARLY_PROFILE
from .http import ServiceError
from .redact import Redactor
from .release import movie_release, today_utc
from .services import Clients
from .tools import _queue_entry, categorize, release_report

POST_CMD = ["sudo", "-n", "-u", "openclaw", "/usr/local/bin/kerrigan-desk-post"]
CAM = {"CAM", "TELESYNC", "TELECINE", "REGIONAL", "DVDSCR", "WORKPRINT"}
BLOCKED_STATES = {"importBlocked", "failedPending", "failed"}
STUCK_AFTER_H = 6          # a request with nothing on the server or downloading after this is "stuck"
RECHECK_DAYS = 3           # a stuck title is checked again this often; it gets a new post only when its
                           # stage changes or new near-misses turn up
SEARCH_FOR_DAYS = 14       # indexer searches for near-misses stop this long after the first one
TRACK_DAYS = 60            # older requests are left alone
FRESH_AT_START_DAYS = 3    # on a first run, requests younger than this keep their stuck checks
MAX_POSTS = 8              # per run; the rest wait for the next run
MAX_SEARCHES = 2           # indexer searches per run (slow, and they hit the indexers)
ALERT_EVERY_H = 24         # while posts keep failing, the admin is pinged this often
DISCORD_LIMIT = 2000

PLAIN = {"too_big": "too big for the server", "too_small": "suspiciously small", "no_seeders": "nobody sharing it",
         "blocklisted": "blocklisted as bad", "language": "wrong language", "not_released": "too early (likely fake)",
         "quality_not_wanted": "a quality the server doesn't take", "already_have": "not better than what's here"}


def _parse(ts: str) -> float:
    try:
        return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def post_with_openclaw(text: str) -> bool:
    try:
        r = subprocess.run(POST_CMD, input=text, text=True, capture_output=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"post failed: {exc}", file=sys.stderr)
        return False
    if r.returncode:
        print(f"post failed ({r.returncode}): {(r.stderr or r.stdout).strip()[-400:]}", file=sys.stderr)
    return r.returncode == 0


def alert_with_webhook(cfg):
    """A function that pings the admin in the channel through the pinned post's webhook, or None when the
    webhook isn't set up. It returns whether the ping went out."""
    from .guide import Discord
    try:
        discord = Discord(cfg.guide_webhook_url, cfg.guide_message_id)
    except ServiceError:
        return None

    def send(text: str) -> bool:
        try:
            discord.post(text, cfg.operator_id)
        except ServiceError as exc:
            print(f"alert failed: {exc}", file=sys.stderr)
            return False
        return True
    return send


class State:
    def __init__(self, state_dir: str):
        self.path = Path(state_dir) / "updates.json"

    def load(self) -> dict | None:
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return None
        except ValueError:
            return None

    def save(self, data: dict):
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)


class Run:
    """One pass over the requests: finds what to post, oldest request first."""

    def __init__(self, c: Clients, now: float | None = None):
        self.c = c
        self.now = now if now is not None else time.time()
        self.redact = Redactor([c.cfg.jellyfin_public_url, c.cfg.seerr_public_url])
        self.searches = 0
        self._details = {}
        self._movies = self._series = None
        self._queues = {}
        self._profiles = None
        me = desk_user(c)
        self.me = me["id"] if me else None
        self.log = RequestLog(c.cfg.state_dir).by_request_id()

    # --- lookups, each fetched once per run ----------------------------
    def details(self, kind: str, tmdb_id: int) -> dict:
        key = (kind, tmdb_id)
        if key not in self._details:
            self._details[key] = self.c.seerr_details(kind, tmdb_id)
        return self._details[key]

    def movies(self) -> list:
        if self._movies is None:
            self._movies = self.c.radarr_movies()
        return self._movies

    def series(self) -> list:
        if self._series is None:
            self._series = self.c.sonarr_series()
        return self._series

    def queue(self, name: str) -> list:
        if name not in self._queues:
            self._queues[name] = self.c.queue(name)
        return self._queues[name]

    def early_profile(self) -> int | None:
        if self._profiles is None:
            self._profiles = {p.get("name"): p.get("id") for p in self.c.quality_profiles("radarr")}
        return self._profiles.get(EARLY_PROFILE)

    def who(self, q: dict) -> str:
        """A mention for whoever asked, or their name, as the start of a sentence."""
        by = q.get("requestedBy") or {}
        if self.me is not None and by.get("id") == self.me:
            entry = self.log.get(str(q.get("id"))) or {}
            if str(entry.get("asked_by_id") or "").isdigit():
                return f"<@{entry['asked_by_id']}> "
            if not entry.get("asked_by"):
                return ""
            # no ID on this request: use the one logged with another request under the same name
            for other in self.log.values():
                if other.get("asked_by") == entry["asked_by"] and str(other.get("asked_by_id") or "").isdigit():
                    return f"<@{other['asked_by_id']}> "
            return f"{entry['asked_by']}: "
        # made in Seerr: Seerr doesn't know anyone's Discord account, so the post names them
        name = by.get("displayName") or by.get("jellyfinUsername") or by.get("username")
        return f"{name}: " if name else ""

    # --- facts about one request -----------------------------------------
    def facts(self, q: dict) -> dict:
        """{"label", "ready_key", "events": [(key, text)], "stuck": callable or None}. Events are what's
        true now; the caller posts the ones it hasn't posted before."""
        media = q.get("media") or {}
        kind = q.get("type") or media.get("mediaType")
        tmdb = media.get("tmdbId")
        events = []
        if kind == "movie":
            item = next((m for m in self.movies() if m.get("tmdbId") == tmdb), None)
            label = (f"{item.get('title')} ({item.get('year')})" if item
                     else self._label_from_seerr(kind, tmdb))
            name, ids = "radarr", "movieId"
        else:
            item = next((s for s in self.series() if s.get("tmdbId") == tmdb
                         or (media.get("tvdbId") and s.get("tvdbId") == media.get("tvdbId"))), None)
            label = item.get("title") if item else self._label_from_seerr(kind, tmdb)
            name, ids = "sonarr", "seriesId"
        out = {"label": label, "events": events, "stuck": None, "kind": kind}
        if q.get("status") == 4:
            events.append(("failed", f"⚠️ {{who}}the request for **{label}** didn't reach the downloader. Reply here "
                                     "and Kerrigan can retry it."))
            return out
        if q.get("status") not in (2, 5) or not item:
            return out
        downloads = [i for i in self.queue(name) if i.get(ids) == item.get("id")]
        for d in downloads:
            if (d.get("trackedDownloadState") or "") in BLOCKED_STATES or d.get("trackedDownloadStatus") == "error":
                e = _queue_entry(d, "movie" if kind == "movie" else "tv")
                problem = "; ".join(self.redact(e["problems"][:2])) or e["state"]
                events.append((f"blocked:{d.get('downloadId') or d.get('id')}",
                               f"⚠️ {{who}}a download of **{e['what']}** is stuck ({e['state']}): {problem[:300]}. "
                               "Reply here and Kerrigan can look into it."))
        if kind == "movie":
            self._movie_facts(q, item, label, downloads, out)
        else:
            self._show_facts(q, item, label, downloads, out)
        return out

    def _label_from_seerr(self, kind: str, tmdb) -> str:
        try:
            d = self.details(kind, tmdb)
        except ServiceError:
            return "a request"
        year = (d.get("releaseDate") or d.get("firstAirDate") or "")[:4]
        return f"{d.get('title') or d.get('name') or '?'} ({year})".replace(" ()", "")

    def _movie_facts(self, q, movie, label, downloads, out):
        events = out["events"]
        quality = (((movie.get("movieFile") or {}).get("quality") or {}).get("quality") or {}).get("name") or ""
        early = movie.get("qualityProfileId") == self.early_profile()
        if movie.get("hasFile"):
            if quality.upper() in CAM:
                release = self._release(q)
                when = f" (expected {release['digital']})" if release and release.get("digital") and \
                    not release.get("digital_out") else ""
                events.append(("cam_in", f"🎬 {{who}}a cam copy of **{label}** is on Jellyfin (Early Release: rough "
                                         "picture and sound). A proper copy replaces it by itself after the digital "
                                         f"release{when}."))
            else:
                events.append(("ready", f"🎬 {{who}}**{label}** is ready to watch on Jellyfin."))
                events.append(("proper_in", f"🎬 {{who}}the proper copy of **{label}** has replaced the cam on "
                                            "Jellyfin."))
            return
        if downloads or not movie.get("monitored"):
            return
        out["stuck"] = lambda search: self._movie_stuck(q, movie, label, early, search)

    def _release(self, q) -> dict | None:
        try:
            return movie_release(self.details("movie", (q.get("media") or {}).get("tmdbId")), today_utc(self.now))
        except ServiceError:
            return None

    def _movie_stuck(self, q, movie, label, early, search: bool) -> tuple | None:
        """(tag, text, listed releases) or None when there's nothing to say (or no search allowed). The tag
        names the situation; a new post needs a new tag or new near-misses."""
        release = self._release(q)
        stage = (release or {}).get("stage", "unknown")
        if stage == "not_out":
            when = (f": digital release expected {release['digital']}" if release.get("digital")
                    else f": in theaters {release['theatrical']}" if release.get("theatrical") else "")
            return ("not_out", f"⏳ {{who}}**{label}** isn't out yet{when}. It's requested and downloads by itself "
                               "once a proper copy exists.", [])
        if stage == "in_theaters" and not early:
            digital = (f"digital release expected {release['digital']}" if release.get("digital")
                       else "no digital release date yet")
            return ("in_theaters", f"🎟️ {{who}}**{label}** is still in theaters ({digital}), so nothing downloads "
                                   "until it's out. Reply here if you'd rather have a cam copy now (worse picture "
                                   "and sound, replaced by a proper copy later).", [])
        if stage == "in_theaters" and early:
            return ("early_no_cam", f"🎟️ {{who}}no cam copy of **{label}** has turned up yet. Radarr keeps "
                                    "looking, and a proper copy comes after the digital release.", [])
        return self._near_misses("radarr", movie, None, label) if search else None

    def _show_facts(self, q, series, label, downloads, out):
        wanted = sorted({s.get("seasonNumber") for s in q.get("seasons") or [] if s.get("seasonNumber")})
        stats = {s.get("seasonNumber"): s.get("statistics") or {} for s in series.get("seasons") or []}
        if not wanted:
            return
        done = [n for n in wanted if stats.get(n, {}).get("episodeCount")
                and stats[n].get("percentOfEpisodes", 0) >= 100]
        word = "Season" if len(wanted) == 1 else "Seasons"
        nums = ", ".join(map(str, wanted))
        if len(done) == len(wanted):
            out["events"].append(("ready", f"📺 {{who}}**{label}** {word.lower()} {nums} "
                                           f"{'is' if len(wanted) == 1 else 'are'} ready to watch on Jellyfin."))
            return
        if downloads:
            return
        pending = [n for n in wanted if n not in done]
        season = pending[0]
        if not stats.get(season, {}).get("episodeCount"):
            out["stuck"] = lambda search: ("not_aired", f"⏳ {{who}}**{label}** season {season} hasn't aired "
                                                        "yet; its episodes download as they air.", [])
            return
        out["stuck"] = lambda search: self._near_misses("sonarr", series, season, label) if search else None

    def _near_misses(self, name, item, season, label) -> tuple | None:
        if self.searches >= MAX_SEARCHES:
            return None
        self.searches += 1
        what = f"**{label}**" + (f" season {season}" if season else "")
        r = release_report(self.c, name, item, season)
        if r.get("acceptable"):
            return ("acceptable", f"🔎 {{who}}a copy of {what} that fits the server's rules has turned up. Reply "
                                  "here and Kerrigan can search again to grab it.", [])
        if not r.get("releases_found"):
            return ("nothing", f"🔎 {{who}}none of our sources have {what} yet. It's still being watched for; reply "
                               "here if you want Kerrigan to look further.", [])
        lines, listed = [], []
        for cand in r.get("candidates", [])[:3]:
            reason = cand.get("turned_down_because") or ""
            plain = PLAIN.get(categorize(reason), reason[:80])
            if categorize(reason) == "too_big" and (r.get("limits") or {}).get("largest_allowed_gb"):
                plain += f" (limit {r['limits']['largest_allowed_gb']} GB)"
            lines.append(f"• {cand.get('quality') or '?'}, {cand.get('size_gb')} GB, "
                         f"{cand.get('seeders')} seeders: {plain}")
            listed.append(cand.get("release"))
        text = (f"🔎 {{who}}nothing for {what} fits the server's rules yet. Closest copies our sources found:\n"
                + "\n".join(self.redact(lines))
                + "\nIt's still being watched for. Reply here if you want Kerrigan to propose one of these to the "
                  "admin.")
        return ("near", text, listed)


def run(c: Clients, apply: bool, post=post_with_openclaw, now: float | None = None, out=print,
        alert=None) -> int:
    """0, or 1 when a post failed (it's retried next run; `alert` pings the admin, once a day)."""
    now = now if now is not None else time.time()
    store = State(c.cfg.state_dir)
    state = store.load()
    first = state is None
    state = state or {"requests": {}}
    r = Run(c, now)
    queued = []   # (request id, key, text, extra)
    requests = sorted(c.seerr_requests(100), key=lambda q: _parse(q.get("createdAt")))
    for q in requests:
        if q.get("is4k") or q.get("status") in (1, 3):
            continue
        rid, age = str(q.get("id")), now - _parse(q.get("createdAt"))
        if age > TRACK_DAYS * 86400:
            continue
        rec = state["requests"].setdefault(rid, {"posted": {}})
        try:
            f = r.facts(q)
        except ServiceError as exc:
            out(f"request {rid}: {exc}")
            continue
        events = f["events"]
        if "proper_in" in (k for k, _ in events) and "cam_in" not in rec["posted"]:
            events = [e for e in events if e[0] != "proper_in"]       # only after a cam was announced
        elif "cam_in" in rec["posted"]:
            events = [e for e in events if e[0] != "ready"]           # the cam's "ready" was its own post
        if first:
            for key, _ in events:
                rec["posted"][key] = now
            if age > FRESH_AT_START_DAYS * 86400:
                rec["stuck_done"] = True
            continue
        who = None
        for key, text in events:
            if key not in rec["posted"]:
                who = who if who is not None else r.who(q)
                queued.append((rid, key, text.replace("{who}", who), None))
        if f["stuck"] and not rec.get("stuck_done") and age >= STUCK_AFTER_H * 3600:
            last = rec.get("stuck_at", 0)
            if last and now - last < RECHECK_DAYS * 86400:
                continue
            since = rec.get("search_since")
            search = not since or now - since <= SEARCH_FOR_DAYS * 86400
            try:
                found = f["stuck"](search)
            except ServiceError as exc:
                out(f"request {rid}: {exc}")
                continue
            if not found:
                continue
            tag, text, listed = found
            new = [x for x in listed if x not in rec.get("listed", [])]
            if tag == rec.get("stuck_tag") and not new:
                if apply:
                    rec["stuck_at"] = now          # checked again, nothing new: stay quiet
                continue
            who = who if who is not None else r.who(q)
            queued.append((rid, f"stuck:{tag}", text.replace("{who}", who),
                           {"tag": tag, "listed": listed, "searched": tag in ("near", "nothing", "acceptable")}))
    if first and apply:
        store.save(state)
        out(f"first run: recorded {len(state['requests'])} requests, posted nothing")
        return 0
    if first:
        out(f"first run: would record {len(state['requests'])} requests and post nothing")
        return 0
    posted = failed = 0
    for rid, key, text, extra in queued:
        if posted >= MAX_POSTS:
            out(f"{len(queued) - posted} more wait for the next run")
            break
        text = text[:DISCORD_LIMIT]
        if not apply:
            out(f"--- would post (request {rid}, {key}):\n{text}")
            posted += 1
            continue
        if not post(text):
            out(f"request {rid}: posting failed; it's retried next run")
            failed += 1
            continue
        posted += 1
        rec = state["requests"][rid]
        if key.startswith("stuck:"):
            rec["stuck_at"], rec["stuck_tag"] = now, extra["tag"]
            rec["listed"] = sorted(set(rec.get("listed", [])) | set(extra["listed"]))
            if extra["searched"]:
                rec.setdefault("search_since", now)
        else:
            rec["posted"][key] = now
        out(f"posted (request {rid}, {key})")
    if apply:
        # forget requests Seerr no longer lists among the newest
        live = {str(q.get("id")) for q in requests}
        state["requests"] = {k: v for k, v in state["requests"].items() if k in live}
        if failed:
            bad = state.setdefault("post_failures", {"since": now, "alerted": 0})
            if alert and now - bad.get("alerted", 0) >= ALERT_EVERY_H * 3600:
                since = dt.datetime.fromtimestamp(bad["since"]).strftime("%b %d, %H:%M")
                if alert(f"⚠️ Request updates aren't reaching this channel: {failed} waiting, failing since "
                         f"{since}. On the server: `journalctl -t overmind-desk-updates`."):
                    bad["alerted"] = now
                    out("pinged the admin in the channel")
        elif posted:
            state.pop("post_failures", None)      # posting works again
        store.save(state)
    elif not queued:
        out("nothing to post")
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="overmind-desk updates")
    ap.add_argument("--apply", action="store_true", help="post and remember (otherwise only show)")
    args = ap.parse_args(argv)
    from .config import Config
    cfg = Config.from_env()
    return run(Clients(cfg), args.apply, alert=alert_with_webhook(cfg))


if __name__ == "__main__":
    sys.exit(main())
