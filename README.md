# SHP AI Fill

Local Crop & Expand and Patch Fill for portrait photography, run through your own
[ComfyUI](https://github.com/comfyanonymous/ComfyUI) installation. It was split out of
[SHP Portrait Tools](https://github.com/stefhartog/shp-portrait-tools) (see [PROVENANCE.md](PROVENANCE.md)).

- **Crop & Expand** — reframe a picture and generate the surroundings with FLUX.2 dev,
  FLUX.1 Fill or FLUX.2 Klein. Klein has separate settings, a soft seam blend and
  optional compatible LoRA support.
- **Patch Fill** — paint an area to replace with FLUX.1 Fill while retaining surrounding context.

<p align="center">
  <a href="docs/images/crop-and-expand.png"><img src="docs/images/crop-and-expand.png" alt="Crop &amp; Expand workspace" width="48%"></a>
  <a href="docs/images/patch-fill.png"><img src="docs/images/patch-fill.png" alt="Patch Fill mask-painting view" width="48%"></a>
</p>

Choose the **connection** at the left of the bar:

- **PhotoCraft** (default): Get Image takes the active PhotoCraft document (merged); Send Result
  grows its canvas and adds the generated area as one layer (one undo step).
- **Standalone**: Get Image opens a local picture (in a plain browser, start AI Fill with `--dir` and
  choose from the list); Send Result saves a numbered PNG beside it and never overwrites.

The choice is remembered. The PhotoCraft watch folder of earlier versions is gone.

## Requirements

- Linux, Git, Python 3.13 and [uv](https://docs.astral.sh/uv/).
- ComfyUI in its **own** Python environment with a supported GPU, plus the models and custom
  nodes for the method you use. See [MODELS.md](MODELS.md). This project does not install
  ComfyUI or any model.
- Optional: PhotoCraft for Get/Send.

## Install and run

```sh
git clone https://github.com/stefhartog/shp-ai-fill.git "$HOME/shp-ai-fill"
cd "$HOME/shp-ai-fill"
uv python install 3.13
uv sync --locked
uv run --no-sync shp-ai-fill --dir "$HOME/Pictures" --comfy http://127.0.0.1:8188
```

Open the local address printed at startup (default `http://127.0.0.1:8768`). AI Fill is a web
app: there is no desktop window or tray icon. If ComfyUI is installed locally but not running,
the page can start it.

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
