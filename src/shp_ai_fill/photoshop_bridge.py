"""Get Image (and, later, Send Result) through the paired AI Fill Connector panel in Photoshop.

The panel reads a temporary 8-bit sRGB copy of the active document (Photoshop does the colour conversion) and
uploads it as packed RGB through the broker (`shared/photoshop.py`). The document itself is never converted.
"""

from pathlib import Path

from PIL import Image

from shp_ai_fill.shared.photocraft import ControlError
from shp_ai_fill.shared.photoshop import IDENTIFIER, MAX_PIXELS

CAPTURE = "capture-srgb8-v1"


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
