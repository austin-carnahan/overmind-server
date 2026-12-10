"""Recommendations: TMDB discovery, related titles and Rotten Tomatoes/IMDb
scores, all through Seerr (no keys of their own), plus Fresh Friday's weekly
candidates. Read-only except fresh.json, the record of what Fresh Friday
already posted. Taste and wording live in Kerrigan's recommendations skill;
this only gathers and filters."""
import datetime as dt
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .http import ServiceError
from .services import Clients

# on_server: one unmistakable word per state. (A "here" field reading
# "not here" was misread as on the server in testing.)
STATUS = {2: "requested, waiting for a copy", 3: "requested, waiting for a copy", 4: "partly", 5: "yes"}
SORTS = {"rating": "vote_average.desc", "popular": "popularity.desc", "new": "primary_release_date.desc"}
TV_SORTS = {"rating": "vote_average.desc", "popular": "popularity.desc", "new": "first_air_date.desc"}
POSTED_WEEKS = 26          # Fresh Friday doesn't repeat a title within this many weeks
NEW_DAYS = 14              # "new" = out on streaming or digital within this many days
DEEP_CUT_AGE = 15          # years: a deep cut is at least this old...
DEEP_CUT_VOTES = (100, 4000)   # ...and known, but not famous (TMDB vote count)
ACCLAIMED = 85             # critics' score that counts as acclaimed (or Certified Fresh)


def reception(rt_critics, rt_audience, rt_label) -> str:
    """Evidence for the skill's lanes, not a verdict: who loved it, and whether audiences and critics
    disagree (a sign of a cult or crowd favourite critics missed)."""
    if rt_critics is None:
        return "no Rotten Tomatoes score: go by IMDb and what people say"
    words = ("critics love it" if rt_critics >= ACCLAIMED or rt_label == "Certified Fresh"
             else "critics mixed" if rt_critics >= 60 else "critics panned it")
    if rt_audience is not None and rt_audience - rt_critics >= 20:
        words += "; audiences like it far more than critics (a possible cult or crowd favourite)"
    return words


def _year(r: dict) -> str:
    return (r.get("releaseDate") or r.get("firstAirDate") or "")[:4]


def _item(r: dict, kind: str | None = None) -> dict:
    kind = kind or r.get("mediaType")
    return {"title": r.get("title") or r.get("name"), "year": _year(r),
            "type": "movie" if kind == "movie" else "TV show", "media_type": kind, "tmdb_id": r.get("id"),
            "tmdb_rating": r.get("voteAverage"), "votes": r.get("voteCount"),
            "about": (r.get("overview") or "")[:180],
            "on_server": STATUS.get((r.get("mediaInfo") or {}).get("status"), "no")}


def downloads(c: Clients) -> dict:
    """What's downloading now, by (media_type, tmdb_id): a short phrase such as
    "downloading now, 40%, 0:20:00 left". Empty if Radarr/Sonarr don't answer."""
    from .tools import _queue_entry
    out = {}
    for name, kind, key, list_fn in (("radarr", "movie", "movie", c.radarr_movies),
                                     ("sonarr", "tv", "series", c.sonarr_series)):
        try:
            records = c.queue(name)
            by_id = None
            for rec in records:
                tmdb = (rec.get(key) or {}).get("tmdbId")
                if not tmdb:                      # older queue records carry only the Radarr/Sonarr id
                    if by_id is None:
                        by_id = {i.get("id"): i.get("tmdbId") for i in list_fn()}
                    tmdb = by_id.get(rec.get("movieId" if kind == "movie" else "seriesId"))
                if not tmdb:
                    continue
                e = _queue_entry(rec, kind)
                k = (kind, int(tmdb))
                if kind == "tv":
                    n = out.get(k, (0,))[0] + 1
                    out[k] = (n, f"downloading now: {n} episode{'s' if n > 1 else ''} in progress")
                else:
                    state = "downloading now" if e["state"] == "downloading" else e["state"]
                    bits = [state] + ([f"{e['progress_percent']}%"] if e["progress_percent"] is not None else []) \
                        + ([f"{e['time_left']} left"] if e.get("time_left") else [])
                    out[k] = (1, ", ".join(bits))
        except ServiceError:
            continue
    return {k: v[1] for k, v in out.items()}


def mark_downloads(c: Clients, titles: list) -> list:
    """Replace on_server with the download state for anything downloading right now."""
    if not titles:
        return titles
    dl = downloads(c)
    for t in titles:
        kind = t.get("media_type") or ("movie" if t.get("type") == "movie" else "tv")
        state = dl.get((kind, int(t.get("tmdb_id") or 0)))
        if state and t.get("on_server") != "yes":
            t["on_server"] = state if t.get("on_server") != "partly" else f"partly; {state}"
    return titles


