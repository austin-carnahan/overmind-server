# NUC host and the OGM-2 GPU module

**Status:** PROPOSED — see [status legend](README.md#status-legend); the NUC
and both GPUs are owned, nothing is installed or tested yet.

This turns [future compute](future-compute.md) into a concrete plan. The
long-deferred "future mini-PC" is an Intel NUC. It takes over Overmind's
always-on services from the Pi and is the first host for an external GPU
module, OGM-2. A later on-demand compute host (Ryzen or EPYC) can take over
heavy GPU work without moving the services again.

Purchasing, listings and prices are tracked privately, not here. This note
records the architecture and the decisions.

## What exists

| Part | State | Notes |
| --- | --- | --- |
| Raspberry Pi 4 (`overmind-01`) | Running everything | See [host note](../hosts/overmind-01/README.md) |
| Intel NUC8i3BEH | Owned, not set up | i3-8109U (2 cores / 4 threads, AVX2), Iris Plus 655 with Quick Sync, two DDR4 SO-DIMM slots, one M.2 2280 slot, 2.5" SATA bay, gigabit Ethernet, one Thunderbolt 3 port. From Intel's spec; confirm on the unit |
| 2 × RTX 2080 Ti (ASUS ROG Strix OC, ZOTAC AMP) | Owned | 11 GB each, Turing (compute capability 7.5), PCIe Gen3, about 305 and 308 mm long. Exact widths and power plugs to measure |
| DeskPi RackMate T1 Plus | Owned | 10-inch 8U rack; inner width and depth still to measure |
| 1200 W ATX PSU | Ordered (2026-12-10) | Check the exact model and its full modular cable set on arrival |
| Thunderbolt dock (EXP GDC TH3P4G3) | Being sourced | Not owned yet; the 60 W USB-PD variant is enough, since the NUC has its own power |
| PCIe switch (PEX8749 kit) | Candidate | Only after one GPU works |
| HDDs (2 × 12–18 TB SATA CMR) | Wanted | See [Storage](#storage) |
| Compute host (Ryzen/EPYC) | Candidate | See [Later compute host](#later-compute-host) |

The two GPUs give 22 GB of VRAM in total, but that is two separate 11 GB
pools, not one allocation.

## Host roles

| Host | Role |
| --- | --- |
| NUC | Always on: media stack, Jellyfin with Quick Sync, OpenClaw agents, file sharing, Caddy, the Library disks. First GPU host (Phase 1) |
| Pi 4 | Lightweight and control: rack status display, monitoring, small services. Keeps running if the NUC is down for maintenance |
| Cerebrate (Pixel 6, Pi Zero) | Unchanged |
| Later compute host | On demand: AI, heavy processing, native PCIe links to GPU modules |

Storage and media stay available while the heavy host is off. That is the
reason media services go on the NUC and not on the compute host.

## Pi → NUC migration

The migration moves services between hosts, which is an architectural change
(AGENTS.md rule 7). Its runbook gets written before anything moves. The
decisions it needs:

1. **Hostname.** Recommended: the NUC joins as `overmind-02` under the host
   pattern, so both machines run side by side during the move. The Pi keeps
   `overmind-01` until its role shrinks.
2. **OS.** Ubuntu Server LTS, as on the Pi, so the runbooks carry over. The
   move goes from arm64 to x86-64. Check every image and every locally built
   tool for an amd64 build.
3. **What moves.** Everything in [services/compose.yaml](../services/compose.yaml)
   plus the host-level pieces: OpenClaw and its agents, overmind-desk,
   cerebrate-mcp, the sudo queue and agent-sudo, Caddy, the crontab jobs. Decide
   per service whether the Pi keeps anything.
4. **Data.** Application databases (Jellyfin, the Arr apps, Seerr, Maintainerr,
   OpenClaw state, overmind-desk's request log) move stopped and backed up
   first, never copied live. `/mnt/library`, `/mnt/substrate` and the Inbox
   keep their logical paths; only the physical mounts change.
5. **The SSD.** The 2 TB SSD's USB enclosure needs a UAS quirk on the Pi
   (see the host note). Retest it on the NUC under sustained writes instead
   of assuming the quirk is still needed. Better: put the SSD inside the NUC.
6. **Access.** Tailscale enrollment, the Funnel for Jellyfin and Seerr,
   `home.arpa` names in [dns-rewrites.yaml](../hosts/dns-rewrites.yaml), and
   PIA as Transmission's only way out all move together. Admin services stay
   private (AGENTS.md rule 1).
7. **Order and rollback.** Move one stack at a time: media first, agents
   last. The Pi keeps its copy until the NUC's copy has run cleanly for a
   while, so rolling back means starting the Pi copy again.

**Conflict to manage:** in Phase 1 the NUC is both the always-on host and the
eGPU host. A Thunderbolt hang or a reboot for GPU testing takes Jellyfin and
the agents down with it. Either do the first GPU bench tests before the
migration, while the NUC runs nothing else, or schedule GPU testing in a
maintenance window.

Jellyfin on Quick Sync: 8th-gen Intel graphics decode and encode H.264 and
HEVC (including 10-bit) and decode VP9, but have no AV1 hardware decode. AV1
sources still transcode on the CPU.

## The GPU module (OGM-2)

A desktop appliance next to the rack, not inside it. It holds two full-size
GPUs of different models, each on its own removable sled, with one standard
ATX PSU and a removable tray for the connection electronics.

### Connection modes

The mechanical design must not lock in Thunderbolt, a switch or one
motherboard. The connection tray is swappable.

| Mode | Path | Limit |
| --- | --- | --- |
| Thunderbolt | NUC TB3 → TH3P4G3 → GPU | Gen3 x4-class tunnel at best, shared by everything behind it |
| Switched | Host link → PEX8749 → two GPUs | Gen3; GPUs share the upstream link; enumeration on the NUC unproven |
| Native cabled | Host SlimSAS/MCIO → powered baseplate → GPU | Needs a host with those ports; x8 per GPU is the common case |
| Direct | Host x16 slot → riser → GPU | Short, qualified risers only |
| Network | GPU host → LAN → clients | Software (APIs, RPC), not PCIe over a cable |

Phases:

1. **One GPU:** NUC → TH3P4G3 → one 2080 Ti, bench-mounted. The dock's own
   case only takes 265 mm cards, too short for ours. The dock supplies slot
   power; the GPU's own power plugs come from the PSU.
2. **Two GPUs:** NUC → TH3P4G3 → PEX8749 → SlimSAS → two powered baseplates.
   Buy the switch only after Phase 1 passes. One GPU working does not prove
   two will. Firmware resource allocation (MMIO/BAR), Thunderbolt
   authorization and switch enumeration are the unknowns.
3. **Native:** the module connects to the later compute host by native cabled
   PCIe, bypassing the dock and the switch.

Things to check before Phase 1: how many PCIe lanes the NUC8i3BEH actually
wires to its Thunderbolt controller; the dock's required power inputs; how
the PSU switches on together with the dock (PS_ON). Never use SATA-to-PCIe
adapters or splitters, and never assume an unfamiliar baseplate socket uses
standard PCIe pinout.

### Power

One 1200 W PSU per module. Rough DC budgets, including about 40 W for fans and
interface boards and excluding the host:

| GPU pair | Load | Share of 1200 W |
| --- | ---: | ---: |
| 2 × 2080 Ti (~300 W) | ~640 W | 53% |
| 2 × 3090 (~350 W) | ~740 W | 62% |
| 2 × 4090-class (~450 W) | ~940 W | 78% |
| 2 × 5090-class (~575 W) | ~1190 W | Not suitable |

A 15 A / 120 V circuit carries about 1,440 W of continuous load. One module
with the 2080 Tis plus the rack fits. A second module, or 450 W-class cards,
needs measured wall power and a look at which circuit it's on first.

### Enclosure

The look is finished lab equipment, not an open mining frame. Netstor's
NA255A expansion chassis is the engineering reference: rigid inner frame, far-end
card supports, dedicated fans with failure alarms, external PCIe connector.
The proposed layout puts the two cards back to back on a central spine, each
cooler facing a removable mesh side panel, with the PSU in its own airflow
compartment.

The target envelope is about 205–215 W × 300–350 H × 420–460 D mm. It is
unmeasured. Two open-air cards back to back, with fan clearance on both sides
and room to bend the power cables, is tight at that width. Measure the cards
and widen the case rather than starve the coolers. At ~940 W and a 15 °C
air temperature rise, the bulk airflow needed is about 110 CFM. Fan ratings
must exceed that once mesh and filters restrict the flow.

Order of work: bench electronics, measure the real parts, CAD, prototype the
sleds, thermal and noise tests, then the permanent panels. Donor cases (ASUS
Prime AP201, Cooler Master QUBE 500) and custom sheet metal stay options until
the CAD exists.

## Storage

This plugs into [storage layout](storage-layout.md); the logical paths don't
change.

- Two HDDs, each with its own filesystem, pooled with mergerfs. **The pool is
  `/mnt/library`.** Losing a disk loses only that disk's files.
- Protect selectively, not by mirroring everything. Configs, compose files,
  application-consistent database dumps, personal media, saves, original
  research and unique checkpoints get versioned local backups plus encrypted
  offsite backups (e.g. Restic to B2). Replaceable films, public datasets and
  downloaded weights stay single-copy, with manifests for re-acquiring them.
  RAID is availability, not backup.
- SSD: OS, application databases, Jellyfin metadata. A fast local NVMe for
  model weights belongs on the GPU host: SSD-streaming inference reads the
  model with direct I/O from a local filesystem (see
  [WiCi research](wici-research.md)), so not over SMB or NFS from the Library.
- On the NUC, the only M.2 slot is wanted twice: by a SATA adapter for the
  HDDs (ASM1166-class) and by a model NVMe. Pick one, or move the model tier
  to the later compute host. 3.5" drives need their own 12 V and 5 V supply.
- New drives: SMART extended test, then a full-capacity write/read pass while
  still empty.

## Inference serving

The GPUs serve through endpoints, the same way the Pixel 6 does.

- They join Cerebrate's model registry and capacity rule as another
  execution node. They don't get a separate scheduler.
  [services/inference](../services/inference/README.md) is where the service
  definition lands.
- First target: an OpenAI-compatible endpoint on the GPU host, reachable over
  Tailscale and the LAN only, that the agents on Overmind can call.
- Experimental endpoints (llama.cpp RPC, CUDA-over-TCP shims) are
  unauthenticated by design. Keep them on localhost or a trusted segment,
  never on the Funnel or the Internet.
- Consumer GPUs have no MIG or hard VRAM isolation. Admission control is the
  application's job.

The research direction (SSD-streamed MoE inference, remote GPU calls,
scheduling) is in [WiCi research](wici-research.md).

## Later compute host

Not purchased. Candidates, in order of interest:

- **ASRock Rack ROMED4ID-2T** (deep Mini-ITX, SP3 EPYC 7002/7003, four DDR4
  ECC RDIMM slots, one Gen4 x16 slot, four Gen4 x8 SlimSAS, dual 10GbE, IPMI).
  Four native x8 GPU links are plausible but not tested.
  [Product page](https://www.asrockrack.com/general/productdetail.asp?Model=ROMED4ID-2T).
- ASRock Rack AM5D4ID2 / AM5D4ID-2T/BCM (Ryzen or EPYC 4000, ECC, IPMI).
- ASUS ROG Strix X870-I (USB4, Gen5 x16, only two DIMMs).
- Threadripper workstation as the fallback.

Target build: 24–32-core EPYC 7003, 128 GB ECC to start, a dedicated model
NVMe. It runs on demand while the NUC stays on. Reserve 3U in the rack, 4U if
cooling needs it.

## Deferred

- **VRAM rework to 22 GB per card.** Deferred until a measured workload needs
  more than 11 GB on one card. RAM and NVMe on the compute host help more
  workloads for similar money.
- **A second OGM-2 module (four GPUs).** Only once one module is proven and
  the circuit budget is measured.
- **Automated hardware procurement.** Parked; kept private.

## Milestones

| # | Milestone | Done when |
| --- | --- | --- |
| 0 | Inventory | Dock and PSU in hand; GPUs, PSU cables and rack measured |
| 1 | One GPU | Bench-mounted safely; `lspci` shows the negotiated link; CUDA runs; sustained load stable with power and temperatures logged |
| 2 | Migration | Services run on the NUC; the Pi copy is retired or reduced; rollback tested |
| 3 | Inference endpoint | Authenticated, Tailscale-only endpoint registered with Cerebrate and used by an agent |
| 4 | Storage | HDDs tested, mergerfs pool as `/mnt/library`, backups running, one restore drill done |
| 5 | SSD-streamed MoE | Same model and settings on stock llama.cpp and InferSSD; time to first token, prefill and decode recorded |
| 6 | Two GPUs | Both enumerate behind the switch; concurrent jobs stable; bandwidth and P2P measured |
| 7 | Enclosure | CAD, sleds, airflow, cable clearance; thermal, load and noise tests pass |
| 8 | Compute host | Native cabled links validated; NUC keeps the services |

For every test, record software versions, model hashes and settings.

## Open questions

1. Which PSU model and cable set arrived, and which TH3P4G3 revision do we get?
2. Exact GPU widths, heights and power plugs.
3. Thunderbolt lane width on the NUC8i3BEH, and its firmware's handling of eGPU BARs.
4. The PEX8749 baseplate power pinout and lane mapping; does it work with an x4 upstream link?
5. Inner rack dimensions, HDD power and the SATA adapter.
6. Does InferSSD build and run correctly for Turing (compute capability 7.5)?
7. Which circuit does the rack share, and what does it already carry?
