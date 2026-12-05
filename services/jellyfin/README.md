# Jellyfin

**Status:** PARTIAL — see [status legend](../../design-notes/README.md#status-legend);
deployed and verified: a movie imported by Radarr showed up and played back
successfully. Backup/restore of `/config` not yet tested.

## Selected implementation

Official `jellyfin/jellyfin` image (see [compose.yaml](compose.yaml)), pinned
`12.4` + digest (upgraded from an unpinned `latest` that resolved to 12.0.0, on
2026-12-05). Releases migrate the database on first start, so stop the
container and copy `/config` before every upgrade; the pre-upgrade copy lives
under `/var/lib/overmind/upgrade-backups/<date>/`. Config
and cache land at `/var/lib/overmind/jellyfin/{config,cache}` — small and
low-write, so that part works today without the SSD. Movies/TV mount
**read-only**: Jellyfin serves the canonical Library, it doesn't own it, and a
read-only mount enforces that at the permission layer instead of just by
convention. No `/dev/dri` passthrough — direct-play only until Pi hardware
transcoding is deliberately tested (AGENTS.md keeps heavy transcoding off the
Pi by default).

WebUI on `8096`, reachable only over Tailscale like everything else on this
host — never port-forwarded.

## Shorts library

A third library, **Shorts**, holds hand-curated short films: first the
Wholphin DVD magazine (McSweeney's, 15 issues, 2005–2012). It is mounted
read-only at `/media/shorts` from `SHORTS_ROOT` (`/mnt/library/shorts`).
No Arr app manages it and both Maintainerr rule groups target only the
Movies and Shows libraries, so nothing here is ever queued for deletion.

- **Library type: Shows.** Each magazine is a series, each issue a season,
  each film an episode, so issues browse as seasons and Next Up works:
  `Wholphin (2005)/Season 01/Wholphin (2005) - S01E03 - <film>.mkv`;
  bonus discs and extras go in `Season 00`.
- **Internet metadata off** for this library. TMDb/TVDB don't list most of
  these films and would mismatch them; titles come from the file names and
  the season posters from the disc covers.
- **Acquisition.** Add the Internet Archive torrent by hand in Transmission
  with the `manual` label and fetch only the DVD image, booklet and
  index (the Archive's low-res MP4 derivatives are letterboxed into 4:3 at
  ~630 kbps). `manual` is matched by neither Radarr nor Sonarr, and
  Cleanuparr's blocker and stall rules act only on Arr queue items.
  Transmission doesn't escape `#` in web-seed URLs, so files named like
  `Wholphin #1.ISO` 404 from the Archive's web seeds. For those, stop the
  torrent, fetch the file over HTTPS from inside the `transmission`
  container (as user `abc`, so it egresses through gluetun) into the
  torrent's own path, and check it against the Archive's MD5.
- **Encoding** happens off the Pi, on the Mac, with HandBrakeCLI: one file
  per DVD title, letterbox bars auto-cropped, anamorphic preserved,
  telecine/interlacing handled, H.264 (x264 slow, RF 22 with light
  `hqdn3d` denoise, ~2.5 Mbps, about 2 GB per issue; RF 20 came out at
  ~3.8 Mbps and looked the same on a side-by-side frame), stereo AAC
  160 kbps. DVD subtitle tracks are kept as selectable tracks and empty ones
  dropped. Episode titles, directors and plots come from the issue's
  booklet as NFO files beside each video. Output lands in the Inbox at
  `/var/spool/overmind/media/shorts/`, is probed, then copied into
  `SHORTS_ROOT`. The DVD image can go once the issue is verified in Jellyfin.

## Still to verify before real use

Confirm accounts/watch-history database survives a container restart at its
`/config` path, back it up per its supported procedure, and decide whether
Kodi remains a client alongside or instead of Jellyfin's own apps.
