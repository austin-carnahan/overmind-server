# Design Studio checkpoint store

**Status:** PARTIAL. Spikes D and E of the
[Mac GIMP worker milestone](../../design-notes/agentic-design-studio-mac-worker-milestone-v0.1.md)
were verified on 2026-10-23. Buckminster runs its own checkpoints (it
committed `0002`). Restoring a checkpoint onto a worker that has lost its
files is **not built yet**; see the environment report's Spike E caveats.

**Agent access.** Buckminster runs this tool from its shell on Overmind.
The shell was an exec allowlist naming only this program until 2026-10-23,
and is now full, with no sudo. Committing only through this tool is now a
rule in Buckminster's `AGENTS.md`, not something the system enforces; the
`openclaw` user owns the store. The tool still validates every input that
decides where it reads or writes, as if an agent chose it: the store path is
fixed, project and staging ids are format-checked, and worker paths must be
under `/Users/dev/DesignStudio/workspaces/`. Treat any new argument the same
way.

Overmind is the authority for design projects. A worker (currently the
`macbook-m1` OpenClaw node running GIMP) edits a working copy. Only a
checkpoint that Overmind has fetched, verified, and committed counts as
saved. See the [environment report](../../design-notes/agentic-design-studio-environment.md)
for the node, policy, and agent setup this depends on.

## Layout

`DESIGN_STORE=/mnt/substrate/design-studio` (on the SSD; `austin:openclaw`,
mode `2775`, so new files belong to group `openclaw`).

```text
projects/<project-id>/
  project.json            metadata, sources, checkpoint list, HEAD (atomic replace)
  sources/<sha256>.<ext>  immutable source files (0444)
  checkpoints/<NNNN-xxxxxx>/   immutable (dir 0555, files 0444)
    document.xcf  preview.png  worker-validation.json  checkpoint.json  verify.json
  staging/<UTC-time>-<rand>/   incomplete or failed; FAILED marker says why
  history/events.jsonl    append-only event log
  .lock                   one writer per project (flock)
```

There is no backup destination yet, so committed checkpoints exist only on the
SSD.

## Tools

- [`worker-reopen-check`](worker-reopen-check) runs **on the Mac**. It opens
  an XCF in a fresh headless `gimp-console` with a throwaway profile (no
  bridge) and prints JSON with the canvas size, the layer list, the GIMP
  version, and the XCF's `sha256`. That JSON becomes the package's
  `worker-validation.json`.
- [`make-gimp-launcher`](make-gimp-launcher) runs **on the Mac**. It builds
  `GIMP Agent Bridge.app`, which opens GIMP through LaunchServices with the
  bridge on. Use it instead of `gimp_launch`, which ties GIMP's lifetime to
  the node host.
- [`demo-record`](demo-record) runs **on the Mac**. It records the GIMP
  window as a demo video (`start`/`stop`) and cuts it down (`tighten`):
  - **Window capture.** It uses `screencapture -v -l<window id>`, not a
    screen region, so it records GIMP even when other windows cover it.
    Region capture recorded the VS Code window in front instead.
  - **Safe during agent runs.** It is passive and needs only Screen
    Recording permission (no Accessibility), so it is safe to run while an
    agent drives GIMP.
  - **Trimming.** `tighten` finds idle stretches with `freezedetect`, keeps
    a short hold (`--hold`, 2.5 s) of each, and can zoom in on the canvas
    (`--crop x,y,w,h` as fractions).
  - **Constant frame rate first.** Window capture only emits frames when the
    window changes, so `tighten` converts to 30 fps before cutting; without
    that, the holds come out empty.
  - **`sheet`** builds a contact sheet, so an agent can review the cut.
  - **Example.** Verified 2026-10-26: 3 minutes of a capstone run became
    15 s. Output goes to `~/DesignStudio/demos/<name>/`.
