# Cleanuparr

**Status:** PARTIAL — see [status legend](../../design-notes/README.md#status-legend);
deployed 2026-12-05 for a **dry run**. Nothing is removed until Dry Run is
switched off deliberately after reviewing its log.

## Why

Fake releases (`.exe`, `.zipx`, `.7z`, `.lnk` posing as video) whose import
Sonarr/Radarr block sat in the Arr queue indefinitely: Transmission's seeding
limits stop them but never delete them, and Remove Completed/Remove Failed
only act on imported or failed downloads. By 2026-12-05 about 70 GB of
leftovers (five fakes, abandoned partials, duplicate copies) had piled up in
`/mnt/downloads`; that was cleaned up by hand the same day.

Chosen over a custom script and over decluttarr (2026-12-05):

- **Malware Blocker** marks blocked file types as unwanted in Transmission
  before they download; if every file is blocked it removes the torrent,
  blocklists the release and searches again. A custom script could only act
  after the fake finished downloading.
- **Failed imports** (strike system, our own message patterns), **stalled
  and slow** downloads, and **orphaned files** (moved aside, not deleted).
- decluttarr doesn't support Transmission (qBittorrent/SABnzbd only), its
  failed-import job doesn't blocklist, and it has no orphan cleanup.
- Risks accepted: mostly one maintainer and fast-moving (a 2.11.2 release
  broke Transmission connections, fixed in 2.11.3), so the image is pinned by
  digest and capped at 512 MB / 1 CPU.

## Ownership boundaries

- **Seeding cleanup stays with Transmission** (ratio 1.25 / 24 h idle) and the
  Arr apps' Remove Completed. Leave Cleanuparr's Download Cleaner *seeding
  rules* off, so two things never decide when a torrent is done.
- `/downloads` is mounted **read-only** for the dry run. The orphaned-files
  job moves files, so it needs `/mnt/downloads:/downloads` read-write; flip
  the mount only when that job goes live, and give it an orphan folder
  inside `/downloads` (e.g. `/downloads/orphaned`) with purge off at first.
- Transmission is reached the same way the Arr apps reach it:
  `http://gluetun:9091`, with the login from `services/transmission/.env`.

## First-time setup (in the WebUI)

Open <http://cleanuparr.home.arpa> (Caddy → `cleanuparr:11011`; direct
fallback `http://overmind-01:11011`) and create the admin account on first
visit (Cleanuparr has its own login; nothing is stored here).

The URLs Cleanuparr itself connects to are the containers' names on the
shared Docker network, the same ones Caddy proxies to. That keeps the
connections working when AdGuard or Caddy is down. The `.home.arpa` pages
are for you, in the browser:

| App | Cleanuparr connects to | Browser page | Where to find what it needs |
| --- | --- | --- | --- |
| Sonarr | `http://sonarr:8989` | <http://sonarr.home.arpa> | API key: Settings → General |
| Radarr | `http://radarr:7878` | <http://radarr.home.arpa> | API key: Settings → General |
| Transmission | `http://gluetun:9091` | <http://transmission.home.arpa> | Login: `USER`/`PASS` in `services/transmission/.env` (same one the browser page asks for) |

1. **Settings → General → Dry Run: on.** Do this before connecting anything.
2. **Arr apps:** add Sonarr and Radarr with the URLs and API keys above.
3. **Download client:** Transmission, with the URL and login above. Run its
   Test.
4. **Malware Blocker:** on for Sonarr and Radarr, both pointing at the
   project's hosted blocklist `https://cleanuparr.pages.dev/static/blacklist`
   (type Blacklist; covers `.exe`, `.zipx`, `.7z`, `.lnk`, archives and
   more). "Delete if any file blocked" stays off: a torrent is removed only
   when *every* file is blocked; otherwise the bad files are just unselected.
   Schedule: once a minute (see Schedules below).
5. **Queue Cleaner → Failed imports:** max strikes 3, include patterns
   `executable file`, `potentially dangerous file`, `archive file`,
   `No files found are eligible for import`; skip if not found in client.
   **Stall rule "stalled":** max strikes 48 (about 4 h of no progress at the
   5-minute interval), reset strikes on progress of at least 10 MB, public and
   private, 0–100 %. Deliberately forgiving: hard-to-find older or newer
   releases can take hours to find peers. (Leave **Downloading metadata**
   at 0: it's qBittorrent-only. A Transmission magnet that never gets its
   metadata should fall under the stall rule instead; confirm in the dry run.)
6. **Download Cleaner:** orphaned files only (scan `/downloads/complete`,
   exclude `Minerva_Myrient`, orphan folder `/downloads/orphaned`, min age
   24 h, purge after: empty during the dry run). Seeding rules off.
7. **Blacklist Sync: off.** It would push one blocklist into Transmission
   itself, for torrents added outside the Arr apps. Everything here comes
   through Sonarr/Radarr, which the Malware Blocker already covers.
8. **Seeker:** replacement search on (after Cleanuparr removes a download it
   asks the Arr app to search again, spaced 10 minutes apart); proactive
   search off, since Sonarr/Radarr already search for missing items.

Then watch **Events/Logs** for a week of real downloads: every "would
remove" entry should be something we'd actually want removed.

### Schedules

Cleanuparr uses Quartz cron, whose **first field is seconds**:
`0/5 * * ? * * *` is every 5 *seconds*, not minutes. That was the Malware
Blocker's default; on the Pi we run it every minute instead, which still
catches a new torrent's files long before they finish downloading.

| Job | Schedule |
| --- | --- |
| Malware Blocker | every 1 min (blocklist re-fetched every 5 min) |
| Queue Cleaner | every 5 min |
| Download Cleaner | hourly |

## Going live (after the dry-run review)

1. Turn Dry Run off.
2. Change the mount to `/mnt/downloads:/downloads` (read-write) and
   `docker compose -f /opt/overmind/services/compose.yaml up -d cleanuparr`.
3. Once orphan moves look right, set Download Cleaner → Orphaned files →
   purge after **720 h** (30 days), so `/downloads/orphaned` doesn't grow
   forever but anything moved by mistake can still be recovered for a month.

## Verify

- `docker ps` shows `cleanuparr` healthy;
  `docker stats --no-stream cleanuparr` stays well under the 512 MB cap.
- The WebUI's download-client and Arr tests pass.

## Rollback

`docker compose -f /opt/overmind/services/compose.yaml stop cleanuparr`,
then remove its `include` line from [../compose.yaml](../compose.yaml).
Config lives in `/var/lib/overmind/cleanuparr/config`; delete it to start over.
Nothing else depends on Cleanuparr.
