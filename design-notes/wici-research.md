# WiCi: research reference for shared GPU compute

**Status:** PROPOSED — see [status legend](README.md#status-legend); research
notes only, nothing built or benchmarked here.

WiCi ("wireless computing infrastructure") sells a GPU appliance that laptops
use over Wi-Fi as if the GPU were local. It also streams huge MoE models from
SSD. Neither is something to buy. It matters to Overmind because it splits
into separate ideas, and some of the code is public. This note records what
is known, where each claim comes from, and what to try on our own hardware
(see [NUC host and GPU module](nuc-host-and-gpu-module.md)).

## Sources and how much to trust them

| Source | What it is | Checked |
| --- | --- | --- |
| [NetworkChuck video](https://www.youtube.com/watch?v=cFdoXn6yvE4) | **Sponsored** demo of an early engineering unit | Transcript read 2026-12-10 |
| [WiCi One](https://wici.ai/wici-one), [technology](https://wici.ai/technology), [developers](https://wici.ai/developers) | Vendor product pages | Not rechecked here; a separate review on 2026-12-10 reported "from $3,499" and shipping in about eight weeks |
| [WiCi research index](https://wici.ai/research) | The company's paper list | Not rechecked here |
| [github.com/wici-ai](https://github.com/wici-ai) | Public code | Checked 2026-12-10 (below) |
| [InferSSD](https://github.com/wici-ai/inferssd) docs and benchmarks | Developer documentation | Checked 2026-12-10 |

Vendor and author numbers are claims, not independent benchmarks.

## What the demo shows

The demo unit is an RTX 5090 (32 GB) with a mini PC running OpenWrt for
networking, plus a 4 TB SSD. The laptop installs a virtual GPU driver.
Applications such as Cyberpunk, Blender and Figma run on the laptop and treat
the remote 5090 as local.

How it gets around Wi-Fi's ~1.5 ms round trips (PCIe takes under a
microsecond):

1. Instructions are batched, compressed and sent without waiting for replies.
2. Only changed data is sent.
3. Answers the laptop will predictably ask for are sent before it asks.
4. Rendered frames come back as compressed video.

The demo reports about 92 FPS in Cyberpunk using ~400 Mb/s of Wi-Fi, against
an estimated 8 Gb/s without these techniques. Frames do return as video, so
it's closer to streaming than "not remote desktop" suggests. The difference
is that the application and its state stay on the laptop.

LLM demo: DeepSeek-V4.1-Flash (763B parameters; a 508 GB Q8_0 checkpoint, 384
experts per layer, 6 active per token, about 15 GB of weights read per token).
It ran from the SSD at roughly 3–15 tokens/s depending on cache state, and
about 8 tokens/s typically. Switching between chat and image models got
faster because inactive models are parked rather than unloaded. Model
revision, quantization and test conditions weren't stated.

## The four ideas, separately

1. **Remote GPU calls.** A client-side driver or API shim forwards GPU work to
   a server, cutting round trips by batching, caching and prediction. This is
   different from streaming a desktop and from calling an inference API. The
   driver and protocol are **not** public.
2. **Memory tiers for MoE models.** Hot experts in VRAM, warm in RAM, the whole
   checkpoint on NVMe, with reads overlapping compute. This works because MoE
   reads only a few experts per token. It does not make an SSD into VRAM, and
   it does nothing for dense models or training memory. **Public:** InferSSD.
3. **Scheduling and model residency.** Several clients share one GPU; idle
   models and contexts are parked in RAM or on SSD so switching is fast.
   Consumer GPUs give no hard isolation between users.
4. **Disaggregation.** The GPU is a shared resource on the network for
   laptops, phones, Pis and agents. Overmind already does this in miniature
   with Cerebrate's endpoints.

For Overmind: ideas 2–4 go into the GPU host's inference service. Idea 1 is
an experiment for remote development (use the GPU from a laptop notebook
without moving the project). The GPU module keeps native PCIe for heavy work.

## Public code (checked 2026-12-10)

| Repo | License | What it is |
| --- | --- | --- |
| [inferssd](https://github.com/wici-ai/inferssd) | Apache-2.0 | SSD-streaming MoE engine built on llama.cpp. Actively developed |
| [sglang](https://github.com/wici-ai/sglang) | Apache-2.0 | Fork of SGLang; changes not reviewed |
| [vkd3d-proton](https://github.com/wici-ai/vkd3d-proton) | LGPL-2.1 | Fork of Proton's Direct3D 12 layer; likely graphics-remoting groundwork, not a working driver |
| spatial-album, spatial-album-backend, thinkless | Mixed | Unrelated to GPU sharing |

The virtual GPU driver, the network protocol and the scheduler aren't public.
Nothing here reproduces WiCi One.

## InferSSD on our hardware

From its docs (README, quickstart, docker, model-compatibility,
machine-profile):

- **Platforms:** Linux with CUDA (or ROCm), macOS Metal, Windows. Uses standard
  GGUF files and serves browser chat plus an OpenAI-compatible API.
- **Turing (2080 Ti, compute capability 7.5): build it ourselves.** The
  Docker image is compiled for 8.6, 8.9, 12.0 and 12.1 only. Other GPUs from
  5.0 up fall back to PTX compiled on first run, which is slow to start and
  untuned. Build from source with `CUDA_ARCHITECTURES="75-real"`. It needs an
  NVIDIA driver for CUDA 12.9 (575.57.08 or later).
- **The model must be on a local disk:** read with direct I/O from ext4, XFS or
  Btrfs, not a network filesystem. Model NVMe goes in the GPU host.
- **Host needs:** Linux with systemd and cgroup v2. The installer uses no sudo.
  CPU code targets AVX2, which the NUC's i3-8109U has.
- **A small host can work.** The developers' RTX 5060 Ti test machine has a
  6-core laptop-class CPU and only 8 GB of RAM. SSD bandwidth (PCIe 4 x4
  there) matters as much as the CPU. The NUC's only M.2 slot is also wanted
  for SATA, which is the real constraint.
- **Models:** many MoE families (DeepSeek, Qwen MoE, GLM, Kimi, MiniMax,
  Gemma 4 and others). Starting point: Qwen3.6-35B-A3B (UD-Q4_K_XL, 22.4 GB:
  twice one card's VRAM, so it already exercises streaming). Next: Qwen3.8
  Flash Next (177B, 3B active; 66–111 GB depending on quantization). The 500 GB-class checkpoints
  (DeepSeek-V4.1-Flash, Muse-Spark-Open) are exploratory only.

Its published benchmark (DeepSeek-V4.1-Flash Q8_0, 4K prompt, 256 output
tokens, decode measured over tokens 129–256), in tokens/s:

| Machine | Prefill: llama.cpp → InferSSD | Decode: llama.cpp → InferSSD |
| --- | --- | --- |
| RTX 5060 Ti 16 GB, 8 GB RAM | 6.95 → 75.1 | 0.242 → 2.55 |
| RTX 5090 32 GB, 32 GB RAM | 8.06 → 164.5 | 0.867 → 7.27 |
| DGX Spark, 128 GB unified | 2.73 → 127.5 | 1.608 → 7.26 |
| M5 Max, 48 GB unified | 5.93 → 28.8 | 0.873 → 2.87 |

None of this was measured on Turing or on PCIe Gen3.

### Experiment plan

1. Pin an InferSSD release or commit. Read its install scripts before running
   them. Build for compute capability 7.5.
2. Run `inferssd profile` on the host to record CPU, GPU transfer rates and
   SSD reads.
3. Run a 35B-A3B model with the same GGUF, prompt, context and settings on
   stock llama.cpp and on InferSSD. Record time to first token, prefill,
   decode, SSD bytes per token, cache hit rate, RAM/VRAM use, power, and
   whether the outputs match.
4. Move to Qwen3.8 Flash Next only if step 3 behaves. Test one GPU before
   splitting across two.

## Papers (listed, not reviewed here)

From the WiCi research index; read before citing.

- *WiCi: Wireless GPU Computing Infrastructure* — Shen, Li, Xu, Meng.
  [arXiv:2608.24204](https://arxiv.org/abs/2608.24204). Reports up to 90%
  lower time to first token and up to ~80% of native GPU performance in the
  applications evaluated.
- *SSD-LLaMA: SSD-Native Inference for Trillion-Parameter MoE at 1+ Token/s on
  a Consumer PC* — Liang et al. [arXiv:2609.18110](https://arxiv.org/abs/2609.18110).
  Expert-granular SSD reads, cache locality, CPU/GPU scheduling.
- *Demo: WiCi: Wireless Computing Infrastructure* — HotMobile 2026
  ([PDF](https://zilimeng.com/papers/wici-hotmobile26.pdf)).
- Home-network latency work by the same group: *Law* (NSDI 2026), *Mortise*
  (NSDI 2026), *Confucius* (INFOCOM 2026).

## Related open-source tools

- [llama.cpp RPC](https://github.com/ggml-org/llama.cpp/tree/master/tools/rpc):
  splits inference across machines. Not general GPU remoting, and
  unauthenticated.
- [KTransformers](https://github.com/kvcache-ai/ktransformers): CPU/GPU hybrid
  MoE inference.
- [rGPU](https://rgpu.dev/), [Cricket](https://github.com/RWTH-ACS/cricket),
  [Chidori](https://github.com/fpolica91/chidori): remote CUDA and PyTorch
  shims, research-grade.
- [vLLM sleep mode](https://docs.vllm.ai/en/latest/features/sleep_mode/),
  [Ollama](https://docs.ollama.com/faq): model parking and residency.
- [Sunshine](https://github.com/LizardByte/Sunshine) /
  [Moonlight](https://moonlight-stream.org/): ordinary game and desktop
  streaming, already the plan for high-end emulation.

Experimental remoting endpoints stay on localhost or a trusted LAN segment,
never on the Funnel or the Internet.