- [`install-gimp-plugins`](install-gimp-plugins) runs **on the Mac** (no
  sudo). It installs [`gimp-plugins/`](gimp-plugins/) into the GIMP profile;
  restart GIMP after a first install or a new procedure or argument. Today
  that is `overmind-import-artifact`, which provides three procedures:
  - `overmind-publish`: uploads the visible composite of a region, and the
    selection as a mask, for Cerebrate, keeping the snapshot's provenance in
    the document. It needs the host's upload token in
    `plug-ins/overmind-import-artifact/overmind-import-artifact.json` (0600).
  - `overmind-import-artifact`: adds an image from the artifact service by
    URL, optionally into an object's layer group. It checks the photo's
    context, or with `snapshot=`, that the document is unchanged since the
    snapshot.
  - `overmind-make-object-group`: groups an object's layer and anchors it.
    New groups are pass-through, so a Multiply member (a contact shadow)
    darkens the room under it.
  - `overmind-set-floor-horizon` and `overmind-place-on-floor`: record the
    floor's horizon in the document, then put an object group down elsewhere
    on the floor:
    - **scale:** the destination's distance below the horizon over the
      floor anchor's, times an optional manual factor;
    - **position:** the floor anchor lands exactly on the destination;
    - **restacked by depth:** in front of objects that are clearly farther
      away, behind clearly nearer ones.

    Every placement starts from a hidden pristine copy, so repeated
    placements never resample. One undo step.
  - `overmind-seamless-blend`: a Poisson blend (GEGL seamless-clone) of a
    patch layer or group into its surroundings, limited to the patch's
    bounding box plus a margin. It's the GIMP-only **fallback**: about 100 s
    for a bed-sized region, where Cerebrate's `seamless_blend` takes about 2 s.
  - `overmind-op-status`: whether an operation started with an `op-id`
    finished, and its result.

  The installer also runs
  [`patch-gimp-agent-bridge`](patch-gimp-agent-bridge) (below).
- **Buckminster's skills** live in [`agents/buckminster/skills/`](../../agents/buckminster/skills/):
  `gimp` and `interior-scene-editing` (what to edit and why), `gimp-worker`,
  `cerebrate-gimp` (the Cerebrate ⇄ GIMP tool contracts: exact calls,
  returns, refusals), `sweethome3d`, `design-python` and `reference-research`.
  [`agents/install-agent-skills buckminster`](../../agents/install-agent-skills)
  symlinks them into its workspace `skills/`, so a `git pull` of
  `/opt/overmind` updates them. See [agents/README.md](../../agents/README.md).
- [`design-checkpoint`](design-checkpoint) runs **on Overmind as `openclaw`**
  and uses only the Python standard library. It pulls files with
  `openclaw nodes invoke ... file.fetch`, so the worker never needs SSH access
  to Overmind.

## Switching the Mac's design tools off and on

The GIMP and Sweet Home 3D tools are specialized, so they stay off while
nobody is using them (since 2026-11-10). Both entries remain in the Mac
node's `~/.openclaw/openclaw.json` with `enabled: false`:

```sh
openclaw config set nodeHost.mcp.servers.gimp.enabled true          # or false
openclaw config set nodeHost.mcp.servers.sweethome3d.enabled true   # or false
openclaw node restart
```

While enabled, the GIMP server is a `uvx` process that holds `~/.cache/uv/.lock`,
which blocks `uv cache` maintenance. The Sweet Home 3D entry retries
`127.0.0.1:9878` all day when the app isn't open. The node's other commands
(files, Ollama) are unaffected either way.

## Agent capabilities: code on Overmind, named operations in GIMP

Agents call named GIMP operations with parameters; they never send code to
GIMP. Computation is different: Buckminster writes and runs its own Python
on Overmind and passes the results to those operations (for example, the
corners for `gimp-item-transform-perspective`).

