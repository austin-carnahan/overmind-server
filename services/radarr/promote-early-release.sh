#!/usr/bin/env bash
# Move movies from the "Early Release" profile to "Default" once they're out
# on digital or disc, and search for a proper copy.
#
# Early Release only allows cam/screener qualities, so Radarr never upgrades
# those movies by itself. Allowing WEB/Bluray in that profile would let
# fake "WEB-DL 1080p" releases (often relabelled cams) replace a working cam
# before the real release exists. Instead this waits for the digital or
# physical release date Radarr has from TMDb, then switches the profile and
# starts a search, when genuine copies are what's out there. Movies with no
# such date yet are left alone.
#
# Scheduled daily from austin's crontab on overmind-01 (see README.md).
# Usage: promote-early-release.sh [--dry-run]
set -euo pipefail

export RADARR_URL="${RADARR_URL:-http://localhost:7878}"
export RADARR_CONFIG="${RADARR_CONFIG:-/var/lib/overmind/radarr/config/config.xml}"
export EARLY_PROFILE="${EARLY_PROFILE:-Early Release - Temporary}"
export DEFAULT_PROFILE="${DEFAULT_PROFILE:-Default}"
export DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

exec python3 - <<'PY'
import datetime as dt, json, os, re, sys, urllib.request

def log(msg, err=False):
    print(f"{dt.datetime.now().astimezone().isoformat(timespec='seconds')} {msg}",
          file=sys.stderr if err else sys.stdout, flush=True)

cfg = open(os.environ["RADARR_CONFIG"]).read()
m = re.search(r"<ApiKey>([^<]+)</ApiKey>", cfg)
if not m:
    log(f"no API key in {os.environ['RADARR_CONFIG']}", err=True); sys.exit(1)
key, base = m.group(1), os.environ["RADARR_URL"].rstrip("/")
dry = os.environ["DRY_RUN"] == "1"

def api(method, path, body=None):
    req = urllib.request.Request(f"{base}/api/v3/{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode())
    req.add_header("X-Api-Key", key)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        return json.loads(raw) if raw else None

profiles = {p["name"]: p["id"] for p in api("GET", "qualityprofile")}
early, default = profiles.get(os.environ["EARLY_PROFILE"]), profiles.get(os.environ["DEFAULT_PROFILE"])
if early is None or default is None:
    log(f"profile missing (have: {sorted(profiles)}); changing nothing", err=True); sys.exit(1)

now = dt.datetime.now(dt.timezone.utc)
def released(movie):
    """Earliest digital/physical release date that has passed, or None."""
    dates = []
    for f in ("digitalRelease", "physicalRelease"):
        if movie.get(f):
            d = dt.datetime.fromisoformat(movie[f].replace("Z", "+00:00"))
            if d <= now:
                dates.append(d)
    return min(dates) if dates else None

due = []
waiting = 0
for mv in api("GET", "movie"):
    if mv["qualityProfileId"] != early or not mv["monitored"]:
        continue
    when = released(mv)
    if when is None:
        waiting += 1
    else:
        due.append((mv, when))

if not due:
    log(f"nothing to promote ({waiting} Early Release movie(s) still waiting for a release date)")
    sys.exit(0)

for mv, when in due:
    log(f"{'dry run: would promote' if dry else 'promote'} {mv['title']} ({mv['year']}), "
        f"released {when.date()}: {os.environ['EARLY_PROFILE']} -> {os.environ['DEFAULT_PROFILE']}, then search")
if dry:
    sys.exit(0)

ids = [mv["id"] for mv, _ in due]
api("PUT", "movie/editor", {"movieIds": ids, "qualityProfileId": default})
cmd = api("POST", "command", {"name": "MoviesSearch", "movieIds": ids})
log(f"promoted {len(ids)} movie(s); search command {cmd.get('id')} queued")
PY
