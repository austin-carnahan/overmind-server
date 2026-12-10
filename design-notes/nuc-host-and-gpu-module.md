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
GPUs bridged with NVLink and one standard ATX PSU. Its connection design lets
several kinds of host attach without rebuilding the module.

### What the parts do

- **TH3P4G3 (EXP GDC):** a Thunderbolt-to-PCIe bridge (Intel JHL7440). It
  turns the host's Thunderbolt 3 or USB4 port back into a PCIe slot that is
  physically x16 but electrically Gen3 x4. Its 24-pin ATX input powers the
  board and the slot's 75 W, and switches the PSU on when the host connects.
  The GPU's own 8-pin plugs go straight to the PSU.
- **PEX8749 kit:** a Broadcom (PLX) Gen3 PCIe switch on an x16 card, with four
  SlimSAS 8i ports, two baseplates and four cables. It fans one link from the
  host out to two GPUs. Each baseplate takes two cables for x16. The seller
  says it works with an x4 link from the host (the dock); not verified.
- **Baseplate:** a standalone, separately powered x16 slot fed by cables.
  Its power socket's pinout is unverified.

### Connector types

| Connector | Standard | Lanes per cable | Found on | Role here |
| --- | --- | --- | --- | --- |
| SlimSAS | SFF-8654 (4i, 8i) | 4 or 8 | The PEX8749 kit; ROMED4ID-2T and other Gen3/Gen4 server boards | The module's internal standard |
| MCIO | SFF-TA-1016 (4i, 8i) | 4 or 8 | Newer EPYC (9004-series) and some AM5 server boards | Adapter cables to SlimSAS for now; matters once cards are Gen5 |
| OCuLink | SFF-8611 | Usually 4 | Mini PCs, handhelds, some eGPU docks | Optional alternative to Thunderbolt |
| Thunderbolt 3 / USB4 | — | x4 tunnel | The NUC, laptops, AM5 boards with USB4 | Through the TH3P4G3 |
| Ribbon riser | — | 16 | Inside a host case | Not a module interface |

SlimSAS and MCIO standardize the connector, not the PCIe signal layout.
Vendors wire the reference clock and reset lines differently, so one kit's
cables and baseplates aren't guaranteed to work with another host's ports.
Test each pairing before relying on it.

### Connection modes

```
A. Thunderbolt, one GPU (Phase 1)
   NUC ─TB3─► TH3P4G3 ─► GPU

B. Thunderbolt + switch (Phase 2)
   NUC ─TB3─► TH3P4G3 ─x4─► PEX8749 ═2×SlimSAS═► baseplate A ─► GPU A
                                    ╚2×SlimSAS═► baseplate B ─► GPU B
   PSU: 24-pin ─► dock (on/off) · baseplate power ─► A, B · 8-pin ─► each GPU

C. Switch in a host's x16 slot
   Host x16 slot ─adapter card═2×SlimSAS═► PEX8749 ═► baseplates A, B ─► GPUs

D. Native SlimSAS (e.g. ROMED4ID-2T)
   Host SlimSAS 8i ports ═1 or 2 cables═► baseplate ─► GPU   (one host link per GPU)

E. Native MCIO
   Host MCIO ports ═MCIO-to-SlimSAS cables═► baseplate ─► GPU

F. Direct riser (inside a host only)
   Host x16 slot ─ribbon riser─► GPU

   NVLink bridge: GPU A ◄═══► GPU B   (any mode, both cards on one host)
```

Phases:

1. **One GPU:** mode A with one 2080 Ti, bench-mounted. The dock's own case
   only takes 265 mm cards, too short for ours.
2. **Two GPUs:** mode B. Buy the switch only after Phase 1 passes. One GPU
   working does not prove two will. Firmware resource allocation (MMIO/BAR),
   Thunderbolt authorization and switch enumeration are the unknowns.
3. **Native:** modes C, D or E with the later compute host.

Things to check before Phase 1: how many PCIe lanes the NUC8i3BEH actually
wires to its Thunderbolt controller; the dock's required power inputs; how
the PSU switches on together with the dock (PS_ON). Never use SATA-to-PCIe
adapters or splitters, and never assume an unfamiliar baseplate socket uses
standard PCIe pinout.