- **Python on Overmind (since 2026-10-27):** `/mnt/substrate/design-studio/python`,
  a uv project on the SSD work surface, group `openclaw` and group-writable:
  - a uv-managed CPython 3.12 with numpy, scipy, OpenCV (headless), Pillow,
    scikit-image and shapely (definition and lock in
    [`buckminster/python/`](buckminster/python/));
  - its `bin/uv` wrapper keeps the cache and interpreter there.
  - **Owned by `openclaw`.** Buckminster adds packages itself (`bin/uv add`);
    its `AGENTS.md` names this directory as the one exception to "no writes
    under `/mnt/substrate/design-studio/`". To carry its additions into the
    repository, copy `pyproject.toml` and `uv.lock` back here. Operator
    changes go through `sudo -u openclaw .../bin/uv`.
  - Buckminster keeps its scripts in its workspace (validated 2026-10-27:
    [E08 rerun](../../experiments/room-v1-capstone/runs/2026-10-27_E08_buckminster_python-validation/notes.md)).
- **Pixels back into GIMP (co-editing):**
  [`buckminster/python/overmind-artifact`](buckminster/python/overmind-artifact)
  (`bin/` in the environment). `get` downloads a signed artifact URL, and `put`
  uploads a PNG or JPEG with Buckminster's own upload token. That token is for
  Cerebrate host `buckminster`; it lives in `.secrets/` in the environment,
  readable by `openclaw` only. The loop:
  1. `overmind-publish` a region of the live document;
  2. `get`;
  3. compute;
  4. `put`;
  5. `overmind-import-artifact` with `snapshot=`.

  Because of `snapshot=`, a result computed before someone edited that region
  is refused, not silently applied. Tested 2026-10-27 on a disposable copy of
  the bedroom:
  - a 1000×700 region round trip took 25 s (publish 16 s);
  - the Canny-edge layer landed registered to the pixel;
  - an import after an edit to the region was refused.

  Revoke the token with `docker exec cerebrate-mcp python -m
  cerebrate_mcp.uploads revoke buckminster`.

  Its skill is [`design-python`](../../agents/buckminster/skills/design-python/SKILL.md),
  linked by `agents/install-agent-skills`. `sudo bash install-buckminster-python`
  hands the environment to `openclaw`, copies the skill beside it as
  `README.md`, and adds the environment exception to `AGENTS.md`.
- **Pixel operations GIMP lacks** become reviewed plug-in procedures in
  [`gimp-plugins/`](gimp-plugins/), like the artifact import and publish.

- **Python plug-ins are still allowed.** GIMP runs fixed, installed code
  (the bridge, our plug-ins) with its bundled Python.
- **Code-running procedures are blocked.** The GIMP Agent MCP's own Python
  tool is off (`GIMP_AGENT_ALLOW_PYTHON=0`). But its `gimp_pdb_call` could
  still reach the PDB procedures that run caller-supplied code:
  - `python-fu-eval` and `python-fu-console`;
  - the Script-Fu eval, console and text console;
  - `extension-script-fu`;
  - `plug-in-script-fu-server`, which opens a network port that runs Scheme.

  [`patch-gimp-agent-bridge`](patch-gimp-agent-bridge) makes the bridge
  refuse them. It's idempotent, and it fails loudly if the bridge's code
  changes shape. Re-run `install-gimp-plugins` after any bridge upgrade, then
  restart GIMP.
- **One bridge at a time.** The same patch makes a second bridge, for
  example from the menu item clicked again, exit if the one in the bridge
  file is alive. Without it, the second bridge took the next port and
  rewrote the file, and when it went away, clients were left pointing at a
  dead port with the live bridge unreachable.
- **Operator access stays.** The bridge's own `exec` is not an agent tool. It
  needs the bridge's local token.

## Sweet Home 3D on the worker (since 2026-10-27)

