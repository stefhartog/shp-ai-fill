# Transition plan: AI Fill as a standalone app

Status: **Phases 1–4 done** (2026-12-07); first release `v0.2.0` published the same day. Follows the route shp-portrait-tools took after the split
(its `TRANSITION-install-and-split.md` and commits `76416e4..cacca64`), adapted to AI Fill.

This is a record of the plan; [README.md](README.md) describes the app as it is now. Changed since: a Photoshop
connection was added in v0.3.0 (`PLAN-photoshop.md`), the setup check became a card in Settings & Info, and the old
command names are still kept.

## Decisions

1. **Rename to `shp-ai-fill`** with compatibility, as portrait-tools did: old commands stay as aliases for one release,
   a one-time move of existing data, old environment variables honoured as fallbacks.
2. **Desktop window + tray** on the portrait-tools pattern: a small supervisor plus one AI Fill worker, the shared
   pywebview `DesktopHost` (WebView2 on Windows, Qt on Linux), launcher with `launcher.json`.
3. **Windows and Linux**, both with a one-command installer on uv.
4. **Connection: PhotoCraft or Standalone.** The watch folder goes. No Photoshop connector for now (it would need its
   own UXP plugin; `shp.skin-tools.connector` belongs to Skin Tools).

What makes AI Fill simpler than Skin Tools: no GPU or ML dependencies in this app (all generation happens in the
user's ComfyUI), no models to fetch, no CUDA wheels. The installer and checks are about ComfyUI, not the NVIDIA stack.

## Never rename

- Anything PhotoCraft relies on: the PhotoCraft control folder (`shp-photocraft-tools/crop` under the config dir;
  on Windows it is built from `global_config_dir()`, so it must be pinned to the old name **before** the config dir is
  renamed, like portrait-tools' `photocraft_config_dir()`), `detect_config("SHPC", "crop")`, the `SHP_PC_*` and
  `SHPC_PC_*` variables, the exchange folder.
- portrait-tools' `editor_handoff.py` still resolves PhotoCraft settings through the `SHPC`/`crop` namespace.
- Output filename suffixes of saved results (users' files and scripts may match them).

## Phase 1: Rename internals (one commit per step, tests green) — done

The Python package is already `shp_ai_fill`.

1. **Distribution and commands.** Command `shp-ai-fill`; `shp-photocraft-crop` and `shpcrop` stay as aliases for one
   release. Docs use the new command.
2. **Data and config folders** `shp-ai-fill` (`~/.local/share/shp-ai-fill`, `~/.config/shp-ai-fill`;
   `%LOCALAPPDATA%\shp-ai-fill`, `%APPDATA%\shp-ai-fill`). Port portrait-tools' `platform_paths` approach: prefer
   the new folder, fall back to `shp-photocraft-tools/crop`, and a `migrate_legacy_roots()` run by the entry points
   (never at import) that moves only AI Fill's own entries (settings, presets, results, `comfy.log`), all or nothing,
   and leaves a note. portrait-tools' own migration deliberately leaves `crop` behind, so the two never fight.
3. **Environment variables** `AIFILL_*` (`AIFILL_DATA`, `AIFILL_COMFY`, `AIFILL_COMFY_DIR`, model-name variables,
   `AIFILL_LIMIT`), with `SHPC_*` honoured when the new one is unset. Drop `SHPC_TOOLS_COMFY` (Tools no longer manages
   a ComfyUI).
4. **Identity and wording**: "SHP Portrait Tools — AI Fill" → "SHP AI Fill" in the page, health identity, PhotoCraft
   layer names, lifecycle strings. README no longer says "used to be part of".

## Phase 2: Connection choice, watch folder removed — done

- Remove `shared/watch_folder.py`, `/api/watch-folder*`, the page's poll and auto-load, `watch_directory()` and the
  watch-directory variables, with their tests.
- Settings: connection `photocraft` or `standalone`. PhotoCraft: Get Image from the controlled PhotoCraft window,
  Send as one layer. Standalone: Get Image opens a local file (desktop picker; the `--dir` image list stays for a plain
  browser until the desktop host lands), result saved as a PNG beside the source. Editor routes refuse in Standalone.

## Phase 3: Desktop host — done

Copy from portrait-tools and adapt (about 2.3k lines there): `supervisor.py` (single worker = the AI Fill server),
`launcher.py`, `desktop/host.py`, `windows_controller.py`, `qt_controller.py`, `icons.py`, `protocol.py`,
`windows_identity.py`, `shared/owned_process.py`, the shortcut / `.desktop` install scripts, and the picker JS API
(`pick_image`) in the page.

AI Fill needs its own identity so both apps can run at once: AppUserModelID `SHP.AIFill`, single-instance names,
window class, icon, and ports that do not collide with portrait-tools (18760/18765): supervisor 18770, worker 18768 (the plain web
app `shp-ai-fill-web` keeps 8768). Tray: PhotoCraft status, ComfyUI status, "AI Fill – <status>", Show, Hide, Restart AI Fill…, Quit….
Quit/restart refuse while a generation runs (`running()`), same drain semantics.

Windows ComfyUI start (today Linux-only): find `venv\Scripts\python.exe` / `.venv\Scripts\python.exe` and the portable
build's `python_embeded\python.exe`; start it detached and outside the worker's Job Object
(`popen_outside_job`, as portrait-tools does for PhotoCraft) so it survives AI Fill restarts.

## Phase 4: One-command installer, first tagged release — done (v0.2.0)

`install.ps1` / `install.sh` as release assets, installing that tag for the current user: WebView2 check on Windows,
Qt runtime check on Linux, uv if missing, Python 3.13, `uv sync --locked`, `launcher.json`, Start Menu shortcut /
`.desktop` launcher, start the app. No NVIDIA or model checks (ComfyUI's job). Optional: offer to install the
`seam-color-correct` node into a ComfyUI folder the user names (refuse to overwrite, as `MODELS.md` does).
First-launch check in Settings: ComfyUI reachable, required nodes and model files per method (`expand.status()`
already computes this), PhotoCraft pairing.

Done as: `install.ps1` / `install.sh` (options `-ComfyUrl`/`--comfy`, `-ComfyDir`/`--comfy-dir`, `-InstallNode`/
`--install-node`, `-SourceDir`/`--source-dir` for a local checkout), `python -m shp_ai_fill.configure` (writes the
ComfyUI keys into `launcher.json`, copies the node, never overwrites), the page's **Setup check** panel
(`/api/setup`: one `/object_info` call, every method, PhotoCraft, a Start ComfyUI button), and the Start Menu
shortcut reported as up to date on an update.

Releasing: set the version in `pyproject.toml`, `uv.lock` and the examples in `install.ps1` / `install.sh`, merge to
`main`, tag `vX.Y.Z`, push the tag, then create the GitHub release with both installers and the current connector as
assets: `gh release create vX.Y.Z install.ps1 install.sh plugins/releases/<version>/shp.ai-fill.connector_PS.ccx`. The
installers download the tag's source archive, so the assets must come from the same tag.

## Later

- The `shared/` and `desktop/` code is now copied in two repos. Extract a small shared package only if fixes keep
  having to be applied twice.
- Uninstall script, in-app Update.

## Open questions

- Keep the browser-tab mode (`--no-browser`) as a supported way to run, or only for development?
