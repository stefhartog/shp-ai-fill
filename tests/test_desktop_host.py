"""Shared desktop-host behaviour (tray model, module controls, quit/restart flow) against a fake platform."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from importlib.resources import files
from pathlib import Path
from unittest.mock import Mock

from shp_ai_fill.desktop.host import DesktopHost, PickerApi

RUNNING = {"phase": "running", "instance": "one", "busy": False, "loaded": True, "revision": 4, "startup_enabled": True}


def status(**fill):
    return {"modules": {"fill": dict(RUNNING, **fill)}, "external": {}, "lifecycle": {"leases": 1}}


class FakeHost(DesktopHost):
    def __init__(self, data, **kwargs):
        super().__init__("http://127.0.0.1:18760/", data, **kwargs)
        self.dialogs = Mock()
        self.dialogs.confirm.return_value = True
        self.window = Mock()
        self.connection = Mock(client="desktop-test", error=None)
        self.connection.lease_lock = Mock(__enter__=Mock(), __exit__=Mock(return_value=False))
        self.spawned, self.alive = [], []

    def own_identity(self):
        return 77, 7700

    def process_alive(self, pid, created):
        return self.alive.pop(0) if self.alive else False

    def spawn_detached(self, command, log):
        self.spawned.append(command)


class DesktopHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.host = FakeHost(Path(self.temp.name), launcher_python="pythonw.exe", launcher_config="launcher.json")

    def test_tray_model_follows_status_and_pending_actions(self):
        host = self.host
        self.assertEqual(host.module_title("fill"), "AI Fill - Disconnected")
        self.assertFalse(host.module_action_enabled("fill", "start"))
        host.update_status(status(), host.status_epoch)
        self.assertEqual(host.module_title("fill"), "AI Fill - Running")
        self.assertFalse(host.module_action_enabled("fill", "start"))
        self.assertTrue(host.module_action_enabled("fill", "stop"))
        host.update_status(status(busy=True), host.status_epoch)
        self.assertEqual(host.module_title("fill"), "AI Fill - Busy")
        self.assertFalse(host.module_action_enabled("fill", "restart"))
        host.update_status(status(phase="stopped", startup_enabled=False), host.status_epoch)
        self.assertTrue(host.module_action_enabled("fill", "start"))
        self.assertFalse(host.startup_checked("fill"))
        host.control_pending, host.pending_module = True, ("fill", "restart")
        self.assertEqual(host.module_title("fill"), "AI Fill - Restarting")
        self.assertFalse(host.module_idle("fill"))
        self.assertEqual([label for label, _ in host.window_actions()][0], "Show AI Fill")

    def test_stale_status_epoch_is_ignored(self):
        host = self.host
        epoch = host.status_epoch
        host.status_epoch += 1
        host.update_status(status(), epoch)
        self.assertEqual(host.modules, {})

    def test_module_control_retries_only_after_confirmation(self):
        host = self.host
        host.connection.control.side_effect = [
            (False, {"code": "confirmation", "error": "Image loaded", "revision": 9}),
            (True, dict(RUNNING, instance="two"))]
        host.module_worker("fill", "restart", {"instance": "one", "confirm": False, "revision": None})
        second = host.connection.control.call_args_list[1].args
        self.assertEqual(second[2], {"instance": "one", "confirm": True, "revision": 9})
        self.assertEqual(host.modules["fill"]["instance"], "two")
        self.assertFalse(host.control_pending or host.dialog_open)
        host.dialogs.confirm.return_value = False
        host.connection.control.reset_mock(side_effect=True)
        host.connection.control.return_value = (False, {"code": "confirmation", "error": "x", "revision": 1})
        host.module_worker("fill", "stop", {"instance": "two", "confirm": False, "revision": None})
        self.assertEqual(host.connection.control.call_count, 1)

    def test_quit_is_refused_while_busy_and_reload_reloads(self):
        host = self.host
        host.pending_action, host.dialog_open = "quit", True
        host.confirm_quit(status(busy=True))
        host.dialogs.confirm.assert_not_called()
        self.assertFalse(host.dialog_open)
        host.pending_action, host.dialog_open = "reload", True
        host.connection.request.return_value = status()
        host.confirm_quit(status())
        host.window.evaluate_js.assert_called_once_with("location.reload()")
        self.assertFalse(host.dialog_open)

    def test_changed_work_during_confirmation_cancels_quit(self):
        host = self.host
        host.pending_action = "quit"
        host.connection.request.return_value = status(revision=5)
        host.confirm_quit(status())
        self.assertFalse(any(call.args[0] == "/api/ui/native-quit" for call in host.connection.request.call_args_list))

    def test_restart_waits_for_drain_then_launches_once_with_both_identities(self):
        host = self.host
        host.pending_action, host.quit_signature = "restart", {"fill": ["one", 4, True]}
        host.alive = [True, False]
        host.connection.request.side_effect = [
            {"draining": True, "pid": 50, "process_identity": [50, 5000]}, {"shutdown_error": None}]
        host.native_shutdown()
        quit_body = host.connection.request.call_args_list[0].args[1]
        self.assertEqual(quit_body["expected"], {"fill": ["one", 4, True]})
        self.assertTrue(quit_body["restart"] and not quit_body["force"])
        self.assertEqual(host.spawned, [["pythonw.exe", "-m", "shp_ai_fill.launcher", "--config", "launcher.json",
                                         "--wait-for-exit", "50", "5000", "--wait-for-exit", "77", "7700"]])
        self.assertTrue(host.quitting)
        host.window.destroy.assert_called_once()

    def test_restart_not_admitted_launches_nothing(self):
        host = self.host
        host.pending_action = "restart"
        host.connection.request.return_value = {"draining": False, "others": 1}
        host.native_shutdown()
        self.assertEqual(host.spawned, [])
        self.assertFalse(host.quitting)

    def test_picker_api_exposes_only_pickers_and_zoom_and_blocks_while_a_dialog_is_open(self):
        host = self.host
        picks = {"image": Path("C:/a.png"), "images": [Path("C:/a.png"), Path("C:/b.png")], "folder": Path("C:/dir")}
        seen = []

        class Fake:
            def __init__(self, window):
                seen.append(window)

            def image(self):
                return picks["image"]

            def images(self):
                return picks["images"]

            def folder(self):
                return picks["folder"]

        host.picker_factory = Fake
        api = PickerApi(host)
        self.assertEqual(sorted(name for name in dir(api) if not name.startswith("_")),
                         ["get_zoom", "pick_folder", "pick_image", "pick_images", "set_zoom"])
        self.assertEqual(api.pick_image(), str(picks["image"]))
        self.assertEqual(api.pick_images(), [str(path) for path in picks["images"]])
        self.assertEqual(api.pick_folder(), str(picks["folder"]))
        self.assertTrue(all(window is host.window for window in seen))
        self.assertFalse(host.dialog_open)
        host.dialog_open = True  # a tray dialog is already open: no second modal
        self.assertIsNone(api.pick_image())
        host.dialog_open = False
        Fake.image = lambda self: None
        self.assertIsNone(api.pick_image())
        Fake.folder = lambda self: (_ for _ in ()).throw(OSError("dialog failed"))
        self.assertIsNone(api.pick_folder())
        self.assertFalse(host.dialog_open)

    @unittest.skipUnless(shutil.which("node"), "Node.js is unavailable")
    def test_page_uses_the_js_bridge_picker(self):
        html = files("shp_ai_fill.ui").joinpath("index.html").read_text(encoding="utf-8")
        code = re.search(r"function desktopPicker\(\) \{.*?\n\}\n", html, re.S)[0]
        script = """