Sweet Home 3D (floor plans, furniture, 3D views, renders) runs on the Mac next to GIMP. The
[sweethome3d-mcp-server](https://github.com/grimashevich/sweethome3d-mcp-server) plug-in (GPL-2.0)
runs an MCP server inside the app. Its calls edit the open project on the app's interface thread, so
the person sees every change live.

- **Install:** [`install-sweethome3d-worker`](install-sweethome3d-worker) `app`, `plugin` and `node`, on
  the Mac as the GIMP user.
  - Sweet Home 3D 7.6.1 comes from SourceForge, the download linked from sweethome3d.com. The script
    checks its SHA-1 and notarization. Its Developer ID is AI Photo Editor Lab SRL, the company that also
    publishes it on the Mac App Store. Don't use the App Store build: its sandbox can't open the port.
  - The plug-in (v1.2.0, commit `026d602`) is built with `javac` against the installed app's jars. That's
    the same Java 8 target as upstream's Maven build, without running its tests or build plug-ins.
  - On first launch, answer the onboarding screen with "Continue with the SourceForge version".
- **Endpoint:** `127.0.0.1:9878/mcp` (`sh3d-mcp.properties`). 9877 is GIMP's bridge.
  - A bearer token is required. The plug-in keeps it in its plugins folder (mode 600), and the Mac node
    reads a copy from `~/.openclaw/.env` (`SH3D_MCP_TOKEN`).
  - The plug-in also checks Host and Origin on every request.
  - After rotating the token in **Tools → MCP Server…**, run `node` again.
- **Publishing:** `nodeHost.mcp.servers.sweethome3d` on the Mac node (`url`, `streamable-http`).
  - No bridge process, and no Gateway MCP config or Gateway restart.
  - The tools appear as `sweethome3d_*` while the node is connected and the app is open.
  - The node excludes `clear_scene`, `load_home` (it replaces the open scene without asking) and
    `delete_level`.
- **Agents:** the [`sweethome3d`](../../agents/buckminster/skills/sweethome3d/SKILL.md) skill is linked by
  `agents/install-agent-skills`. [`install-buckminster-sweethome3d`](install-buckminster-sweethome3d) on Overmind (sudo):
  - adds `sweethome3d_*` to Buckminster's `alsoAllow` and to every other agent's `deny`.
- **Tested 2026-10-27, directly against the plug-in:**
  - 401 without the token; 46 tools with it.
  - A 300×380 cm room was built with a bed, a bedside table, a door and a window fitted into the walls.
  - A low-quality 800×600 render came back inline in 12 s.
  - `restore_checkpoint` returned the scene to empty.
- **Limits:**
  - **Undo:** agent edits aren't on Sweet Home 3D's Edit → Undo. Checkpoints (in memory, lost on quit) are
    the way back.
  - **Furniture:** catalogue items (about 180) and generated shapes only; no model import.
  - **Sessions:** idle sessions expire after 30 min. The node reconnects, but the call that finds the
    expired session fails once.

## Lost responses and plug-in crashes

**Lost responses.** A call's response can be lost: a dropped connection, or a
plug-in that died.
- `overmind-seamless-blend` and `overmind-import-artifact` take an `op-id`
  and journal their progress in the document (parasite `overmind-ops`).
- `overmind-op-status(image, op-id)` reports `done` with the result,
  `started` (not finished), `failed` with the error, or `unknown`.
- Re-running with the same `op-id` after `done` returns the recorded result
  instead of repeating the work, so a retry can't duplicate layers.

**Plug-in crashes hang GIMP.** If a plug-in dies during a call, GIMP hangs
waiting for it, and only a force-quit recovers. On 2026-10-26 this froze
the interactive GIMP twice:
- the GEGL graph in the blend segfaulted, because GEGL wasn't initialised in
  the plug-in process (fixed: `Gegl.init`);
- reproduced and fixed in a throwaway headless GIMP:
  `GIMP3_DIRECTORY=<tmp> gimp-console -i -n --quit --batch-interpreter=python-fu-eval -b ...`
  (the pattern `worker-reopen-check` uses).

**Test new pixel-processing plug-in code headless first,** never in the
session someone is working in.

**The bridge's `close_image` (`gimp_close_image`) doesn't close an image that
has a window.** It calls `image.delete()`, which GIMP declines while a
display exists, and reports "closed" anyway. libgimp can't list an image's
displays, so close such windows by hand. Not patched.

## Object groups and alignment (open decision)

Agent edits keep each object in a layer group, holding its original pixels
and its repairs (see the
[`interior-scene-editing`](../../agents/buckminster/skills/interior-scene-editing/SKILL.md) skill). Every
layer is still movable on its own. With the Move tool's default "Pick a layer
or guide", dragging on the canvas grabs whatever is under the cursor (a
patch, a cutout), and that member drifts out of alignment with its group.

