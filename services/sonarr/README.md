# Sonarr

**Status:** PARTIAL — see [status legend](../../design-notes/README.md#status-legend);
deployed and connected to Prowlarr/Transmission the same way as
[Radarr](../radarr/README.md). Real TV downloads (single episodes and season
packs) grab, import and clean up end to end since 2026-09. Queue cleanup of
stuck/fake downloads: [Cleanuparr](../cleanuparr/README.md). Quality profile
below.

## Selected implementation

`linuxserver/sonarr` (see [compose.yaml](compose.yaml)), the same pattern as
[Radarr](../radarr/README.md): config at `/var/lib/overmind/sonarr/config`
(works today), `/tv` blocked on the SSD, `/downloads` mounted read-only from
the same host path Transmission uses so no remote-path-mapping is needed and
Sonarr can only copy promoted files out, never touch Transmission's seeding
data.

**Download client setup** (in Sonarr's WebUI, not stored in compose): Host
`gluetun`, Port `9091` — Transmission has no network/hostname of its own (see
[pia](../pia/README.md)). Credentials are whatever was set in Transmission's
`settings.json`.

Automatic imports must not bypass the [ingestion gate](../ingestion/README.md).
Begin with copy-and-verify imports; enable hardlinks only after testing that
Sonarr, Transmission, and the filesystem actually share a compatible mount
view — separate bind mounts can silently prevent linking even on one SSD.

## Quality profile and size limits

Profile **Default** (id 6, the one Seerr requests use) allows SDTV through
1080p (HDTV, WEB-DL, WEBRip, Bluray-720p, Bluray-1080p); no Remux, no 2160p.
Every 1080p quality is capped at **38 MB/min** (preferred 15), about 1.6 GB
for a 42-minute episode, so files stay modest.

**Bluray-1080p allowed since 2026-11-29.** It had been left out, which blocked
older shows entirely: their complete-season packs are almost always Bluray
rips. Supernatural S05 had 77 search results and none were approved; Twin Peaks
sat at 0/48 since September. Bluray-1080p now has the same 38 MB/min cap as the
other 1080p qualities (it had defaulted to 155), so large Bluray encodes are
still rejected and compact x265 season packs get through.

**Minimum free space: 250 GB** (Settings › Media Management › Importing, 250000 MB, set 2026-12-05). Below that, imports stop instead of filling the SSD; downloads still finish but wait in the queue. It's a backstop: the [daily disk check](../../scripts/README.md) warns at 70% use, long before this point (about 86%).

Rollback: the previous profile and quality definitions were saved on
`overmind-01` in `~/sonarr-backup-20261129-100242/`
(`qualityprofile-6.json`, `qualitydefinition.json`). PUT them back to
`/api/v3/qualityprofile/6` and `/api/v3/qualitydefinition/<id>`, or untick
Bluray-1080p in Settings › Profiles › Default.

Verify: Settings › Quality shows Bluray-1080p max 38; a series search for an
older show returns approved releases (Activity › Queue fills).
