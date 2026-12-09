"""Photoshop connection: pairing broker, server wiring, Get Image, Send Result and the plugin's fixed address.

Host-free: never connects to desktop Photoshop. The broker tests are copied from shp-portrait-tools.
"""

from concurrent.futures import ThreadPoolExecutor
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from shp_ai_fill import launcher as L
from shp_ai_fill import photoshop_bridge as PSB
from shp_ai_fill import server as C
from shp_ai_fill.shared.photocraft import ControlError
from shp_ai_fill.shared.photoshop import Broker, CHUNK, CredentialStore, PROTOCOL, handle_http

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "photoshop"


class MemoryStore:
    def __init__(self):
        self.value = None

    def load(self):
        return self.value

    def save(self, value):
        self.value = value

    def clear(self):
        self.value = None


def paired(**kwargs):
    broker = Broker(MemoryStore(), **kwargs)
    token = broker.pair(broker.pairing_code()["code"])["token"]
    broker.hello("test-session", PROTOCOL)
    return broker, token


def poll(test, broker):
    end = time.monotonic() + 2
    while time.monotonic() < end:
        result = broker.poll()
        if result:
            return result
        time.sleep(.002)
    test.fail("No Photoshop command was queued")


class BrokerTests(unittest.TestCase):
    def test_pairing_expires_is_rate_limited_and_revoke_invalidates(self):
        clock = [0]
        broker, token = paired(clock=lambda: clock[0])
        self.assertTrue(broker.authorize("Bearer " + token))
        code = broker.pairing_code()["code"]
        clock[0] = 121
        with self.assertRaisesRegex(ValueError, "fresh pairing"):
            broker.pair(code)
        code = broker.pairing_code()["code"]
        for _ in range(5):
            with self.assertRaisesRegex(ValueError, "Incorrect"):
                broker.pair("wrong")
        with self.assertRaisesRegex(ValueError, "fresh pairing"):
            broker.pair(code)
        broker.revoke()
        self.assertFalse(broker.authorize("Bearer " + token))
        self.assertIsNone(broker.session)
        self.assertIsNone(broker.store.value)

    def test_bounded_ordered_upload_and_no_replay_after_delivery(self):
        broker, _ = paired(timeout=2)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(broker.execute, "capture", {},
                                 finish=lambda job, result: job.blob("pixels").read_bytes())
            command = poll(self, broker)
            self.assertIsNone(broker.poll())
            rid = command["request"]
            with self.assertRaisesRegex(ControlError, "already"):
                broker.execute("capture", {})
            broker.upload(rid, "pixels", 0, b"abc")
            for name, offset, data in (("../outside", 0, b"x"), ("pixels", 0, b"x"),
                                       ("pixels", 3, b"x" * (CHUNK + 1))):
                with self.assertRaises(ValueError):
                    broker.upload(rid, name, offset, data)
            broker.upload(rid, "pixels", 3, b"def")
            broker.reply(rid, {"result": {}})
            self.assertEqual(future.result(), b"abcdef")
        self.assertEqual(broker.request_status(rid)["state"], "completed")
        self.assertIsNone(broker.poll())
        with self.assertRaises(ValueError):
            broker.reply(rid, {"result": {}})

    def test_timeout_and_session_restart_are_uncertain_not_requeued(self):
        broker, _ = paired(timeout=.03)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(broker.execute, "status", {})
            rid = poll(self, broker)["request"]
            with self.assertRaisesRegex(ControlError, "NOT replayed"):
                future.result()
        self.assertEqual(broker.request_status(rid)["state"], "uncertain")
        self.assertIsNone(broker.poll())
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(broker.execute, "capture", {})
            poll(self, broker)
            broker.hello("new-session", PROTOCOL)
            with self.assertRaisesRegex(ControlError, "restarted"):
                future.result()

    def test_http_rejects_browser_origin_bad_host_and_missing_auth(self):
        broker, token = paired()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, code, body, content_type):
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                handle_http(self, broker)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def get(connect_host="127.0.0.1", **headers):
                connection = http.client.HTTPConnection(connect_host, server.server_port, timeout=2)
                try:
                    connection.request("GET", "/api/photoshop/poll", headers=headers)
                    response = connection.getresponse()
                    return response.status, response.read()
                finally:
                    connection.close()

            headers = {"Authorization": "Bearer " + token, "X-SHP-Session": "test-session"}
            self.assertEqual(get()[0], 401)
            self.assertEqual(get(**headers, Origin="http://evil.example")[0], 403)
            self.assertEqual(get(**headers, Host="evil.example")[0], 403)
            self.assertEqual(get(**headers, Host=f"localhost.evil.example:{server.server_port}")[0], 403)
            self.assertEqual(get(**headers, Host=f"localhost:{server.server_port}"), (200, b"null"))
            self.assertEqual(get(Authorization="Bearer " + token)[0], 400)
            self.assertEqual(get(**headers), (200, b"null"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_dpapi_credential_is_encrypted_and_user_round_trips(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CredentialStore(Path(directory) / "credential")
            token = "secret-token-test"
            store.save(token)
            self.assertNotIn(token.encode(), store.path.read_bytes())
            self.assertEqual(store.load(), token)
            store.path.write_bytes(b"corrupt")
            with self.assertRaises(ControlError):
                store.load()
            store.clear()
            self.assertIsNone(store.load())


class ServerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.broker, self.token = paired(timeout=2)
        for target, value in (("CONNECTION_FILE", Path(temp.name) / "connection.json"),
                              ("PHOTOSHOP_AVAILABLE", True),
                              ("PHOTOSHOP", {"broker": self.broker, "bridge": None}),
                              ("STATE", {"img": None, "seq": 0, "job": C.X.Job(), "thread": None, "imgs": {}})):
            patcher = patch.object(C, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        C.api_connection({"connection": "photoshop"})

    def serve(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), C.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join()
        self.addCleanup(stop)
        return server

    def request(self, server, method, route, value=None, headers=None):
        connection = http.client.HTTPConnection(*server.server_address, timeout=3)
        try:
            body = json.dumps(value).encode() if value is not None else None
            connection.request(method, route, body, headers or {})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_pairing_routes_need_the_page_and_revoke_forgets_the_panel(self):
        server = self.serve()
        origin = f"http://127.0.0.1:{server.server_port}"
        self.assertEqual(self.request(server, "POST", "/api/connection/pair", {},
                                      {"Content-Type": "application/json"})[0], 403)
        code, result = self.request(server, "POST", "/api/connection/pair", {},
                                    {"Content-Type": "application/json", "Origin": origin})
        self.assertEqual(code, 200)
        self.assertEqual(result["expires_seconds"], 120)
        C.STATE.update(doc={"name": "ps"}, source_kind="photoshop")
        code, result = self.request(server, "POST", "/api/connection/revoke", {},
                                    {"Content-Type": "application/json", "Origin": origin})
        self.assertEqual((code, result), (200, {"revoked": True}))
        self.assertFalse(self.broker.authorize("Bearer " + self.token))
        self.assertIsNone(C.STATE["source_kind"])
        with patch.object(C, "PHOTOSHOP_AVAILABLE", False), self.assertRaisesRegex(ValueError, "only available"):
            C.api_photoshop_pair({})

    def test_status_round_trip_while_the_page_request_holds_the_lock(self):
        server = self.serve()
        headers = {"Authorization": "Bearer " + self.token, "X-SHP-Session": "test-session"}
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.request, server, "POST", "/api/pc/status", {},
                                 {"Content-Type": "application/json"})
            deadline, job = time.monotonic() + 2, None
            while job is None and time.monotonic() < deadline:
                code, job = self.request(server, "GET", "/api/photoshop/poll", headers=headers)
                self.assertEqual(code, 200)
                if job is None:
                    time.sleep(.002)
            self.assertEqual(job["kind"], "status")
            self.assertTrue(C.LOCK.locked())
            doc = {"index": 3, "name": "Portrait.psd", "width": 40, "height": 30}
            code, reply = self.request(server, "POST", "/api/photoshop/reply",
                                       {"request": job["request"], "value": {"result": {"doc": doc}}},
                                       {**headers, "Content-Type": "application/json"})
            self.assertEqual((code, reply["accepted"]), (200, True))
            self.assertEqual(future.result(), (200, {"connected": True, "doc": doc}))

    def test_panel_requests_are_not_user_work(self):
        class Owner:
            def work(self, path):
                raise AssertionError(f"{path} was counted as work")
        server = self.serve()
        server.owner = Owner()
        headers = {"Authorization": "Bearer " + self.token, "X-SHP-Session": "test-session",
                   "Content-Type": "application/json"}
        code, result = self.request(server, "POST", "/api/photoshop/hello",
                                    {"session": "test-session", "protocol": PROTOCOL, "capabilities": []}, headers)
        self.assertEqual(code, 200)
        self.assertEqual(result["protocol"], PROTOCOL)

    def test_disconnected_panel_is_reported_without_sending_a_command(self):
        self.broker.last_seen = -100
        with patch.object(self.broker, "execute", side_effect=AssertionError("no command expected")):
            status = C.api_pc_status({})
            setup = C.setup_photocraft()
        self.assertFalse(status["connected"])
        self.assertIn("AI Fill Connector", status["message"])
        self.assertFalse(setup["connected"])
        self.assertIn("pair it", setup["message"])

    def panel(self, pixels, doc, *, size=None):
        """Answer one capture command the way the AI Fill Connector does."""
        job = poll(self, self.broker)
        self.assertEqual(job["kind"], "capture")
        data = pixels.tobytes()[:size]
        for offset in range(0, len(data), CHUNK):
            self.broker.upload(job["request"], "pixels", offset, data[offset:offset + CHUNK])
        self.broker.reply(job["request"], {"result": {"doc": doc}})

    def document(self, width, height):
        return {"index": 7, "name": "Portrait 1.psd", "width": width, "height": height, "mode": "RGBColorMode",
                "depth": 16, "profile": "Adobe RGB (1998)", "marker": "[7]", "capture": "123-abc"}

    def get(self, picture):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(C.api_fetch, {})
            self.panel(picture, self.document(*picture.size))
            return future.result()

    def test_get_image_loads_the_srgb_copy(self):
        from PIL import Image
        self.broker.hello("test-session", PROTOCOL, [PSB.CAPTURE])
        picture = Image.new("RGB", (40, 30), (200, 120, 40))
        picture.putpixel((0, 0), (1, 2, 3))
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(C.api_fetch, {})
            self.panel(picture, self.document(40, 30))
            result = future.result()
        self.assertEqual((result["source_kind"], result["width"], result["height"]), ("photoshop", 40, 30))
        self.assertEqual(result["pc_doc"]["name"], "Portrait 1.psd")
        self.assertEqual(C.STATE["source_kind"], "photoshop")
        self.assertEqual(list(C.STATE["img"].getdata()), list(picture.getdata()))
        C.api_connection({"connection": "photocraft"})
        self.assertIsNone(C.STATE["source_kind"])

    def test_incomplete_or_invalid_capture_leaves_the_loaded_picture(self):
        from PIL import Image
        self.broker.hello("test-session", PROTOCOL, [PSB.CAPTURE])
        C.STATE["img"] = sentinel = object()
        picture = Image.new("RGB", (40, 30))
        for doc, size, message in ((self.document(40, 30), 100, "incomplete"),
                                   ({**self.document(40, 30), "width": 0}, None, "invalid picture size"),
                                   ({**self.document(40, 30), "capture": "../x"}, None, "invalid document")):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(C.api_fetch, {})
                self.panel(picture, doc, size=size)
                with self.assertRaisesRegex(ControlError, message):
                    future.result()
        self.assertIs(C.STATE["img"], sentinel)

    def test_send_result_hands_the_layer_and_signed_margins_to_the_panel(self):
        import numpy as np
        from PIL import Image
        self.broker.hello("test-session", PROTOCOL, [PSB.CAPTURE, PSB.SEND])
        self.get(Image.new("RGB", (40, 30)))
        layer = np.zeros((34, 50, 4), np.uint8)  # grow left 12 and bottom 6, crop right 2 and top 2
        layer[..., 0], layer[..., 3] = np.arange(50, dtype=np.uint8), 255
        C.STATE["job"].result = {"canvas": Image.new("RGB", (50, 34)), "layer": Image.fromarray(layer, "RGBA"),
                                 "margins": (12, -2, -2, 6)}
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(C.api_send_result, {})
            job = poll(self, self.broker)
            self.assertEqual(job["kind"], "expand")
            params = job["params"]
            self.assertEqual((params["margins"], params["width"], params["height"]), ([12, -2, -2, 6], 50, 34))
            self.assertEqual((params["doc"]["capture"], params["doc"]["width"]), ("123-abc", 40))
            self.assertEqual(params["name"], "SHP AI Fill Crop & Expand")
            data = b"".join(self.broker.download(job["request"], "layer", offset, 50 * 4 * 10)
                            for offset in range(0, layer.nbytes, 50 * 4 * 10))
            self.assertEqual(data, layer.tobytes())
            self.broker.reply(job["request"], {"result": {"document": "Portrait 1.psd", "layer": 12, "sent": True}})
            self.assertEqual(future.result(), {"sent": True, "layer": 12, "document": "Portrait 1.psd",
                                               "width": 50, "height": 34})

    def test_send_result_refusals(self):
        import numpy as np
        from PIL import Image
        self.broker.hello("test-session", PROTOCOL, [PSB.CAPTURE, PSB.SEND])
        self.get(Image.new("RGB", (40, 30)))
        layer = Image.fromarray(np.zeros((30, 40, 4), np.uint8), "RGBA")
        C.STATE["job"].result = {"canvas": Image.new("RGB", (40, 30)), "layer": layer, "margins": (0, 0, 0, 0),
                                 "mode": "patch"}
        with ThreadPoolExecutor(max_workers=1) as pool:  # the panel's own refusal reaches the page
            future = pool.submit(C.api_send_result, {})
            job = poll(self, self.broker)
            self.assertEqual(job["params"]["name"], "SHP AI Fill Patch Fill")
            self.broker.reply(job["request"], {"error": "The document changed since Get Image; Get Image again."})
            with self.assertRaisesRegex(ControlError, "changed since Get Image"):
                future.result()
        with patch.object(self.broker, "execute", side_effect=AssertionError("no command expected")):
            C.STATE["job"].result.update(mode="expand", margins=(1, 0, 0, 0))  # does not fit the Get Image document
            with self.assertRaisesRegex(ControlError, "get the picture again"):
                C.api_send_result({})
            self.broker.capabilities = frozenset([PSB.CAPTURE])
            with self.assertRaisesRegex(ControlError, "cannot send results yet"):
                C.api_send_result({})
            self.broker.last_seen = -100
            with self.assertRaisesRegex(ValueError, "Photoshop is disconnected"):
                C.api_send_result({})
            self.broker.last_seen = time.monotonic()
            C.api_connection({"connection": "standalone"})
            C.STATE["source_kind"] = "photoshop"
            with self.assertRaisesRegex(ValueError, "choose Photoshop"):
                C.api_send_result({})

    def test_send_selection_hands_the_mask_to_the_panel_and_renews_the_marker(self):
        import base64
        import io
        import numpy as np
        from PIL import Image
        self.broker.hello("test-session", PROTOCOL, [PSB.CAPTURE, PSB.SEND, PSB.SELECTION])
        self.get(Image.new("RGB", (40, 30)))
        mask = np.zeros((30, 40), np.uint8)
        mask[5:15, 10:30] = 255
        buffer = io.BytesIO()
        Image.fromarray(mask, "L").save(buffer, "PNG")
        request = {"seq": C.STATE["seq"], "mask": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()}
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(C.api_selection_send, request)
            job = poll(self, self.broker)
            self.assertEqual(job["kind"], "selection")
            self.assertEqual((job["params"]["width"], job["params"]["height"], job["params"]["bytes"]), (40, 30, 1200))
            self.assertEqual(job["params"]["doc"]["marker"], "[7]")
            data = b"".join(self.broker.download(job["request"], "mask", offset, 400) for offset in range(0, 1200, 400))
            self.assertEqual(data, mask.tobytes())
            self.broker.reply(job["request"], {"result": {"document": "Portrait 1.psd", "sent": True, "marker": "[8]"}})
            self.assertEqual(future.result(), {"sent": True, "document": "Portrait 1.psd", "width": 40, "height": 30})
        self.assertEqual(C.STATE["doc"]["marker"], "[8]")  # a later Send Result of this Get still fits
        self.broker.capabilities = frozenset([PSB.CAPTURE, PSB.SEND])
        with patch.object(self.broker, "execute", side_effect=AssertionError("no command expected")):
            with self.assertRaisesRegex(ControlError, "Connector 0.4.0"):
                C.api_selection_send(request)

    def test_panel_without_get_image_is_asked_to_update(self):
        with patch.object(self.broker, "execute", side_effect=AssertionError("no command expected")):
            with self.assertRaisesRegex(ControlError, "updated connector"):
                C.api_fetch({})
        self.broker.last_seen = -100
        with self.assertRaisesRegex(ValueError, "Open the AI Fill Connector"):
            C.api_fetch({})


class PluginTests(unittest.TestCase):
    def test_plugin_talks_only_to_ai_fill_default_port(self):
        manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
        source = (PLUGIN / "main.js").read_text(encoding="utf-8")
        base = re.search(r'const BASE = "([^"]+)";', source).group(1)
        self.assertEqual(base, f"http://localhost:{L.DEFAULT_PORTS[L.MODULE]}/api/photoshop/")
        self.assertEqual(manifest["requiredPermissions"]["network"]["domains"],
                         [f"http://localhost:{L.DEFAULT_PORTS[L.MODULE]}"])
        self.assertEqual(manifest["id"], "shp.ai-fill.connector")  # not Portrait Tools' shp.skin-tools.connector

    def test_panel_entrypoint_and_files_match(self):
        manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
        source = (PLUGIN / "main.js").read_text(encoding="utf-8")
        entry = manifest["entrypoints"][0]["id"]
        self.assertIn(f"panels: {{{entry}: {{", source)
        self.assertTrue((PLUGIN / manifest["main"]).is_file())
        for icon in manifest["icons"] + manifest["entrypoints"][0]["icons"]:
            self.assertTrue((PLUGIN / icon["path"]).is_file(), icon["path"])
            stem, suffix = icon["path"].rsplit(".", 1)
            self.assertTrue((PLUGIN / f"{stem}@2x.{suffix}").is_file(), icon["path"])

    def test_package_for_the_manifest_version_matches_the_source(self):
        """plugins/releases/<version>/ holds the .ccx made by UXP Developer Tool (Package) from plugins/photoshop:
        after changing the plugin, raise its version and package it again."""
        import zipfile
        manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
        package = PLUGIN.parent / "releases" / manifest["version"] / f"{manifest['id']}_PS.ccx"
        self.assertTrue(package.is_file(), f"package {package} is missing")
        def same_lines(name, data):  # a checkout may have CRLF where the package has LF, or the other way
            return data if name.endswith(".png") else data.replace(b"\r\n", b"\n")

        sources = {path.relative_to(PLUGIN).as_posix(): path.read_bytes()
                   for path in PLUGIN.rglob("*") if path.is_file()}
        with zipfile.ZipFile(package) as archive:
            packed = {item.filename: archive.read(item) for item in archive.infolist() if not item.is_dir()}
        self.assertEqual(sorted(packed), sorted(sources))
        for name, data in packed.items():
            if name != "manifest.json":
                self.assertEqual(same_lines(name, data), same_lines(name, sources[name]), name)
        # The packaged manifest names its one host as an object instead of a list.
        self.assertEqual(json.loads(packed["manifest.json"]), {**manifest, "host": manifest["host"][0]})

    def test_protocol_version_matches_the_server(self):
        source = (PLUGIN / "protocol.js").read_text(encoding="utf-8")
        self.assertIn(f"const VERSION = {PROTOCOL}, CHUNK = {CHUNK}", source.replace("2 * 1024 * 1024", str(CHUNK)))


if __name__ == "__main__":
    unittest.main()