def _pmap(fn, items, workers=8):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, items))


def _keyword_ids(c: Clients, words: str) -> list:
    ids = []
    for word in [w.strip() for w in words.split(",") if w.strip()][:3]:
        results = c.seerr_get("/search/keyword", query=word, page=1).get("results") or []
        exact = [k for k in results if k.get("name", "").lower() == word.lower()]
        if exact or results:
            ids.append(str((exact or results)[0]["id"]))
    return ids


def _genre_id(c: Clients, kind: str, name: str) -> str | None:
    genres = c.seerr_get(f"/genres/{kind}") or []
    match = next((g for g in genres if g.get("name", "").lower() == name.lower()), None)
    return str(match["id"]) if match else None


def discover_titles(c: Clients, kind: str = "movie", keyword: str = "", genre: str = "", year_from: int | None = None,
                    year_to: int | None = None, min_votes: int = 200, sort: str = "rating", page: int = 1) -> dict:
    if kind not in ("movie", "tv"):
        return {"found": False, "note": "kind is 'movie' or 'tv'."}
    params = {"sortBy": (SORTS if kind == "movie" else TV_SORTS).get(sort, SORTS["rating"]),
              "voteCountGte": max(int(min_votes or 0), 0), "page": max(min(int(page or 1), 5), 1)}
    if keyword:
        ids = _keyword_ids(c, keyword)
        if not ids:
            return {"found": False, "note": f"TMDB has no keyword like '{keyword}'. Try a genre or another word."}
        params["keywords"] = ",".join(ids)
    if genre:
        gid = _genre_id(c, kind, genre)
        if not gid:
            names = [g.get("name") for g in c.seerr_get(f"/genres/{kind}") or []]
            return {"found": False, "note": f"No genre called '{genre}'.", "genres": names}
        params["genre"] = gid
    date = "primaryReleaseDate" if kind == "movie" else "firstAirDate"
    if year_from:
        params[f"{date}Gte"] = f"{int(year_from)}-01-01"
    if year_to:
        params[f"{date}Lte"] = f"{int(year_to)}-12-31"
    results = c.seerr_get(f"/discover/{'movies' if kind == 'movie' else 'tv'}", **params).get("results") or []
    return {"found": bool(results), "titles": mark_downloads(c, [_item(r, kind) for r in results[:20]]),
            "note": "TMDB tags are loose (a movie set at Christmas counts as a Christmas movie): use judgment. "
                    "Get scores and links with scores before posting."}


def _resolve(c: Clients, title: str, year: int | None, media_type: str | None, tmdb_id: int | None):
    if tmdb_id and media_type in ("movie", "tv"):
        return {"id": tmdb_id, "mediaType": media_type, "title": title}
    results = [r for r in c.seerr_search(title)[:10]
               if (not year or _year(r) == str(year)) and (not media_type or r["mediaType"] == media_type)]
    want = title.strip().lower()
    exact = [r for r in results if (r.get("title") or r.get("name") or "").lower() == want]
    return (exact or results or [None])[0]


def more_like(c: Clients, title: str, year: int | None = None, media_type: str | None = None,
              tmdb_id: int | None = None) -> dict:
    r = _resolve(c, title, year, media_type, tmdb_id)
    if not r:
        return {"found": False, "note": "Seerr found nothing by that name."}
    kind = r["mediaType"]
    base = f"/{kind}/{int(r['id'])}"
    seen, out = set(), []
    for path in ("/recommendations", "/similar"):
        for x in c.seerr_get(base + path, page=1).get("results") or []:
            if x.get("id") not in seen:
                seen.add(x.get("id"))
                out.append(_item(x, kind))
    return {"found": bool(out), "like": f"{r.get('title') or r.get('name')} ({_year(r)})".replace(" ()", ""),
            "titles": mark_downloads(c, out[:20])}


def score(c: Clients, tmdb_id: int, media_type: str) -> dict:
    """Rotten Tomatoes and IMDb for one title, and the link to post: Rotten Tomatoes, else IMDb."""
    details = c.seerr_details(media_type, tmdb_id)
    ratings = c.seerr_ratings(media_type, tmdb_id)
    rt, imdb = ratings.get("rt") or {}, ratings.get("imdb") or {}
    imdb_id = details.get("imdbId") or (details.get("externalIds") or {}).get("imdbId")
    imdb_url = imdb.get("url") or (f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else "")
    runtime = details.get("runtime") or (details.get("episodeRunTime") or [None])[0]
    return {"title": details.get("title") or details.get("name"), "year": _year(details),
            "type": "movie" if media_type == "movie" else "TV show", "tmdb_id": tmdb_id,
            "rt_critics": rt.get("criticsScore"), "rt_audience": rt.get("audienceScore"),
            "rt_label": rt.get("criticsRating"), "reception": reception(rt.get("criticsScore"), rt.get("audienceScore"), rt.get("criticsRating")),
            "imdb": imdb.get("criticsScore"),
            "runtime_min": runtime, "on_server": STATUS.get((details.get("mediaInfo") or {}).get("status"), "no"),
            "link": rt.get("url") or imdb_url or ""}


