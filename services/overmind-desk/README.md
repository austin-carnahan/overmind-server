# overmind-desk

**Status:** PARTIAL — see [status legend](../../design-notes/README.md#status-legend);
Stage 2 (read-only tools and escalation) installed on overmind-01 on
2026-12-05: healthy, all nine tools answered over HTTP with no keys,
addresses or paths in their results, and sudoers refuses anything but
status. Not yet connected to an agent. Design: [Kerrigan on Discord — the help desk](../../design-notes/kerrigan-discord-desk.md).

The MCP server behind `kerrigan-desk`, the Discord help-desk agent. Its tools
are the agent's only tools, so this server is the boundary: it holds the API
keys, does a fixed set of things, rate-limits, logs every call, and redacts
every result (no keys, addresses, internal host names, links or paths)
before the agent sees it.

- Streamable HTTP on `127.0.0.1:8003/mcp`; `GET /healthz` for its own health.
- A systemd service under its own `overmind-desk` user, running the code from
  this checkout with a uv-managed Python 3.12 venv in `/opt/overmind-desk`.
- FastMCP 4.1.0, the same pins as [cerebrate-mcp](../cerebrate-mcp/README.md);
  otherwise the standard library.

## Tools (Stage 2)

| Tool | What it does |
| --- | --- |
| `service_health` | Jellyfin, Seerr, Sonarr, Radarr, Prowlarr, Bazarr, Transmission, Cleanuparr: working / has problems / not answering / stopped, plus whether the VPN is connected |
| `find_title` | Up to three matches: Seerr state and requests, whether Sonarr/Radarr have it, episodes on the server, current downloads, in Jellyfin |
| `queue_summary` | Everything downloading or waiting to import, with progress and problem messages |
| `why_nothing_qualifies` | A live release search for a title (a show's first incomplete season by default), with rejections grouped by reason and the profile's size limit in GB. Once per title per 30 minutes |
| `indexer_health` | Prowlarr indexers enabled and failing, as counts only |
| `storage_level` | Plenty / getting full (<20% free) / full (<5%) |
| `remote_access_check` | Jellyfin on the server, then Jellyfin and Seerr through their public Funnel addresses, resolved through public DNS so the check takes the same route an outside visitor does |
| `cleanuparr_recent` | Cleanuparr's recent events and the number of active strikes |
| `escalate` | Appends to `/var/lib/overmind/desk/escalations.jsonl` |

Limits: 200 tool calls an hour in total (`OVERMIND_DESK_CALLS_PER_HOUR`). MCP
calls don't say which Discord member asked, so there's no per-member limit.
Fixes (refresh, re-search, retry, cancel, restart) arrive in Stage 3.

Container state comes from `sudo overmind-svc status <name>`. The sudoers
file allows status for exactly eight containers (`svc.py` must list the
same eight). Sonarr, Radarr, Prowlarr and Bazarr have no Docker health
check, so for those "working" comes from `/ping` and their health API.

## Install / update

Prerequisite: `overmind-svc` is installed (`hosts/overmind-01/install-overmind-svc`).
If you have a dedicated Jellyfin API key, put it in
`~/.config/overmind-desk/jellyfin-api-key` (mode 0600) first.

```bash
cd /opt/overmind && git pull --rebase
sudo bash /opt/overmind/services/overmind-desk/install-overmind-desk
```

The installer creates `/etc/overmind-desk/env` from [env.example](env.example)
if it's missing. It fills empty values from the host and never overwrites one:
- the Arr apps' `config.xml` keys, Seerr's `settings.json`, Bazarr's `config.yaml`
  and Cleanuparr's `users.db`;
- Transmission's `.env`;
- the Funnel routes from `tailscale serve status --json`;
- the Jellyfin key file, which it deletes once the key has been copied.

It prints which names it filled, never the values. If `/healthz` reports
missing settings, edit `/etc/overmind-desk/env` and
`sudo systemctl restart overmind-desk`.

Code-only changes: `git pull`, then `sudo systemctl restart overmind-desk`.
Re-run the installer after changing `requirements.txt`, the unit, the sudoers
file or the CLI.

## Operate

```bash
overmind-desk escalations [--days N]   # what Kerrigan passed on
overmind-desk status                   # unit state and /healthz
journalctl -t overmind-desk            # every tool call: name, arguments, outcome, time
```

## Verify

- `curl -s http://127.0.0.1:8003/healthz` → `{"ok": true}`.
- `sudo -u overmind-desk sudo -n /usr/local/sbin/overmind-svc status jellyfin` works;
  `... restart jellyfin` and `... status caddy` are refused.
- A live smoke test: call each read tool with an MCP client (for example
  FastMCP's) and check no result contains a key, an address or a path.

Tests (fake services, no network):

```bash
cd services/overmind-desk && python -m unittest discover -s tests -v
```

## Rollback

```bash
sudo systemctl disable --now overmind-desk
sudo rm -f /etc/systemd/system/overmind-desk.service /etc/sudoers.d/overmind-desk /usr/local/bin/overmind-desk
sudo rm -rf /opt/overmind-desk
```

Keep `/etc/overmind-desk` (keys) and `/var/lib/overmind/desk` (escalations)
unless starting over. Nothing else depends on this service. If the agent is
wired up, remove `mcp.servers.desk` from OpenClaw too.