**Decision (2026-10-26): rely on technique for now; no position locks.**
- **By hand:** select the group in the Layers panel and drag with the Move
  tool set to "Move the active layer" (or hold Shift).
- **Agents:** move groups, never members. Cmd+Z undoes a stray drag. The
  groups' anchors also let a patch be realigned.

**If we pin later.** GIMP's Lock position spreads both ways, as tested
through the PDB:
- a locked member also blocks moving its group;
- a locked group blocks moving itself and all its members.

So members can't be locked while their group stays draggable. The options
are:
1. **Pin every object group.** Unlock, move, re-lock to move it. The plug-in
   would lock the groups it creates and briefly unlock one while placing a
   patch.
2. **Pin only surfaces that never move** ("Room", walls) and leave movable
   objects unlocked.

## Publishing a checkpoint

1. On the worker, put `document.xcf` and `preview.png` in an outbox folder
   under `~/DesignStudio/workspaces/<project>/outbox/<n>/`. That is the only
   tree `file.fetch` may read. Optionally add `worker-validation.json` (the
   output of `worker-reopen-check document.xcf`). It needs a shell on the
   worker, so only the operator can produce it. Agent-run checkpoints omit
   it and rely on Overmind's checks.
2. On Overmind:

   ```bash
   sudo -u openclaw bash -lc 'cd; D=/opt/overmind/services/design-studio/design-checkpoint
   $D stage  <project> --node macbook-m1 --src-dir <outbox> --description "..." --layers "A,B,C"
   $D verify <project> <staging-id>
   $D commit <project> <staging-id>
   $D status <project>'
   ```

   A new project needs `$D init <project> --node macbook-m1 --source <path>`
   first. It fetches the source file and pins it under its hash.

## Restoring a checkpoint to the worker

Normally you resume from the worker's own outbox copy, after `file_fetch`
confirms its sha256 matches the committed manifest. When that copy is gone,
restoring is an **operator step** for now. Agents can't push files to the Mac,
because `openclaw nodes invoke` passes params as a single argv string and
Linux caps one argument at 128 KB.

```bash
design-checkpoint restore-command <project> [<checkpoint>]   # default: HEAD
```

This prints a `run_on_mac` line
(`mkdir -p … && rsync -a --chmod=u+w overmind-01:<checkpoint dir>/ ~/DesignStudio/workspaces/<project>/restore/<id>/`)
and the `expect_sha256` to check afterwards. It reuses the Mac's existing SSH
access to Overmind and adds no service. Buckminster can run it and hand the
line to the user. Verified 2026-10-23 by restoring `0002-3f2f0f`; the hash
matched.

If agent-driven restore becomes worth it, the cheapest step up is a
read-only share in the existing Samba container, which the Mac keeps
mounted.

## What "verified" means