const assert = require('node:assert/strict');
const bridge = {pick_image: async () => 'C:/a.png'};
let top = {pywebview: {api: bridge}};
const window = {get top(){ return top; }};
""" + code + """
(async () => {
  assert.equal(await desktopPicker().pick_image(), 'C:/a.png');
  top = {};
  assert.equal(desktopPicker(), null);
  top = {get pywebview(){ throw new Error('cross-origin'); }};
  assert.equal(desktopPicker(), null);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        result = subprocess.run([shutil.which("node"), "-"], input=script, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_window_geometry_keeps_the_normal_size_and_remembers_maximized(self):
        host = self.host
        host.window = Mock(width=1200, height=800, x=40, y=30)
        host.save_geometry()
        saved = json.loads((host.data / "window.json").read_text())
        self.assertEqual(saved, {"width": 1200, "height": 800, "x": 40, "y": 30, "maximized": False})
        # Maximized: the normal size stays, only the flag changes, whatever the window reports meanwhile.
        host.window_state = "maximized"
        host.window.width, host.window.height, host.window.x, host.window.y = 2560, 1400, -8, -8
        host.save_geometry()
        saved = json.loads((host.data / "window.json").read_text())
        self.assertEqual(saved, {"width": 1200, "height": 800, "x": 40, "y": 30, "maximized": True})
        # Minimized: nothing is captured (Windows reports off-screen coordinates).
        host.window_state = "minimized"
        host.window.x = host.window.y = -32000
        host.save_geometry()
        self.assertTrue(json.loads((host.data / "window.json").read_text())["maximized"])
        # A fresh host reopens maximized with the remembered normal size.
        fresh = FakeHost(host.data)
        fresh.load_geometry()
        self.assertEqual(fresh.window_state, "maximized")
        self.assertEqual((fresh.geometry["width"], fresh.geometry["x"]), (1200, 40))

    def test_interface_zoom_is_validated_applied_and_saved_with_the_geometry(self):
        host = self.host
        host.window = Mock(width=1200, height=800, x=40, y=30)
        host.apply_zoom = Mock()
        api = PickerApi(host)
        self.assertEqual(api.get_zoom(), {"zoom": 1.0, "levels": [0.8, 0.9, 1.0, 1.1, 1.25]})
        host.save_geometry()
        self.assertNotIn("zoom", json.loads((host.data / "window.json").read_text()))  # 100% is not written
        self.assertEqual(api.set_zoom(0.9), 0.9)
        host.apply_zoom.assert_called_once_with(0.9)
        self.assertEqual(json.loads((host.data / "window.json").read_text())["zoom"], 0.9)
        for bad in (0.5, "big", None, 2):
            self.assertEqual(api.set_zoom(bad), 0.9)
        self.assertEqual(host.apply_zoom.call_count, 1)
        fresh = FakeHost(host.data)
        fresh.load_geometry()
        self.assertEqual((fresh.zoom, fresh.geometry["width"]), (0.9, 1200))
        self.assertNotIn("zoom", fresh.geometry)
        # A bad saved zoom is ignored without losing the window size.
        (host.data / "window.json").write_text(json.dumps({"width": 900, "height": 700, "zoom": 3}))
        fresh = FakeHost(host.data)
        fresh.load_geometry()
        self.assertEqual((fresh.zoom, fresh.geometry["width"]), (1.0, 900))
        # A failing engine call is reported, and the level is still kept.
        host.apply_zoom.side_effect = RuntimeError("gone")
        host.message = Mock()
        self.assertEqual(api.set_zoom(1.1), 1.1)
        host.message.assert_called_once()

    def test_show_never_unmaximizes_and_undoes_only_a_minimize(self):
        host = self.host
        host.raise_window = Mock()
        for state, maximized, expected in (("maximized", True, []), ("normal", False, []),
                                           ("minimized", True, ["maximize"]), ("minimized", False, ["restore"])):
            host.window = Mock()
            host.window_state, host.geometry = state, {"maximized": maximized}
            host.show()
            host.window.show.assert_called_once()
            called = [name for name in ("maximize", "restore") if getattr(host.window, name).called]
            self.assertEqual(called, expected, state)

    def test_page_address_trusted_origins_and_following_the_worker(self):
        host = self.host
        host.connection.request.return_value = {"ports": {"fill": 18765}}
        self.assertEqual(host.resolve_page(), "http://127.0.0.1:18765")
        self.assertTrue(host.trusted_origin("http://127.0.0.1:18760"))
        self.assertTrue(host.trusted_origin("http://127.0.0.1:18765"))
        self.assertFalse(host.trusted_origin("http://127.0.0.1:9999"))
        host.update_status(status(instance="one"), host.status_epoch)
        host.window.load_url.assert_not_called()  # the status page moves on to the page by itself
        host.update_status(status(instance="one"), host.status_epoch)
        host.window.load_url.assert_not_called()
        host.update_status(status(instance="two"), host.status_epoch)  # restarted: back to the status page
        host.window.load_url.assert_called_once_with("http://127.0.0.1:18760/")
        host.update_status(status(phase="stopped", instance="two"), host.status_epoch)
        self.assertEqual(host.window.load_url.call_count, 2)
        host.update_status(status(phase="stopped", instance="two"), host.status_epoch)
        self.assertEqual(host.window.load_url.call_count, 2)
        host.connection.request.side_effect = OSError("down")
        host.message = Mock()
        self.assertIsNone(host.resolve_page(attempts=2, delay=0))
        host.message.assert_called_once()


if __name__ == "__main__":
    unittest.main()
