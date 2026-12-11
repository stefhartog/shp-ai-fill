# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

SHP AI Fill: a local app (stdlib HTTP server + single HTML page, shown in a desktop window or a browser) that does **Crop & Expand** (outpainting) and
**Patch Fill** (inpainting) for portraits by driving the user's own external ComfyUI over HTTP/WebSocket. It can
get/send documents from/to PhotoCraft. It was split out of `shp-portrait-tools` (see `PROVENANCE.md`) and is being made a standalone desktop app
in phases (`TRANSITION-standalone.md`; Phases 1–4 done: rename; PhotoCraft/Standalone connection, watch folder
removed; desktop window + tray; one-command installer. First release: v0.2.0).

Naming and compatibility rules:
- Command `shp-ai-fill` is the desktop launcher (`launcher.py`); `shp-ai-fill-web` is the plain web app (`app.py`),
  and `shp-photocraft-crop`/`shpcrop` are its aliases for one release. Both entry points run `migrate_legacy_data()`
  (unless `AIFILL_DATA` is set; old `shp-photocraft-tools/crop` → `shp-ai-fill`), `app.py` **before** importing
  `server` (whose `DATA` is resolved at import). Never migrate at import time.
- Read settings variables with `platform_paths.env("NAME")` (`AIFILL_NAME`, falling back to `SHPC_NAME`).
- Never rename anything PhotoCraft relies on: the control folder (`photocraft_config_dir()`, still
  `shp-photocraft-tools/<module>`), `detect_config("SHPC", "crop")`, `SHP_PC_*`/`SHPC_PC_*`, the exchange folder.
  Also unchanged on purpose: the `shpcrop` suffix of saved results.

## Commands

Python 3.13, managed with uv. Dependencies: numpy, pillow, opencv, plus pywebview with pystray (Windows) or PySide6/qtpy (Linux) for the desktop
window (no web framework, no pytest).

```sh
uv sync --locked
uv run --no-sync shp-ai-fill                                                        # desktop window + tray
uv run --no-sync shp-ai-fill-web --dir "$HOME/Pictures" --comfy http://127.0.0.1:8188  # browser, http://127.0.0.1:8768
uv run --no-sync python tests/run.py                                                        # full test suite
```

Always run tests through `tests/run.py`: it clears the user's `AIFILL_*`/`SHPC_*` variables and sets `AIFILL_DATA`,
`SHP_PC_*` and `AIFILL_COMFY` to a temp dir / dead ports **before** the modules are imported (paths like `server.DATA` are computed at import time), runs
`test_expand.py` as a plain-assert script, then unittest-discovers `tests/test_*.py`. To run a subset, use the same
env isolation, e.g. temporarily narrow the `pattern=` in `run.py`, or run `python tests/test_expand.py` alone. Tests
use a stub ComfyUI (`StubComfy`/`stub_server` in `test_expand.py`, imported by other tests) and
`tests/fake_photocraft.py`; no GPU, ComfyUI or models are needed. `test_launcher.py` starts a real supervisor and
worker on free ports with `--no-browser`; desktop tests check the host logic without opening a window.

## Architecture

