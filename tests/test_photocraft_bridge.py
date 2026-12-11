"""AI Fill PhotoCraft send contracts against an in-memory fake. Shared transport tests live upstream."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from fake_photocraft import FakePhotoCraft
from shp_ai_fill.photocraft_bridge import Bridge
from shp_ai_fill.shared.photocraft import ControlError
from shp_ai_fill.shared.photocraft import bridge as B


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def bridge(self, **fake_options):
        b = Bridge(port=1, token_file=self.root / "no-token", exchange=self.root / "exchange", read_root=self.root)
        b.config_dir = self.root / "config"
        b.client = FakePhotoCraft(b, **fake_options)
        return b

    def test_open_uses_absolute_path_in_gui_and_relative_when_headless(self):
        for headless in (False, True):
            with self.subTest(headless=headless):
                b = self.bridge(headless=headless)
                b.headless = headless
                b.client.calls.clear()
                rel = "scratch.png"
                Image.new("RGB", (4, 4)).save(b.exchange / rel)
                b._open(rel)
                method, params = next(c for c in b.client.calls if c[0] in ("app.open", "doc.open"))
                if headless:
                    self.assertEqual((method, params["path"]), ("doc.open", "exchange/scratch.png"))
                else:
                    self.assertEqual((method, params["path"]), ("app.open", str(b.exchange / rel)))

    def test_open_refuses_exchange_outside_read_root(self):
        b = self.bridge()
        b.read_root = self.root / "elsewhere"
        with self.assertRaises(ControlError):
            b._open("scratch.png")
        self.assertFalse(any(c[0] == "app.open" for c in b.client.calls))

    def test_crop_signed_margins_and_grouped_undo(self):
        b = self.bridge()
        layer = np.zeros((58, 60, 4), np.uint8)
        b.send_expand(layer, b.client.documents[0], (-4, 5, 0, 5))
        self.assertIn(("image.crop", {"x": 4, "y": -5, "width": 60, "height": 58}), b.client.calls)
        self.assertIn(("history.selectSnapshot", {"snapshot": 7}), b.client.calls)
        self.assertFalse(any(c.startswith("select.") or "layerMask" in c for c, p in b.client.calls))
        self.assertEqual(b.client.active, 1)
        self.assertEqual(list(b.exchange.iterdir()), [])

    def test_failed_send_cleans_scratch_and_reports_error(self):
        b = self.bridge(fail_copy=True)
        with self.assertRaisesRegex(ControlError, "copy failed"):
            b.send_expand(np.zeros((58, 64, 4), np.uint8), b.client.documents[0], (0, 5, 0, 5))
        self.assertEqual(b.client.active, 1)
        self.assertEqual(len(b.client.documents), 1)
        self.assertEqual(list(b.exchange.iterdir()), [])

    def test_selection_is_loaded_from_a_scratch_mask_document(self):
        b = self.bridge()
        mask = np.zeros((48, 64), np.uint8)
        mask[10:20, 5:30] = 255
        result = b.send_selection(mask, b.client.documents[0])
        self.assertEqual(result, {"document": "portrait:one.png", "width": 64, "height": 48})
        np.testing.assert_array_equal(b.client.files[0], mask)  # opened as a one-channel mask
        load = [c for c in b.client.calls if c[0] == "select.loadSelection"]
        self.assertEqual(load, [("select.loadSelection", {"channel": "composite", "document": 2})])
        order = [c[0] for c in b.client.calls if c[0] in ("document.activate", "select.loadSelection", "file.close")]
        self.assertEqual(order[:3], ["document.activate", "select.loadSelection", "file.close"])
        self.assertEqual((b.client.active, len(b.client.documents)), (1, 1))
        self.assertEqual(list(b.exchange.iterdir()), [])
        with self.assertRaisesRegex(ControlError, "get the picture again"):
            b.send_selection(np.zeros((40, 64), np.uint8), b.client.documents[0])


class AgentConnectionTests(unittest.TestCase):
    """PhotoCraft 0.24.1+: the ordinary window publishes agent-connection.json; AI Fill prefers it."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = self.root / "settings"
        self.settings.mkdir()
        self.documents = self.root / "Documents"
        self.token = self.settings / "agent-control.token"
        self.token.write_text("b" * 64)
        self.env = {"APPDATA": str(self.root / "appdata"), "XDG_CONFIG_HOME": str(self.root / "xdg"),
                    "PHOTOCRAFT_CONFIG_DIR": str(self.settings)}

    def publish(self, pid=4242, **extra):
        data = {"version": 1, "pid": pid, "port": 7979, "tokenFile": str(self.token), "app": "0.24.6"} | extra
        (self.settings / "agent-connection.json").write_text(json.dumps(data))

    def prefs(self, text):
        (self.settings / "config.toml").write_text("[integrations]\n" + text)

    def test_connection_needs_a_live_process_and_a_well_formed_file(self):
        self.assertIsNone(B.agent_connection(self.env, alive=lambda pid: True))
        self.publish()
        found = B.agent_connection(self.env, alive=lambda pid: pid == 4242)
        self.assertEqual((found["port"], found["token_file"], found["settings_dir"]), (7979, self.token, self.settings))
        self.assertIsNone(B.agent_connection(self.env, alive=lambda pid: False))
        for bad in ({"version": 2}, {"port": "7979"}, {"tokenFile": "relative.token"}, {"pid": 0}):
            with self.subTest(bad=bad):
                self.publish(**bad)
                self.assertIsNone(B.agent_connection(self.env, alive=lambda pid: True))
        (self.settings / "agent-connection.json").write_text("{not json")
        self.assertIsNone(B.agent_connection(self.env, alive=lambda pid: True))

    def test_agent_folders_default_set_and_closed(self):
        default = self.documents / "ArtCraft" / "Agents" / "PhotoCraft"
        self.assertEqual(B.agent_folders(self.settings, self.documents), (default, default))
        self.prefs('readRoot = ""\nwriteRoot = ""\n')
        self.assertEqual(B.agent_folders(self.settings, self.documents), (default, default))
        shared = (self.root / "Agent Files").as_posix()
        self.prefs(f'readRoot = "{shared}"\nwriteRoot = "relative"\n')
        self.assertEqual(B.agent_folders(self.settings, self.documents), (Path(shared), None))
        (self.settings / "config.toml").unlink()
        (self.settings / "preferences.json").write_text(json.dumps({"integrations": {"writeRoot": shared}}))
        self.assertEqual(B.agent_folders(self.settings, self.documents), (default, Path(shared)))

    def test_agents_enabled_from_saved_preferences(self):
        self.prefs("connectAgents = true\ncontrolPort = 7878\n")
        self.assertTrue(B.agents_enabled(self.settings))
        self.prefs("allowAgentControl = false\nconnectAgents = true\n")
        self.assertFalse(B.agents_enabled(self.settings))
        self.prefs("connectAgents = false\ncontrolPort = 7878\n")
        self.assertFalse(B.agents_enabled(self.settings))

    def test_bridge_prefers_the_open_window_and_falls_back_at_the_next_status(self):
        default = self.documents / "ArtCraft" / "Agents" / "PhotoCraft"
        configured = {"SHP_PC_PORT": "1", "SHP_PC_TOKEN_FILE": str(self.root / "own.token"),
                      "SHP_PC_EXCHANGE": str(self.root / "exchange"), "SHP_PC_READ_ROOT": str(self.root / "exchange")}
        real = B.agent_connection
        live = {"on": True}

        def connection(environ=None, alive=None):
            return real(self.env, alive=lambda pid: live["on"])

        with patch.dict(os.environ, self.env | configured), \
             patch.object(B, "_documents_dir", return_value=self.documents), \
             patch.object(B, "agent_connection", side_effect=connection):
            self.publish()
            b = Bridge()
            self.assertEqual((b.route, b.port), ("configured", 1))
            b.refresh()
            self.assertEqual((b.route, b.port, b.token_file), ("agents", 7979, self.token))
            self.assertTrue(b.client.challenge)
            self.assertEqual(b.exchange, default / "SHP AI Fill")
            self.assertTrue(b.exchange.is_dir())
            calls = []
            b.client.call = lambda method, **params: calls.append((method, params))
            b._save("file 1.png", 3)
            self.assertEqual(calls, [("app.save", {"path": "SHP AI Fill/file 1.png"})])
            # PhotoCraft closes: the next status check goes back to the configured instance.
            live["on"] = False
            b.client.call = lambda method, **params: (_ for _ in ()).throw(ControlError("down"))
            with self.assertRaises(ControlError):
                b.status()
            self.assertEqual((b.route, b.port), ("configured", 1))

    def test_differing_read_and_write_folders_are_refused(self):
        self.prefs(f'readRoot = "{(self.root / "in").as_posix()}"\nwriteRoot = "{(self.root / "out").as_posix()}"\n')
        self.publish()
        with patch.dict(os.environ, self.env), \
             patch.object(B, "agent_connection", return_value={"port": 7979, "token_file": self.token,
                                                                "settings_dir": self.settings, "app": ""}):
            b = Bridge()
            with self.assertRaisesRegex(ControlError, "read and write folders differ"):
                b.refresh()

    def test_explicit_settings_pin_the_configured_route(self):
        self.publish()
        with patch.object(B, "agent_connection", return_value={"port": 7979, "token_file": self.token,
                                                                "settings_dir": self.settings, "app": ""}):
            b = Bridge(port=1, token_file=self.root / "t", exchange=self.root / "x", read_root=self.root)
            b.refresh()
            self.assertEqual((b.route, b.port), ("configured", 1))

    def test_launch_starts_the_ordinary_app_without_control_flags(self):
        self.prefs("connectAgents = true\ncontrolPort = 7979\n")
        executable = self.root / "photocraft.exe"
        executable.touch()
        published = {"after": 2}

        def connection(environ=None, alive=None):
            published["after"] -= 1
            if published["after"] > 0:
                return None
            return {"port": 7979, "token_file": self.token, "settings_dir": self.settings, "app": ""}

        def dirs(environ=None):
            return [self.settings]

        with patch.dict(os.environ, self.env | {"PHOTOCRAFT_BIN": str(executable),
                                                "PHOTOCRAFT_CONTROL_PORT": "1"}), \
             patch.object(B, "photocraft_settings_dirs", side_effect=dirs), \
             patch.object(B, "_documents_dir", return_value=self.documents), \
             patch.object(B, "agent_connection", side_effect=connection), \
             patch.object(B.subprocess, "Popen") as popen, \
             patch("shp_ai_fill.shared.windows_process.popen_outside_job") as outside, \
             patch.object(B.time, "sleep"):
            b = Bridge()
            b.config_dir = self.root / "config"
            b.client = None
            with patch.object(Bridge, "session", return_value={}):
                result = b.launch()
            started = outside if sys.platform == "win32" else popen
            args, kwargs = started.call_args
            self.assertEqual(args[0], [str(executable)])
            self.assertFalse(any(k.startswith("PHOTOCRAFT_CONTROL") or k == "PHOTOCRAFT_CONFIG_DIR"
                                 for k in kwargs["env"]))
            self.assertEqual((result["launched"], result["route"]), (str(executable), "agents"))

    def test_launch_keeps_the_controlled_instance_when_agents_are_off(self):
        self.prefs("connectAgents = false\n")
        with patch.dict(os.environ, self.env), \
             patch.object(B, "photocraft_settings_dirs", return_value=[self.settings]), \
             patch.object(B, "agent_connection", return_value=None):
            b = Bridge()
            self.assertIsNone(b._launch_ordinary())


if __name__ == "__main__":
    unittest.main()
