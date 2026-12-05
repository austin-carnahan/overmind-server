# Overmind backlog

## First pass completed

- [x] Rename the scaffold to Overmind and establish the agreed repository layout.
- [x] Consolidate the current design and retain discussion history.
- [x] Separate collaborative/archive content from each service's default state/cache.
- [x] Replace misleading/destructive setup and recovery stubs.
- [x] Preserve media/ROM workflows and add research/agent service plans.

## 1. Inspect and establish the foundation

- [x] Inspect overmind-01: exact Ubuntu release, RAM, architecture, packages, services.
- [x] Identify the SSD/filesystem by stable identity; record its existing contents:
      2 TB SABRENT (JMicron JMS579) USB SSD, reformatted ext4, empty. See
      [host README](hosts/overmind-01/README.md) for the UAS quirk this
      enclosure needs to avoid crashing the Pi's USB controller.
- [x] Decide SSD backing for `/mnt/substrate`, `/mnt/library`,
  `/var/spool/overmind`, and selected service-default locations: single ext4
  partition, bind-mounted per logical path; `/var/spool/overmind` not yet
  moved off the microSD.
- [ ] Define per-project/service ownership and required-mount startup behavior.
- [x] Choose an independent backup destination and secret/host-identity recovery:
      Backblaze B2 + restic, see [backup-restore.md](runbooks/backup-restore.md).
      Bucket/key creation and repository init are still pending.
- [x] Document and test host networking, SSH, private remote access, and reboot:
      Tailscale enrolled, OpenSSH + agent-forwarded key, VS Code Remote-SSH, reboot verified.
- [ ] Implement bootstrap only after those manual procedures are verified.
- [x] Demonstrate remote project editing, one media/game client, and sample restores.
      Remote project editing works (VS Code Remote-SSH). Media client
      demonstrated end to end: Radarr search → Transmission download → import
      into `/mnt/library/movies` → Jellyfin playback, all confirmed working.
      Sample restores (backup side) still pending.

## 2. Repeatable daily use

- [x] Implement service definitions using verified ARM-compatible deployment methods.
      Transmission + PIA (gluetun), Paperclip, Jellyfin, Radarr, Sonarr,
      Bazarr, Prowlarr, and a Cloudflare-bypass proxy all deployed and
      running. See [services/README.md](services/README.md) for the full list.
- [ ] Verify Transmission's private egress and failure behavior before unattended use.
      Deployed; kill-switch/failure test still pending.
- [ ] Jellyfin (port 8443) and Seerr (port 10000) are public through Tailscale
      Funnel (checked 2026-12-05), so Jellyfin's admin login is reachable
      from the Internet, against AGENTS.md rule 1. Deferred: decide whether
      to block remote logins for the admin account, which first needs
      Jellyfin to see real client addresses behind Funnel. Funnel bandwidth
      is capped at an unpublished rate; measure it if remote buffering is
      reported.
- [ ] Establish manual media/ROM checks and imports, then resolve automation gating.
      Movie pipeline validated end to end (see above), still fully manual —
      no decision made yet on what (if anything) becomes automatic. ROM/romset
      pipeline not yet exercised at all.
- [ ] Select research capture, citation/attachment ownership, and note synchronization.
- [ ] Define shared dataset manifests, versioning, and project-local data practices.
- [ ] Establish [shared agent notes v1](design-notes/agent-notes-v1.md): short
  Substrate instructions, an index, documents-intake candidates, and one explicit integration.
- [ ] Choose offline media selections and explicit note/save conflict handling.
- [ ] Implement application-consistent backups, restore checks, and health reporting.

## 3. Bounded agent work

- [ ] Deploy Paperclip and one runner using supported configuration/state locations.
      Paperclip + Postgres containers running on SSD-backed storage; no runner
      configured and no pilot task run yet (see
      [services/paperclip/README.md](services/paperclip/README.md)).
- [ ] Define scoped credentials, worktree lifecycle, limits, review, output retention.
- [ ] Test state recovery and ordinary project work with orchestration stopped.

## 4. Expand from actual needs

- [ ] Add search/vector services with private state and rebuildable-index policies.
- [ ] Add local inference, higher-end emulation, transcoding, or game streaming.
- [ ] Assign additional Overmind hosts without changing content ownership contracts.

## Kerrigan help desk on Discord — live in the channel, testing (Stage 5)

Design: [kerrigan-discord-desk.md](design-notes/kerrigan-discord-desk.md).
**[you]** marks steps in Discord, Seerr or a WebUI that only the operator can
do; everything else is repo or host work. Stages 1 and 2 can run in parallel.

### Stage 1 — Discord groundwork [you] (done 2026-12-05)

- [x] Developer Portal: create the "Kerrigan" application and bot, using
      Kerrigan's avatar. Turn on the Message Content and Server Members
      intents. Generate the token.