- Desktop (copied from shp-portrait-tools and renamed; keep the identity distinct so both apps run at once:
  AppUserModelID `SHP.AIFill`, ports 18768/18770 vs portrait-tools' 18760/18765):
  `launcher.py` reads/creates `launcher.json` (config dir), starts or reuses `supervisor.py` (shell server on
  `shell_port` + one worker, `python -m shp_ai_fill.server` on `ports.fill`, owner-token control, UI leases,
  native-quit drain) and opens `desktop/` (pywebview `DesktopHost`; `windows_controller.py` WebView2 + pystray,
  `qt_controller.py` on Linux). The page calls `window.top.pywebview.api.pick_image` for Standalone Get, and `get_zoom`/`set_zoom` for Settings & Info >
  interface size (`ZOOM_LEVELS`, saved as `zoom` in `window.json`, re-applied after each page load; ported from
  Portrait Tools 8851398).
  `launcher.service_environment()` passes `comfy`/`comfy_dir` and PhotoCraft settings to the worker; a set
  environment variable always wins. ComfyUI is started outside the worker's Job Object (`popen_outside_job`) so it
  outlives the worker and Restart. With `manage_comfy` (default on) the worker starts ComfyUI on launch
  (`AIFILL_COMFY_AUTOSTART`, `server.autostart_comfy`) and records any ComfyUI it starts (`comfy_process.py`,
  pid + creation time in the data folder); on Quit, not Restart, `ShellServer.stop_comfy` stops only that one.
  `tests/run.py` sets `AIFILL_COMFY_AUTOSTART=0` and a missing `AIFILL_COMFY_DIR` so tests never start a real one.
- Install: `install.ps1` / `install.sh` (release assets; `-SourceDir`/`--source-dir` installs a local checkout via
  `git archive`, i.e. committed or `git write-tree` content only) install a tag into a marker-guarded folder, run
  `uv sync --locked`, then `python -m shp_ai_fill.configure` (`configure.py`: ComfyUI keys into `launcher.json` via
  `launcher.update_config`, seam node copy that never overwrites) and the shortcut / `.desktop` scripts. The Settings &
  Info ComfyUI card calls `/api/setup` (`server.api_setup`, one `/object_info` for all `SETUP_METHODS`).
- `src/shp_ai_fill/server.py` — `ThreadingHTTPServer` on 127.0.0.1. POST JSON routes in the `ROUTES` dict; every
  route runs under a global `LOCK` except `NO_LOCK` (`/api/job`, `/api/cancel`, which must answer while a run is in
  progress). The connection (`photocraft`, `photoshop` (Windows only) or `standalone`, `connection.json` in the data
  folder) gates the editor: in Standalone `bridge()` raises and `/api/pc/status` reports `code: "standalone"`.
  Photoshop (being built, `PLAN-photoshop.md`): the UXP panel in `plugins/photoshop/` (`shp.ai-fill.connector`, fixed
  to `localhost:18768`) pairs and polls `/api/photoshop/*` (`shared/photoshop.py` broker, copied from Portrait Tools);
  `Handler.do_POST`/`do_GET` take those routes before `LOCK` and before owner work accounting. Its `.ccx` (made with UXP
  Developer Tool > Package) lives in `plugins/releases/<manifest version>/`; `test_photoshop` checks it matches the source,
  so after a plugin change raise the manifest version and package again. Single-user in-memory `STATE` (loaded image, PhotoCraft doc, current `Job`, worker thread). Generation runs
  in a background thread; the page polls `/api/job`. Two modes (crop vs patch) keep separate settings/presets files
  (`mode_settings`, `mode_presets_path`) under `$AIFILL_DATA` (default `~/.local/share/shp-ai-fill`, or
  `%LOCALAPPDATA%\shp-ai-fill` on Windows — see `shared/platform_paths.py`).
- `src/shp_ai_fill/expand.py` — all non-HTTP logic: frame geometry (`frame_margins`, signed margins: positive =
  generate, negative = crop), `SETTINGS`/`DEFAULTS` with ranges and `fill_settings` persistence, ComfyUI API-format
  graph builders per method (`build_graph` FLUX.2 dev, `build_fill_graph` FLUX.1 Fill, `build_klein_graph` FLUX.2 Klein
  with Python-side seam blend/colour match, `build_flux3_graph` FLUX.3 Klein with the AusBoss outpaint LoRA on a gray
  canvas, pasted back with the same Klein blend (`flux3_prepare`, `klein3_*` settings), `build_patch_graph` (FLUX.1
  Fill) and `build_patch3_graph` (Patch Fill with FLUX.3 Klein: masked sampling + box prompt, `patch3_*` settings;
  `status(..., mode="patch")` picks the prefix)), the `Comfy` client with a minimal stdlib WebSocket
  (`_WS`, falls back to polling `/history`), `status()` which checks `/object_info` for required nodes/model files, and
  the `expand_variations` / `patch_variations` loops (seed, seed+1, …). Model filenames come from `AIFILL_*` env vars.
- `src/shp_ai_fill/segment.py` — Select: SAM 3.1 through core ComfyUI nodes (`SAM3_Detect`; `prompt_text` adds
  `:50` so each prompt finds every match), `detect()` returns a full-size L mask. Server: `/api/segment` (outside
  `LOCK`, own `SEGMENT_LOCK`; answers a red RGBA PNG for the page), `/api/selection/send` (PhotoCraft
  `send_selection` via `select.loadSelection` from a scratch mask document; Photoshop `selection` job,
  capability `selection-gray8-v1`, which renews the Get marker; local: `<stem>_shpmask_NNN.png`). The page's
  Select tab is a third `X.mode` ('select') with its own `X.selMask`, no presets; Use in Patch Fill copies it
  into `X.mask`.
- `src/shp_ai_fill/photocraft_bridge.py` — subclass of `shared/photocraft/bridge.py` that sends a result back as a
  canvas resize + one layer in a single undo step. The shared bridge (ported from Portrait Tools 6ff52a7) prefers PhotoCraft
  0.24.1+'s ordinary window when its `agent-connection.json` names a live pid (`refresh()` only at status / Get Image,
  never mid-send; challenge auth; exchange `<agent folder>/SHP AI Fill`), else the configured `SHP_PC_*` instance;
  a `Bridge(...)` with explicit arguments stays on the configured route.
- `src/shp_ai_fill/shared/` — **copies** of helpers from shp-portrait-tools (lifecycle/browser-tab tracking,
  local output, Windows process/fs helpers, PhotoCraft client incl. Flatpak discovery). Fixes upstream are
  not synced automatically.
- `src/shp_ai_fill/ui/index.html` — the whole front end, no build step; shared CSS/JS from `shared/ui/` is served by
  the server. Tabs as in Portrait Tools' Skin Tools page: Crop & Expand / Patch Fill / Select (`selectView` → `setCropMode`,
  locked while work runs) and Settings & Info (theme via `theme.js` into `#themeSettings`, connection, setup check,
  About). In Portrait Tools the mode came from its shell (`shp-tools-crop-mode` messages); that path still works.
- `comfyui/custom_nodes/seam-color-correct/` — a ComfyUI custom node (`SeamColorCorrect`) the user installs into
  their ComfyUI; it is shipped in the sdist (`tests/test_comfy_node_distribution.py` checks that).

The FLUX.2 dev graph mirrors the user's ComfyUI workflow `flux2_expand_simple.json`; required ComfyUI nodes and models
per method are listed in `MODELS.md`. `docs/source/` holds historical design notes from the original `shpcrop`
project (file paths there are outdated, but the frame model and generation pipeline descriptions still apply).
