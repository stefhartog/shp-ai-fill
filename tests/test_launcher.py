"""Launcher configuration, supervisor + worker start/reuse/control and shutdown, in temporary folders only."""

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from shp_ai_fill import launcher as L
from shp_ai_fill.supervisor import external_status


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "launcher.json"

    def write(self, **values):
        self.config.write_text(json.dumps(values))

    def test_default_config_is_written_once_and_valid(self):
        self.assertTrue(L.write_default_config(self.config))
        self.config.write_text(self.config.read_text().replace("18768", "18769"))
        self.assertFalse(L.write_default_config(self.config))  # never overwrites
        config = L.read_config(self.config)
        self.assertEqual(config["ports"], {"fill": 18769})
        self.assertEqual((config["shell_port"], config["startup"]), (L.SHELL_PORT, {"fill": True}))

    def test_invalid_values_are_reported(self):
        for values, message in (({"ports": {"fill": 80}}, "'ports'"), ({"ports": {"skin": 18768}}, "'ports'"),
                                ({"shell_port": 18768}, "shell_port"), ({"startup": {"fill": 1}}, "startup"),
                                ({"comfy": "127.0.0.1:8188"}, "'comfy'"), ({"comfy_dir": "relative"}, "comfy_dir"),
                                ({"photocraft": {"port": 7878}}, "PhotoCraft")):
            self.write(**values)
            with self.assertRaisesRegex(L.LaunchError, message):
                L.read_config(self.config)
        self.config.write_text("[]")
        with self.assertRaisesRegex(L.LaunchError, "JSON object"):
            L.read_config(self.config)

    def test_service_environment_fills_defaults_and_explicit_values_win(self):
        pc = dict(port=7878, token_file=str(self.root / "t"), exchange=str(self.root / "x"),
                  read_root=str(self.root), executable=str(self.root / "pc.exe"), editor_config=str(self.root / "e"))
        comfy_dir = str(self.root / "ComfyUI")
        self.write(comfy="http://127.0.0.1:8190", comfy_dir=comfy_dir, photocraft=pc)
        config = L.read_config(self.config)
        environment = L.service_environment(config, {})
        self.assertEqual((environment["AIFILL_COMFY"], environment["AIFILL_COMFY_DIR"]), ("http://127.0.0.1:8190", comfy_dir))
        self.assertEqual(environment["SHP_PC_PORT"], "7878")
        explicit = L.service_environment(config, {"SHPC_COMFY": "http://other:1", "AIFILL_COMFY_DIR": "/x",
                                                  "SHP_PC_PORT": "9999"})
        self.assertNotIn("AIFILL_COMFY", explicit)
        self.assertEqual((explicit["AIFILL_COMFY_DIR"], explicit["SHP_PC_PORT"]), ("/x", "9999"))

    def test_external_status_reports_photocraft_and_comfy(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            status = external_status({"AIFILL_COMFY": f"http://127.0.0.1:{port}", "SHP_PC_PORT": str(free_port())})
        self.assertEqual(status["comfy"], {"reachable": True, "address": f"127.0.0.1:{port}"})
        self.assertFalse(status["photocraft"]["reachable"])
        self.assertFalse(external_status({"SHP_PC_PORT": "not a port"})["photocraft"]["reachable"])


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.cleanup_temp)
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.config = self.root / "config" / "launcher.json"
        self.shell_port, self.port = free_port(), free_port()
        self.config.parent.mkdir()
        self.config.write_text(json.dumps({"ports": {"fill": self.port}, "shell_port": self.shell_port}))
        environment = patch.dict(os.environ, {"AIFILL_DATA": str(self.data), "XDG_STATE_HOME": str(self.root / "state"),
                                              "AIFILL_COMFY": f"http://127.0.0.1:{free_port()}",
                                              "LOCALAPPDATA": str(self.root / "local"),
                                              "APPDATA": str(self.root / "roaming")})
        environment.start()
        self.addCleanup(environment.stop)
        self.pids = set()
        self.addCleanup(self.stop_servers)

    def cleanup_temp(self):
        # On Windows the venv's pythonw redirector keeps log handles until its killed child has exited.
        deadline = time.monotonic() + (15 if sys.platform == "win32" else 0)
        while True:
            try:
                return self.temp.cleanup()
            except PermissionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(.2)

    def stop_servers(self):
        for pid in self.pids:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

    def launch(self):
        result = L.launch(self.config, no_browser=True)
        self.pids.update(result["servers"].values())
        return result

    def get(self, port, path):
        with urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as response:
            data = response.read()
            return json.loads(data) if response.headers["Content-Type"] == "application/json" else data

    def post(self, path, body, port=None):
        base = f"http://127.0.0.1:{port or self.shell_port}"
        request = Request(base + path, json.dumps(body).encode(),
                          {"Origin": base, "Content-Type": "application/json", "X-SHP-Control": "1"})
        with urlopen(request, timeout=60) as response:
            return json.load(response)

    def running(self):
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline:
            state = self.get(self.shell_port, "/api/status")["modules"]["fill"]
            if state["phase"] == "running":
                return state
            if state["phase"] == "error":
                self.fail(state)
            time.sleep(.1)
        self.fail("AI Fill did not start")

    def test_start_reuse_control_and_native_quit(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = executor.map(lambda _: self.launch(), range(2))
        self.assertEqual(first["servers"], second["servers"])  # concurrent clicks start one supervisor
        state = self.running()
        health = self.get(self.port, "/api/health")
        self.assertEqual((health["application"], health["module"]), ("shp-ai-fill", "fill"))
        self.assertEqual(health["data"], str(self.data.resolve()))
        self.assertEqual((health["instance"], health["owner_protocol"]), (state["instance"], 1))
        self.assertIn(b"SHP AI Fill", self.get(self.shell_port, "/"))
        self.assertIn(b'id="xConnection"', self.get(self.port, "/"))
        status = self.get(self.shell_port, "/api/status")
        self.assertEqual(set(status["external"]), {"photocraft", "comfy"})
        self.assertFalse(status["external"]["comfy"]["reachable"])
        with self.assertRaises(HTTPError) as raised:  # the owner channel needs the supervisor's token
            self.post("/api/owner/status", {}, self.port)
        self.assertEqual(raised.exception.code, 403)
        stopped = self.post("/api/modules/fill/stop", {"instance": state["instance"]})
        self.assertEqual(stopped["phase"], "stopped")
        with self.assertRaises(OSError):
            self.get(self.port, "/api/health")
        restarted = self.post("/api/modules/fill/start", {})
        self.assertEqual(restarted["phase"], "running")
        self.assertNotEqual(restarted["instance"], state["instance"])
        self.post("/api/ui/heartbeat", {"client": "desktop-test"})
        signature = {"fill": [restarted["instance"], restarted["revision"], restarted["loaded"]]}
        quit_result = self.post("/api/ui/native-quit", {"client": "desktop-test", "confirm": True,
                                                         "expected": signature})
        self.assertTrue(quit_result["draining"])
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                self.get(self.shell_port, "/api/health")
            except OSError:
                break
            time.sleep(.2)
        else:
            self.fail("Supervisor did not stop")
        with self.assertRaises(OSError):
            self.get(self.port, "/api/health")

    def test_occupied_port_is_refused_and_not_stopped(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", self.shell_port))
            listener.listen()
            with self.assertRaisesRegex(L.LaunchError, "not a healthy AI Fill server"):
                L.launch(self.config, no_browser=True)


if __name__ == "__main__":
    unittest.main()
