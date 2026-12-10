"""What each tool does, as plain functions over Clients. Results are short,
plain-language facts for the agent to explain; server.py adds limits,
logging and redaction. Read-only: nothing here changes a service."""
import datetime as dt
import os

from .http import ServiceError
from .release import movie_release
from .services import MEDIA_STATUS, REQUEST_STATUS, Clients
from .svc import container_state

# ---------------------------------------------------------------------------
# service_health


def service_health(c: Clients, svc_state=None) -> dict:
    svc_state = svc_state or (lambda name: container_state(c.cfg.svc, name))
    out = []

    def check(name, fn, container=None):
        entry = {"service": name}
        if container:
            state = svc_state(container)
            if state not in ("unknown",) and not state.startswith("running"):
                entry.update(status="stopped", details=[f"container is {state}"])
                out.append(entry)
                return
        try:
            ok, details = fn()
            entry.update(status="working" if ok else "has problems", details=details)
        except ServiceError as exc:
            entry.update(status="not answering", details=[str(exc)])
        out.append(entry)

    def arr(name):
        def fn():
            if not c.arr_ping(name):
                return False, ["doesn't answer its ping"]
            issues = c.arr_health(name)
            details = [f"{i.get('type', 'notice')}: {i.get('message', '')}" for i in issues]
            return not any(i.get("type") == "error" for i in issues), details
        return fn

    check("Jellyfin", lambda: (c.jellyfin_health(), []), "jellyfin")
    check("Seerr", lambda: (bool(c.seerr_status().get("version")), []), "seerr")
    check("Sonarr", arr("sonarr"), "sonarr")
    check("Radarr", arr("radarr"), "radarr")
    check("Prowlarr", arr("prowlarr"), "prowlarr")
    check("Bazarr", lambda: (c.bazarr_ok(), []), "bazarr")

    def transmission():
        stats = c.transmission("session-stats")
        return True, [f"{stats.get('activeTorrentCount', 0)} active, "
                      f"{stats.get('pausedTorrentCount', 0)} paused, {stats.get('torrentCount', 0)} total"]
    check("Transmission", transmission, "transmission")
    check("Cleanuparr", lambda: (c.cleanuparr_health(), []))

    vpn = svc_state("gluetun")
    if vpn == "unknown":
        vpn_word = "unknown"
    elif "(healthy)" in vpn:
        vpn_word = "connected"
    else:
        vpn_word = "not connected"
    return {"services": out, "vpn": vpn_word,
            "note": "Downloads only run while the VPN is connected." if vpn_word == "not connected" else ""}


# ---------------------------------------------------------------------------
# find_title and queue_summary


def _year(r: dict) -> str:
    return (r.get("releaseDate") or r.get("firstAirDate") or "")[:4]


def _queue_entry(item: dict, kind: str) -> dict:
    if kind == "movie":
        m = item.get("movie") or {}
        what = f"{m.get('title', item.get('title', '?'))} ({m.get('year', '')})".replace(" ()", "")
    else:
        s, e = item.get("series") or {}, item.get("episode") or {}
        what = s.get("title", item.get("title", "?"))
        if e:
            what += f" S{e.get('seasonNumber', 0):02d}E{e.get('episodeNumber', 0):02d}"
    size, left = item.get("size") or 0, item.get("sizeleft") or 0
    state = item.get("trackedDownloadState") or item.get("status") or "unknown"
    words = {"downloading": "downloading", "importPending": "downloaded, waiting to be imported",
             "importBlocked": "downloaded, but can't be imported", "importing": "importing",
             "failedPending": "failed", "failed": "failed", "ignored": "ignored",
             "queued": "waiting in line", "paused": "paused", "delay": "held back briefly by a delay rule",
             "completed": "downloaded"}.get(state, state)
    problems = [m for sm in item.get("statusMessages") or [] for m in sm.get("messages") or []]
    if item.get("errorMessage"):
        problems.append(item["errorMessage"])
    return {"what": what, "state": words, "progress_percent": round(100 * (1 - left / size)) if size else None,
            "time_left": item.get("timeleft"), "problems": problems[:5],
            "_movie_id": item.get("movieId"), "_series_id": item.get("seriesId")}


