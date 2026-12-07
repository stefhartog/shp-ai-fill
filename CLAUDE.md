# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

SHP AI Fill: a local web app (stdlib HTTP server + single HTML page) that does **Crop & Expand** (outpainting) and
**Patch Fill** (inpainting) for portraits by driving the user's own external ComfyUI over HTTP/WebSocket. It can
get/send documents from/to PhotoCraft. It was split out of `shp-portrait-tools` (see `PROVENANCE.md`); names such as
`shp-photocraft-crop`, `SHPC_*`, `SHP_PC_*` and the `crop` data folder are kept on purpose for compatibility with
existing installs — do not rename them.

## Commands

Python 3.13, managed with uv. Dependencies: numpy, pillow, opencv only (no web framework, no pytest).

```sh
uv sync --locked
uv run --no-sync shp-photocraft-crop --dir "$HOME/Pictures" --comfy http://127.0.0.1:8188   # serves http://127.0.0.1:8768
uv run --no-sync python tests/run.py                                                        # full test suite
```

Always run tests through `tests/run.py`: it sets `SHPC_DATA`, `SHP_PC_*` and `SHPC_COMFY` to a temp dir / dead
ports **before** the modules are imported (paths like `server.DATA` are computed at import time), runs
`test_expand.py` as a plain-assert script, then unittest-discovers `tests/test_*.py`. To run a subset, use the same
env isolation, e.g. temporarily narrow the `pattern=` in `run.py`, or run `python tests/test_expand.py` alone. Tests
use a stub ComfyUI (`StubComfy`/`stub_server` in `test_expand.py`, imported by other tests) and
`tests/fake_photocraft.py`; no GPU, ComfyUI or models are needed.

## Architecture

- `src/shp_ai_fill/server.py` — `ThreadingHTTPServer` on 127.0.0.1. POST JSON routes in the `ROUTES` dict; every
  route runs under a global `LOCK` except `NO_LOCK` (`/api/job`, `/api/cancel`, which must answer while a run is in
  progress). Single-user in-memory `STATE` (loaded image, PhotoCraft doc, current `Job`, worker thread). Generation runs
  in a background thread; the page polls `/api/job`. Two modes (crop vs patch) keep separate settings/presets files
  (`mode_settings`, `mode_presets_path`) under `$SHPC_DATA` (default `~/.local/share/shp-photocraft-tools/crop`, or
  `%LOCALAPPDATA%\…` on Windows — see `shared/platform_paths.py`).
- `src/shp_ai_fill/expand.py` — all non-HTTP logic: frame geometry (`frame_margins`, signed margins: positive =
  generate, negative = crop), `SETTINGS`/`DEFAULTS` with ranges and `fill_settings` persistence, ComfyUI API-format
  graph builders per method (`build_graph` FLUX.2 dev, `build_fill_graph` FLUX.1 Fill, `build_klein_graph` FLUX.2 Klein
  with Python-side seam blend/colour match, `build_patch_graph`), the `Comfy` client with a minimal stdlib WebSocket
  (`_WS`, falls back to polling `/history`), `status()` which checks `/object_info` for required nodes/model files, and
  the `expand_variations` / `patch_variations` loops (seed, seed+1, …). Model filenames come from `SHPC_*` env vars.
- `src/shp_ai_fill/photocraft_bridge.py` — subclass of `shared/photocraft/bridge.py` that sends a result back as a
  canvas resize + one layer in a single undo step.
- `src/shp_ai_fill/shared/` — **copies** of helpers from shp-portrait-tools (lifecycle/browser-tab tracking,
  watch folder, local output, Windows process/fs helpers, PhotoCraft client incl. Flatpak discovery). Fixes upstream are
  not synced automatically.
- `src/shp_ai_fill/ui/index.html` — the whole front end, no build step; shared CSS/JS from `shared/ui/` is served by
  the server.
- `comfyui/custom_nodes/seam-color-correct/` — a ComfyUI custom node (`SeamColorCorrect`) the user installs into
  their ComfyUI; it is shipped in the sdist (`tests/test_comfy_node_distribution.py` checks that).

The FLUX.2 dev graph mirrors the user's ComfyUI workflow `flux2_expand_simple.json`; required ComfyUI nodes and models
per method are listed in `MODELS.md`. `docs/source/` holds historical design notes from the original `shpcrop`
project (file paths there are outdated, but the frame model and generation pipeline descriptions still apply).
