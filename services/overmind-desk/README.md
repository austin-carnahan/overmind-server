# overmind-desk

**Status:** PARTIAL — see [status legend](../../design-notes/README.md#status-legend);
Stages 2 and 3 (diagnosis, fixes, escalation) installed on overmind-01 on
2026-12-05: healthy, every tool answered over HTTP with no keys, addresses
or paths in its results, each fix was tried live on a harmless target (a
real restart wasn't; see [TODO](../../TODO.md)), and sudoers allows only
status for eight containers and restart for six. Not yet connected to an
agent. Design: [Kerrigan on Discord — the help desk](../../design-notes/kerrigan-discord-desk.md).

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

## Tools

Diagnosis (`tools.py`):

| Tool | What it does |
| --- | --- |
| `service_health` | Jellyfin, Seerr, Sonarr, Radarr, Prowlarr, Bazarr, Transmission, Cleanuparr: working / has problems / not answering / stopped, plus whether the VPN is connected. Health checks in `IGNORED_HEALTH` (`services.py`) are skipped: Prowlarr's indexer-proxy check, because the Cloudflare solver is idle |
| `find_title` | Up to three matches: Seerr state and requests, whether Sonarr/Radarr have it, episodes on the server, current downloads, in Jellyfin; for a movie not yet on the server, its release stage (`release.py`: not out, in theaters, out; dates US first; a theatrical release over 180 days ago counts as out) with advice |
| `queue_summary` | Everything downloading or waiting to import, with progress and problem messages |
| `server_snapshot` | The server's state in one look: downloading now (progress, time left), new on the server in the last 14 days (Jellyfin, movies and shows with new-episode counts), requested and waiting for a copy (Radarr/Sonarr monitored and missing, newest 10 and a count), library counts, and space. A section whose service is down is listed in `errors`; the rest still answer |
| `why_nothing_qualifies` | A live release search for a title (a show's first incomplete season by default), with rejections grouped by reason and the profile's size limit in GB. Once per title per 30 minutes |
| `indexer_health` | Prowlarr indexers enabled and failing, as counts only |
| `storage_level` | Plenty / getting full (<20% free) / full (<5%), with free and total space and the percentage used, summed over the distinct disks of `OVERMIND_DESK_STORAGE_PATHS` |
| `remote_access_check` | Jellyfin on the server, then Jellyfin and Seerr through their public Funnel addresses, resolved through public DNS so the check takes the same route an outside visitor does |
| `cleanuparr_recent` | Cleanuparr's recent events and the number of active strikes |
| `server_guide` | The channel's pinned start-here post rendered with live settings, plus those settings: Maintainerr's deletion rules in words, Leaving Soon days, Seerr's request limit, Bazarr's languages ([pinned post](#the-pinned-start-here-post)) |
| `account_check` | One account's settings by Jellyfin username: Jellyfin state (working, locked, disabled), libraries, remote access and streaming cap, video conversion, default audio and subtitle preferences; Seerr account (or "made on first sign-in" with the default permissions), request permissions, automatic approval, request-limit use. Never email, password, devices, watch history or requests |
| `discover_titles` | TMDB discovery through Seerr: keyword (resolved to TMDB keyword ids), genre, years, minimum votes, sort; 20 titles with tmdb_id and whether they're on the server |
| `more_like` | TMDB recommendations and similar titles for one title |
| `scores` | Rotten Tomatoes critics/audience/Certified Fresh and a plain reception line (who loved it; audiences far above critics), IMDb, runtime, on-server, and the link to post (RT page, else IMDb); takes tmdb_ids or {title, year} for up to 10 titles |
| `fresh_picks` | Fresh Friday candidates: movies out at home in the last 14 days and new shows with good scores, plus deep cuts (15+ years old, 100-4,000 TMDB votes, good scores) from the new picks' recommendations, the movies requested this week, or the "cult film" keyword; skips titles in `fresh.json` and anything requested or on the server. Also `requested_this_week`, by title only. Once per 30 minutes |
| `fresh_posted` | Records posted tmdb_ids in `/var/lib/overmind/desk/fresh.json` for 26 weeks |
| `escalate` | Appends to `/var/lib/overmind/desk/escalations.jsonl` |

Fixes (`fixes.py`). Each checks its guard, makes one change, then checks the
result and reports it. A refusal is an ordinary result (`"done": false` and
a reason); `"escalate": true` means the design says to pass it on.

| Tool | What it does | Limit |
| --- | --- | --- |
| `refresh_library` | Jellyfin library scan | Once per 15 min |
| `refresh_metadata` | Re-fetch one Jellyfin item's details and images (never a rematch) | Once per item per 15 min |
| `research` | Arr search for a monitored, missing movie, season or show; reports the search result and any download it started | Once per title per 30 min |
| `promote_early_release` | Moves a monitored movie from Early Release to Default, then searches: once a digital or disc date has passed, or with `proper_copy_out=true` only if a live search shows a copy Default accepts. Never the other way | Once per movie per 30 min, shared with `research` |
| `switch_to_early_release` | Two-step. The one move onto Early Release: a requested, monitored movie on Default that's in theaters (not on digital or disc), with no file and nothing downloading; then searches. Logged to `requests.jsonl` | Once per movie per 30 min, shared with `research` |
| `propose_download` | Files a download proposal for a requested title: a copy from `why_nothing_qualifies`' `candidates`, or a web magnet or .torrent link with its page. Downloads nothing; the operator approves on the server | One pending per title, 20 in total |
| `proposal_status` | Whether a title's proposal is waiting, approved or declined (with the reason) | — |
| `subtitle_search` | Bazarr search-missing for a movie or a whole show; skipped if nothing is missing; reports what's still missing | Once per title per 30 min |
| `retry_request` | Seerr retry of a *failed* request; reports its new state | Once per request per hour |
| `request_title` | Two-step. A normal Seerr request under Kerrigan's own Seerr account (Seerr's `userId`), approved at once; Radarr/Sonarr search as usual. One exact match or it asks which; shows need named seasons (ones already requested or on the server are dropped); Early Release only for a movie in theaters and not yet on digital or disc; a movie's dry run includes its release stage and advice. Her account's limit (20 movies, 10 seasons a week) applies. Logs who asked (`asked_by`, and `asked_by_id`, their Discord ID, for the request updates) with the Seerr request id to `requests.jsonl` | — |
| `cancel_request` | Two-step (preview, then `confirm=true`). Refused while downloading or with any file on the server. Unmonitors in the Arr, then deletes the Seerr request(s); never touches files | — |
| `restart_service` | Two-step. Jellyfin, Seerr, Sonarr, Radarr, Prowlarr or Bazarr, only when broken (container not running/unhealthy, or its functional check fails); waits for it to work again | 1/service/hour, 2/day, a second failure the same day is escalated; history in `restarts.jsonl` survives restarts of the desk |

Other limits are in memory (a desk restart clears them). 200 tool calls an
hour in total (`OVERMIND_DESK_CALLS_PER_HOUR`). MCP calls don't say which
Discord member asked, so there's no per-member limit.

Container state and restarts go through `sudo overmind-svc status|restart
<name>`. The sudoers file allows status for exactly eight containers and
restart for six (`svc.py` must list the same). Sonarr, Radarr, Prowlarr and Bazarr have no Docker health
check, so for those "working" comes from `/ping` and their health API.

Approving (`proposals.py`): a copy from the Arr's own indexers is grabbed by
the Arr (`POST release`, its "download anyway"); a web link is pushed
(`POST release/push`) and grabbed if the Arr accepts it. `--force` adds a
refused link to Transmission with the Arr's download-client label, so the
Arr still sees and imports it. Nothing in the MCP tools adds torrents.

## Request updates

`overmind-desk-updates.timer` runs `python -m overmind_desk.updates --apply`
every 15 minutes ([design](../../design-notes/kerrigan-discord-desk.md#3-request-updates-in-the-channel)).
It reads Seerr's newest 100 requests (any requester, last 60 days) and
posts in the channel, as Kerrigan's bot, when one is:

- **ready:** the movie, or every requested season, is on the server;
- **Early Release:** a cam copy arrived (with the expected digital date),
  later the proper copy replaced it;
- **failed:** Seerr couldn't hand it to Radarr/Sonarr;
- **blocked:** a download can't be imported or failed;
- **stuck,** six hours after the request with nothing on the server or
  downloading: its release stage (not out; in theaters, with a cam copy on
  offer; no cam yet), or for a released title the closest copies our
  indexers turned down and why (no 4K or Remux), or "none of our sources
  have it". Checked again every 3 days; a new post only when the stage
  changes or new near-misses turn up. Indexer searches stop 14 days after
  the first, and at most 2 run per pass.

At most 8 posts a run. The first run (no `updates.json`) records every
request and posts nothing, except that requests from the last 3 days keep
their stuck checks.

Mentions: Kerrigan's requests use `asked_by_id` from `requests.jsonl`.
An entry without one uses the ID logged with another request under the
same name, else just the name (no mention, so no notification); requests made in Seerr name the
person's Seerr user, without a mention.

Posting: `sudo -n -u openclaw /usr/local/bin/kerrigan-desk-post` with the
text on stdin. The wrapper ([kerrigan-desk-post](kerrigan-desk-post))
posts only to the channel in `/etc/kerrigan-desk/post-channel`, on the desk
account, through the running Gateway (`openclaw gateway call send`, about
7 s and 230 MB per post; `openclaw message send` loads the Discord plugin
in a fresh process, about 70 s and 700 MB); sudoers allows exactly that command,
no arguments. The channel file has its own world-readable folder because
the wrapper runs as `openclaw`, which can't enter `/etc/overmind-desk`
(0750, the desk's keys). With the file there, every post failed from
2026-12-10 to 2026-12-13 and nothing said so.

A failed post is retried next run, and it is no longer quiet: the run exits
1 (the unit shows in `systemctl --failed`), and the admin is pinged in the
channel through the pinned post's webhook, once a day while it lasts. The
installer turns the timer on only when
`sudo -u openclaw /usr/local/bin/kerrigan-desk-post --check` passes (it
posts nothing). The unit has no
`NoNewPrivileges` (sudo) or `ProtectHome` (the OpenClaw CLI lives in
`/home/openclaw`).

State: `/var/lib/overmind/desk/updates.json`. Delete it to start over (the
next run is a first run).

## The pinned start-here post

The pinned post in the media channel is rendered from
[start-here.md](start-here.md): one embed per `# ` heading. `{{slots}}` are
filled when it's rendered: the public addresses, admin name and Venmo handle
come from `/etc/overmind-desk/env`, which keeps them out of git. The
Maintainerr day counts, Seerr's request limit and Bazarr's languages come
from the live services. `guide.py` renders it for the `server_guide` tool,
and `overmind-desk-guide.timer` runs `guide --apply` daily at 07:20. That
edits the message through the webhook that posted it, then says in the
channel which sections changed.

The job changes nothing and pings the admin (`OVERMIND_DESK_OPERATOR_ID`)
once per distinct problem when:
- **Maintainerr's rules change shape.** Section 4's wording is checked
  against the template's `retention-rules:` line, not generated. Reword the
  section, update that line, and run `overmind-desk guide --apply`. A
  changed day count alone needs nothing.
- **The post was edited by hand in Discord** since the last update. Edit
  `start-here.md` instead; the job never overwrites a hand edit.
- **A slot has no value,** or the post goes over Discord's 6000-character
  limit.

State: `/var/lib/overmind/desk/guide.json` (a digest of what was last
published and the last ping).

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

Then, once, make Kerrigan's Seerr account for `request_title`:
`overmind-desk requests account` (what it would do), then
`overmind-desk requests account --apply`.

Code-only changes: `git pull`, then `sudo systemctl restart overmind-desk`.
Re-run the installer after changing `requirements.txt`, the unit, the sudoers
file or the CLI.

## Operate

```bash
overmind-desk escalations [--days N]   # what Kerrigan passed on
overmind-desk status                   # unit state and /healthz
overmind-desk proposals [--all]        # download proposals waiting for you
overmind-desk approve <id> [--force]   # grab it through Sonarr/Radarr (sudo password)
overmind-desk decline <id> [reason]    # Kerrigan can pass the reason on
overmind-desk guide [--print|--apply]  # pinned post: what would change / show it / update it now
overmind-desk requests [--days N]      # what Kerrigan requested, and who asked
overmind-desk requests account [--apply]  # make her Seerr account / set its limit (once, at install)
overmind-desk updates [--apply]        # request updates the next run would post (or post them now)
journalctl -t overmind-desk-updates    # what the update runs posted
journalctl -t overmind-desk            # every tool call: name, arguments, outcome, time
```

## Verify

- `curl -s http://127.0.0.1:8003/healthz` → `{"ok": true}`.
- `overmind-desk requests account` → "Seerr user Kerrigan (id N) is set up".
- `overmind-desk guide` → "the pinned post is up to date";
  `systemctl list-timers overmind-desk-guide.timer` shows the next run.
- `overmind-desk updates` lists what the next run would post (or "nothing to
  post"); `systemctl list-timers overmind-desk-updates.timer` shows the
  next run.
- `sudo -u openclaw /usr/local/bin/kerrigan-desk-post --check` → "ok": the
  wrapper can read its channel and find OpenClaw, as the user it runs as.
  `journalctl -t overmind-desk-updates -n 20` must show no "post failed".
- `sudo -l -U overmind-desk` lists eight `status` and six `restart` commands,
  and `kerrigan-desk-post ""` as openclaw;
  `sudo -n -l -U overmind-desk /usr/local/sbin/overmind-svc restart gluetun`
  exits non-zero (refused), as do `stop` and any other name.
- A live smoke test: call each read tool with an MCP client (for example
  FastMCP's) and check no result contains a key, an address or a path.
  Fixes: `restart_service jellyfin` (no confirm) must say it's working and
  refuse; `refresh_library` twice must be limited the second time.

Tests (fake services, no network):

```bash
cd services/overmind-desk && python -m unittest discover -s tests -v
```

## Rollback

```bash
sudo systemctl disable --now overmind-desk overmind-desk-guide.timer overmind-desk-updates.timer
sudo rm -f /etc/systemd/system/overmind-desk.service /etc/systemd/system/overmind-desk-guide.* \
    /etc/systemd/system/overmind-desk-updates.* /etc/sudoers.d/overmind-desk /usr/local/bin/overmind-desk \
    /usr/local/bin/kerrigan-desk-post
sudo rm -rf /opt/overmind-desk /etc/kerrigan-desk
```

Keep `/etc/overmind-desk` (keys) and `/var/lib/overmind/desk` (escalations, restart history,
requests, Fresh Friday's record) unless starting over. The Fresh Friday automation is OpenClaw's:
`openclaw automations list`, then `openclaw automations remove <id>` as openclaw. Kerrigan's Seerr user can stay (her requests are ordinary
requests); delete it in Seerr's Users page if wanted. Nothing else depends on this service. If the agent is
wired up, remove `mcp.servers.desk` from OpenClaw too.
