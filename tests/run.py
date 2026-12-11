"""Run all AI Fill checks with isolated data/config roots and no live services."""

import os
import runpy
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent

with tempfile.TemporaryDirectory(prefix="shp-ai-fill-tests-") as tmp:
    for key in [key for key in os.environ if key.startswith(("AIFILL_", "SHPC_", "PHOTOCRAFT_"))]:
        os.environ.pop(key)  # the user's own overrides (data, ComfyUI, PhotoCraft) must not reach the tests
    os.environ.update(AIFILL_DATA=tmp + "/data", SHP_PC_PORT="1", SHP_PC_TOKEN_FILE=tmp + "/token",
                      SHP_PC_EXCHANGE=tmp + "/exchange", SHP_PC_READ_ROOT=tmp, AIFILL_COMFY="http://127.0.0.1:1",
                      # Never start (or stop) a real ComfyUI from the tests.
                      AIFILL_COMFY_AUTOSTART="0", AIFILL_COMFY_DIR=tmp + "/no-comfyui",
                      # Keep the user's launcher.json, logs and window state out of the tests.
                      XDG_CONFIG_HOME=tmp + "/config", XDG_STATE_HOME=tmp + "/state")
    if os.name == "nt":
        os.environ["APPDATA"] = tmp + "/appdata"  # also hides the user's open PhotoCraft (agent-connection.json)
    runpy.run_path(str(ROOT / "test_expand.py"), run_name="__main__")
    suite = unittest.defaultTestLoader.discover(str(ROOT), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
