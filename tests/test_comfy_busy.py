"""A ComfyUI that is running but not answering (e.g. out of GPU memory) is not the same as one that is not running."""

import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shp_ai_fill import expand as X
from shp_ai_fill import server as C


def silent_server(test):
    """A listening socket that accepts connections (via the backlog) and never answers."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    test.addCleanup(sock.close)
    return f"http://127.0.0.1:{sock.getsockname()[1]}"


def dead_url():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # nothing listens: the connection is refused
    return f"http://127.0.0.1:{port}"


class ComfyBusyTests(unittest.TestCase):
    def test_timeout_is_busy_and_refusal_is_not_reachable(self):
        with self.assertRaises(X.ComfyBusy) as busy:
            X.Comfy(silent_server(self))._req("GET", "/object_info", timeout=0.5)
        self.assertIn("running but not responding", str(busy.exception))
        self.assertNotIn("Start it", str(busy.exception))
        with self.assertRaises(X.ExpandError) as gone:
            X.Comfy(dead_url())._req("GET", "/object_info", timeout=2)
        self.assertNotIsInstance(gone.exception, X.ComfyBusy)
        self.assertIn("not reachable", str(gone.exception))

    def test_status_reports_busy(self):
        with patch.object(X, "OBJECT_INFO_TIMEOUT", 0.5):
            result = X.status(X.DEFAULTS, silent_server(self))
        self.assertFalse(result["reachable"])
        self.assertTrue(result["busy"])
        self.assertFalse(X.status(X.DEFAULTS, dead_url())["busy"])

    def test_run_keeps_waiting_while_comfy_is_slow(self):
        job = X.Job()
        outputs = {"out": {"images": []}}
        answers = [X.ComfyBusy("slow"), X.ComfyBusy("slow"), {"p1": {"outputs": outputs}}]
        texts = []

        def history(comfy, path, timeout=60):
            texts.append(job.text)
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with patch.object(X, "_WS", side_effect=OSError), patch.object(X.Comfy, "json", autospec=True, side_effect=history), \
                patch.object(X.time, "sleep"):
            self.assertEqual(X.Comfy("http://127.0.0.1:9").wait("p1", "c", {"1": {}}, job), outputs)
        self.assertIn("not responding", texts[-1])

    def test_run_fails_at_once_when_comfy_is_gone_and_cancel_still_works(self):
        job = X.Job()
        with patch.object(X, "_WS", side_effect=OSError), patch.object(X.time, "sleep"), \
                patch.object(X.Comfy, "json", side_effect=X.ExpandError("ComfyUI is not reachable")):
            with self.assertRaisesRegex(X.ExpandError, "not reachable"):
                X.Comfy("http://127.0.0.1:9").wait("p1", "c", {"1": {}}, job)

        def busy_then_cancel(*args, **kwargs):
            job.cancel = True
            raise X.ComfyBusy("slow")

        with patch.object(X, "_WS", side_effect=OSError), patch.object(X.time, "sleep"), \
                patch.object(X.Comfy, "json", side_effect=busy_then_cancel), patch.object(X.Comfy, "interrupt") as interrupt:
            with self.assertRaises(X.Cancelled):
                X.Comfy("http://127.0.0.1:9").wait("p1", "c", {"1": {}}, job)
        interrupt.assert_called_once_with("p1")


class ServerBusyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name) / "ComfyUI"
        (folder / ".venv" / "Scripts").mkdir(parents=True)
        (folder / ".venv" / "bin").mkdir(parents=True)
        (folder / "main.py").write_text("")
        (folder / ".venv" / "Scripts" / "python.exe").write_text("")
        (folder / ".venv" / "bin" / "python").write_text("")
        for target, value in (("COMFY_DIR", folder), ("CONNECTION_FILE", Path(temp.name) / "connection.json")):
            patcher = patch.object(C, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_busy_comfy_is_not_started_twice(self):
        busy = X.ComfyBusy("ComfyUI at http://127.0.0.1:8188 is running but not responding")
        with patch.object(C.X, "COMFY_URL", "http://127.0.0.1:8188"), \
                patch.object(C.X.Comfy, "object_info", side_effect=busy), patch.object(C, "spawn_comfy") as spawn:
            with self.assertRaisesRegex(ValueError, "not responding"):
                C.api_comfy_start({})
            spawn.assert_not_called()
            setup = C.api_setup({})
        self.assertTrue(setup["comfy"]["busy"])
        self.assertFalse(setup["comfy"]["startable"])
        self.assertEqual({m["message"] for m in setup["methods"]}, {"ComfyUI is not responding"})

    def test_absent_comfy_is_still_startable(self):
        with patch.object(C.X, "COMFY_URL", "http://127.0.0.1:8188"), \
                patch.object(C.X.Comfy, "object_info", side_effect=X.ExpandError("not reachable")):
            setup = C.api_setup({})
        self.assertFalse(setup["comfy"]["busy"])
        self.assertTrue(setup["comfy"]["startable"])


if __name__ == "__main__":
    unittest.main()
