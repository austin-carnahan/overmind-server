# Maintainerr

**Status:** PARTIAL — Maintainerr 3.33.0 is deployed on `overmind-01` with
its private state at `/var/lib/overmind/maintainerr/data`. The retention policy
is defined in [retention-policy-v1.json](retention-policy-v1.json) and applied
from the deployed checkout. See [status legend](../../design-notes/README.md#status-legend)
and the [Seerr + Maintainerr design brief](../../design-notes/overmind_seerr_maintainerr_setup_brief.md).

## Selected implementation

[Maintainerr/Maintainerr](https://github.com/Maintainerr/Maintainerr) —
verified real before adopting it: 2,200+ stars, described by its own README
as "looks and smells like Seerr, does the opposite" (a companion project, not
affiliated infrastructure), confirmed `linux/amd64` + `arm64`.

Pinned `3.33.0` + digest (upgraded from `3.13.0` on 2026-12-05). Before upgrading, test the image and resolve a fresh
digest deliberately.
Data lives at `/var/lib/overmind/maintainerr/data`, SSD-backed. Runs as
`user: 1000:1000` directly (this image's own convention, not PUID/PGID env
vars) — matches `austin`'s UID.

Automated retention/cleanup — evaluates rules using Jellyfin viewing state,
Seerr request state, and Radarr/Sonarr metadata; matches enter a visible
"Leaving Soon" collection for a grace period before Maintainerr tells
Radarr/Sonarr to remove or unmonitor them. Never in the playback or download
path — if it's offline, everything else keeps working normally.

## No built-in login — a real, accepted gap, not an oversight

Maintainerr has no application-level authentication at all. Per the design
brief, the accepted boundary for now is Tailscale-only reachability (no
router port-forward) — the same network posture as everything else here, but
without the extra app-auth layer every *other* service in this project has.
Revisit with an authenticated reverse proxy only if that stops being
sufficient — don't add one preemptively.

## Setup and policy application

- **Connect** Jellyfin, [Seerr](../seerr/README.md), Radarr, and Sonarr, each
  with their own API key. Use a **separate Jellyfin API key** from Seerr's,
  not a shared one.
- Create service connections using separate scoped API keys. They remain only
  in Maintainerr's private state, never this repository.
- Apply the committed policy from the host checkout:

  ```sh
  /opt/overmind/scripts/apply-maintainerr-retention
  /opt/overmind/scripts/apply-maintainerr-retention --apply
  ```

  The first command resolves the policy without changing the service. The
  second upserts its three rule groups. It talks only to Maintainerr's loopback
  API by default and does not print service credentials.

The pinned start-here post in the media channel describes this policy, and
its day counts follow the live rules by themselves. If a rule gains or loses
a condition, the daily update stops and pings the admin: reword section 4 of
[start-here.md](../overmind-desk/start-here.md) and update its
`retention-rules:` line ([how](../overmind-desk/README.md#the-pinned-start-here-post)).

### Retention policy (v1 file, revised 2026-12-05)

```text
Movie: watched at least once + inactive for 30 days + no Jellyfin favorites
  → Leaving Soon — Movies for 14 days → whole-movie delete through Radarr

Show: ended + started by at least one Jellyfin user
      + no episode watched for 30 days + no Jellyfin favorites
  → Leaving Soon — TV for 14 days → whole-show delete through Sonarr

Episode (any show): watched + last viewed more than 30 days ago
      + no favorite on the episode, its season or its show
  → Leaving Soon — Episodes for 14 days → Sonarr deletes the episode file
    and unmonitors the episode
```

**2026-12-05 changes.** The show rule used to require the show to be
*unmonitored* as well. Sonarr never unmonitors a show by itself, so in practice
no show ever qualified, and ongoing shows (SNL, Last Week Tonight) grew
forever. That condition is gone. The show rule also no longer needs anyone to have *finished* the show (decided the same day): an ended show nobody has watched for 30 days goes, so abandoned shows don't linger with their unwatched episodes. Someone on a long break from a show loses it and can request it again from Seerr, or heart it to keep it. The new episode rule clears watched
episodes of every show, ended or not. Maintainerr's episode `Delete` also
unmonitors the episode in Sonarr (checked in the v3.33.0 source), so Sonarr
doesn't download it again, and it removes a torrent only if that torrent
covers nothing but deleted episodes.

The trade-off: "watched" means watched by anyone. On a shared server an
episode one person finished 30 days ago leaves even if someone else hasn't
reached it yet. The 14-day Leaving Soon row and the heart are the answer: a
heart on the show keeps every episode.

Each group names its Jellyfin library by title (`library_title`), because
**Shows** and the hand-curated **Shorts** are both show libraries; Shorts is
never targeted.

The Jellyfin heart is the normal keep-forever control: a favorite from any
Jellyfin profile prevents the title from entering any collection or being
deleted. Removing the favorite makes it eligible again only when every other
condition also matches. Manual Maintainerr exclusions remain available for
exceptions.

The movie and show groups use Maintainerr's whole-title `Delete` action, so
Radarr/Sonarr remove the media, their record, and the title directory. A
direct library mount (commented out in [compose.yaml](compose.yaml)) is not
required and must not be added for this policy. Manually imported media is
outside the policy because it is not Arr-managed.

Rollback: revert the policy file and re-apply, then delete the "Leaving Soon —
Episodes" rule group in Maintainerr's UI (the apply script only adds and
updates groups). A copy of Maintainerr's database from before the change is in
`~/maintainerr-backup-20261205/` on overmind-01.
