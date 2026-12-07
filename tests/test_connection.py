"""Connection choice: PhotoCraft or Photoshop (Get/Send through the editor) or Standalone (local files only)."""

import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image

from shp_ai_fill import server as C


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target, value in (("CONNECTION_FILE", self.root / "connection.json"),
                              ("STATE", {"img": None, "seq": 0, "job": C.X.Job(), "thread": None, "imgs": {}})):
            patcher = patch.object(C, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_defaults_to_photocraft_and_persists_choice(self):
        self.assertEqual(C.api_connection({})["connection"], "photocraft")
        self.assertEqual(C.api_connection({"connection": "standalone"})["connection"], "standalone")
        self.assertEqual(json.loads(C.CONNECTION_FILE.read_text()), {"connection": "standalone"})
        self.assertEqual(C.api_connection({})["connection"], "standalone")
        with self.assertRaisesRegex(ValueError, "photocraft, photoshop or standalone"):
            C.api_connection({"connection": "lightroom"})
        with patch.object(C, "PHOTOSHOP_AVAILABLE", False):
            self.assertFalse(C.api_connection({})["photoshop_available"])
            with self.assertRaisesRegex(ValueError, "only available on Windows"):
                C.api_connection({"connection": "photoshop"})
        self.assertEqual(C.connection(), "standalone")
        C.CONNECTION_FILE.write_text("not json")
        self.assertEqual(C.connection(), "photocraft")

    def test_change_refused_while_generating(self):
        with patch.object(C, "running", return_value=True):
            with self.assertRaisesRegex(ValueError, "running generation"):
                C.api_connection({"connection": "standalone"})
        self.assertFalse(C.CONNECTION_FILE.exists())

    def test_standalone_refuses_editor_calls_before_touching_the_picture(self):
        C.api_connection({"connection": "standalone"})
        self.assertEqual(C.api_pc_status({})["code"], "standalone")
        C.STATE["img"] = sentinel = object()
        with patch.object(C.PCB, "Bridge") as bridge:
            with self.assertRaisesRegex(ValueError, "Standalone has no PhotoCraft"):
                C.api_fetch({})
            C.STATE["job"].result = {"layer": Image.new("RGBA", (4, 4)), "margins": (0, 0, 0, 0)}
            C.STATE["doc"] = {"name": "doc"}
            with self.assertRaisesRegex(ValueError, "Standalone has no PhotoCraft"):
                C.api_send({})
            bridge.assert_not_called()
        self.assertIs(C.STATE["img"], sentinel)

    def test_switching_drops_photocraft_binding_and_local_save_works(self):
        source = self.root / "portrait.png"
        Image.new("RGB", (64, 64), (10, 20, 30)).save(source)
        with patch.object(C, "bridge") as bridge:
            bridge.return_value.fetch.return_value = (source, {"name": "PC image"})
            loaded = C.api_fetch({})
        self.assertEqual(loaded["source_kind"], "photocraft")
        C.STATE["job"].result = {"canvas": Image.new("RGB", (64, 64)), "layer": Image.new("RGBA", (64, 64)),
                                 "margins": (0, 0, 0, 0)}
        C.api_connection({"connection": "standalone"})
        self.assertIsNone(C.STATE["doc"])
        self.assertIsNone(C.STATE["source_kind"])
        with self.assertRaisesRegex(ValueError, "Get Image again"):
            C.api_send_result({})
        C.api_load({"path": str(source)})
        C.STATE["job"].result = {"canvas": Image.new("RGB", (64, 64)), "layer": Image.new("RGBA", (64, 64)),
                                 "margins": (0, 0, 0, 0)}
        saved = C.api_send_result({})
        self.assertEqual(Path(saved["path"]).name, "portrait_shpcrop_001.png")

    def test_connection_route_requires_same_origin(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), C.Handler)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            body = json.dumps({"connection": "standalone"}).encode()
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(base + "/api/connection", body, {"Content-Type": "application/json",
                                                                  "Origin": "http://untrusted.invalid"}), timeout=5)
            self.assertEqual(error.exception.code, 403)
            self.assertFalse(C.CONNECTION_FILE.exists())
            with urlopen(Request(base + "/api/connection", body, {"Content-Type": "application/json",
                                                                  "Origin": base}), timeout=5) as response:
                self.assertEqual(json.load(response)["connection"], "standalone")
        finally:
            server.shutdown()
            server.server_close()
            worker.join()

    def test_watch_folder_routes_are_gone(self):
        self.assertFalse(any("watch" in route for route in C.ROUTES))
        page = (Path(C.__file__).parent / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("watch-folder", page)
        self.assertIn('id="xConnection"', page)


if __name__ == "__main__":
    unittest.main()