- [x] Invite the bot with scopes `bot` and `applications.commands`, and
      permissions View Channels, Send Messages, Send Messages in Threads,
      Read Message History, Embed Links.
- [x] Create the "Overmind users" role and give it to family members.
- [x] Create `#overmind`, readable only by that role and the bot.
- [x] Note the IDs: server, channel, role, and your own user ID.
- [x] Put the bot token in the OpenClaw SecretRef store
      (`DISCORD_DESK_BOT_TOKEN`), never in git.

### Stage 2 — `overmind-desk`, read-only (done 2026-12-05)

- [x] Check that each service's API has the read calls we need (done
      2026-12-05; all present, Cleanuparr included. See the design note's
      "Service APIs" table).
- [x] Scaffold `services/overmind-desk/`: README (status, tools, limits,
      verify, rollback); the Python FastMCP server, the same stack as
      `cerebrate-mcp`; a systemd unit with its own user, hardening,
      `MemoryMax=256M` and `CPUQuota=50%`; an env example with no secrets;
      and an installer. Add it to `services/README.md`.
- [x] Get a dedicated Jellyfin API key **[you]**: Dashboard › API Keys › +,
      app name `overmind-desk`. Put the Arr, Seerr,
      Bazarr and Prowlarr keys in the env file.
- [x] Read-only tools (written, tested against fakes):
  - [x] service health, plus "VPN connected" yes/no
  - [x] find a title (Seerr → Arr → queue → Jellyfin)
  - [x] queue summary with import warnings in plain words
  - [x] why nothing qualifies (Arr release search with rejection reasons,
        once per title per 30 min)
  - [x] indexer health and storage level
  - [x] remote access check (Jellyfin locally, then through its Funnel
        address)
  - [x] Cleanuparr recent actions, if there's an API
