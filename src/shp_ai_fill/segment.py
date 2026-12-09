"""Select: a mask from a text prompt with SAM 3 / 3.1 in ComfyUI (core nodes, no custom node).

The graph: CheckpointLoaderSimple (the SAM checkpoint gives MODEL and its CLIP) -> CLIPTextEncode -> SAM3_Detect ->
MaskToImage -> PreviewImage. SAM3_Detect returns a full-resolution union of every detection.

Prompts: comma-separated, one detector pass each (ComfyUI's SAM 3 tokenizer splits them). ComfyUI keeps only one
detection per prompt unless the prompt says `name:N`, so `prompt_text` adds `:MAX_DETECTIONS` to every part that
has no count: "tattoo" alone would find only the strongest tattoo.
"""
import io
import re
import uuid

import cv2
import numpy as np
from PIL import Image, ImageFilter

from shp_ai_fill.shared.platform_paths import env

from . import expand as X

MODEL = env("SAM_MODEL", "sam3.1_multiplex_fp16.safetensors")
MAX_DETECTIONS = 50
REQUIRED_NODES = ["LoadImage", "CheckpointLoaderSimple", "CLIPTextEncode", "SAM3_Detect", "MaskToImage", "PreviewImage"]
SETTINGS = {"threshold": (float, 0.05, 0.95, 0.5), "grow": (int, 0, 200, 0)}
DEFAULTS = {key: spec[3] for key, spec in SETTINGS.items()}
_COUNT = re.compile(r":\s*[\d.]+\s*$")


def prompt_text(prompt):
    """'tattoo, text:3' -> 'tattoo:50, text:3'. Brackets are dropped, as ComfyUI's tokenizer does."""
    parts = [part.strip() for part in str(prompt).replace("(", "").replace(")", "").split(",")]
    parts = [part if _COUNT.search(part) else f"{part}:{MAX_DETECTIONS}" for part in parts if part]
    if not parts:
        raise X.ExpandError("type what to select, for example: tattoo")
    return ", ".join(parts)


def options(info, node, field):
    spec = ((info.get(node, {}).get("input", {}).get("required", {}) or {}).get(field)
            or (info.get(node, {}).get("input", {}).get("optional", {}) or {}).get(field))
    if not spec:
        return []
    first = spec[0]
    return list(first) if isinstance(first, list) else list(((spec[1] if len(spec) > 1 else {}) or {}).get("options", []))


def models(info):
    """Checkpoints that look like SAM 3 / 3.1, for the model list (the configured one first if present)."""
    found = [name for name in options(info, "CheckpointLoaderSimple", "ckpt_name") if "sam3" in name.lower()]
    return sorted(found, key=lambda name: (name != MODEL, name.lower()))


def status(model=None, url=None, info=None):
    """{ok, reachable, message, models} for the Select tab and the setup check."""
    if info is None:
        try:
            info = X.Comfy(url).object_info()
        except X.ExpandError as e:
            return {"ok": False, "reachable": False, "busy": isinstance(e, X.ComfyBusy), "message": str(e), "models": []}
    missing = [node for node in REQUIRED_NODES if node not in info]
    problems = ["ComfyUI lacks the nodes: " + ", ".join(missing) + " (update ComfyUI)"] if missing else []
    model = model or MODEL
    if model not in options(info, "CheckpointLoaderSimple", "ckpt_name"):
        problems.append(f"SAM model '{model}' is not installed in ComfyUI's models/checkpoints")
    return {"ok": not problems, "reachable": True, "message": "; ".join(problems), "models": models(info)}


def build_graph(image_name, prompt, model, threshold):
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": model}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 1], "text": prompt_text(prompt)}},
        "4": {"class_type": "SAM3_Detect", "inputs": {"model": ["2", 0], "image": ["1", 0], "conditioning": ["3", 0],
                                                      "threshold": float(threshold), "refine_iterations": 2,
                                                      "individual_masks": False}},
        "5": {"class_type": "MaskToImage", "inputs": {"mask": ["4", 0]}},
        "out": {"class_type": "PreviewImage", "inputs": {"images": ["5", 0]}},
    }


def grow(mask, px):
    """Grow a mask (L) by `px` pixels with a round brush."""
    if px <= 0:
        return mask
    k = 2 * int(px) + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    return Image.fromarray(cv2.dilate(np.asarray(mask, np.uint8), kernel))


def feather(mask, px):
    """Soften a mask's edge by a Gaussian of `px` pixels (for a soft selection)."""
    return mask.filter(ImageFilter.GaussianBlur(px)) if px > 0 else mask


def settings(values=None):
    """Checked Select settings: threshold and grow."""
    out = dict(DEFAULTS)
    for key, value in (values or {}).items():
        if key not in SETTINGS:
            continue
        kind, low, high, _ = SETTINGS[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise X.ExpandError(f"{key} must be a number")
        if not low <= value <= high:
            raise X.ExpandError(f"{key} must be between {low} and {high}")
        out[key] = kind(value)
    return out


def detect(picture, prompt, model=None, values=None, url=None, job=None, upload=None):
    """The mask (L, picture size, 0 or 255) of everything matching `prompt`. `upload` is a cache {"key", "name"} so a
    picture is sent to ComfyUI once for several prompts."""
    s = settings(values)
    model = model or MODEL
    readiness = status(model, url)
    if not readiness["ok"]:
        raise X.ExpandError(readiness["message"])
    comfy = X.Comfy(url)
    job = job or X.Job()
    if upload is not None and upload.get("name"):
        name = upload["name"]
    else:
        name = comfy.upload(X._png(picture.convert("RGB")), f"aifill_select_{uuid.uuid4().hex[:12]}.png")
        if upload is not None:
            upload["name"] = name
    graph = build_graph(name, prompt, model, s["threshold"])
    client = uuid.uuid4().hex
    out = comfy.wait(comfy.queue(graph, client), client, graph, job)
    try:
        data = comfy.view(out["out"]["images"][0])
    except (KeyError, IndexError, TypeError) as e:
        raise X.ExpandError("ComfyUI returned no mask") from e
    with Image.open(io.BytesIO(data)) as image:
        mask = image.convert("L")
    if mask.size != picture.size:
        mask = mask.resize(picture.size, Image.Resampling.BILINEAR)
    mask = mask.point(lambda v: 255 if v >= 128 else 0)
    return grow(mask, s["grow"])
