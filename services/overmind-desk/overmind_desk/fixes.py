"""Stage 3: the fixes. Each one checks its guard, makes one named change
through Clients, then checks the result and says what it found, so the agent
can quote a result instead of claiming one.

Refusals are ordinary results ({"done": False, "reason": ...}) for the agent
to explain; "escalate": True means the design says to pass it on. The two
that interrupt people, undo something or file something, restart_service,
cancel_request and request_title, are two-step: without confirm=True they
only say what they would do.

Nothing here deletes files, removes downloads, grabs a release or changes a
setting. Limits come from the design note's "What she can do"."""
import calendar
import time

from . import svc
from .desk_requests import RequestLog, desk_user
from .http import ServiceError
from .release import movie_release, today_utc
from .restarts import RestartLog
from .services import REQUEST_STATUS, Clients
from .tools import NOT_IN_ARR, _allowed_qualities, _queue_entry, _reason, _year, arr_series_for, arr_target, categorize

# The same profile names as services/radarr/promote-early-release.sh.
EARLY_PROFILE, DEFAULT_PROFILE = "Early Release - Temporary", "Default"

LABELS = {"jellyfin": "Jellyfin", "seerr": "Seerr", "sonarr": "Sonarr", "radarr": "Radarr",
          "prowlarr": "Prowlarr", "bazarr": "Bazarr"}


def _label(item: dict) -> str:
    return f"{item.get('title', '?')} ({item.get('year', '')})".replace(" ()", "")


