# PIA / outbound privacy

**Status:** PROPOSED — see [status legend](../../design-notes/README.md#status-legend);
selected implementation below, no deployment verified yet.

## Selected implementation

[Gluetun](https://github.com/qdm12/gluetun) as a VPN-sidecar container
(`compose.yaml`), configured for PIA over **OpenVPN** — gluetun has no native
WireGuard support for PIA, only OpenVPN with `OPENVPN_USER`/`OPENVPN_PASSWORD`.
Chosen over an all-in-one image (e.g. `haugene/transmission-openvpn`) because
Gluetun keeps the VPN concern in its own container, actively maintained,
reusable by any future service that needs the same egress boundary — not
welded to Transmission specifically.

Gluetun's firewall rules block all traffic if the tunnel drops, so this is a
fail-closed kill switch by construction, not something bolted on afterward.
Any container attached via `network_mode: service:gluetun` (see
[transmission](../transmission/README.md)) inherits that boundary and has no
other network path.

Credentials: copy [.env.example](.env.example) to `.env` (git-ignored) and
fill in the real PIA username/password. Never commit the real file.

## Port forwarding (trial from 2026-12-05)

Before: PIA in `US Chicago`, `VPN_PORT_FORWARDING=off`, so no peer could
connect in; Transmission's port test said closed and most torrents stopped at
the 24 h idle limit before reaching the 1.25 ratio.

- **Region.** No US PIA region offers port forwarding: PIA's server list
  (`serverlist.piaservers.net/vpninfo/servers/v6`) shows `port_forward=false`
  for every US region on 2026-12-05. [compose.yaml](compose.yaml) now sets
  `SERVER_REGIONS="CA Toronto,CA Ontario,CA Montreal"` with
  `PORT_FORWARD_ONLY=on`, overriding any `SERVER_REGIONS` left in `.env`.
- **gluetun version.** Pinned by digest to the `latest` build of commit
  `8e39ca5` (2026-12-04). It carries #3503 (retry when the first port request
  fails; before it, one failure silently disabled forwarding until a restart)
  and #3574 (refresh stale port data). No tagged release had both yet.
  The project moved to `passteque/gluetun`; `qmcgaw/gluetun` still publishes.
- **Persistence.** `/var/lib/overmind/gluetun` is bind-mounted at `/gluetun`,
  so PIA keeps the same port for up to ~60 days across restarts.
- **Transmission's port.** [sync-transmission-port.sh](sync-transmission-port.sh)
  copies `/var/lib/overmind/gluetun/forwarded_port` into Transmission's
  peer-port over RPC and turns off Transmission's own UPnP/NAT-PMP mapping
  (it can never work inside the tunnel). Every 5 minutes from austin's
  crontab:

  ```text
  */5 * * * * /opt/overmind/services/pia/sync-transmission-port.sh >> /var/lib/overmind/gluetun/port-sync.log 2>&1
  ```

**Verify:**

- `docker logs gluetun | grep -i "port forward"` shows a port;
  `cat /var/lib/overmind/gluetun/forwarded_port` has it.
- Exit address is Canadian:
  `docker exec gluetun wget -qO- https://ipinfo.io/json`.
- Transmission agrees: `transmission-remote … -si` shows that "Listen port",
  and `-pt` says "Port is open: Yes".
- Kill switch still holds: Transmission's egress IP equals gluetun's, never
  the host's.

**Rollback** (snapshot in `~/gluetun-rollback-20261205/` on `overmind-01`):
`compose.yaml.orig`, `pia.env.orig`, the Transmission baseline, and
`compose.yaml.rollback`, which is the old file pointing at the old image,
kept locally as `overmind-rollback/gluetun:2026-09-09-2942553`.

1. Remove the `sync-transmission-port.sh` crontab line.
2. `cp ~/gluetun-rollback-20261205/compose.yaml.rollback /opt/overmind/services/pia/compose.yaml`
   (or `git revert` the commit and set the image to the rollback tag).
3. `docker compose -f /opt/overmind/services/compose.yaml up -d gluetun transmission`.
4. Set Transmission's peer port back: `transmission-remote … -p 51413`.

## Still to verify before unattended use

Routed public address, DNS behavior inside the tunnel, actual kill-switch
behavior (kill the tunnel, confirm Transmission traffic stops rather than
falling back to the host's normal interface), restart ordering, and that host
administration (SSH over Tailscale) keeps working independently of this
container. Tailscale remote access and encrypted DNS do not replace this
egress boundary — they are separate concerns.
