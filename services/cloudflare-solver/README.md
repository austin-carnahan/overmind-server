# Cloudflare bypass proxy

**Status:** PARTIAL — see [status legend](../../design-notes/README.md#status-legend);
deployed and confirmed working against a real Cloudflare-protected tracker
(every test request returned 200, ~17-18s each, where FlareSolverr had failed
100% of the time). Ultimately not needed for the indexer actually in use —
switched to one that doesn't require Cloudflare bypass — but proven
functional and left in place for whichever indexer needs it next.

## Current use and limits (2026-12-05)

- **Wired, but idle.** Prowlarr's FlareSolverr-type proxy points here, and
  both indexers (LimeTorrents, The Pirate Bay) carry its `flaresolverr` tag.
  Prowlarr only calls the solver when a response is a Cloudflare challenge;
  every real search logs "CF Protection not detected". Since 2026-09-14 the
  solver's only traffic has been Prowlarr's proxy health check
  (`prowlarr.servarr.com/v1/ping`, about every 6 h).
- **Its health check fails** since 2026-12-05 (the solver returns 500 on the
  ping), so Prowlarr reports "All indexer proxies are unavailable". No search
  uses the proxy, so the Kerrigan desk ignores that check (`IGNORED_HEALTH`
  in [services.py](../overmind-desk/overmind_desk/services.py)). If an
  indexer starts needing the bypass, fix or replace the solver and remove
  that entry.
- **Partial bypass today.** One-time test on 2026-12-05: `nowsecure.nl`
  passed (a `cf_clearance` cookie in 7 s);
  `scrapingcourse.com/cloudflare-challenge` failed (still "Just a moment…",
  HTTP 403, after 22 s). The upstream project's last change was 2025-06 and
  its open issue #3 reports the bypass no longer working. If an indexer
  starts needing Cloudflare bypass and this fails, look at Byparr (an
  actively maintained FlareSolverr replacement) rather than FlareSolverr.

## Chromium leak and the reaper

The solver starts one Chromium per request and calls `page.quit()`, but the
browser survives. By 2026-12-05 the health-check pings alone had left 247
Chromium processes (22 browsers, oldest 15 days) and the container used
1.6-1.9 GB. [reap-chromium.sh](reap-chromium.sh) kills Chromium processes
inside the container that are older than 10 minutes (a solve takes ~17 s),
SIGKILLing anything that ignores SIGTERM. First run: 1.64 GiB -> 188 MiB.

It runs hourly from austin's crontab on `overmind-01` (no sudo needed;
austin is in the `docker` group):

```text
17 * * * * /opt/overmind/services/cloudflare-solver/reap-chromium.sh >> /var/lib/overmind/cloudflare-solver/reap.log 2>&1
```

- Check: `crontab -l`, `tail /var/lib/overmind/cloudflare-solver/reap.log`,
  `docker stats --no-stream cloudflare-solver` (expect ~200 MB, not GBs).
- Dry run: `reap-chromium.sh --dry-run`.
- Rollback: remove the crontab line. The container itself is unchanged.

## Selected implementation: `simple-cloudflare-solver`, not FlareSolverr

Originally `flaresolverr/flaresolverr`. Swapped after FlareSolverr consistently
failed to solve a real tracker's Cloudflare challenge on this host — every
attempt detected the challenge, then hung for the full timeout with zero
variance (not a resource/config issue; `shm_size: 2gb` made no difference).
That pattern reads as Cloudflare's bot-detection successfully identifying the
automated browser, not a fixable local misconfiguration.

Verified before switching (don't trust a blog post's tool recommendation
without checking): confirmed neither Prowlarr nor this proxy was ever routed
through PIA (both showed the same non-VPN egress IP as each other, distinct
from gluetun's), ruling out VPN-IP-reputation as the cause; confirmed
`nlevee/simple-cloudflare-solver` is a real, active (89 stars, MIT, not
archived), `arm64`-published image using a genuinely different bypass library
(`CloudflareBypassForScraping`) rather than the same Chromium approach under
a different name.

Configure identically to how FlareSolverr would have been configured in
Prowlarr (Settings → Indexer Proxies → FlareSolverr type, since this project
implements the same API contract) — just pointed at this container's port
instead. Default port is `8000`, not FlareSolverr's `8191`; update
[compose.yaml](compose.yaml)'s port mapping and Prowlarr's proxy URL together
if you change it.

## Resolved

Confirmed working (see Status above). Not currently wired to any indexer in
active use, since the indexer that needed it was swapped for one that
doesn't — reconnect it the same way described above (Settings → Indexer
Proxies) whenever an indexer actually needs Cloudflare bypass again.