def _limited(what: str, wait: float) -> dict:
    return {"done": False, "limited": True, "retry_in_minutes": int(wait // 60) + 1,
            "reason": f"{what} was done recently; it's spaced out to go easy on the server."}


def _downloads(c: Clients, name: str, item_id: int) -> list:
    key = "movieId" if name == "radarr" else "seriesId"
    out = []
    for q in c.queue(name):
        if q.get(key) == item_id:
            e = _queue_entry(q, "movie" if name == "radarr" else "tv")
            e.pop("_movie_id"), e.pop("_series_id")
            out.append(e)
    return out


# ---------------------------------------------------------------------------
# Jellyfin


def refresh_library(c: Clients, limiter) -> dict:
    wait = limiter("library", 900)
    if wait:
        return _limited("A library scan", wait)
    c.jellyfin_refresh_library()
    return {"done": True, "note": "Jellyfin started scanning the library. New files show up within a few minutes; "
                                  "a big scan can take longer."}


def refresh_metadata(c: Clients, title: str, year: int | None, limiter) -> dict:
    items = c.jellyfin_search(title, limit=10)
    exact = [i for i in items if i.get("Name", "").casefold() == title.strip().casefold()] or items
    if year:
        exact = [i for i in exact if str(i.get("ProductionYear", "")) == str(year)]
    names = sorted({f"{i.get('Name')} ({i.get('ProductionYear', '?')})" for i in exact})
    if not exact:
        return {"done": False, "reason": "Nothing in Jellyfin by that name" + (f" from {year}" if year else "") + "."}
    if len(exact) > 1:
        return {"done": False, "reason": "More than one item in Jellyfin matches; ask which one, and give the year.",
                "matches": names}
    item = exact[0]
    wait = limiter(f"metadata:{item.get('Id')}", 900)
    if wait:
        return _limited("A metadata refresh for this item", wait)
    c.jellyfin_refresh_item(item["Id"])
    return {"done": True, "refreshed": names[0],
            "note": "Jellyfin is fetching its details and pictures again; it takes a minute or two. If it's still "
                    "the wrong title afterwards, it's matched to the wrong thing: escalate that."}


# ---------------------------------------------------------------------------
# Sonarr / Radarr / Bazarr


def _await_command(c: Clients, name: str, command_id: int, wait_s: float, sleep) -> str:
    for attempt in range(max(1, int(wait_s // 3))):
        if attempt:
            sleep(3)
        status = (c.arr_command_status(name, command_id).get("status") or "").lower()
        if status in ("completed", "failed", "aborted", "cancelled", "orphaned"):
            return "finished" if status == "completed" else "failed"
    return "still running"


def research(c: Clients, title: str, year: int | None, season: int | None, limiter,
             wait_s: float = 60, sleep=time.sleep) -> dict:
    target = arr_target(c, title, year)
    if not target:
        return {"done": False, "reason": NOT_IN_ARR}
    name, item, _ = target
    label = _label(item)
    if not item.get("monitored"):
        return {"done": False, "title": label,
                "reason": "It isn't being watched for (not monitored), so it won't be searched. If they still want "
                          "it, they can request it again in Seerr."}
    if name == "radarr":
        if item.get("hasFile"):
            return {"done": False, "title": label, "reason": "The movie is already on the server."}
        body = {"name": "MoviesSearch", "movieIds": [item["id"]]}
    else:
        if season is not None:
            s = next((x for x in item.get("seasons", []) if x.get("seasonNumber") == season), None)
            if not s:
                return {"done": False, "title": label, "reason": f"The show has no season {season}."}
            if not s.get("monitored"):
                return {"done": False, "title": label,
                        "reason": f"Season {season} isn't being fetched (not monitored). Getting it means a new "
                                  "request in Seerr for that season."}
            if (s.get("statistics") or {}).get("percentOfEpisodes", 0) >= 100:
                return {"done": False, "title": label, "reason": f"Every episode of season {season} is on the server."}
            body = {"name": "SeasonSearch", "seriesId": item["id"], "seasonNumber": season}
        else:
            st = item.get("statistics") or {}
            if st.get("episodeCount", 0) and st.get("episodeFileCount", 0) >= st.get("episodeCount", 0):
                return {"done": False, "title": label, "reason": "Every wanted episode is on the server."}
            body = {"name": "SeriesSearch", "seriesId": item["id"]}
    wait = limiter(f"search:{name}:{item['id']}", 1800)
    if wait:
        return _limited("A search for this title", wait)
    return {"done": True, "searched": label, "season": season if name == "sonarr" else None,
            **_search_and_report(c, name, item["id"], body, wait_s, sleep)}


def _search_and_report(c: Clients, name: str, item_id: int, body: dict, wait_s: float, sleep) -> dict:
    cmd = c.arr_command(name, body)
    search = _await_command(c, name, cmd.get("id"), wait_s, sleep) if cmd.get("id") else "started"
    downloading = _downloads(c, name, item_id)
    out = {"search": search, "downloading_now": downloading}
    if search == "finished" and not downloading:
        out["note"] = ("Nothing acceptable was found. why_nothing_qualifies explains what's out there and why it "
                       "was turned down.")
    elif search == "still running":
        out["note"] = "The search is still going; check the queue in a few minutes."
    elif search == "failed":
        out["note"] = "The search itself failed; check indexer_health."
    return out


def _released(movie: dict, now: float) -> str:
    """The earliest digital or disc release date that has passed (YYYY-MM-DD), or ''."""
    passed = []
    for field in ("digitalRelease", "physicalRelease"):
        when = movie.get(field) or ""
        try:
            t = calendar.timegm(time.strptime(when[:19], "%Y-%m-%dT%H:%M:%S"))   # Radarr's dates are UTC
        except ValueError:
            continue
        if t <= now:
            passed.append(when[:10])
    return min(passed) if passed else ""


def _proper_copies(c: Clients, movie: dict, default_id: int) -> dict:
    """Search now and count copies that only fail Early Release's quality rule but would pass
    Default's: a quality Default allows, under its size limit, with someone sharing it."""
    allowed = _allowed_qualities(c.quality_profile("radarr", default_id).get("items"))
    caps = {d.get("quality", {}).get("name"): d.get("maxSize") for d in c.quality_definitions("radarr")}
    runtime = movie.get("runtime") or 0
    proper, qualities = 0, set()
    for rel in c.releases("radarr", movieId=movie["id"]):
        q = ((rel.get("quality") or {}).get("quality") or {}).get("name")
        if q not in allowed or not (rel.get("seeders") or 0):
            continue
        cap = caps.get(q)
        if cap and runtime and (rel.get("size") or 0) > cap * runtime * 1024 * 1024:
            continue
        if any(categorize(_reason(r)) not in ("quality_not_wanted",) for r in rel.get("rejections") or []):
            continue
        proper += 1
        qualities.add(q)
    return {"proper_copies": proper, "qualities": sorted(qualities)}


def promote_early_release(c: Clients, title: str, year: int | None, proper_copy_out: bool, limiter,
                          wait_s: float = 60, sleep=time.sleep, now=time.time) -> dict:
    target = arr_target(c, title, year)
    if not target or target[0] != "radarr":
        return {"done": False, "reason": "No movie by that name in Radarr. This only applies to movies."}
    _, movie, _ = target
    label = _label(movie)
    profiles = {p.get("name"): p.get("id") for p in c.quality_profiles("radarr")}
    early, default = profiles.get(EARLY_PROFILE), profiles.get(DEFAULT_PROFILE)
    if early is None or default is None:
        return {"done": False, "escalate": True, "reason": "Radarr's profiles aren't what this tool expects. Escalate it."}
    if movie.get("qualityProfileId") != early:
        return {"done": False, "title": label, "reason": "It isn't on Early Release, so there's nothing to promote. "
                                                         "research or why_nothing_qualifies may help instead."}
    if not movie.get("monitored"):
        return {"done": False, "title": label, "reason": "It isn't being watched for (not monitored). If they still "
                                                         "want it, they can request it again in Seerr."}
    released = _released(movie, now())
    if not released and not proper_copy_out:
        return {"done": False, "title": label,
                "reason": "No digital or disc release date has passed yet, so it stays on Early Release (cam copies "
                          "only). If the person says a proper copy is out, call again with proper_copy_out=true and "
                          "the search results will be checked first."}
    wait = limiter(f"search:radarr:{movie['id']}", 1800)
    if wait:
        return _limited("A search for this movie", wait)
    evidence = {}
    if not released:
        evidence = _proper_copies(c, movie, default)
        if not evidence["proper_copies"]:
            return {"done": False, "title": label, **evidence,
                    "reason": "The search found no proper copy yet (only cams or copies too big for the server), so it "
                              "stays on Early Release. Copies labelled as proper before the official release are often "
                              "relabelled cams. It's promoted automatically once a digital or disc date passes."}
    c.radarr_set_profile(movie["id"], default)
    now_on = c.arr_item("radarr", movie["id"]).get("qualityProfileId")
    if now_on != default:
        return {"done": False, "title": label, "escalate": True, "reason": "Radarr didn't take the change. Escalate it."}
    out = {"done": True, "promoted": label, "because": f"released {released}" if released else
           f"{evidence['proper_copies']} proper copies found ({', '.join(evidence['qualities'])})"}
    out.update(_search_and_report(c, "radarr", movie["id"], {"name": "MoviesSearch", "movieIds": [movie["id"]]},
                                  wait_s, sleep))
    return out


def switch_to_early_release(c: Clients, title: str, year: int | None, confirm: bool, limiter, asked_by: str = "",
                            wait_s: float = 60, sleep=time.sleep, now: float | None = None) -> dict:
    """The one move onto Early Release: a requested movie on Default that's in theaters, not out on digital
    or disc, with no file and nothing downloading. promote_early_release (and the daily job) move it back."""
    target = arr_target(c, title, year)
    if not target or target[0] != "radarr":
        return {"done": False, "reason": "No movie by that name in Radarr: it has to be requested first "
                                         "(request_title with early_release=true does both)."}
    _, movie, r = target
    label = _label(movie)
    profiles = {p.get("name"): p.get("id") for p in c.quality_profiles("radarr")}
    early, default = profiles.get(EARLY_PROFILE), profiles.get(DEFAULT_PROFILE)
    if early is None or default is None:
        return {"done": False, "escalate": True, "reason": "Radarr's profiles aren't what this tool expects. Escalate it."}
    if movie.get("qualityProfileId") == early:
        return {"done": False, "title": label, "reason": "It's already on Early Release."}
    if movie.get("qualityProfileId") != default:
        return {"done": False, "title": label, "escalate": True,
                "reason": "It's on a profile other than Default; only the admin changes that. Escalate it."}
    if not movie.get("monitored"):
        return {"done": False, "title": label, "reason": "It isn't being watched for (not monitored). If they still "
                                                         "want it, request it again."}
    if movie.get("hasFile"):
        return {"done": False, "title": label, "reason": "A copy is already on the server."}
    if _downloads(c, "radarr", movie["id"]):
        return {"done": False, "title": label, "reason": "A copy is downloading right now."}
    release = movie_release(c.seerr_details("movie", r["id"]), today_utc(now))
    if release["stage"] != "in_theaters":
        why = ("it's already out on digital or disc, so a proper copy comes the usual way" if release["stage"] == "out"
               else "it isn't in theaters yet, so there are no early copies to get")
        return {"done": False, "title": label, "release": release, "reason": f"Early Release isn't for it: {why}."}
    if not confirm:
        return {"done": False, "would_switch": label, "release": release,
                "what_it_does": "Moves it to Early Release: Radarr then takes a cam or screener copy (worse picture "
                                "and sound) and searches now. Once a digital or disc release date passes, the "
                                "daily job moves it back to Default and a proper copy replaces the cam.",
                "next": "Make sure they want a cam copy now rather than waiting, then call again with confirm=true."}
    wait = limiter(f"search:radarr:{movie['id']}", 1800)
    if wait:
        return _limited("A search for this movie", wait)
    c.radarr_set_profile(movie["id"], early)
    if c.arr_item("radarr", movie["id"]).get("qualityProfileId") != early:
        return {"done": False, "title": label, "escalate": True, "reason": "Radarr didn't take the change. Escalate it."}
    RequestLog(c.cfg.state_dir).add(title=label, kind="movie", seasons=None, profile="Early Release",
                                    asked_by=asked_by[:200], result="switched to Early Release")
    out = {"done": True, "switched": label, "release": release}
    out.update(_search_and_report(c, "radarr", movie["id"], {"name": "MoviesSearch", "movieIds": [movie["id"]]},
                                  wait_s, sleep))
    return out


def subtitle_search(c: Clients, title: str, year: int | None, limiter) -> dict:
    target = arr_target(c, title, year)
    if not target:
        return {"done": False, "reason": NOT_IN_ARR}
    name, item, _ = target
    label = _label(item)
    kind = "movie" if name == "radarr" else "tv"
    if kind == "movie" and not item.get("hasFile"):
        return {"done": False, "title": label, "reason": "The movie isn't on the server yet, so there's nothing to "
                                                         "find subtitles for."}
    if kind == "tv" and not (item.get("statistics") or {}).get("episodeFileCount"):
        return {"done": False, "title": label, "reason": "No episodes are on the server yet."}
    before = c.bazarr_missing(kind, item["id"])
    if not any(before):
        return {"done": False, "title": label, "nothing_missing": True,
                "reason": "Bazarr has every subtitle language this server is set to fetch for it. If they can't see "
                          "them, check the subtitle setting in their player, or escalate a request for another "
                          "language."}
    wait = limiter(f"subtitles:{name}:{item['id']}", 1800)
    if wait:
        return _limited("A subtitle search for this title", wait)
    out = {"done": True, "searched": label}
    try:
        c.bazarr_search_missing(kind, item["id"])
    except ServiceError as exc:
        if "no answer" not in str(exc):
            raise
        out["note"] = "Bazarr is still searching (a show can take a while); check again in a few minutes."
        return out
    try:
        missing = c.bazarr_missing(kind, item["id"])
    except ServiceError:
        return {**out, "note": "The search ran, but Bazarr didn't say what's still missing."}
    if kind == "movie":
        langs = missing[0] if missing else []
        out["still_missing"] = langs
        out["note"] = ("Subtitles found; they'll show in Jellyfin shortly (a metadata refresh helps if not)."
                       if not langs else "No acceptable subtitles found yet for: " + ", ".join(langs)
                       + ". Bazarr keeps looking on its own schedule.")
    else:
        lacking, had = sum(1 for m in missing if m), sum(1 for m in before if m)
        out["episodes_missing_subtitles"] = {"before": had, "after": lacking}
        out["note"] = ("Every episode on the server has its subtitles now." if not lacking else
                       f"{lacking} episodes still have no acceptable subtitles; Bazarr keeps looking on its own "
                       "schedule.")
    return out


# ---------------------------------------------------------------------------
# Seerr requests


def _requested(c: Clients, title: str, year: int | None) -> list:
    """Seerr matches that have requests: [(search result, its requests)]."""
    out = []
    for r in c.seerr_search(title)[:5]:
        if (year and _year(r) != str(year)) or not r.get("mediaInfo"):
            continue
        reqs = (c.seerr_details(r["mediaType"], r["id"]).get("mediaInfo") or {}).get("requests") or []
        if reqs:
            out.append((r, reqs))
    return out


def _seerr_label(r: dict) -> str:
    return f"{r.get('title') or r.get('name') or '?'} ({_year(r)})".replace(" ()", "")


def retry_request(c: Clients, title: str, year: int | None, limiter) -> dict:
    found = _requested(c, title, year)
    failed = [(r, q) for r, reqs in found for q in reqs if q.get("status") == 4]
    if not failed:
        if not found:
            return {"done": False, "reason": "No request found for that title. Check the name with find_title."}
        return {"done": False, "reason": "None of the requests for it have failed, so there's nothing to retry. "
                                         "find_title shows where it is."}
    if len({r["id"] for r, _ in failed}) > 1:
        return {"done": False, "reason": "Failed requests for more than one title match; ask which, and give the year.",
                "matches": sorted({_seerr_label(r) for r, _ in failed})}
    r = failed[0][0]
    results = []
    for _, q in failed:
        wait = limiter(f"retry:{q['id']}", 3600)
        if wait:
            return _limited("A retry of this request", wait)
        after = c.seerr_retry(q["id"])
        results.append({1: "waiting for approval", 2: "approved", 3: "declined", 4: "failed again",
                        5: "completed"}.get(after.get("status"), "unknown"))
    ok = all(x in ("approved", "completed") for x in results)
    return {"done": True, "retried": _seerr_label(r), "request_now": results,
            "note": "It reached the downloader; find_title shows its progress." if ok else
                    "It failed again: Sonarr/Radarr didn't accept it. Escalate it."}


def cancel_request(c: Clients, title: str, year: int | None, confirm: bool) -> dict:
    found = _requested(c, title, year)
    if not found:
        return {"done": False, "reason": "No request found for that title" + (f" from {year}" if year else "")
                + ". Check the name with find_title."}
    if len(found) > 1:
        return {"done": False, "reason": "More than one requested title matches; ask which, and give the year.",
                "matches": [_seerr_label(r) for r, _ in found]}
    r, reqs = found[0]
    label, kind = _seerr_label(r), r["mediaType"]
    blockers = []
    if (r.get("mediaInfo") or {}).get("status") in (4, 5):
        blockers.append("some or all of it is already on the server")
    name, item = None, None
    if kind == "movie":
        item = next((m for m in c.radarr_movies() if m.get("tmdbId") == r.get("id")), None)
        name = "radarr"
        if item and item.get("hasFile"):
            blockers.append("the movie file is on the server")
    else:
        item = arr_series_for(c.sonarr_series(), r)
        name = "sonarr"
        files = ((item or {}).get("statistics") or {}).get("episodeFileCount", 0)
        if files:
            blockers.append(f"{files} episodes are on the server")
    if item and _downloads(c, name, item["id"]):
        blockers.append("it's downloading right now")
    if blockers:
        return {"done": False, "title": label, "escalate": True,
                "reason": "Can't cancel it: " + "; ".join(dict.fromkeys(blockers)) + ". Cancelling would mean "
                          "removing a download or files, which only the admin does. Escalate it."}
    if not confirm:
        return {"done": False, "would_cancel": label, "type": "movie" if kind == "movie" else "TV show",
                "requests": len(reqs),
                "what_it_does": "Deletes the request in Seerr and stops Sonarr/Radarr looking for it. No files are "
                                "touched, and it can be requested again in Seerr later.",
                "next": "Confirm the exact title and year with the person, then call again with confirm=true."}
    if item:
        c.arr_set_monitored(name, item["id"], False)
    for q in reqs:
        c.seerr_delete_request(q["id"])
    left = (c.seerr_details(kind, r["id"]).get("mediaInfo") or {}).get("requests") or []
    still_watched = bool(item) and bool(c.arr_item(name, item["id"]).get("monitored"))
    out = {"done": not left and not still_watched, "cancelled": label, "requests_deleted": len(reqs),
           "requests_left": len(left),
           "downloader": ("still looking for it" if still_watched else "stopped looking for it") if item
           else "never had it"}
    out["note"] = ("Cancelled. Say in the channel what you cancelled, without saying who asked for it."
                   if out["done"] else "Only partly cancelled; escalate it.")
    return out


def _match(c: Clients, title: str, year: int | None, media_type: str | None, tmdb_id: int | None = None) -> list:
    """Seerr search results for the title, most popular first: the one with tmdb_id if given, else
    exact-title matches if there are any, else the close ones."""
    results = [r for r in c.seerr_search(title)[:10]
               if (not year or _year(r) == str(year)) and (not media_type or r["mediaType"] == media_type)]
    results.sort(key=lambda r: -(r.get("popularity") or 0))
    if tmdb_id:
        return [r for r in results if r.get("id") == tmdb_id]
    want = title.strip().lower()
    exact = [r for r in results if (r.get("title") or r.get("name") or "").lower() == want]
    return exact or results


def _limit_left(q: dict, noun: str) -> str:
    if not q or not q.get("limit"):
        return "no limit"
    return f"{max(q['limit'] - q.get('used', 0), 0)} of {q['limit']} {noun} left this week"


def _after_request(kind: str, out: dict) -> str:
    """What Kerrigan says once a request is filed: one line, true for the title's release stage."""
    release = out.get("release") or {}
    stage = release.get("stage") if kind == "movie" else None
    if stage == "not_out":
        when = (f" (digital release expected {release['digital']})" if release.get("digital")
                else f" (in theaters {release['theatrical']})" if release.get("theatrical") else "")
        now = (f"It isn't out yet{when}: say so, and that it downloads by itself once a proper copy exists. "
               "Don't say it's being searched for.")
    elif stage == "in_theaters" and out.get("profile") == "Early Release":
        now = ("It's on Early Release: a cam copy downloads when one turns up, and a proper copy replaces it after "
               "the digital release. Say so.")
    elif stage == "in_theaters":
        when = (f"expected {release['digital']}" if release.get("digital") else "no date yet")
        now = (f"It's still in theaters, so nothing downloads until the digital release ({when}). Say so; don't "
               "say it's being searched for.")
    else:
        now = "Radarr/Sonarr are searching for it now."
    return ("Confirm in one short line: the title, and that it's requested. " + now + " Don't explain the "
            "updates on every request: the server posts in the channel when it's ready, when a download fails, "
            "and after about six hours if nothing has turned up, and the pinned post says so. Mention it only on "
            "someone's first request in this conversation, or when they ask. If they come back: find_title shows "
            "whether it's downloading; if nothing is after a few minutes, why_nothing_qualifies explains why, and "
            "the skill's \"look further\" steps take over.")


def request_title(c: Clients, title: str, year: int | None, media_type: str | None, seasons: list | None,
                  early_release: bool, confirm: bool, asked_by: str, tmdb_id: int | None = None,
                  now: float | None = None, asked_by_id: str = "") -> dict:
    """File a normal Seerr request under Kerrigan's own account (approved automatically; Radarr/Sonarr
    then search the usual way)."""
    if media_type not in (None, "movie", "tv"):
        return {"done": False, "reason": "media_type is 'movie' or 'tv'."}
    found = _match(c, title, year, media_type, tmdb_id)
    if not found:
        return {"done": False, "reason": "Seerr found nothing by that name" + (f" from {year}" if year else "")
                                         + ". Check the spelling, or try without the year."}
    if len(found) > 1:
        return {"done": False, "reason": "More than one title matches. Ask which one they mean (the year, or "
                                         "what it's about), then call again with its tmdb_id.",
                "matches": [{"title": _seerr_label(r), "type": "movie" if r["mediaType"] == "movie" else "TV show",
                             "tmdb_id": r["id"], "about": (r.get("overview") or "")[:120]} for r in found[:5]]}
    r = found[0]
    kind, label = r["mediaType"], _seerr_label(r)
    details = c.seerr_details(kind, r["id"])
    media = details.get("mediaInfo") or {}
    status = media.get("status")
    if status == 6:
        return {"done": False, "title": label, "reason": "The admin has blocked this title in Seerr; escalate if "
                                                         "they really want it."}
    body = {"mediaType": kind, "mediaId": r["id"], "is4k": False}
    out = {"title": label, "type": "movie" if kind == "movie" else "TV show"}
    if kind == "movie":
        if seasons:
            return {"done": False, "title": label, "reason": "That's a movie; seasons are only for shows."}
        if status in (2, 3):
            return {"done": False, "title": label, "reason": "It's already requested. find_title says how it's going."}
        if status in (4, 5):
            return {"done": False, "title": label, "reason": "It's already on the server."}
        profile = "Default"
        release = movie_release(details, today_utc(now))
        out["release"] = release
        if early_release:
            if release["stage"] == "out":
                return {"done": False, "title": label, "release": release,
                        "reason": "It's already out on digital or disc, so Early Release isn't for it: request it "
                                  "without early_release and a proper copy comes the usual way."}
            if release["stage"] != "in_theaters":
                return {"done": False, "title": label, "release": release,
                        "reason": "It isn't in theaters yet, so there are no early copies to get. Request it without "
                                  "early_release; it downloads by itself once a proper copy is out."}
            early = next((p for p in c.quality_profiles("radarr") if p.get("name") == EARLY_PROFILE), None)
            if not early:
                return {"done": False, "title": label, "escalate": True,
                        "reason": "The Early Release profile is missing in Radarr; escalate it."}
            body["profileId"], profile = early["id"], "Early Release"
        out["profile"] = profile
    else:
        if early_release:
            return {"done": False, "title": label, "reason": "Early Release is only for movies."}
        if not seasons:
            return {"done": False, "title": label,
                    "reason": "For a show, ask which seasons they'll watch and give them (seasons: [1, 2])."}
        exists = {s.get("seasonNumber") for s in details.get("seasons") or []}
        asked = sorted({int(n) for n in seasons})
        unknown = [n for n in asked if n not in exists]
        if unknown:
            return {"done": False, "title": label, "reason": f"It has no season {', '.join(map(str, unknown))}.",
                    "seasons": sorted(n for n in exists if n)}
        taken = {s.get("seasonNumber") for s in media.get("seasons") or [] if (s.get("status") or 1) >= 2}
        new = [n for n in asked if n not in taken]
        if not new:
            return {"done": False, "title": label,
                    "reason": "Those seasons are already requested or on the server. find_title says how it's going."}
        body["seasons"] = new
        out["seasons"] = new
        if len(new) < len(asked):
            out["already_requested_or_on_server"] = [n for n in asked if n in taken]
    me = desk_user(c)
    if me is None:
        return {"done": False, "escalate": True,
                "reason": "Your Seerr account isn't set up yet (the admin runs `overmind-desk requests account "
                          "--apply`). Escalate, and tell them to request it in Seerr meanwhile."}
    quota = c.seerr_quota(me["id"]).get("movie" if kind == "movie" else "tv") or {}
    noun = "movies" if kind == "movie" else "seasons"
    if quota.get("restricted"):
        return {"done": False, "title": label,
                "reason": f"Your weekly request limit ({quota.get('limit')} {noun}) is used up. They can request it "
                          "in Seerr themselves, under their own limit."}
    if not confirm:
        return {"done": False, "would_request": out, "your_limit": _limit_left(quota, noun),
                "what_it_does": "Files a request in Seerr under your account (Kerrigan), approved automatically. "
                                "Radarr or Sonarr then search right away and it downloads the usual way.",
                "next": "Confirm the exact title and year (and the seasons) with the person, then call again with "
                        "confirm=true, asked_by (their Discord name) and asked_by_id (the sender's id in this "
                        "message's conversation info). Without asked_by_id the update can't mention them, so "
                        "they aren't notified when it's ready."}
    body["userId"] = me["id"]
    code, res = c.seerr_post("/request", body)
    res = res if isinstance(res, dict) else {}
    log = RequestLog(c.cfg.state_dir)
    entry = dict(title=label, kind=kind, seasons=out.get("seasons"), profile=out.get("profile"),
                 asked_by=asked_by[:200], asked_by_id=asked_by_id if asked_by_id.isdigit() else "")
    if code != 201:
        why = str(res.get("message") or f"HTTP {code}")[:300]
        log.add(**entry, result=f"refused: {why}")
        return {"done": False, "title": label, "reason": f"Seerr turned the request down: {why}"}
    log.add(**entry, request_id=res.get("id"),
            result=f"request {res.get('id')} {REQUEST_STATUS.get(res.get('status'), res.get('status'))}")
    return {"done": True, "requested": out, "status": REQUEST_STATUS.get(res.get("status"), "filed"),
            "next": _after_request(kind, out)}


# ---------------------------------------------------------------------------
# Restarts


def broken(c: Clients, name: str, svc_state) -> str:
    """'' if the service works, else what's wrong. Only a failing container state or a failing
    functional check counts; warnings in an Arr's health list don't."""
    state = svc_state(name)
    if state != "unknown" and not state.startswith("running"):
        return f"its container is {state}"
    if "(unhealthy)" in state:
        return "its container reports itself unhealthy"
    check = {"jellyfin": c.jellyfin_health, "seerr": lambda: bool(c.seerr_status().get("version")),
             "sonarr": lambda: c.arr_ping("sonarr"), "radarr": lambda: c.arr_ping("radarr"),
             "prowlarr": lambda: c.arr_ping("prowlarr"), "bazarr": c.bazarr_ok}[name]
    try:
        return "" if check() else "it answers, but says it isn't working"
    except ServiceError as exc:
        return f"it doesn't answer ({exc})"


def restart_service(c: Clients, service: str, confirm: bool, restarts: RestartLog, svc_state, restarter,
                    settle_s: float = 90, sleep=time.sleep) -> dict:
    name = service.strip().lower()
    if name not in svc.RESTART_NAMES:
        return {"done": False, "reason": "Only " + ", ".join(LABELS.values()) + " can be restarted from here. "
                                         "Anything else is the admin's: escalate it."}
    label = LABELS[name]
    why_broken = broken(c, name, svc_state)
    if not why_broken:
        return {"done": False, "reason": f"{label} is working, so restarting it isn't allowed. The problem is "
                                         "somewhere else; keep diagnosing."}
    refusal = restarts.refusal(name)
    if refusal:
        return {"done": False, "reason": refusal, "escalate": True, "broken_because": why_broken}
    if not confirm:
        return {"done": False, "would_restart": label, "broken_because": why_broken,
                "next": f"Say in the channel first that restarting {label} interrupts anyone using it"
                        + (" (anyone watching stops)" if name == "jellyfin" else "")
                        + ", then call again with confirm=true."}
    refusal = restarts.claim(name)
    if refusal:
        return {"done": False, "reason": refusal, "escalate": True}
    restarter(name)   # overmind-svc itself waits up to 2 minutes for running/healthy
    after = broken(c, name, svc_state)
    for _ in range(int(settle_s // 5)):   # apps without a health check answer a little after "running"
        if not after:
            break
        sleep(5)
        after = broken(c, name, svc_state)
    return {"done": not after, "restarted": label, "working_now": not after,
            **({"still_wrong": after} if after else {}),
            "note": f"{label} is working again." if not after else
                    f"{label} is still broken after the restart. Don't restart it again: escalate it."}


# ---------------------------------------------------------------------------
# Download proposals: filed here, approved by the operator on the server (proposals.py)


def propose_download(c: Clients, props, title: str, source: str, release_title: str, why_missed: str,
                     year: int | None = None, season: int | None = None, link: str = "", page_url: str = "",
                     size_gb: float | None = None, seeders: int | None = None, quality: str = "", notes: str = "",
                     asked_by: str = "") -> dict:
    from .proposals import TOO_BIG, check_link
    if source not in ("indexer", "web"):
        return {"done": False, "reason": "source must be 'indexer' (a copy from why_nothing_qualifies' candidates) "
                                         "or 'web' (a magnet or .torrent link you found)."}
    target = arr_target(c, title, year)
    if not target:
        return {"done": False, "reason": "It has to be requested first (request_title), so Sonarr or Radarr can "
                                         "import what's downloaded. " + NOT_IN_ARR}
    name, item, _ = target
    if not item.get("monitored"):
        return {"done": False, "reason": "It isn't being watched for (not monitored); it needs a new request "
                                         "(request_title)."}
    if not release_title.strip():
        return {"done": False, "reason": "Give the release's exact name (as the indexer or the page shows it)."}
    if TOO_BIG.search(release_title):
        return {"done": False, "reason": "4K and Remux copies are too big for this server to play; pick a 1080p or "
                                         "smaller copy."}
    if name == "sonarr" and season is None:
        return {"done": False, "reason": "For a show, say which season the copy is for."}
    if source == "web":
        bad = check_link(link)
        if bad:
            return {"done": False, "reason": bad}
        if not page_url.startswith(("https://", "http://")):
            return {"done": False, "reason": "Give the page where you found it (page_url), so the admin can check it."}
    rec = props.add({"title": _label(item), "arr": name, "arr_id": item["id"],
                     "season": season if name == "sonarr" else None, "source": source,
                     "release_title": release_title.strip(), "link": link.strip() if source == "web" else "",
                     "page_url": page_url if source == "web" else "", "size_gb": size_gb, "seeders": seeders,
                     "quality": quality, "why_missed": why_missed, "notes": notes, "asked_by": asked_by})
    if isinstance(rec, str):
        return {"done": False, "reason": rec}
    return {"done": True, "proposal": rec["id"], "title": rec["title"],
            "next": "Post in the channel mentioning the admin (see USER.md) so they're notified, with the title, the "
                    "copy and why the normal search missed it. Tell the person it's waiting for the admin's approval; "
                    "nothing downloads until then."}


def proposal_status(c: Clients, props, title: str, year: int | None = None) -> dict:
    target = arr_target(c, title, year)
    if not target:
        return {"found": False, "reason": NOT_IN_ARR}
    name, item, _ = target
    mine = [p for p in props.all() if p.get("arr") == name and p.get("arr_id") == item["id"]]
    if not mine:
        return {"found": False, "title": _label(item), "reason": "No download proposal for this title."}
    words = {"pending": "waiting for the admin", "approved": "approved: it's been sent to the downloader",
             "declined": "declined by the admin"}
    return {"found": True, "title": _label(item),
            "proposals": [{"id": p["id"], "filed": p.get("time"), "release": p.get("release_title"),
                           "status": words.get(p.get("status"), p.get("status")),
                           **({"admin_said": p["reason"]} if p.get("reason") else {})} for p in mine[-3:]],
            "note": "Once approved, find_title shows the download's progress."}
