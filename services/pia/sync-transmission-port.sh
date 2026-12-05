#!/usr/bin/env bash
# Keep Transmission's peer port equal to PIA's forwarded port.
#
# gluetun writes the port PIA assigned to /gluetun/forwarded_port
# (bind-mounted at /var/lib/overmind/gluetun). Transmission shares gluetun's
# network namespace, so peers reach it on that port through the tunnel. This
# sets Transmission's peer-port to match and turns off its own UPnP/NAT-PMP
# mapping, which can never work inside the tunnel. Idempotent: does nothing
# when they already match.
#
# Scheduled every 5 minutes from austin's crontab on overmind-01 (see README.md).
# Usage: sync-transmission-port.sh [--dry-run]
set -euo pipefail

PORT_FILE="${PORT_FILE:-/var/lib/overmind/gluetun/forwarded_port}"
TR_ENV="${TR_ENV:-/opt/overmind/services/transmission/.env}"
DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

log() { echo "$(date -Is) $*"; }

if [[ ! -s "$PORT_FILE" ]]; then
  log "no forwarded port yet ($PORT_FILE missing or empty); leaving Transmission unchanged"
  exit 0
fi
port="$(head -n1 "$PORT_FILE" | tr -dc '0-9')"
if [[ -z "$port" ]] || (( port < 1024 || port > 65535 )); then
  log "unexpected port value in $PORT_FILE: '$(head -c 40 "$PORT_FILE")'" >&2
  exit 1
fi

# USER/PASS for Transmission RPC (same login the Arr apps use).
# shellcheck disable=SC1090
set -a; . "$TR_ENV"; set +a
trc() { docker exec transmission transmission-remote 127.0.0.1:9091 -n "$USER:$PASS" "$@"; }

# transmission-remote 4.x prints "Listen port: N" and "Port forwarding enabled: Yes|No".
info="$(trc -si)"
current="$(awk -F': *' '/Listen ?port/ {print $2; exit}' <<<"$info" | tr -dc '0-9')"
portmap="$(awk -F': *' '/Port forwarding enabled/ {print $2; exit}' <<<"$info")"
if [[ -z "$current" ]]; then
  log "could not read Transmission's listen port; leaving it unchanged" >&2
  exit 1
fi
if [[ "$current" == "$port" && "$portmap" == "No" ]]; then
  exit 0
fi

if (( DRY_RUN )); then
  log "dry run: would set Transmission peer-port $current -> $port, port mapping $portmap -> No"
  exit 0
fi

trc -p "$port" -M >/dev/null
log "Transmission peer-port $current -> $port (port mapping $portmap -> No)"
