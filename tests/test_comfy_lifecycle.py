"""manage_comfy: AI Fill starts ComfyUI with itself and, on Quit (not Restart), stops the ComfyUI it started."""

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from shp_ai_fill import comfy_process
from shp_ai_fill import launcher as L
from shp_ai_fill import server as C
from shp_ai_fill.supervisor import ShellServer

if sys.platform == "win32":
    # The base interpreter's pythonw, not the venv's: the venv pythonw is a launcher that starts the real interpreter
    # suspended and then resumes it, so stopping it right after the start (as these tests do) could leave that
    # interpreter suspended for good. pythonw, because a python.exe child would open a console window.
    from shp_ai_fill.shared.windows_process import background_python
    SLEEPER = [background_python(getattr(sys, "_base_executable", sys.executable)), "-c", "import time; time.sleep(60)"]
else:
    SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def sleeper(test):
    """A stand-in ComfyUI process, started the way AI Fill starts ComfyUI (its own session on POSIX)."""
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    process = subprocess.Popen(SLEEPER, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)

    def cleanup():
        if process.poll() is None:
            process.kill()
        process.wait(10)
    test.addCleanup(cleanup)
    return process


class SettingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = Path(self.temp.name) / "launcher.json"

    def read(self, **values):
        self.config.write_text(json.dumps(values))
        return L.read_config(self.config)

    def test_on_by_default_and_can_be_turned_off(self):
        self.assertEqual(L.service_environment(self.read(), {})["AIFILL_COMFY_AUTOSTART"], "1")
        self.assertEqual(L.service_environment(self.read(manage_comfy=False), {})["AIFILL_COMFY_AUTOSTART"], "0")
        explicit = L.service_environment(self.read(), {"AIFILL_COMFY_AUTOSTART": "0"})
        self.assertEqual(explicit["AIFILL_COMFY_AUTOSTART"], "0")

    def test_invalid_value_is_reported(self):
        with self.assertRaises(L.LaunchError):
            self.read(manage_comfy="yes")


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)

    def test_stop_ends_only_the_recorded_process(self):
        self.assertFalse(comfy_process.stop(self.data))  # nothing recorded: a user's own ComfyUI is left alone
        process = sleeper(self)
        comfy_process.record(self.data, process.pid)
        self.assertEqual(comfy_process.recorded(self.data), process.pid)
        self.assertTrue(comfy_process.stop(self.data))
        process.wait(10)
        self.assertFalse((self.data / comfy_process.RECORD).exists())

    def test_stale_or_reused_records_are_dropped(self):
        process = sleeper(self)
        comfy_process.record(self.data, process.pid)
        saved = json.loads((self.data / comfy_process.RECORD).read_text())
        saved["identity"][1] += 1  # same pid, different process start: a reused pid
        (self.data / comfy_process.RECORD).write_text(json.dumps(saved))
        self.assertIsNone(comfy_process.recorded(self.data))
        self.assertFalse((self.data / comfy_process.RECORD).exists())
        self.assertFalse(comfy_process.stop(self.data))
        self.assertIsNone(process.poll())  # the unrelated process keeps running


class ServerTests(unittest.TestCase):
    def test_started_comfy_is_recorded(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(C, "DATA", Path(directory)), patch.object(C, "COMFY_PROC", {"p": None}), \
             patch.object(C.X, "status", return_value={"reachable": False}), \
             patch.object(C, "comfy_command", return_value=(Path(directory), SLEEPER)):
            self.assertTrue(C.api_comfy_start({})["started"])
            process = C.COMFY_PROC["p"]
            try:
                self.assertEqual(comfy_process.recorded(Path(directory)), process.pid)
            finally:
                comfy_process.stop(Path(directory))
                process.wait(10)

    def test_autostart_reports_instead_of_raising(self):
        with patch.object(C, "api_comfy_start", side_effect=ValueError("no ComfyUI found")) as start:
            C.autostart_comfy()
        start.assert_called_once()


class QuitTests(unittest.TestCase):
    def quit(self, data, restart=False, manage=True):
        server = SimpleNamespace(drain_restart=restart,
                                 worker=SimpleNamespace(config={"manage_comfy": manage}, data=data))
        ShellServer.stop_comfy(server)

    def test_quit_stops_restart_and_setting_off_keep(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            process = sleeper(self)
            comfy_process.record(data, process.pid)
            self.quit(data, restart=True)
            self.quit(data, manage=False)
            time.sleep(0.3)
            self.assertIsNone(process.poll())
            self.quit(data)
            self.assertIsNotNone(process.wait(10))


if __name__ == "__main__":
    unittest.main()