def scores(c: Clients, items: list) -> dict:
    """Each item is {tmdb_id, media_type} or, for a title from a web list, {title, year}."""
    wanted, missing = [], []
    for i in [i for i in items[:10] if isinstance(i, dict)]:
        kind = i.get("media_type") or None
        if i.get("tmdb_id") and (kind or "movie") in ("movie", "tv"):
            wanted.append((int(i["tmdb_id"]), kind or "movie"))
        elif i.get("title"):
            r = _resolve(c, str(i["title"])[:200], i.get("year"), kind, None)
            if r:
                wanted.append((int(r["id"]), r["mediaType"]))
            else:
                missing.append(str(i["title"])[:200])
    if not wanted:
        return {"found": False, "note": "Give titles as {tmdb_id, media_type}, or {title, year}.",
                "not_found": missing}
    out = {"found": True, "titles": mark_downloads(c, [{**t, "media_type": w[1]} for w, t in
                                                         zip(wanted, _pmap(lambda w: score(c, *w), wanted))]),
           "note": "Post each title with its link. No link: say so rather than inventing one."}
    if missing:
        out["not_found"] = missing
    return out


# ---------------------------------------------------------------------------
# Fresh Friday


class Posted:
    """What Fresh Friday posted: {tmdb_id: date}, kept for POSTED_WEEKS."""

    def __init__(self, state_dir: str, today: dt.date):
        self.path, self.today = Path(state_dir) / "fresh.json", today

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        cutoff = (self.today - dt.timedelta(weeks=POSTED_WEEKS)).isoformat()
        return {k: v for k, v in data.items() if v >= cutoff}

    def add(self, ids: list) -> int:
        data = self.load()
        data.update({str(int(i)): self.today.isoformat() for i in ids})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp, self.path)
        return len(data)


def _home_release(details: dict) -> str:
    """The first streaming or digital (TMDB type 4) date, preferring the US: when a proper copy exists."""
    by_country = {r.get("iso_3166_1"): r.get("release_dates") or []
                  for r in (details.get("releases") or {}).get("results") or []}
    for country in (["US"] if "US" in by_country else []) + [k for k in by_country if k != "US"]:
        dates = sorted(d["release_date"][:10] for d in by_country[country]
                       if d.get("type") == 4 and d.get("release_date"))
        if dates:
            return dates[0]
    return ""


def _good(s: dict, rt_min: int, tmdb_min: float, tmdb_rating) -> bool:
    if s.get("rt_critics") is not None:     # Fresh Friday's new picks: acclaim is the lane
        return s["rt_critics"] >= rt_min or s.get("rt_label") == "Certified Fresh"
    return (tmdb_rating or 0) >= tmdb_min


def requested_this_week(c: Clients, today: dt.date) -> list:
    """Every title requested in Seerr in the last 7 days (newest first), by title only, never by who."""
    since = (today - dt.timedelta(days=7)).isoformat()
    seen, wanted = set(), []
    try:
        requests = c.seerr_requests(50)
    except ServiceError:
        return []
    for q in requests:
        m = q.get("media") or {}
        kind = q.get("type") or m.get("mediaType")
        if (q.get("createdAt") or "")[:10] < since or q.get("status") == 3 or kind not in ("movie", "tv"):
            continue
        if m.get("tmdbId") and (kind, m["tmdbId"]) not in seen:
            seen.add((kind, m["tmdbId"]))
            wanted.append((kind, m["tmdbId"]))
    def details_of(x):
        try:
            return c.seerr_details(*x)
        except ServiceError:
            return {}
    details = _pmap(details_of, wanted[:20])
    return [{"title": d.get("title") or d.get("name"), "year": (d.get("releaseDate") or d.get("firstAirDate") or "")[:4],
             "media_type": kind, "tmdb_id": tmdb} for (kind, tmdb), d in zip(wanted[:20], details) if d]


