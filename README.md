# SHP AI Fill

Local Crop & Expand and Patch Fill for portrait photography, run through your own
[ComfyUI](https://github.com/comfyanonymous/ComfyUI) installation. It was split out of
[SHP Portrait Tools](https://github.com/stefhartog/shp-portrait-tools) (see [PROVENANCE.md](PROVENANCE.md)).

- **Crop & Expand** — reframe a picture and generate the surroundings with FLUX.2 dev,
  FLUX.1 Fill, FLUX.2 Klein or FLUX.3 Klein. Klein has separate settings, a soft seam blend and
  optional compatible LoRA support; FLUX.3 Klein uses an outpaint LoRA, with INT8 or BF16 files.
- **Patch Fill** — paint an area to replace with FLUX.1 Fill or FLUX.3 Klein while retaining surrounding context.
- **Select** — select things from a text prompt with SAM 3.1 (for example `tattoo, text`), correct the
  selection with the brush, then use it as the Patch Fill mask, send it as the selection of the document
  in PhotoCraft or Photoshop, or save it as a PNG mask.

<p align="center">
  <a href="docs/images/crop-and-expand.png"><img src="docs/images/crop-and-expand.png" alt="Crop &amp; Expand workspace" width="48%"></a>
  <a href="docs/images/patch-fill.png"><img src="docs/images/patch-fill.png" alt="Patch Fill mask-painting view" width="48%"></a>
</p>

The window has four tabs: **Crop & Expand**, **Patch Fill**, **Select** and **Settings & Info** (theme, connection,
ComfyUI setup check, About). Choose the **connection** in Settings & Info:

- **PhotoCraft** (default): Get Image takes the active PhotoCraft document (merged); Send Result
  grows its canvas and adds the generated area as one layer (one undo step). With PhotoCraft 0.24.1 or later,
  turn on agents in PhotoCraft's Preferences › AI Integrations: AI Fill then works with your open PhotoCraft
  window (Portrait Tools can be connected to it at the same time) and keeps its exchange files in
  `SHP AI Fill` in PhotoCraft's agent folder (by default `Documents/ArtCraft/Agents/PhotoCraft`). Without that
  it uses the separately configured PhotoCraft control connection as before.
- **Photoshop** (Windows): the same, through the AI Fill Connector panel in Photoshop; see
  [Photoshop connection](#photoshop-connection-windows).
- **Standalone**: Get Image opens a local picture (the desktop window shows a file dialog; in a plain
  browser, start the web app with `--dir` and choose from the list); Send Result saves a numbered PNG
  beside it and never overwrites.

The choice is remembered. The PhotoCraft watch folder of earlier versions is gone.

## Requirements

- Windows 10/11 or Linux (x86_64 or aarch64).
- For the desktop window: the Microsoft Edge WebView2 Runtime on Windows (normally present); on
  Linux a desktop session and the system libraries Qt needs (e.g. `libxcb-cursor0`).
- ComfyUI in its **own** Python environment with a supported GPU, plus the models and custom
  nodes for the method you use. See [MODELS.md](MODELS.md). AI Fill does not install ComfyUI or
  any model.
- Optional: PhotoCraft, or Photoshop 28.0 or later on Windows, for Get/Send.

## Install

One command installs the latest release for the current user (no administrator/root rights). It
installs [uv](https://docs.astral.sh/uv/) if needed, downloads the release, installs Python 3.13 and
the locked dependencies, writes `launcher.json`, adds a Start Menu / app-menu launcher and starts
AI Fill.

**Windows** (PowerShell):

```powershell
irm https://github.com/stefhartog/shp-ai-fill/releases/latest/download/install.ps1 | iex
```

**Linux:**

```sh
curl -LsSf https://github.com/stefhartog/shp-ai-fill/releases/latest/download/install.sh | sh
```

Tell it where your ComfyUI is to let AI Fill start it and to install the `seam-color-correct` node
there (an existing node folder is never replaced; if it differs, the installer says so and leaves it):

```powershell
& ([scriptblock]::Create((irm https://github.com/stefhartog/shp-ai-fill/releases/latest/download/install.ps1))) -ComfyDir D:\ComfyUI_windows_portable -InstallNode
```

```sh
curl -LsSf https://github.com/stefhartog/shp-ai-fill/releases/latest/download/install.sh | sh -s -- --comfy-dir ~/ComfyUI --install-node
```

Run the same command again to **update**; settings, presets and results are kept. The app is
installed in `%LOCALAPPDATA%\Programs\shp-ai-fill` (Windows) or `~/.local/share/shp-ai-fill-app`
(Linux). The other options (a specific release, another folder, a ComfyUI on another address with
`-ComfyUrl` / `--comfy`, no launch at the end, and on Windows a Desktop shortcut) are listed at the
top of [install.ps1](install.ps1) and [install.sh](install.sh). The installer never replaces a
shortcut or launcher file it did not write.

After the first start, open **Settings & Info** (it opens by itself while no method is ready): its
ComfyUI card shows whether ComfyUI is reachable (with a button to start a local one), whether the
seam node is loaded, which nodes or model files each method still lacks, and whether PhotoCraft or
Photoshop is connected.

## Photoshop connection (Windows)

AI Fill talks to Photoshop through its own panel, **AI Fill Connector** (separate from Portrait Tools'
Skin Tools Connector; both can be installed).

1. Download `shp.ai-fill.connector_PS.ccx` from the
   [latest release](https://github.com/stefhartog/shp-ai-fill/releases/latest) and open it: Creative Cloud
   Desktop installs it into Photoshop. UXP Developer Tool is not needed.
2. In Photoshop, open **Plugins > AI Fill Connector**.
3. In AI Fill, choose **Settings & Info > Connection > Photoshop** and click **Create pairing code**. Enter
   the code in the panel within 2 minutes and click **Pair with AI Fill**. This is needed once; the panel
   reconnects by itself while it is loaded.

**Get Image** reads the active document: Photoshop makes a temporary flattened copy, converts it to 8-bit
sRGB and closes it again, so your document is not changed. Documents with transparent areas and 32-bit
documents are refused. **Send Result** grows or crops the canvas and adds the generated area as the top
layer, converted to the document's profile and bit depth, as one History step; it is refused when the
document changed since Get Image, so Get Image again before each send. **Send selection** (Select tab, needs
AI Fill Connector 0.4.0 or newer) makes the selection the document's selection, as one History step; Send
Result still works for the same Get Image afterwards.

The panel only connects to AI Fill on its default port (18768, `ports.fill` in `launcher.json`). Forget
pairing in Settings & Info removes the stored pairing.

## Run from a checkout

```sh
git clone https://github.com/stefhartog/shp-ai-fill.git "$HOME/shp-ai-fill"
cd "$HOME/shp-ai-fill"
uv python install 3.13
uv sync --locked
uv run --no-sync shp-ai-fill
```

`shp-ai-fill` opens AI Fill in its own window with a tray icon (PhotoCraft and ComfyUI status,
Show/Hide, Restart AI Fill…, Quit…). Closing the window keeps AI Fill running in the tray; Quit and
Restart refuse while a generation runs. Starting it again brings the existing window forward.
`--no-browser` starts (or reuses) the services without a window. If ComfyUI is installed locally but
not running, the page can start it (Linux and Windows, including the portable build); it keeps
running when AI Fill quits.

Menu entries for a checkout (the installer does this for you):

- Windows: `uv run --no-sync python scripts/install_windows_shortcut.py` adds a Start Menu shortcut
  (`--desktop` also on the desktop, `--dry-run` shows what it would write, `--remove` takes it away).
- Linux: `uv run --no-sync python scripts/install_desktop.py` adds `~/.local/bin/shp-ai-fill`, a menu
  entry, a desktop shortcut and the icon. Existing files are never overwritten.

The window is backed by a small local supervisor (default `http://127.0.0.1:18770`) and the AI Fill
server (`18768`). Both are configured in `launcher.json` in the config folder
(`~/.config/shp-ai-fill`, Windows `%APPDATA%\shp-ai-fill`), which is created on first start
(`python -m shp_ai_fill.configure --comfy URL --comfy-dir DIR [--install-node]` sets the ComfyUI keys):

| Key | Meaning |
| --- | --- |
| `ports` | `{"fill": 18768}`, the AI Fill server port |
| `shell_port` | supervisor port, `18770` |
| `startup` | `{"fill": true}`, start AI Fill with the window |
| `comfy` | optional ComfyUI address, e.g. `http://127.0.0.1:8188` |
| `comfy_dir` | optional absolute ComfyUI folder, used to start it |
| `manage_comfy` | `true` (default): start ComfyUI when AI Fill starts and stop it when you choose Quit. Only a ComfyUI that AI Fill started is stopped (also one started with the Start ComfyUI button); one you started yourself keeps running, and Restart keeps ComfyUI and its loaded models. `false`: never start or stop it automatically |
| `photocraft` | optional saved PhotoCraft connection |

Environment variables (below) take precedence over `comfy` and `comfy_dir`.

The plain web app is still available: `uv run --no-sync shp-ai-fill-web --dir "$HOME/Pictures"
--comfy http://127.0.0.1:8188` serves `http://127.0.0.1:8768` for a browser. `shp-photocraft-crop`
and `shpcrop` are aliases of `shp-ai-fill-web` for this release.

Settings, presets and results are stored in `~/.local/share/shp-ai-fill` (Windows:
`%LOCALAPPDATA%\shp-ai-fill`), or `$AIFILL_DATA`. On first start, `shp-ai-fill` moves an existing
AI Fill folder from SHP Portrait Tools (`shp-photocraft-tools/crop`) there; if the move is refused
because files are in use, the old folder keeps being used until the next start. PhotoCraft's control
folder (`shp-photocraft-tools/crop` under the config folder) keeps its name.

Environment variables are named `AIFILL_*` (`AIFILL_DATA`, `AIFILL_COMFY`, `AIFILL_COMFY_DIR`,
`AIFILL_LIMIT` and the model file names in [MODELS.md](MODELS.md)). The old `SHPC_*` names are still
read when the new one is unset. PhotoCraft settings keep their names (`SHP_PC_*`, `SHPC_PC_*`).

## Tests

```sh
uv run --no-sync python tests/run.py
```

Tests use synthetic images and fake ComfyUI/PhotoCraft services; they do not need a GPU,
ComfyUI or models.
