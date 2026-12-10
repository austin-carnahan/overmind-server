"""Where a movie is in its release, from TMDb's release dates (Seerr's movie details carry them):
not out anywhere, in theaters, or out on digital or disc. Used by find_title, request_title,
switch_to_early_release and the request updates, so Kerrigan is told the stage instead of having
to notice it."""
import datetime as dt
import time

# TMDb release types: 1 premiere, 2 limited theatrical, 3 theatrical, 4 digital, 5 physical, 6 TV
KINDS = {2: "theatrical", 3: "theatrical", 4: "digital", 5: "disc"}

# Many older films have only a theatrical date in TMDb. Theatrical windows run weeks to a few months,
# so a film in theaters this long ago is treated as out at home even without a digital date.
THEATRICAL_WINDOW_DAYS = 180

EARLY_CHOICE = ("Early Release (a cam copy now: worse picture and sound, replaced by a proper copy by itself "
                "after the digital release) or waiting for a proper copy (requested now, it downloads by itself "
                "once it's out)")


def today_utc(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now if now is not None else time.time()))


def _dates(details: dict) -> dict:
    """kind -> [(YYYY-MM-DD, country)]"""
    out = {"theatrical": [], "digital": [], "disc": []}
    for country in (details.get("releases") or {}).get("results") or []:
        cc = country.get("iso_3166_1")
        for d in country.get("release_dates") or []:
            kind, day = KINDS.get(d.get("type")), (d.get("release_date") or "")[:10]
            if kind and len(day) == 10:
                out[kind].append((day, cc))
    return out


def _first(entries: list, today: str, past: bool) -> str | None:
    """The earliest date that has passed (past=True) or is still to come, the US's if it has one."""
    hits = [(d, cc) for d, cc in entries if (d <= today) == past]
    us = [d for d, cc in hits if cc == "US"]
    pool = us or [d for d, _ in hits]
    return min(pool) if pool else None


def movie_release(details: dict, today: str | None = None) -> dict:
    """{"stage": "not_out" | "in_theaters" | "out" | "unknown", "theatrical": date, "digital": date,
    "digital_out": bool, "advice": one line for the agent}. Dates prefer the US."""
    today = today or today_utc()
    d = _dates(details)
    home_passed = [x for x in d["digital"] + d["disc"] if x[0] <= today]
    first_theatrical = min((day for day, _ in d["theatrical"] if day <= today), default=None)
    long_ago = (first_theatrical is not None and
                dt.date.fromisoformat(today) - dt.date.fromisoformat(first_theatrical)
                > dt.timedelta(days=THEATRICAL_WINDOW_DAYS))
    out = {"theatrical": _first(d["theatrical"], today, True) or _first(d["theatrical"], today, False),
           "digital": _first(d["digital"], today, True) or _first(d["digital"], today, False),
           "digital_out": bool(home_passed) or long_ago}
    if home_passed:
        since = _first(d["digital"] + d["disc"], today, True)
        out["stage"] = "out"
        out["advice"] = (f"Out on digital or disc since {since}: a proper copy exists, so it's requested normally "
                         "(no Early Release).")
    elif long_ago:
        out["stage"] = "out"
        out["advice"] = (f"In theaters since {first_theatrical}, long enough ago that proper copies exist: it's "
                         "requested normally (no Early Release).")
    elif first_theatrical:
        out["stage"] = "in_theaters"
        digital = (f"the digital release is expected {out['digital']}" if out["digital"]
                   else "no digital release date is announced yet")
        out["advice"] = (f"In theaters since {_first(d['theatrical'], today, True)}; {digital}. Ask which they want: "
                         f"{EARLY_CHOICE}.")
    elif any(d.values()):
        out["stage"] = "not_out"
        when = f" (in theaters {out['theatrical']})" if out["theatrical"] else ""
        out["advice"] = (f"Not out anywhere yet{when}. Requested now, it downloads by itself once a proper copy "
                         "exists; Early Release only becomes possible once it's in theaters.")
    else:
        out["stage"] = "unknown"
        out["advice"] = "TMDb has no release dates for it, so its stage isn't known."
    return out
