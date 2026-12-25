# ComfyUI models and nodes for AI Fill

**No model weights are bundled.** `uv sync` installs AI Fill's Python dependencies only.
ComfyUI, its PyTorch/GPU environment, models and custom nodes are installed separately.

## ComfyUI models and nodes

AI Fill calls an external [ComfyUI](https://github.com/Comfy-Org/ComfyUI) runtime. Follow
ComfyUI's current GPU/PyTorch installation instructions in its **own** `venv/` or `.venv/`,
then install custom-node dependencies into that environment, not AI Fill's `.venv`.

You only need the files and nodes of the methods you use; Settings & Info lists what each one still lacks:

| Method | Used in | Custom nodes |
|---|---|---|
| [FLUX.2 dev](#flux2-dev-models) | Crop & Expand | ComfyUI-GGUF, comfyui-inpaint-nodes, seam-color-correct |
| [FLUX.1 Fill](#flux1-fill-models) | Crop & Expand, Patch Fill | comfyui-inpaint-nodes, seam-color-correct |
| [FLUX.2 Klein](#flux2-klein) | Crop & Expand | none |
| [FLUX.3 Klein](#flux3-klein) | Crop & Expand, Patch Fill | none |
| [SAM 3.1](#sam-31-the-select-tab) | Select | none |

For **FLUX.2 dev**, use a ComfyUI revision supporting `ReferenceLatent`,
`EmptyFlux2LatentImage` and `Flux2Scheduler`. **FLUX.1 Fill** instead uses core `UNETLoader`,
`DualCLIPLoader` (type `flux`, device `cpu`), `InpaintModelConditioning` and `KSampler`.
No FLUX.2-specific nodes or models are needed for Fill. AI Fill was developed on a 24 GB GPU; that is
context, not a tested minimum. Keep ComfyUI up to date: FLUX.3 Klein and SAM 3.1 need recent versions.

| Custom node | Required exported node | Installation source |
|---|---|---|
| ComfyUI-GGUF (FLUX.2 dev only) | `UnetLoaderGGUF` | [city96/ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF), under `ComfyUI/custom_nodes/`; install its requirements using ComfyUI's Python. |
| comfyui-inpaint-nodes (FLUX.2 dev, FLUX.1 Fill) | `INPAINT_ColorMatch` | [Acly/comfyui-inpaint-nodes](https://github.com/Acly/comfyui-inpaint-nodes), under `custom_nodes/`; follow its dependency instructions. Other inpainting weights are not used by this graph. |
| seam-color-correct (FLUX.2 dev, FLUX.1 Fill) | `SeamColorCorrect` | Repo-managed copy: [`comfyui/custom_nodes/seam-color-correct/`](comfyui/custom_nodes/seam-color-correct/), included in source checkout/release. Install as below. |

### Installing the included seam node

The installer does this with `--comfy-dir DIR --install-node` (Windows: `-ComfyDir DIR -InstallNode`). By hand,
from the AI Fill checkout (or extracted source release), copy the whole package to a fresh
ComfyUI installation. The following refuses to overwrite an existing node:

```sh
COMFY_DIR=/absolute/path/to/ComfyUI
test -d "$COMFY_DIR/custom_nodes" &&
  test ! -e "$COMFY_DIR/custom_nodes/seam-color-correct" &&
  cp -R comfyui/custom_nodes/seam-color-correct "$COMFY_DIR/custom_nodes/"
```

An existing destination must be reviewed manually; do not overwrite a working custom node
without comparing it. The package imports only `torch` and `torch.nn.functional`, supplied
by ComfyUI's own PyTorch environment; do not add torch to AI Fill's environment for this node.
It registers `SeamColorCorrect` with IMAGE/IMAGE/MASK inputs and an IMAGE output.
Restart **ComfyUI**, when no generation is active, after installing the node (AI Fill's own Restart keeps
ComfyUI running). Once ComfyUI is running, verify registration without generation:

```sh
curl -fsS http://127.0.0.1:8188/object_info/SeamColorCorrect
```

The JSON must contain a
`SeamColorCorrect` entry; an empty object or startup import error means it has not loaded.
Dev/Fill readiness requires this node; Klein's local seam correction does not.

The copied `__init__.py` is byte-identical to the existing local node at the time of copying:
SHA-256 `f14e335bf4ffb87117f767392bb23adef07441c72678b426ca362fd362c161e8`.
Its docstring explicitly identifies a port of **OpenFill's `quality.seam_field`**; this is
not a claim of an independently original algorithm. The source carried no separate license
file, and this copy introduces no invented license grant. Review rights before redistribution.
Only source was copied, not Python caches, weights or the ComfyUI environment.

### FLUX.2 Klein

| File | ComfyUI folder | Upstream |
|---|---|---|
| `flux-2-klein-9b.safetensors` | `models/diffusion_models/` | [BFL FLUX.2 Klein 9B](https://huggingface.co/black-forest-labs/FLUX.2-klein-9B); choose the actual installed safetensors filename in AI Fill |
| `qwen_3_8b_fp8mixed.safetensors` | `models/text_encoders/` | [Comfy-Org Klein encoder](https://huggingface.co/Comfy-Org/flux2-klein-9B/tree/main/split_files/text_encoders) |
| `flux2-vae.safetensors` | `models/vae/` | Same FLUX.2 VAE as dev |

Klein uses core `UNETLoader`, `CLIPLoader` type `flux2`, `VAEEncode`,
`ReferenceLatent`, `SetLatentNoiseMask`, `CFGGuider`, `Flux2Scheduler`, Euler and
standard image/mask scaling nodes. No GGUF, Telea/blur custom nodes or custom
colour-correction node is required. Neural upscale needs its loader only if
selected; Lanczos is the default.

Its settings are independent `klein_*` fields: 4 steps, 2 MP, feather 32,
seam correction off and LoRA off. Optional `klein_lora_name` /
`klein_lora_strength` select local Klein-specific weights under `models/loras`
(strength default 1). AI Fill checks recognised safetensors projection widths
without allocating GPU tensors. Dev Turbo (width 6144) and FLUX.1 Turbo (3072)
do not fit Klein 9B (4096); errors are explicit rather than silently skipping.
Local inspection uses `AIFILL_COMFY_DIR` (default `~/ComfyUI`); unknown formats or
external model locations fail conservatively. Compatible shapes do not prove
training family, effectiveness or a recommended step count. Follow the adapter's
publisher guidance and upstream licences; AI Fill downloads no models.

### FLUX.3 Klein

| File | ComfyUI folder | Upstream |
|---|---|---|
| `flux3-image-klein-int8-convrot.safetensors` (or the BF16 model) | `models/diffusion_models/` | [black-forest-labs/flux-3-image-klein-comfy](https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy) (licence click) |
| `qwen3vl_4b_int8_convrot.safetensors` (BF16 encoder optional) | `models/text_encoders/` | same repository |
| `flux2-vae.safetensors` | `models/vae/` | Same FLUX.2 VAE as dev |
| `flux-3-image-klein-outpaint.safetensors` | `models/loras/` | AusBoss's FLUX 3 Image Klein Outpaint LoRA ([Civitai](https://civitai.com/models/3003865)), FLUX Kommunity License |

Needs ComfyUI 0.41 or newer (`CLIPLoader` type `flux3`). Only core nodes are used: `UNETLoader`,
`CLIPLoader`, `VAELoader`, `LoraLoaderModelOnly`, `ReferenceLatent`, `ConditioningZeroOut`,
`EmptyFlux2LatentImage`, `KSampler` and image scaling; the AusBoss custom nodes are not needed.

The graph follows the LoRA's own workflow: the picture is padded with flat gray `#808080`, scaled to
about 1 MP (multiple of 32) and given as the reference; a fresh latent is sampled with 16 steps, CFG 1,
euler/simple, LoRA strength 1.5. The prompt is the LoRA's trigger sentence; AI Fill's prompt field, if
filled, is added as `Scene: …`. AI Fill then pastes the original back over a 24 px overlap with the
`klein3_feathering` blend, and seam colour correction (on by default) removes FLUX.3's slight colour
shift. Settings are independent `klein3_*` fields; the model and the text encoder are separate
choices, so INT8 (about twice as fast) and BF16 (best quality) files can be switched in the page. Either
precision of the 4B encoder works with either model; the BF16 encoder is optional (the prompt is mostly the fixed trigger), and
the INT8 encoder with the BF16 model saves memory. The Qwen3-VL 8B encoder does not fit: the setup check
reads the safetensors headers (model `txt_in` width = 8 encoder layers × hidden size) and says so before a run.

The LoRA was trained with the original covering 45–93 % of the canvas: very large expansions (the
picture below about half the frame) are outside its training range.

**Patch Fill with FLUX.3 Klein** uses the same model and encoder files, but no LoRA by default (the
outpaint LoRA is trained on gray borders, not holes) and also needs `SetLatentNoiseMask` and
`LoadImageMask` (core). FLUX.3 Klein is an edit model, not an inpainting model like FLUX.1 Fill: it has
no mask input. So AI Fill combines three things on the context crop around the painted patch:
masked sampling (only the patch, grown by 16 px, is generated; the rest of the latent is put back every
step), the crop itself as the edit reference, and a box prompt in the format of ComfyUI's
`Flux3LayoutPrompt` (`In <ref_image_0>, completely remove everything inside <obj_1> …`, or
`replace … with <your prompt>`, followed by the box in thousandths). The crop is at most twice the tight crop
around the patch on each side, whatever the context slider says: when the patch is small in a large picture,
Klein redraws what it sees in the reference instead of removing it. The result is pasted back inside the painted patch with the
`patch3_feathering` inward feather, as with FLUX.1 Fill. Its settings are `patch3_*` fields in Patch
Fill's own settings file: 16 steps, about 1 MP, feather 16 px.

### SAM 3.1: the Select tab

Select uses only core ComfyUI nodes (`CheckpointLoaderSimple`, `CLIPTextEncode`, `SAM3_Detect`,
`MaskToImage`; update ComfyUI if `SAM3_Detect` is missing) and one model in `models/checkpoints`:
`sam3.1_multiplex_fp16.safetensors` from [Comfy-Org/sam3.1](https://huggingface.co/Comfy-Org/sam3.1)
(SAM License; override the name with `AIFILL_SAM_MODEL`, or choose another SAM 3 checkpoint in the tab).
Commas separate prompts (`tattoo, text`). ComfyUI keeps only one detection per prompt unless the prompt
says `name:N`, so AI Fill adds `:50` to every part without a count; `face:1` keeps one face. The mask
comes back at full resolution; grow px widens it, and feather px softens only the selection sent to the
editor or saved. SAM 3.1 in ComfyUI is a little rougher than Portrait Tools' SAM 3 (`transformers`) and
can miss fine line work, so correct the selection with Paint and Erase.

### FLUX.2 dev models

Place the following files under the ComfyUI model directories, or equivalent locations
registered through ComfyUI's model-path configuration. Names/case must match the dropdown
selection or environment variable exactly:

| File used by default | ComfyUI location | Source |
|---|---|---|
| `flux2-dev-q3_k_m.gguf` | `models/unet/` (GGUF loader) | [city96/FLUX.2-dev-gguf](https://huggingface.co/city96/FLUX.2-dev-gguf): upstream filename is `flux2-dev-Q3_K_M.gguf`; rename locally to the lowercase default or select its actual name in AI Fill. |
| `mistral_3_small_flux2_fp8.safetensors` | `models/text_encoders/` | [Comfy-Org/Flux-2-Dev](https://huggingface.co/Comfy-Org/Flux-2-Dev/tree/main/split_files/text_encoders) |
| `flux2-vae.safetensors` | `models/vae/` | [Comfy-Org/Flux-2-Dev](https://huggingface.co/Comfy-Org/Flux-2-Dev/tree/main/split_files/vae) |
| `Flux_2-Turbo-LoRA_comfyui.safetensors` | `models/loras/` | [Comfy-Org/Flux-2-Dev](https://huggingface.co/Comfy-Org/Flux-2-Dev/tree/main/split_files/loras); optional only when **turbo lora** is off. |
| `4xNomos8k_atd_jpg.safetensors` | `models/upscale_models/` | [Phips/4xNomos8k_atd_jpg](https://huggingface.co/Phips/4xNomos8k_atd_jpg) |

These source listings/filenames were inspected; multi-GB weights were not downloaded for
this documentation update. No verified full weight checksums are recorded here.
Pin the chosen upstream revision, compare the downloaded file's SHA-256 with that revision's
published LFS `oid sha256` (when available), and retain the digest with your deployment.
Review upstream model licenses/access conditions, especially [FLUX.2-dev](https://huggingface.co/black-forest-labs/FLUX.2-dev).

The model/upscaler dropdowns choose alternative installed files. FLUX.2 also offers
**Lanczos (no model)**: selecting it skips neural upscaling and does not require the upscale
model or `UpscaleModelLoader` / `ImageUpscaleWithModel` nodes. Its existing neural upscaler
remains the default. There is no model auto-download in AI Fill.
Its `/api/status` queries ComfyUI `/object_info` and reports missing nodes/models for the selected method before
Generate is enabled; it is a presence check, not an inference/VRAM compatibility test.

### FLUX.1 Fill models

Select **FLUX.1 Fill** in the method dropdown of Crop & Expand or Patch Fill. This is native Fill, not FLUX.1 dev/Kontext,
FLUX.2, GGUF, or a Nunchaku checkpoint. It uses the full Fill weights cast by `UNETLoader`
to `fp8_e4m3fn` at load time; it does not require a separate pre-quantized FP8 diffusion file.

| File used by default | ComfyUI location | Source |
|---|---|---|
| `flux1-fill-dev.safetensors` | `models/diffusion_models/` | [black-forest-labs/FLUX.1-Fill-dev](https://huggingface.co/black-forest-labs/FLUX.1-Fill-dev) |
| `clip_l.safetensors` | `models/text_encoders/` | [comfyanonymous/flux_text_encoders](https://huggingface.co/comfyanonymous/flux_text_encoders) |
| `t5xxl_fp8_e4m3fn_scaled.safetensors` | `models/text_encoders/` | Same text-encoder source; use the **scaled** FP8 file. |
| `ae.safetensors` | `models/vae/` | Same BFL Fill source; not `flux2-vae.safetensors`. |

These filenames were verified in the installed ComfyUI and upstream file listings; the full
weights were not downloaded or rehashed for this addition. Follow the revision/LFS verification
procedure above for a fresh download. Review the Fill model's license/access conditions,
including its non-commercial terms, before use.

The existing inpaint colour-match and included seam node are required for Fill. AI Fill converts
the source to sRGB before upload, so the standalone workflow's `LoadImageSRGB` custom loader
is not required. The Fill graph scales the feather mask to the 0.5 MP generation canvas,
uses `InpaintModelConditioning` with `noise_mask=false`, then Euler/simple sampling, CFG 1,
denoise 1 and native guidance 30 (28 steps). Colour match uses the resized mask to exclude
the new area from statistics. Lanczos resizing restores final resolution before seam correction
and feathered original paste-back. No LoRA, comparison branches or Nunchaku.
Fill defaults to **Lanczos (no model)**; optionally choose an installed neural model in its
upscaler dropdown. This inserts `UpscaleModelLoader` / `ImageUpscaleWithModel` after colour
matching, then retains exact-size Lanczos resizing before seam correction and paste-back.
Only that option requires the selected model under `models/upscale_models/` and both upscale
nodes. It uses the same models as FLUX.2 but persists independently as `fill_upscale`
(`lanczos` by default). Additional time/VRAM and detail changes are possible.

Settings `fill_guidance`, `fill_steps`, `fill_megapixels`, `fill_feathering` and `fill_unet`
are independent of existing FLUX.2 fields. Fill defaults are 30 / 28 / 0.5 / 64 /
`flux1-fill-dev.safetensors`. The Fill **text encoding**
selector persists `fill_clip_device`: `cpu` (default) or `default` (ComfyUI GPU/auto
placement and offloading). The original proven workflow uses CPU; GPU fit/performance is
not guaranteed, even with smaller diffusion weights. This choice is shared by Crop & Expand and Patch Fill and is not part of presets.
With either option,
this is not CPU-only diffusion and does not guarantee a particular GPU memory budget.
The model dropdown reflects `UNETLoader`'s files: choose genuine full FLUX.1 Fill weights,
not another architecture or the experimental `svdq` Nunchaku weights.

### Model file names

Models, LoRAs and upscalers with a dropdown are chosen in AI Fill. The others can be overridden with an
environment variable (the file name as ComfyUI lists it):

| Variable | Default | Used by |
|---|---|---|
| `AIFILL_CLIP` | `mistral_3_small_flux2_fp8.safetensors` | FLUX.2 dev |
| `AIFILL_LORA` | `Flux_2-Turbo-LoRA_comfyui.safetensors` | FLUX.2 dev |
| `AIFILL_VAE` | `flux2-vae.safetensors` | FLUX.2 dev, FLUX.2 Klein, FLUX.3 Klein |
| `AIFILL_KLEIN_CLIP` | `qwen_3_8b_fp8mixed.safetensors` | FLUX.2 Klein |
| `AIFILL_FILL_CLIP_L` | `clip_l.safetensors` | FLUX.1 Fill |
| `AIFILL_FILL_T5` | `t5xxl_fp8_e4m3fn_scaled.safetensors` | FLUX.1 Fill |
| `AIFILL_FILL_VAE` | `ae.safetensors` | FLUX.1 Fill |
| `AIFILL_SAM_MODEL` | `sam3.1_multiplex_fp16.safetensors` | Select |

AI Fill defaults to `http://127.0.0.1:8188` (`--comfy` / `AIFILL_COMFY` override).
AI Fill does not change or install that ComfyUI checkout. See [README.md](README.md) for
data paths and PhotoCraft integration.