### Bandwidth: what Gen3 costs

Each 2080 Ti is a Gen3 x16 card, so Gen3 itself isn't what holds it back. A
Gen4 or Gen5 host gives these cards nothing extra. Lane count and sharing are
what matter.

| Mode | Host ↔ GPU, per direction (theory) | Expected in practice | Shared by both GPUs? | Share of the card's maximum |
| --- | --- | --- | --- | --- |
| A Thunderbolt | Gen3 x4: 3.9 GB/s | ~2.5–3 GB/s (tunnel overhead) | — | ~20% |
| B Thunderbolt + switch | Gen3 x4: 3.9 GB/s | ~2.5–3 GB/s in total | Yes | 10–20% each |
| C Switch in an x16 slot | Gen3 x16: 15.8 GB/s | ~12–13 GB/s | Yes | 50–100% |
| D/E Native, one cable per GPU | Gen3 x8: 7.9 GB/s | ~6.5 GB/s | No | ~50% |
| D/E Native, two cables per GPU | Gen3 x16: 15.8 GB/s | ~12–13 GB/s | No | 100% |
| OCuLink x4 | Gen3 x4 (card's limit): 3.9 GB/s | ~3.5 GB/s | — | ~25% |
| NVLink, GPU ↔ GPU | — | ~48 GB/s each way (measured by Puget Systems) | Pair only | — |

The "in practice" figures are expectations to measure, not results.

Where the link matters:

| Workload | Sensitive to the host link? | Why |
| --- | --- | --- |
| Inference, model fits on one card | Barely | The link is used when loading: 11 GB takes ~4 s over Thunderbolt, ~1 s at x16, and the disk is usually slower than either |
| Model split across both cards by layers | A little | Only small activations cross per token |
| Model split across both cards by tensor parallelism | Very, between the GPUs | NVLink carries it. Without NVLink in modes A and B it goes through host memory over the shared Thunderbolt link |
| SSD-streamed MoE (InferSSD) | Very, host to GPU | Experts stream every token. Mode A caps near 3 GB/s, about what a Gen3 NVMe delivers; C, D and F give roughly four times that |
| Training, data parallel | Moderately | Gradient sync each step (NVLink if bridged); data loading is modest |
| Games and rendering | Moderately | eGPU losses of 10–30% are commonly reported; not a goal here |

With future Gen4 or Gen5 cards, the Gen3 switch and Thunderbolt become real
limits. The native paths keep up: SlimSAS to Gen4, MCIO to Gen5.

### Connection strategy: one fixed core, several ways in

The module supports several connection types from one configuration and
chooses them by the problem each solves, rather than supporting everything.

- **Fixed core:** two baseplates, each fed by two SlimSAS 8i inputs (x16), at
  the 4-slot pitch the NVLink bridge needs, plus the PSU and fans. Every GPU
  sees the same input whatever the host.
- **Direct path:** each baseplate's cables run to the host, one host link per
  GPU at full bandwidth. Covers SlimSAS hosts (cables straight in), MCIO
  hosts (MCIO-to-SlimSAS cables) and any host with a spare x16 slot (a
  host-side x16-to-2×SlimSAS 8i adapter card, which replaces ribbon risers).
- **Shared path:** the baseplate cables go to the PEX8749 instead, and the
  switch takes a single link from the host. Its seat is the TH3P4G3
  (Thunderbolt/USB4), an OCuLink-to-x16 slot board (OCuLink hosts), or two
  cables from a host's x16 adapter card (mode C). The switch tray stays
  installed.
- **Changing path:** move four short internal cables between the switch and
  the rear pass-through, with the power off. Sleds, cards and PSU don't
  change.
- **Split:** GPU A on the switch (the NUC over Thunderbolt) and GPU B direct to
  another host also works. NVLink needs both cards on one host, so splitting
  gives up the bridge.
- **Rear panel:** labelled, strain-relieved pass-throughs for SlimSAS cables
  (GPU A ×2, GPU B ×2, switch uplink ×2), the dock's Thunderbolt port, and an
  optional OCuLink port. Prefer one continuous cable from host to baseplate
  over panel couplers. Each extra connector pair costs signal margin:
  tolerable at Gen3, risky at Gen4, out at Gen5. Keep cables short (well
  under 1 m, shorter at Gen4).

| Connection | Problem it solves | When |
| --- | --- | --- |
| Thunderbolt 3 / USB4 | The NUC now; laptops; machines with no slots | Phases 1–2 |
| SlimSAS direct | Full, independent links to the later EPYC host | Long-term primary |
| x16 slot + adapter card | Any desktop host; replaces risers | When a slot host exists |
| MCIO | Newer servers; Gen5 cards later | Adapter cables only until Gen5 cards |
| OCuLink | Mini PCs with OCuLink: more bandwidth than Thunderbolt, no tunnel | Optional switch seat |
| Ribbon riser | Only inside a host case | Not a module interface |

### NVLink

The two 2080 Tis get an NVLink bridge.

- **What it gives:** 2080 Tis support 2-way NVLink. A bridged pair talks
  directly at about 48 GB/s each way (Puget Systems' measurement), several
  times x16 PCIe, and it enables peer-to-peer access between the cards.
- **Where it helps:** most when one model is sharded across both cards
  (tensor-parallel inference, e.g. vLLM with tensor parallel size 2, for
  models up to ~20 GB). Little for data-parallel training (Puget measured
  3–6%). Nothing for independent jobs on each card.
- **In this module** it matters most in modes A and B, where it keeps
  GPU-to-GPU traffic off the shared Thunderbolt link. NVLink works whatever
  the PCIe path, as long as both cards are on the same host. That's
  expected over Thunderbolt but untested.
- **Bridge:** GeForce RTX NVLink bridges are rigid and come in 3-slot and
  4-slot widths. They're no longer current products, so buy used. The Quadro
  RTX HB 2-slot bridge is reported to work with 2080 Tis but isn't officially
  supported.
- **Spacing:** the Strix is about 2.7 slots thick, so a 3-slot bridge would
  leave ~6 mm for the second card's fans. **Use a 4-slot bridge:** 81.28 mm
  card-to-card pitch, leaving an air gap of ~26 mm.
- **Alignment:** both cards face the same way at exactly that pitch, with
  their NVLink edges level. The Strix is a custom board and the Zotac AMP may
  differ. Before buying a bridge, check on both cards where the NVLink
  connector sits (distance from the bracket, height above the slot edge) and
  whether a cap or shroud covers it.
- **Verify:** `nvidia-smi nvlink -s`, `nvidia-smi topo -m`, CUDA's
  `p2pBandwidthLatencyTest`, NCCL `all_reduce_perf`.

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
NVLink fixes the layout. The two cards stand side by side, facing the same
way at the 4-slot pitch, with the bridge across their top edges. Their
baseplates mount to one rigid rail with holes at the standard 20.32 mm slot
pitch, so other cards (thicker, blower-style, not bridged) can sit at
whatever spacing they need. Far-end card supports stay adjustable per card.
The PSU sits in its own airflow compartment below or behind the cards.

The target envelope is about 205–215 W × 300–350 H × 420–460 D mm, and it is
unmeasured. Side by side at that pitch, the pair is roughly 140 mm across.
Card height plus baseplate plus room to bend the power cables takes very
roughly 200 mm of height. One card breathes from the side mesh, the other
through the ~26 mm gap. Workstations run 2080 Ti pairs this way, but it needs
forced airflow through the gap: verify under simultaneous load. Measure the
cards and widen the case rather than starve the coolers. At ~940 W and a
15 °C air temperature rise, the bulk airflow needed is about 110 CFM. Fan
ratings must exceed that once mesh and filters restrict the flow.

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
| 6 | Two GPUs | Both enumerate behind the switch; NVLink active; concurrent jobs stable; link and NVLink bandwidth measured |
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
8. Do the Strix's and the Zotac's NVLink connectors line up for one rigid 4-slot bridge?
9. Do the kit's baseplates and cables work when plugged straight into a host's SlimSAS ports (modes D, E)?