def fresh_picks(c: Clients, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    since = today - dt.timedelta(days=NEW_DAYS)
    posted = Posted(c.cfg.state_dir, today).load()
    fresh = lambda r: str(r.get("id")) not in posted                      # noqa: E731

    # New movies: released in the last half year, out at home in the last two weeks.
    movies = []
    for page in (1, 2):
        movies += c.seerr_get("/discover/movies", sortBy="popularity.desc", voteCountGte=20, page=page,
                              primaryReleaseDateGte=(today - dt.timedelta(days=180)).isoformat(),
                              primaryReleaseDateLte=today.isoformat()).get("results") or []
    movies = [r for r in {r["id"]: r for r in movies}.values() if fresh(r)]
    homes = _pmap(lambda r: _home_release(c.seerr_details("movie", r["id"])), movies)
    movies = [(r, d) for r, d in zip(movies, homes) if d and since.isoformat() <= d <= today.isoformat()]
    shows = [r for r in c.seerr_get("/discover/tv", sortBy="popularity.desc", voteCountGte=10, page=1,
                                    firstAirDateGte=(today - dt.timedelta(days=30)).isoformat(),
                                    firstAirDateLte=today.isoformat()).get("results") or [] if fresh(r)]
    scored = _pmap(lambda x: score(c, x["id"], "movie"), [r for r, _ in movies])
    new = [{**s, "out_at_home": d, "about": _item(r)["about"]} for (r, d), s in zip(movies, scored)
           if _good(s, 80, 7.0, r.get("voteAverage"))]
    show_scores = _pmap(lambda r: score(c, r["id"], "tv"), shows[:12])
    new += [{**s, "first_aired": r.get("firstAirDate"), "about": _item(r, "tv")["about"]}
            for r, s in zip(shows[:12], show_scores) if _good(s, 85, 7.5, r.get("voteAverage"))]
    new.sort(key=lambda s: -(s.get("rt_critics") or (s.get("imdb") or 0) * 10))

    # Deep cuts: older, known-but-not-famous titles TMDB links to this week's best new movies and to the
    # movies people requested this week, plus a cult wildcard that rotates by week. Nothing already
    # requested or on the server.
    old_enough = str(today.year - DEEP_CUT_AGE)
    lo, hi = DEEP_CUT_VOTES
    requested = requested_this_week(c, today)
    cands, seen = [], {str(s["tmdb_id"]) for s in new} | {str(q["tmdb_id"]) for q in requested}
    anchors = [(s["tmdb_id"], f"if you like {s['title']}") for s in new if s["type"] == "movie"][:4]
    anchors += [(q["tmdb_id"], f"since {q['title']} was requested this week")
                for q in requested if q["media_type"] == "movie"][:4]
    for tmdb_id, why in anchors:
        for r in c.seerr_get(f"/movie/{tmdb_id}/recommendations", page=1).get("results") or []:
            if (fresh(r) and str(r["id"]) not in seen and _year(r) and _year(r) <= old_enough
                    and lo <= (r.get("voteCount") or 0) <= hi and (r.get("voteAverage") or 0) >= 7.0
                    and (r.get("mediaInfo") or {}).get("status") not in (2, 3, 4, 5)):
                seen.add(str(r["id"]))
                cands.append((r, why))
    cult = _keyword_ids(c, "cult film")
    if cult:
        week = today.isocalendar()[1]
        for r in c.seerr_get("/discover/movies", keywords=cult[0], sortBy="vote_average.desc", voteCountGte=lo,
                             voteCountLte=hi, page=week % 5 + 1).get("results") or []:
            if (fresh(r) and str(r["id"]) not in seen and _year(r) and _year(r) <= old_enough
                    and (r.get("mediaInfo") or {}).get("status") not in (2, 3, 4, 5)):
                seen.add(str(r["id"]))
                cands.append((r, "a cult favourite"))
    cands = cands[:20]
    cut_scores = _pmap(lambda x: score(c, x[0]["id"], "movie"), cands)
    deep = [{**s, "why": why, "about": _item(r)["about"]} for (r, why), s in zip(cands, cut_scores)
            if _good(s, 85, 7.4, r.get("voteAverage"))]
    return {"new": mark_downloads(c, new[:10]), "deep_cuts": mark_downloads(c, deep[:10]),
            "requested_this_week": [f"{q['title']} ({q['year']})".replace(" ()", "") for q in requested],
            "skipped_already_posted": len(posted),
            "note": "Pick 3 new and 1-2 deep cuts by your taste (at least one tied to this week's requests when "
                    "a good one is there), post them with their links, then call fresh_posted with the tmdb_ids "
                    "you posted. Always post: in a thin week, fewer new picks and more deep cuts. Never offer a "
                    "title from requested_this_week: it's already on its way."}


def fresh_posted(c: Clients, tmdb_ids: list, today: dt.date | None = None) -> dict:
    ids = [int(i) for i in tmdb_ids[:10] if str(i).isdigit()]
    if not ids:
        return {"done": False, "reason": "Give the tmdb_ids of the titles you posted."}
    kept = Posted(c.cfg.state_dir, today or dt.date.today()).add(ids)
    return {"done": True, "recorded": len(ids), "remembered": kept,
            "note": f"These won't come back in Fresh Friday for {POSTED_WEEKS} weeks."}
