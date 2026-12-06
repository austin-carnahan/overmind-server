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
  `Wholphin (2005)/Season 01/Wholphin (2005) - S01E03 - <film>.mkv`.
  A bonus disc goes in `Season 00` as specials, with `airsbefore_season` in
  each episode NFO so it sorts next to its issue (the issue 7 bonus disc),
  and both `season00-poster.jpg` and `season-specials-poster.jpg`. Disc
  menu loops that aren't films go in the season's `extras/`, with no NFO
  (issue 10). Menu pages that are complete films, with the menu text
  burned into the opening, are ordinary episodes after the menu's own list.
- **Internet metadata off** for this library. TMDb/TVDB don't list most of
  these films and would mismatch them; titles come from the file names and
  the season posters from the disc covers.
- **Acquisition.** Download the DVD image, booklet, index and cover scan
  over HTTPS from the Internet Archive straight to the Mac that encodes
  them, and check each file against the MD5 in the item's
  `archive.org/metadata/<id>` record. Skip the Archive's low-res MP4
  derivatives: they are letterboxed into 4:3 at ~630 kbps. Transmission
  isn't used. Tried 2026-12-05: the Archive torrents had no working peers,
  Transmission didn't use their web seeds, and its web seeds don't escape
  `#` in file names. Fetching over HTTPS through gluetun/PIA ran at
  ~16 KB/s against ~5.8 MB/s direct. This is a plain HTTPS download from a
  library, so the PIA requirement for torrent traffic doesn't apply. The Pi
  only receives the finished encodes.
- **Damaged uploads.** A matching MD5 only proves the download equals the
  upload; some uploads were ripped with unreadable sectors filled with
  zeros. Before encoding, count all-zero 2048-byte sectors in each VOB.
  Issue 3 lost a whole title set this way, and issue 9 lost the middle of
  Sparks and the end of Jerrycan. The Archive's own MP4s are made from the
  same image, so they don't help. A partly readable film is kept: the
  readable sectors are joined with a short title card where footage is
  missing, and the NFO title says "(incomplete)". Issue 6 isn't on the
  Archive at all.
- **Artwork.** Each issue's cover is the season poster
  (`seasonNN-poster.jpg` in the series folder). Season backdrops go in the
  season folder as `backdrop.jpg`, `backdrop1.jpg`, …: cover spreads,
  disc art, booklet photos. Jellyfin reads numbered backdrops only without
  a dash (`backdrop-1.jpg` is ignored; `fanart-1.jpg` is the dashed form it
  does read), up to `backdrop20.jpg`. The series folder holds each issue's
  main backdrop as `backdrop1.jpg`, `backdrop2.jpg`, …. Episode images are `<episode>-thumb.jpg`, taken
  from booklet production stills where there are any and from frames of
  the encode otherwise, centred on a blurred 16:9 fill. Jellyfin can't
  attach images as extras, so a booklet becomes a 1080p page-spread video,
  one chapter per spread, in `Season NN/extras/`. The original PDF and
  scans stay in the season folder; Jellyfin ignores them.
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
