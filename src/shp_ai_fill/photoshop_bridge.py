"""Get Image and Send Result through the paired AI Fill Connector panel in Photoshop.

Get: the panel reads a temporary 8-bit sRGB copy of the active document (Photoshop does the colour conversion) and
uploads it as packed RGB through the broker (`shared/photoshop.py`). The document itself is never converted.
Send: the panel downloads the result layer (RGBA, sRGB), builds it in a temporary document converted to the
document's mode, profile and depth, then changes the canvas by the signed margins and adds the layer as one history
step. It refuses when the document changed since Get.
"""

from pathlib import Path

import numpy as np
from PIL import Image

from shp_ai_fill.shared.photocraft import ControlError
from shp_ai_fill.shared.photoshop import IDENTIFIER, MAX_PIXELS

CAPTURE = "capture-srgb8-v1"
SEND = "expand-rgba8-v1"
SELECTION = "selection-gray8-v1"


def _document(doc):
    """The document the panel reported; anything unexpected means an incompatible or broken panel."""
    if not isinstance(doc, dict):
        raise ControlError("The Photoshop panel sent no document description")
    width, height = doc.get("width"), doc.get("height")
    if (type(width) is not int or type(height) is not int or not 0 < width * height <= MAX_PIXELS
            or width <= 0 or height <= 0):
        raise ControlError("The Photoshop panel reported an invalid picture size")
    if (type(doc.get("index")) is not int or not isinstance(doc.get("name"), str)
            or not isinstance(doc.get("marker"), str) or not isinstance(doc.get("capture"), str)
            or not IDENTIFIER.fullmatch(doc["capture"])):
        raise ControlError("The Photoshop panel sent an invalid document description")
    return doc


class Bridge:
    def __init__(self, broker):
        self.broker = broker

    def status(self):
        result = self.broker.execute("status", {})
        return {"connected": True, "doc": result.get("doc")}

    def fetch(self, dest_dir):
        """Get the active document as an sRGB PNG in `dest_dir`. Returns (path, document info)."""
        if CAPTURE not in self.broker.capabilities:
            raise ControlError("This AI Fill Connector cannot get pictures yet; load the updated connector in "
                               "Photoshop and reconnect it")
        dest = Path(dest_dir)

        def finish(job, result):
            doc = _document(result.get("doc"))
            width, height = doc["width"], doc["height"]
            path = job.blob("pixels")
            if not path.is_file() or path.stat().st_size != width * height * 3:
                raise ControlError("The picture from Photoshop arrived incomplete; Get Image again")
            image = Image.frombytes("RGB", (width, height), path.read_bytes())
            stem = Path(doc["name"]).stem or "photoshop"
            stem = "".join(c if c.isalnum() or c in "-_ ." else "_" for c in stem)
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / f"{stem}.png"
            image.save(out, compress_level=1)  # no profile: AI Fill reads untagged pictures as sRGB
            return out, doc

        return self.broker.execute("capture", {}, finish=finish)

    def send_patch(self, layer_rgba, doc):
        return self.send_expand(layer_rgba, doc, (0, 0, 0, 0), name="SHP AI Fill Patch Fill")

    def send_expand(self, layer_rgba, doc, margins, name="SHP AI Fill Crop & Expand"):
        """Change the canvas by signed margins (positive grows) and add `layer_rgba` as one history step."""
        if SEND not in self.broker.capabilities:
            raise ControlError("This AI Fill Connector cannot send results yet; load the updated connector in "
                               "Photoshop and reconnect it")
        layer = np.ascontiguousarray(layer_rgba, dtype=np.uint8)
        if layer.ndim != 3 or layer.shape[2] != 4:
            raise ValueError("the result layer must be RGBA")
        height, width = layer.shape[:2]
        left, top, right, bottom = (int(m) for m in margins)
        if not 0 < width * height <= MAX_PIXELS:
            raise ControlError("The result is larger than Photoshop transfers allow (40 megapixels)")
        source = _document(doc)
        if (source["width"], source["height"]) != (width - left - right, height - top - bottom):
            raise ControlError(f"the document was {source['width']}x{source['height']} at Get Image but the result "
                               f"started from {width - left - right}x{height - top - bottom}: get the picture again")
        params = {"doc": {key: source[key] for key in ("index", "name", "width", "height", "marker", "capture")},
                  "margins": [left, top, right, bottom], "width": width, "height": height, "name": name,
                  "bytes": layer.nbytes}

        def prepare(job):
            job.blob("layer").write_bytes(layer.tobytes())

        def finish(job, result):
            if not isinstance(result, dict) or result.get("sent") is not True:
                raise ControlError("Photoshop did not confirm the result; inspect the document before sending again")
            return {"layer": result.get("layer"), "document": result.get("document") or source["name"],
                    "width": width, "height": height}

        return self.broker.execute("expand", params, prepare=prepare, finish=finish)

    def send_selection(self, mask, doc):
        """Make `mask` (L, 0..255, the document's size) the selection of the document of Get Image, as one history
        step. The panel renews the Get Image (a selection changes the history), so `doc` gets the new marker."""
        if SELECTION not in self.broker.capabilities:
            raise ControlError("This AI Fill Connector cannot set selections yet; install AI Fill Connector 0.4.0 "
                               "or newer in Photoshop and reconnect it")
        values = np.ascontiguousarray(mask, dtype=np.uint8)
        if values.ndim != 2:
            raise ValueError("the selection must be one channel")
        height, width = values.shape
        source = _document(doc)
        if (source["width"], source["height"]) != (width, height):
            raise ControlError(f"the document was {source['width']}x{source['height']} at Get Image but the selection "
                               f"is {width}x{height}: get the picture again")
        params = {"doc": {key: source[key] for key in ("index", "name", "width", "height", "marker", "capture")},
                  "width": width, "height": height, "bytes": values.nbytes}

        def prepare(job):
            job.blob("mask").write_bytes(values.tobytes())

        def finish(job, result):
            if not isinstance(result, dict) or result.get("sent") is not True or not isinstance(result.get("marker"), str):
                raise ControlError("Photoshop did not confirm the selection")
            doc["marker"] = result["marker"]
            return {"document": result.get("document") or source["name"], "width": width, "height": height}

        return self.broker.execute("selection", params, prepare=prepare, finish=finish)