def queue_summary(c: Clients, keep_ids: bool = False) -> dict:
    items, errors = [], []
    for name, kind in (("radarr", "movie"), ("sonarr", "tv")):
        try:
            items += [_queue_entry(i, kind) for i in c.queue(name)]
        except ServiceError as exc:
            errors.append(f"{name.capitalize()} {exc}")
    if not keep_ids:
        for i in items:
            i.pop("_movie_id"), i.pop("_series_id")
    return {"downloads": items, "count": len(items), "errors": errors}


NEW_DAYS = 14


def server_snapshot(c: Clients, storage_paths, now: dt.datetime | None = None) -> dict:
    """The state of the server in one look: downloading now, new on the server, requested and waiting
    for a copy, library size and space. A section whose service doesn't answer says so; the rest stand."""
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = (now - dt.timedelta(days=NEW_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    out, errors = {}, []

    downloading = queue_summary(c, keep_ids=True)
    out["downloading"] = [{k: d[k] for k in ("what", "state", "progress_percent", "time_left")}
                          for d in downloading["downloads"]]
    errors += downloading["errors"]

    try:
        movies, shows = [], {}
        for i in c.jellyfin_recent():
            if str(i.get("DateCreated") or "")[:19] < cutoff:
                continue
            if i.get("Type") == "Movie":
                movies.append(f"{i.get('Name')} ({i.get('ProductionYear')})".replace(" (None)", ""))
            elif i.get("Type") == "Episode" and i.get("SeriesName"):
                shows[i["SeriesName"]] = shows.get(i["SeriesName"], 0) + 1
        out["new_on_server"] = {"days": NEW_DAYS, "movies": movies[:30],
                                "shows": [f"{name}: {n} new episode{'s' if n > 1 else ''}"
                                          for name, n in list(shows.items())[:20]]}
    except ServiceError as exc:
        errors.append(f"Jellyfin {exc}")

    busy_movies = {d["_movie_id"] for d in downloading["downloads"] if d["_movie_id"]}
    busy_series = {d["_series_id"] for d in downloading["downloads"] if d["_series_id"]}
    waiting = []
    try:
        for m in c.radarr_movies():
            if (m.get("monitored") and not m.get("hasFile") and m.get("isAvailable", True)
                    and m.get("id") not in busy_movies):
                waiting.append((m.get("added") or "", f"{m.get('title')} ({m.get('year')})"))
    except ServiceError as exc:
        errors.append(f"Radarr {exc}")
    try:
        for sr in c.sonarr_series():
            st = sr.get("statistics") or {}
            have, want = st.get("episodeFileCount") or 0, st.get("episodeCount") or 0
            if sr.get("monitored") and want > have and sr.get("id") not in busy_series:
                waiting.append((sr.get("added") or "", f"{sr.get('title')}: {want - have} episodes missing"))
    except ServiceError as exc:
        errors.append(f"Sonarr {exc}")
    waiting.sort(reverse=True)
    out["requested_waiting_for_a_copy"] = {"count": len(waiting), "newest": [w for _, w in waiting[:10]]}

    try:
        n = c.jellyfin_counts()
        out["library"] = {"movies": n.get("MovieCount"), "shows": n.get("SeriesCount"),
                          "episodes": n.get("EpisodeCount")}
    except ServiceError as exc:
        errors.append(f"Jellyfin {exc}")
    out["space"] = storage_level(storage_paths)
    out["errors"] = errors
    out["note"] = ("New on the server is ready to watch tonight. Don't offer to request anything downloading "
                   "or waiting for a copy: say it's on its way.")
    return out


def find_title(c: Clients, title: str) -> dict:
    results = c.seerr_search(title)[:3]
    if not results:
        return {"matches": [], "note": "Seerr found nothing by that name."}
    movies = c.radarr_movies() if any(r["mediaType"] == "movie" for r in results) else []
    series = c.sonarr_series() if any(r["mediaType"] == "tv" for r in results) else []
    queues, profiles = {}, None
    try:
        jf = c.jellyfin_search(title)
    except ServiceError:
        jf = None
    matches = []
    for r in results:
        kind = r["mediaType"]
        name = r.get("title") or r.get("name") or "?"
        mi = r.get("mediaInfo") or {}
        requests, details = [], None
        if mi or kind == "movie":   # search results leave requests and release dates out; details have them
            try:
                details = c.seerr_details(kind, r["id"])
                full = (details.get("mediaInfo") or {}).get("requests") or []
                requests = [REQUEST_STATUS.get(q.get("status"), "unknown") for q in full]   # statuses, never who
            except ServiceError:
                requests = ["unknown"] if mi else []
        entry = {"title": name, "year": _year(r), "type": "movie" if kind == "movie" else "TV show",
                 "seerr": MEDIA_STATUS.get(mi.get("status"), "not requested") if mi else "not requested",
                 "requests": requests}
        if kind == "movie":
            if details is not None and mi.get("status") not in (4, 5):
                entry["release"] = movie_release(details)
            m = next((x for x in movies if x.get("tmdbId") == r.get("id")), None)
            if m:
                entry["downloader"] = {"added": True, "monitored": m.get("monitored"),
                                       "file": "in the library" if m.get("hasFile") else "no file yet"}
                if profiles is None:
                    try:
                        profiles = {p.get("id"): p.get("name") for p in c.quality_profiles("radarr")}
                    except ServiceError:
                        profiles = {}
                if profiles.get(m.get("qualityProfileId")) == "Early Release - Temporary":
                    entry["downloader"]["profile"] = ("Early Release: cam copies only, until it's out on digital "
                                                      "or disc (promote_early_release)")
                q = queues.setdefault("radarr", c.queue("radarr"))
                entry["downloading"] = [_queue_entry(i, "movie") for i in q if i.get("movieId") == m.get("id")]
            else:
                entry["downloader"] = {"added": False}
        else:
            s = arr_series_for(series, r)
            if s:
                st = s.get("statistics") or {}
                have, wanted = st.get("episodeFileCount", 0), st.get("episodeCount", 0)
                total = st.get("totalEpisodeCount", wanted)
                episodes = f"{have} of the {wanted} wanted episodes are on the server"
                if total > wanted:
                    episodes += f"; the show has {total}, the rest aren't being fetched (not monitored)"
                entry["downloader"] = {"added": True, "monitored": s.get("monitored"), "episodes": episodes}
                q = queues.setdefault("sonarr", c.queue("sonarr"))
                entry["downloading"] = [_queue_entry(i, "tv") for i in q if i.get("seriesId") == s.get("id")]
            else:
                entry["downloader"] = {"added": False}
        for d in entry.get("downloading", []):
            d.pop("_movie_id"), d.pop("_series_id")
        if jf is not None:
            entry["in_jellyfin"] = any((i.get("Name", "").lower() == name.lower())
                                       and (not entry["year"] or str(i.get("ProductionYear", "")) == entry["year"])
                                       for i in jf)
        matches.append(entry)
    return {"matches": matches}


# ---------------------------------------------------------------------------
# why_nothing_qualifies

CATEGORIES = (
    ("too_small", ("minimum size", "smaller than")),
    ("too_big", ("maximum size", "larger than", "size")),
    ("no_seeders", ("seeder",)),
    ("blocklisted", ("blocklist",)),
    ("language", ("language",)),
    ("not_released", ("not yet", "release date", "aired", "minimum age", " cam", "telesync", "delay")),
    ("already_have", ("existing file", "already", "cutoff")),
    ("quality_not_wanted", ("not wanted in profile", "quality")),
)


def _reason(rej) -> str:
    return rej if isinstance(rej, str) else (rej.get("reason") or rej.get("message") or "") if isinstance(rej, dict) else ""


def categorize(reason: str) -> str:
    low = reason.lower()
    for cat, words in CATEGORIES:
        if any(w in low for w in words):
            return cat
    return "other"


def _allowed_qualities(items) -> set:
    names = set()
    for it in items or []:
        if it.get("items"):
            if it.get("allowed"):
                names |= {sub.get("quality", {}).get("name") for sub in it["items"]}
            else:
                names |= _allowed_qualities(it["items"])
        elif it.get("allowed") and it.get("quality"):
            names.add(it["quality"].get("name"))
    names.discard(None)
    return names


def _limits(c: Clients, name: str, profile_id: int, runtime_min: int) -> dict:
    try:
        profile = c.quality_profile(name, profile_id)
        allowed = _allowed_qualities(profile.get("items"))
        defs = [d for d in c.quality_definitions(name) if d.get("quality", {}).get("name") in allowed]
        caps = [d.get("maxSize") for d in defs if d.get("maxSize")]
    except ServiceError:
        return {}
    out = {"profile": profile.get("name"), "allowed_qualities": sorted(allowed)}
    if caps and runtime_min:
        out["largest_allowed_gb"] = round(max(caps) * runtime_min / 1024, 1)
        out["per"] = "movie" if name == "radarr" else "episode"
    return out


def arr_target(c: Clients, title: str, year: int | None = None):
    """The first Seerr match (optionally of that year) that Sonarr or Radarr has:
    ("radarr"|"sonarr", Arr item, Seerr result), or None."""
    movies, series = None, None
    for r in c.seerr_search(title)[:5]:
        if year and _year(r) != str(year):
            continue
        if r["mediaType"] == "movie":
            movies = movies if movies is not None else c.radarr_movies()
            m = next((x for x in movies if x.get("tmdbId") == r.get("id")), None)
            if m:
                return "radarr", m, r
        else:
            series = series if series is not None else c.sonarr_series()
            s = arr_series_for(series, r)
            if s:
                return "sonarr", s, r
    return None


def arr_series_for(series: list, r: dict):
    mi = r.get("mediaInfo") or {}
    return next((x for x in series if x.get("tmdbId") == r.get("id")
                 or (mi.get("tvdbId") and x.get("tvdbId") == mi.get("tvdbId"))), None)


NOT_IN_ARR = ("It isn't in Sonarr or Radarr yet, so nothing has been searched. It may not be requested "
              "(request_title can request it), or a request filed moments ago hasn't reached them yet.")


def why_nothing_qualifies(c: Clients, title: str, season: int | None = None, limiter=None) -> dict:
    target = arr_target(c, title)
    if not target:
        return {"found": False, "note": NOT_IN_ARR}
    name, item, r = target
    if name == "sonarr" and season is None:
        seasons = [s for s in item.get("seasons", []) if s.get("seasonNumber", 0) > 0 and s.get("monitored")
                   and (s.get("statistics") or {}).get("percentOfEpisodes", 0) < 100]
        season = seasons[0]["seasonNumber"] if seasons else None
        if season is None:
            return {"found": True, "title": item.get("title"), "note": "Every monitored season is complete."}
    key = f"release:{name}:{item.get('id')}:{season}"
    if limiter:
        wait = limiter(key)
        if wait:
            return {"found": True, "title": item.get("title"), "limited": True,
                    "retry_in_minutes": int(wait // 60) + 1,
                    "note": "This title was searched recently; searches hit the indexers, so they're spaced out."}
    return release_report(c, name, item, season)


def release_report(c: Clients, name: str, item: dict, season: int | None = None) -> dict:
    """Search the indexers now for one Arr item (a season, for a show) and explain the rejections, with
    the near-misses worth proposing. Slow; callers space it out."""
    params = {"movieId": item["id"]} if name == "radarr" else {"seriesId": item["id"], "seasonNumber": season}
    releases = c.releases(name, **params)
    counts, examples = {}, []
    approved = [x for x in releases if x.get("approved")]
    for rel in releases:
        if rel.get("approved"):
            continue
        reasons = [_reason(x) for x in rel.get("rejections") or []]
        cats = {categorize(x) for x in reasons if x} or {"other"}
        for cat in cats:
            counts[cat] = counts.get(cat, 0) + 1
        if len(examples) < 4 and reasons:
            examples.append(reasons[0])
    sizes = [x.get("size", 0) for x in releases if x.get("size")]
    from .proposals import TOO_BIG
    rejected = sorted((x for x in releases if not x.get("approved") and not TOO_BIG.search(x.get("title") or "")),
                      key=lambda x: -(x.get("seeders") or 0))
    candidates = [{"release": x.get("title"), "size_gb": round((x.get("size") or 0) / 1e9, 1),
                   "seeders": x.get("seeders") or 0,
                   "quality": ((x.get("quality") or {}).get("quality") or {}).get("name"),
                   "turned_down_because": next((_reason(r) for r in x.get("rejections") or [] if _reason(r)), "")}
                  for x in rejected[:6]]
    out = {"found": True, "title": item.get("title"), "year": item.get("year"),
           "season": season if name == "sonarr" else None,
           "releases_found": len(releases), "acceptable": len(approved),
           "rejected_by_reason": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
           "example_reasons": examples,
           "smallest_copy_gb": round(min(sizes) / 1e9, 1) if sizes else None,
           "most_seeders": max((x.get("seeders") or 0 for x in releases), default=0),
           "limits": _limits(c, name, item.get("qualityProfileId"), item.get("runtime") or 0),
           "candidates": candidates}
    if approved:
        out["note"] = ("Some copies are acceptable; the downloader should grab one on its next search, "
                       "or a re-search will.")
    return out


# ---------------------------------------------------------------------------
# indexer_health, storage_level, remote_access_check, cleanuparr_recent


def indexer_health(c: Clients) -> dict:
    indexers = c.prowlarr_indexers()
    enabled = [i for i in indexers if i.get("enable")]
    failing = c.prowlarr_indexer_status()
    issues = c.arr_health("prowlarr")
    word = ("none enabled" if not enabled else "all failing" if len(failing) >= len(enabled)
            else "some failing" if failing else "working")
    return {"status": word, "enabled": len(enabled), "failing": len(failing), "health_issues": len(issues)}


def _size(n: float) -> str:
    return f"{n / 1e12:.1f} TB" if n >= 1e12 else f"{n / 1e9:.0f} GB"


def storage_level(paths) -> dict:
    """The level, and free and total space summed over the distinct disks holding the paths."""
    seen, free, total = set(), 0, 0
    for p in paths:
        try:
            st = os.stat(p)
            if st.st_dev in seen:
                continue
            vfs = os.statvfs(p)
        except OSError:
            continue
        seen.add(st.st_dev)
        free += vfs.f_bavail * vfs.f_frsize
        total += vfs.f_blocks * vfs.f_frsize
    if not seen or not total:
        return {"level": "unknown"}
    share = free / total
    level = "plenty" if share >= 0.20 else "getting full" if share >= 0.05 else "full"
    return {"level": level, "free": _size(free), "total": _size(total), "used_percent": round(100 - 100 * share)}


# ---------------------------------------------------------------------------
# account_check: settings only. Never email, password, devices, addresses,
# watch history or what anyone requested.

# Seerr permission bits (server/lib/permissions.ts). ADMIN passes every check.
P_ADMIN, P_MANAGE_REQUESTS, P_REQUEST, P_AUTO_APPROVE = 2, 16, 32, 128
P_AUTO_APPROVE_MOVIE, P_AUTO_APPROVE_TV, P_REQUEST_ADVANCED = 256, 512, 8192
P_REQUEST_MOVIE, P_REQUEST_TV = 262144, 524288
SUBTITLE_MODES = {"Default": "as the file marks them (default and forced tracks)", "Always": "always",
                  "OnlyForced": "only forced ones (signs and foreign dialogue)", "None": "never",
                  "Smart": "when the audio isn't in their preferred language"}


def _can(bits: int, *perms) -> bool:
    return bool(bits & P_ADMIN) or any(bits & p for p in perms)


def seerr_permissions(bits: int) -> dict:
    return {"can_request_movies": _can(bits, P_REQUEST, P_REQUEST_MOVIE),
            "can_request_shows": _can(bits, P_REQUEST, P_REQUEST_TV),
            "movies_approved_automatically": _can(bits, P_AUTO_APPROVE, P_AUTO_APPROVE_MOVIE, P_MANAGE_REQUESTS),
            "shows_approved_automatically": _can(bits, P_AUTO_APPROVE, P_AUTO_APPROVE_TV, P_MANAGE_REQUESTS),
            "can_pick_movie_profile": _can(bits, P_REQUEST_ADVANCED)}


def _quota(q: dict, noun: str) -> str:
    if not q or not q.get("limit"):
        return "no limit"
    text = f"{q.get('used', 0)} of {q['limit']} {noun} used in the last {q.get('days', 7)} days"
    return text + " (limit reached)" if q.get("restricted") else text


def account_check(c: Clients, username: str) -> dict:
    name = username.strip().lstrip("@").lower()
    if not name:
        return {"found": False, "note": "Give the Jellyfin username (the name they sign in with)."}
    jf = next((u for u in c.jellyfin_users() if str(u.get("Name", "")).lower() == name), None)
    if jf is None:
        return {"found": False, "note": "No Jellyfin account has that username. Check the spelling (it's the "
                                        "name they sign in with); a new account is the admin's to make."}
    pol, conf = jf.get("Policy") or {}, jf.get("Configuration") or {}
    if pol.get("EnableAllFolders"):
        libraries = "all"
    else:
        names = c.jellyfin_libraries()
        libraries = [names[i] for i in (str(f).replace("-", "").lower() for f in pol.get("EnabledFolders") or [])
                     if i in names] or "none"
    if pol.get("IsDisabled"):   # Jellyfin disables an account after too many wrong passwords
        state = ("locked, probably by too many wrong passwords: the admin can unlock it"
                 if pol.get("InvalidLoginAttemptCount") else "disabled by the admin")
    else:
        state = "working"
    cap = pol.get("RemoteClientBitrateLimit") or 0
    jellyfin = {
        "account": state,
        "has_password": bool(jf.get("HasPassword")),
        "has_signed_in": bool(jf.get("LastLoginDate")),
        "libraries": libraries,
        "can_play_outside_home": bool(pol.get("EnableRemoteAccess")),
        "streaming_cap_outside_home": f"{cap / 1e6:g} Mbps" if cap else "none",
        "server_may_convert_video": bool(pol.get("EnableVideoPlaybackTranscoding")),
        "preferred_audio_language": conf.get("AudioLanguagePreference") or "the file's default",
        "subtitles": SUBTITLE_MODES.get(conf.get("SubtitleMode"), conf.get("SubtitleMode") or "default"),
        "preferred_subtitle_language": conf.get("SubtitleLanguagePreference") or "none set",
    }
    jf_id = str(jf.get("Id", "")).replace("-", "").lower()
    su = next((u for u in c.seerr_users()
               if str(u.get("jellyfinUserId") or "").replace("-", "").lower() == jf_id
               or str(u.get("jellyfinUsername") or "").lower() == name), None)
    if su is None:
        signin = c.seerr_signin_settings()
        if signin["media_server_login"] and signin["new_login"]:
            seerr = {"account": "not created yet: Seerr makes it the first time they sign in with their "
                                "Jellyfin username and password",
                     "after_first_sign_in": seerr_permissions(signin["default_permissions"])}
        else:
            seerr = {"account": "not created yet, and new Jellyfin sign-ins are off in Seerr: the admin has to "
                                "import the account"}
    else:
        bits = int(su.get("permissions") or 0)
        q = c.seerr_quota(su["id"])
        seerr = {"account": "working", **seerr_permissions(bits),
                 "movie_requests": _quota(q.get("movie"), "movies"),
                 "show_requests": _quota(q.get("tv"), "seasons")}
    return {"found": True, "username": jf.get("Name"), "jellyfin": jellyfin, "seerr": seerr,
            "note": "Audio and subtitle preferences here are the account's defaults; many apps (Wholphin "
                    "included) have their own settings that override them."}


def remote_access_check(c: Clients, probe) -> dict:
    cfg = c.cfg
    try:
        local = c.jellyfin_health()
    except ServiceError:
        local = False
    out = {"jellyfin_on_server": "working" if local else "not working",
           "jellyfin_address": cfg.jellyfin_public_url or None, "seerr_address": cfg.seerr_public_url or None}
    for label, url, path in (("jellyfin_from_outside", cfg.jellyfin_public_url, "/health"),
                             ("seerr_from_outside", cfg.seerr_public_url, "/api/v1/status")):
        if not url:
            out[label] = "not configured"
            continue
        try:
            out[label] = "reachable" if probe(url, path) == 200 else "not reachable"
        except ServiceError:
            out[label] = "not reachable"
    if not local:
        out["diagnosis"] = "Jellyfin itself isn't working on the server."
    elif out["jellyfin_from_outside"] == "not reachable":
        out["diagnosis"] = ("Jellyfin works on the server but can't be reached from outside: the way in is broken "
                            "on our side. Escalate it.")
    elif out["jellyfin_from_outside"] == "reachable":
        out["diagnosis"] = ("The server is reachable from outside, so the problem is most likely on their device "
                            "or network.")
    else:
        out["diagnosis"] = "The outside check isn't configured."
    return out


def _pick(d: dict, *keys):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def cleanuparr_recent(c: Clients, limit: int = 20) -> dict:
    events = c.cleanuparr_list("events", min(max(limit, 1), 50))
    strikes = c.cleanuparr_list("strikes", 1)
    items = [{"when": _pick(e, "timestamp", "createdAt", "created", "date", "time"),
              "kind": _pick(e, "eventType", "type", "action", "strikeType"),
              "what": _pick(e, "message", "title", "downloadName", "name", "reason"),
              "dry_run": _pick(e, "isDryRun", "dryRun")}
             for e in events.get("items", [])[:limit]]
    return {"events": items, "events_total": events.get("totalCount", len(items)),
            "active_strikes": strikes.get("totalCount", 0),
            "note": "" if items else "Cleanuparr hasn't recorded anything yet."}
