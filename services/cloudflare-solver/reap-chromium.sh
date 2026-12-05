#!/usr/bin/env bash
# Kill Chromium processes left behind inside the cloudflare-solver container.
#
# simple-cloudflare-solver starts one Chromium per request and calls
# page.quit(), but the browser survives (~80 MB each, plus helpers). Prowlarr's
# proxy health check alone leaked one every ~6 h: 22 browsers / 1.6-1.9 GB by
# 2026-12-05. A real solve takes ~17 s, so anything older than MAX_AGE_S is
# stale and safe to kill; in-flight requests are never touched.
#
# Scheduled hourly from austin's crontab on overmind-01 (see README.md).
# Usage: reap-chromium.sh [--dry-run]
set -euo pipefail

CONTAINER="${CONTAINER:-cloudflare-solver}"
MAX_AGE_S="${MAX_AGE_S:-600}"
DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

if [[ "$(docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null)" != "true" ]]; then
  echo "$(date -Is) $CONTAINER not running; nothing to do"
  exit 0
fi

# pid etimes comm, for chromium processes older than MAX_AGE_S
mapfile -t stale < <(
  docker exec "$CONTAINER" ps -eo pid=,etimes=,comm= |
    awk -v max="$MAX_AGE_S" '$3 ~ /^chrom/ && $2 > max {print $1}'
)

before_kb=$(docker exec "$CONTAINER" ps -eo rss= | awk '{s+=$1} END {print s+0}')
if (( ${#stale[@]} == 0 )); then
  echo "$(date -Is) no stale chromium (container rss ${before_kb} KB)"
  exit 0
fi

if (( DRY_RUN )); then
  echo "$(date -Is) dry run: would kill ${#stale[@]} stale chromium processes (container rss ${before_kb} KB)"
  exit 0
fi

docker exec "$CONTAINER" kill "${stale[@]}" 2>/dev/null || true
sleep 5
# Anything that ignored SIGTERM gets SIGKILL.
mapfile -t left < <(
  docker exec "$CONTAINER" ps -eo pid=,etimes=,comm= |
    awk -v max="$MAX_AGE_S" '$3 ~ /^chrom/ && $2 > max {print $1}'
)
(( ${#left[@]} )) && docker exec "$CONTAINER" kill -9 "${left[@]}" 2>/dev/null || true

after_kb=$(docker exec "$CONTAINER" ps -eo rss= | awk '{s+=$1} END {print s+0}')
echo "$(date -Is) killed ${#stale[@]} stale chromium processes; container rss ${before_kb} -> ${after_kb} KB"
