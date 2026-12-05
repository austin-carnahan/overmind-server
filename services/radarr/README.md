# Radarr

**Status:** PARTIAL — see [status legend](../../design-notes/README.md#status-legend);
deployed and verified end to end: search via [Prowlarr](../prowlarr/README.md),
download via Transmission, import into `/movies`, playback in Jellyfin — all
confirmed working. Set the Quality Profile deliberately (uncheck Remux/2160p
unless you actually want 40-80GB+ files) rather than trusting the default.

## Selected implementation

`linuxserver/radarr` (see [compose.yaml](compose.yaml)), pinned `7.0.3` +
digest (upgraded from an unpinned `latest` that resolved to 6.3.0, on
2026-12-05). Config lives at `/var/lib/overmind/radarr/config` and works today
without the SSD; `/movies` does not, see below.

Since Radarr 7, Transmission 4's label support changes the download layout:
new movie torrents land directly in Transmission's download directory
(`/downloads/complete/<name>`) tagged with the `radarr` label, not in a
`radarr/` category subfolder. Torrents from before the upgrade are still
matched by that subfolder. Anything that matches movie downloads by path
should use the label instead.

`/downloads` is mounted **read-only**, pointed at the same host directory as
[Transmission's](../transmission/README.md) `TRANSMISSION_DOWNLOAD_ROOT`, at
the same container path Transmission itself uses. Both containers agreeing on
the literal path means no remote-path-mapping configuration is needed, and the
read-only mount means Radarr can only copy a promoted file out to `/movies`,
never mutate or remove Transmission's seeding data directly — begin with
copy-and-verify imports; enable hardlinks only after testing that Radarr,
Transmission, and the underlying filesystem actually share a compatible mount
view, since separate bind mounts can silently prevent linking even when both
are backed by the same SSD.

**Download client setup** (in Radarr's WebUI, not stored in compose): Host
`gluetun`, Port `9091` — Transmission has no network/hostname of its own (see
[pia](../pia/README.md)), so the container to reach is gluetun's, using its
published port. Credentials are whatever was set in Transmission's
`settings.json`.

Automatic imports must not bypass the [ingestion gate](../ingestion/README.md).

## Quality profile and size limits

Profile **Default** (id 6, the one Seerr requests use) allows SDTV through
1080p (DVD, HDTV, WEB-DL, WEBRip, Bluray-720p, Bluray-1080p); no Remux, no
2160p, no BR-DISK. Every 720p and 1080p quality is capped at **38 MB/min**
(preferred 15), about 3.8 GB for a 100-minute film. Profile 8, "Early
Release - Temporary", is separate (see
[below](#early-release--default-on-the-release-date)).

**Bluray-1080p allowed since 2026-12-05**, matching
[Sonarr's 2026-11-29 change](../sonarr/README.md#quality-profile-and-size-limits).
It had been left out of the profile, and its own size limit was unlimited.
Now it has the same 38 MB/min cap as the other 1080p qualities, so large
Bluray encodes are still rejected and compact ones get through. Found while
checking Wild Mountain Thyme, which had 26 copies rejected as "not wanted in
profile"; its re-search then grabbed a Bluray-1080p copy.

**Minimum free space: 250 GB** (Settings › Media Management › Importing, 250000 MB, set 2026-12-05). Below that, imports stop instead of filling the SSD; downloads still finish but wait in the queue. It's a backstop: the [daily disk check](../../scripts/README.md) warns at 70% use, long before this point (about 86%).

Rollback: the previous profile and quality definitions were saved on
`overmind-01` in `~/radarr-backup-20261205-131553/` (`qualityprofile-6.json`,
`qualitydefinition.json`). PUT them back to `/api/v3/qualityprofile/6` and
`/api/v3/qualitydefinition/<id>`, or untick Bluray-1080p in Settings ›
Profiles › Default.

Verify: Settings › Quality shows Bluray-1080p max 38; an interactive search
for an older film shows Bluray-1080p copies under the cap as approved.

## Early Release → Default on the release date

Profile 8, **Early Release - Temporary**, allows only cam and screener
qualities (CAM, TELESYNC, TELECINE, REGIONAL, DVDSCR). It's meant for movies
still in theaters. It never upgrades by itself, and that's deliberate:
allowing WEB/Bluray in it would let fake "WEB-DL 1080p" releases, often
relabelled cams, replace a working cam before any real release exists. Those
fakes cluster before the digital release date.

[promote-early-release.sh](promote-early-release.sh) runs daily. It looks for
monitored movies on Early Release whose **digital or physical release date**
(from TMDb, via Radarr) has passed, switches them to Default and starts a
search. A movie with no such date yet stays on Early Release; ask Kerrigan
(`promote_early_release` in [overmind-desk](../overmind-desk/README.md)) or the admin for a
manual switch if one is clearly out. Added 2026-12-05; the first run switched
You Can See Everything (digital release 2026-11-24, CAM copy until then).

```sh
# austin's crontab on overmind-01
40 6 * * * /opt/overmind/services/radarr/promote-early-release.sh >> /var/lib/overmind/radarr-promote/promote.log 2>&1
```

Verify: `promote-early-release.sh --dry-run` lists what it would switch, or
"nothing to promote"; the log gets one line a day.

Rollback: remove the crontab line. A switched movie can be moved back in
Radarr (Movie › Edit › Quality Profile); nothing else depends on the script.

## Removing a download: use Radarr, not Transmission

Radarr searches for a movie when it's added and when a download fails.
After that it only watches RSS feeds for **new** releases. If a download is
removed in Transmission directly, Radarr never learns it failed: the movie
sits monitored with no file and is never searched again. Wild Mountain
Thyme waited from 2026-11-27 to 2026-12-05 that way, after its torrent was
removed in Transmission.

Remove downloads from **Activity › Queue** in Radarr (or Sonarr) instead,
with "Blocklist release" and "Search for replacement" ticked.
[Cleanuparr](../cleanuparr/README.md), once its dry run ends, does the same
for stalled and failed downloads automatically. A title already stuck this
way needs a manual search (the movie's **Search** button), or the help
desk's re-search once Stage 3 lands.