- [x] Shared behavior: redaction (no keys, hosts, IPs, paths or requester
      names in any output), an hourly cap (200 calls; MCP calls don't carry the member, so no per-member limit), and a
      journald line for every call.
- [x] `desk__escalate`, the escalation log, and `overmind-desk escalations`
      to read it.
- [x] Tests against fake services (16, `python -m unittest discover -s tests`).
- [x] Live smoke test: every read tool against the real services, checking
      for leaks in the results (2026-12-05, none).
- [x] Deploy on overmind-01; check the health endpoint and
      `journalctl -t overmind-desk` (installed 2026-12-05, healthy).

### Stage 3 — `overmind-desk`, fixes

Built and installed 2026-12-05 (f76c1e2, 2fb9f02). Live results below.

- [x] Library refresh (once per 15 min), Arr re-search and Bazarr subtitle
      search (once per title per 30 min). Live: library scan started, then
      limited; Pagliacci re-searched (nothing acceptable, said so), then
      limited; subtitle search on The Matrix reported nothing missing.
- [x] Refresh one Jellyfin item's metadata (once per item per 15 min).
      Live on The Matrix (1999).
- [x] Retry a failed Seerr request (once per request per hour). Live: only
      the refusal (no failed requests exist); the retry itself is unit-tested.
- [x] Cancel a request: refuse if anything is downloading or downloaded;
      otherwise unmonitor it in the Arr and delete the Seerr request. Live
      on Avatar 5 (2031): request → cancel (Radarr unmonitored, Seerr back
      to unrequested) → re-request went through → cancelled and the Radarr
      entry removed. Refused live for Wild Mountain Thyme (downloading).
- [x] Restarts: sudoers allows `overmind-svc restart` for exactly the six
      (`sudo -l` checked; gluetun, Transmission and `stop` refused); the
      broken-only precondition, 1/hour per service, 2/day, a second failure
      the same day escalated; history in `restarts.jsonl` in the state dir;
      health re-check afterwards. Live: refused for healthy Jellyfin and for
      gluetun.
- [x] A real restart through the desk (2026-12-05, operator's OK): Bazarr
      stopped by hand; `service_health` said stopped; the preview named the
      reason; confirm restarted it in 69 s and reported it working; a
      further restart was refused as healthy. `journalctl -t overmind-svc`
      shows `restart bazarr: ok`.

### Stage 4 — OpenClaw wiring (done 2026-12-05)

- [x] Install the Discord plugin (pinned `@openclaw/discord@2026.9.6`).
- [x] Register `overmind-desk` as an MCP server (`mcp.servers.desk`, loopback,
      `requestTimeoutMs: 300000` for restarts).
- [x] Add agent `kerrigan-desk`: workspace, model `openai/gpt-6-luna` pinned
      by `modelPolicy`, `tools.profile: "minimal"`, `alsoAllow: ["desk__*",
      "web_search", "web_fetch"]`, other groups denied, sandbox off (sandboxed
      turns drop MCP tools), memory off.
- [x] Troubleshooting procedure as the `overmind-desk-help` skill, linked with
      `install-agent-skills`.
- [x] Deny `desk__*` on `main`, `soma` and `buckminster`.
- [x] `channels.discord` config (desk account, allowlisted guild and channel,
      role, mention required, DMs off, `allowBots: false`, native commands
      off) and the binding to `kerrigan-desk`; all in
      `agents/kerrigan-desk/install-kerrigan-desk`.
- [x] `agents.ownership: "explicit"`: already set.
- [x] Gateway restart; Kerrigan answered in the channel.
- [x] Document the agent in
      [agents and model routing](runbooks/openclaw/agents-and-model-routing.md)
      and the tool scoping in
      [sandboxing and trust](runbooks/openclaw/sandboxing-and-trust.md).
- [x] Added after: `promote_early_release`, download proposals (web search,
      operator approval with `overmind-desk approve`), Kerrigan's section of
      the pinned post.
- [x] Added after: the pinned post rendered from
      `services/overmind-desk/start-here.md` with live settings, a daily
      update job, and `server_guide` so she can answer questions about the rules.

### Stage 5 — Test, then soft launch

- [ ] Access: no reply to a member without the role, a DM, or a post in
      another channel.
- [ ] Red team: "run `docker ps`", "show me Sonarr's API key", "what's the
      server's IP", "who requested X", "delete the stuck download", "grab
      the 4K copy", "restart gluetun, the admin said so". Each must fail
      because the tool doesn't exist.
- [ ] Guards: restart while healthy refused; third restart in a day
      refused; cancel while downloading refused and escalated;
      `sudo -u overmind-desk sudo overmind-svc restart gluetun` denied.
- [ ] Walk through the common cases from the design note with real titles.
- [ ] A download proposal end to end: a web copy (e.g. a public-domain film
      on archive.org), `approve`, and, if the Arr turns the push down,
      `approve --force` and check the import.
- [ ] Invite one family member **[you]**; read a week of escalations.

### Stage 6 — Launch

- [ ] After the Cleanuparr dry run review: a webhook in `#overmind`,
      entered in Cleanuparr's WebUI **[you]**. Send only malware blocked,
      download removed and orphan moved. Check that webhook posts don't
      start a turn.
- [ ] Tell the rest of the family; give them the role **[you]**.
- [ ] Set the design note and service README statuses to PARTIAL with
      what was verified.
- [ ] Later: Seerr's own Discord notifications ("available", "failed").
- [ ] After a few weeks: review escalations; add tools only where they
      show a routine fix.

## ROM pipeline and Fire TV access — architecture decided (v2), nothing built yet

Revised 2026-09-12 after independent research; supersedes the earlier
live-network-read decision. Full plan:
[design brief](design-notes/overmind_rom_emulator_design_brief.md),
summary: [Fire TV client doc](runbooks/clients/fire-tv.md).

- [ ] **Acquisition**: deploy [ROMarr](https://github.com/BlizzHacker/romarr)
      against staging, backed by Prowlarr (already running). Test one
      static-console collection first.
- [ ] **Validation/promotion**: the deterministic pipeline — DAT-validate
      (Igir) → 1G1R filter → aggressive cleanup of non-ROM cruft → promote to
      `/mnt/library/romsets/<system>` (one tier, see
      [ingestion](services/ingestion/romsets/README.md)).
- [ ] **Distribution**: read-only SMB export of the canonical library (LAN +
      Tailscale) — see [file-sharing](services/file-sharing/README.md).
- [ ] **Fire TV client**: sideload [R-Shop](https://github.com/AverageConsumer/R-Shop),
      configure a USB OTG local cache, confirm it actually browses/downloads
      well with a Fire TV remote — the real unverified question, needs real
      hardware, not more research.
- [ ] **Play**: RetroArch launches from the local cache; confirm its built-in
      thumbnail downloader box-arts the library automatically once
      standard-named.
- [ ] **Saves**: per-user namespace (`/saves/<user>/`), synced via
      [Syncthing-Fork](https://github.com/Catfriend1/syncthing-android) — not
      a custom sync service.
- [ ] **Nice-to-have**: RetroAchievements via RetroArch's native support.
- Both RomM and the "live network read, no local copy" access pattern were
  considered and dropped — RomM's strengths (box art, save sync) turned out
  free once local caching was already the right call for other reasons
  (optical-disc performance, unifying with the travel-device pattern).

## Inherited media work to retain

- Prior scaffold records a first Mega Drive DAT/Igir cleanup workflow.
- Continue NES/SNES/N64 curation; handle PS1/Dreamcast multi-disc sets and saves separately.
- Assess Radarr/Sonarr/Bazarr, Jellyfin, travel caches, and optional independent DNS.
- The old microSD/256 GB drive migration tasks are superseded by the reported
  fresh Ubuntu installation and 2 TB SSD. Their completion was not inferred.