| Check | Catches |
| --- | --- |
| Each file's sha256 on the worker (reported by `file.fetch`) matches the sha256 on Overmind | Transfer corruption |
| Required files present; manifest schema and project match | Incomplete packages |
| Files match the manifest at verify time **and again at commit time** | Changes made after verification |
| Structural XCF parse without GIMP: header, canvas, layer names, kinds, offsets, opacity, and every tile pointer inside the file with the expected tile count | Malformed or truncated XCFs, even when their hashes are honest |
| If present: `worker-validation.json` layer order matches the parse, and its `xcf_sha256` matches the manifest | A reopen check run on a different file |
| `preview.png` fully decodes (chunk CRCs, zlib, exact pixel byte count) at canvas size | Broken previews |
| `parent_checkpoint_id` equals HEAD under the project lock | Two writers both building on the same HEAD |

Commit then renames the staging folder into `checkpoints/` (atomic, because
it stays on one filesystem), makes it read-only, and atomically replaces
`project.json` with the new HEAD. If a crash happens between the rename and
the HEAD write, `status` lists the checkpoint under
`unrecorded_checkpoint_dirs`; nothing assumes the HEAD write happened.

The XCF is not opened by GIMP on Overmind. That was a deliberate choice (no
GIMP on the Pi for now). The worker's fresh-process reopen, bound to the
exact file by hash, covers "does GIMP open it". If server-side GIMP is ever
wanted, run it in a container on the SSD, not as a host package.

Read-only permissions guard against accidents only. The owner can `chmod`
them back.

## Claude Code on the Mac

Claude Code can drive the same GIMP, Cerebrate and Sweet Home 3D tools, through MCP servers registered for the user in
`~/.claude.json` (user scope since 2026-12-07, so they work from any project; before that, local scope for this repo
only), not in this repository:

- `gimp` runs `uvx --from gimp-agent-mcp==0.5.0 gimp-agent-mcp serve` with `GIMP_AGENT_ALLOW_PYTHON=0`,
  the same server and settings as Buckminster's;
- `cerebrate` is `http://127.0.0.1:18002/mcp`, through an SSH tunnel to Overmind's loopback-only endpoint:
  `ssh -N -L 127.0.0.1:18002:127.0.0.1:8002 overmind-01`;
- `sweethome3d` is `http://127.0.0.1:9878/mcp` (since 2026-11-13), the plug-in inside the Sweet Home 3D
  app, so it exists only while the app is open (`open -a "Sweet Home 3D"`). A `headersHelper` reads the
  bearer token from the plug-in's `sh3d-mcp.token` at connect time, so the token isn't copied into
  `~/.claude.json`. `clear_scene`, `load_home` and `delete_level` are denied in the user's `~/.claude/settings.json`
  (and still in this repository's ignored `.claude/settings.local.json`), matching Buckminster's `toolFilter`. Rollback: remove the entry from
  `~/.claude.json` (a `~/.claude.json.bak-sh3d-*` backup was taken) and the three deny rules.

Buckminster's GIMP skills are in [`agents/buckminster/skills/`](../../agents/buckminster/skills/).
Claude Code loads `gimp`, `interior-scene-editing`, `cerebrate-gimp`, `reference-research`,
`design-python` and `sweethome3d` through user-wide symlinks in `~/.claude/skills/` (and `~/.agents/skills/` for
Codex), made by the [substrate](https://github.com/austin-carnahan/substrate) repo's `install` since 2026-12-07,
so they work in any project and there's still one copy. (From 2026-11-13 to 2026-12-07 the links were in this
repo's `.claude/skills/`.) `gimp-worker` isn't linked: it describes Buckminster's remote node. Claude Code
doesn't use Buckminster's artifact-upload token (`design-python`'s `overmind-artifact put`): GIMP runs
on the same Mac, so it loads computed results from local files. The MCP servers above work from any project; the Cerebrate one still needs the SSH tunnel. OpenClaw
agents don't read `~/.claude.json`, so where Claude Code registers them doesn't affect Buckminster. Rollback to
this-repo-only: `~/.claude/backups/claude.json.before-user-mcp-20261207`.
