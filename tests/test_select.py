"""Select: SAM 3 prompts, graph, status, detection and the server routes (no ComfyUI: a fake client)."""

import base64
import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from shp_ai_fill import expand as X
from shp_ai_fill import segment as SAM
from shp_ai_fill import server as S


def png_data(image):
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def sam_info(models=(SAM.MODEL,)):
    info = {node: {"input": {"required": {}}} for node in SAM.REQUIRED_NODES}
    info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"] = [list(models)]
    return info


class FakeComfy:
    def __init__(self, mask):
        self.mask, self.uploads, self.graphs = mask, [], []

    def object_info(self):
        return sam_info()

    def upload(self, png, name):
        self.uploads.append(name)
        return name

    def queue(self, graph, client):
        self.graphs.append(graph)
        return "sam"

    def wait(self, *args):
        return {"out": {"images": [{"filename": "mask.png"}]}}

    def view(self, info):
        return X._png(self.mask)


class SegmentTests(unittest.TestCase):
    def test_every_prompt_part_asks_for_all_matches(self):
        self.assertEqual(SAM.prompt_text("tattoo"), f"tattoo:{SAM.MAX_DETECTIONS}")
        self.assertEqual(SAM.prompt_text(" tattoo , text:3,(face): 1 ,,"), f"tattoo:{SAM.MAX_DETECTIONS}, text:3, face: 1")
        for empty in ("", " , ", "()"):
            with self.assertRaisesRegex(X.ExpandError, "type what to select"):
                SAM.prompt_text(empty)

    def test_graph_uses_the_checkpoint_clip_and_detector(self):
        graph = SAM.build_graph("in.png", "tattoo", "sam.safetensors", 0.4)
        for nid, node in graph.items():
            for value in node["inputs"].values():
                if isinstance(value, list):
                    self.assertIn(value[0], graph, (nid, value))
        self.assertEqual(graph["2"]["inputs"], {"ckpt_name": "sam.safetensors"})
        self.assertEqual(graph["3"]["inputs"], {"clip": ["2", 1], "text": f"tattoo:{SAM.MAX_DETECTIONS}"})
        detect = graph["4"]["inputs"]
        self.assertEqual((detect["model"], detect["image"], detect["conditioning"], detect["threshold"],
                          detect["individual_masks"]), (["2", 0], ["1", 0], ["3", 0], 0.4, False))
        self.assertEqual(graph["out"]["inputs"]["images"], ["5", 0])

    def test_status_reports_nodes_model_and_lists_sam_checkpoints(self):
        info = sam_info(("flux.safetensors", "sam3_fp16.safetensors", SAM.MODEL))
        result = SAM.status(info=info)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(result["models"], [SAM.MODEL, "sam3_fp16.safetensors"])
        self.assertIn("is not installed", SAM.status("other.safetensors", info=info)["message"])
        del info["SAM3_Detect"]
        self.assertIn("lacks the nodes: SAM3_Detect", SAM.status(info=info)["message"])
        self.assertFalse(SAM.status(url="http://127.0.0.1:9")["reachable"])

    def test_settings_are_checked(self):
        self.assertEqual(SAM.settings({"threshold": 0.3, "grow": 4, "other": 1}), {"threshold": 0.3, "grow": 4})
        for values in ({"threshold": 0}, {"threshold": True}, {"grow": -1}, {"grow": "5"}):
            with self.assertRaises(X.ExpandError):
                SAM.settings(values)

    def test_detect_binarises_resizes_grows_and_uploads_once(self):
        picture = Image.new("RGB", (80, 60), (10, 20, 30))
        small = Image.new("L", (40, 30), 0)
        small.paste(200, (10, 10, 20, 20))  # 20..40 x 20..40 at full size
        small.paste(60, (25, 5, 30, 8))  # below half: not selected
        comfy = FakeComfy(small.convert("RGB"))
        upload = {}
        with patch.object(X, "Comfy", return_value=comfy):
            mask = SAM.detect(picture, "tattoo", values={"threshold": 0.3}, upload=upload)
            grown = SAM.detect(picture, "text", values={"grow": 3}, upload=upload)
        self.assertEqual(len(comfy.uploads), 1)
        self.assertEqual([g["1"]["inputs"]["image"] for g in comfy.graphs], comfy.uploads * 2)
        self.assertEqual(comfy.graphs[0]["4"]["inputs"]["threshold"], 0.3)
        values = np.asarray(mask)
        self.assertEqual(mask.size, picture.size)
        self.assertEqual(set(np.unique(values)), {0, 255})
        self.assertEqual(values[30, 30], 255)
        self.assertEqual(values[12, 55], 0)
        self.assertGreater(np.count_nonzero(np.asarray(grown)), np.count_nonzero(values))
        self.assertEqual(np.asarray(grown)[30, 18], 255)  # grown 3 px past the left edge at x=20

    def test_detect_refuses_when_sam_is_missing(self):
        comfy = FakeComfy(Image.new("RGB", (4, 4)))
        comfy.object_info = lambda: {}
        with patch.object(X, "Comfy", return_value=comfy), self.assertRaisesRegex(X.ExpandError, "SAM3_Detect"):
            SAM.detect(Image.new("RGB", (4, 4)), "tattoo")
        self.assertEqual(comfy.uploads, [])


class ServerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        source = self.root / "pictures" / "portrait.png"
        source.parent.mkdir()
        Image.new("RGB", (40, 30), (100, 80, 60)).save(source)
        for target, value in (("CONNECTION_FILE", self.root / "connection.json"),
                              ("STATE", {"img": None, "seq": 0, "job": X.Job(), "thread": None, "imgs": {}})):
            patcher = patch.object(S, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        S.api_connection({"connection": "standalone"})
        self.loaded = S.api_load({"path": str(source)})
        self.source = source

    def test_segment_answers_a_red_mask_png_of_the_picture(self):
        found = Image.new("L", (40, 30), 0)
        found.paste(255, (5, 5, 15, 10))
        with patch.object(S.SAM, "detect", return_value=found) as detect:
            result = S.api_segment({"seq": self.loaded["seq"], "prompt": "tattoo", "threshold": 0.4, "grow": 2,
                                    "model": "sam.safetensors", "other": 1})
        args, kwargs = detect.call_args
        self.assertEqual(args[1:], ("tattoo", "sam.safetensors", {"threshold": 0.4, "grow": 2}))
        self.assertEqual(kwargs["upload"]["seq"], self.loaded["seq"])
        self.assertEqual(result["selected"], 50)
        with Image.open(io.BytesIO(base64.b64decode(result["mask"].split(",", 1)[1]))) as image:
            self.assertEqual((image.mode, image.size), ("RGBA", (40, 30)))
            np.testing.assert_array_equal(np.asarray(image.getchannel("A")), np.asarray(found))
        # the uploaded picture is reused for the same Get, not for a new one
        S.STATE["upload"]["name"] = "kept.png"
        with patch.object(S.SAM, "detect", return_value=found) as detect:
            S.api_segment({"seq": self.loaded["seq"], "prompt": "text"})
        self.assertEqual(detect.call_args.kwargs["upload"]["name"], "kept.png")

    def test_segment_refusals(self):
        with self.assertRaisesRegex(ValueError, "image changed"):
            S.api_segment({"seq": self.loaded["seq"] + 1, "prompt": "tattoo"})
        S.SEGMENT_LOCK.acquire()
        try:
            with self.assertRaisesRegex(ValueError, "already being made"):
                S.api_segment({"seq": self.loaded["seq"], "prompt": "tattoo"})
        finally:
            S.SEGMENT_LOCK.release()

        def reload(*args, **kwargs):  # a new Get while SAM runs: the old answer is dropped
            S.STATE["seq"] += 1
            return Image.new("L", (40, 30))
        with patch.object(S.SAM, "detect", side_effect=reload), self.assertRaisesRegex(ValueError, "image changed"):
            S.api_segment({"seq": self.loaded["seq"], "prompt": "tattoo"})

    def test_segment_runs_outside_the_page_lock(self):
        self.assertIn("/api/segment", S.NO_LOCK)
        self.assertIn("/api/segment/status", S.ROUTES)
        self.assertNotIn("/api/selection/send", S.NO_LOCK)

    def test_local_selection_is_saved_as_a_numbered_mask_beside_the_picture(self):
        mask = Image.new("RGBA", (40, 30), (0, 0, 0, 0))
        mask.paste((255, 60, 90, 255), (10, 10, 30, 20))
        result = S.api_selection_send({"seq": self.loaded["seq"], "mask": png_data(mask), "feather": 2})
        saved = Path(result["path"])
        self.assertTrue(result["saved"])
        self.assertEqual((saved.parent, saved.name), (self.source.parent, "portrait_shpmask_001.png"))
        with Image.open(saved) as image:
            values = np.asarray(image)
        self.assertEqual(image.mode, "L")
        self.assertEqual(values[0, 0], 0)
        self.assertGreater(values[15, 20], 245)
        self.assertTrue(0 < values[15, 10] < 255)  # feathered edge
        second = S.api_selection_send({"seq": self.loaded["seq"], "mask": png_data(mask)})
        self.assertEqual(Path(second["path"]).name, "portrait_shpmask_002.png")
        with self.assertRaisesRegex(ValueError, "image changed"):
            S.api_selection_send({"seq": self.loaded["seq"] + 1, "mask": png_data(mask)})

    def test_editor_selection_goes_to_the_bridge(self):
        mask = Image.new("L", (40, 30))
        mask.paste(255, (1, 1, 5, 5))
        S.STATE.update(source_kind="photocraft", doc={"index": 1, "name": "doc"})
        S.api_connection({"connection": "photocraft"})
        S.STATE.update(source_kind="photocraft", doc={"index": 1, "name": "doc"})

        class Bridge:
            def send_selection(self, values, doc):
                self.values, self.doc = values, doc
                return {"document": "doc", "width": 40, "height": 30}
        bridge = Bridge()
        with patch.object(S, "bridge", return_value=bridge):
            result = S.api_selection_send({"seq": self.loaded["seq"], "mask": png_data(mask)})
        self.assertEqual(result, {"sent": True, "document": "doc", "width": 40, "height": 30})
        np.testing.assert_array_equal(bridge.values, np.asarray(mask))
        S.api_connection({"connection": "standalone"})
        S.STATE.update(source_kind="photocraft", doc={"index": 1, "name": "doc"})
        with self.assertRaisesRegex(ValueError, "choose PhotoCraft"):
            S.api_selection_send({"seq": self.loaded["seq"], "mask": png_data(mask)})


if __name__ == "__main__":
    unittest.main()
