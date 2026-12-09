"""Phase 4 setup: the page's setup check, the installer's configure step, and the installer scripts themselves."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shp_ai_fill import configure as CF
from shp_ai_fill import launcher as L
from shp_ai_fill import server as C
from test_expand import StubComfy, stub_server

ROOT = Path(__file__).resolve().parent.parent


class SetupCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target, value in (("CONNECTION_FILE", self.root / "connection.json"),
                              ("COMFY_DIR", self.root / "ComfyUI")):
            patcher = patch.object(C, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_reachable_comfy_reports_each_method_from_one_object_info(self):
        srv, url = stub_server()
        self.addCleanup(srv.shutdown)
        with patch.object(C.X, "COMFY_URL", url), patch.object(C.X.Comfy, "object_info",
                                                               autospec=True, side_effect=C.X.Comfy.object_info) as info:
            result = C.api_setup({})
        self.assertEqual(info.call_count, 1)
        self.assertTrue(result["comfy"]["reachable"])
        self.assertTrue(result["node"])
        methods = {(m["mode"], m["method"]): m for m in result["methods"]}
        self.assertEqual(list(methods), [(mode, method) for mode, method, _ in C.SETUP_METHODS] + [("select", "sam3")])
        self.assertFalse(methods[("select", "sam3")]["ok"])  # the stub has no SAM nodes
        self.assertIn("SAM3_Detect", methods[("select", "sam3")]["message"])
        self.assertTrue(methods[("expand", "flux2")]["ok"], methods[("expand", "flux2")]["message"])
        self.assertTrue(methods[("patch", "flux1_fill")]["ok"], methods[("patch", "flux1_fill")]["message"])
        self.assertFalse(methods[("expand", "flux2_klein")]["ok"])  # the stub lacks the Klein nodes
        self.assertIn("lacks the nodes", methods[("expand", "flux2_klein")]["message"])
        self.assertFalse(methods[("expand", "flux3_klein")]["ok"])  # nor the FLUX.3 Klein model
        self.assertIn("FLUX.3 Klein model", methods[("expand", "flux3_klein")]["message"])
        self.assertIn("FLUX.3 Klein model", methods[("patch", "flux3_klein")]["message"])

        StubComfy.state["drop"] = ["SeamColorCorrect"]
        with patch.object(C.X, "COMFY_URL", url):
            result = C.api_setup({})
        self.assertFalse(result["node"])
        self.assertFalse(any(m["ok"] for m in result["methods"] if m["method"] not in ("flux2_klein", "flux3_klein")))

    def test_unreachable_comfy_and_startable_folder(self):
        dead = "http://127.0.0.1:9"
        with patch.object(C.X, "COMFY_URL", dead):
            result = C.api_setup({})
            self.assertFalse(result["comfy"]["reachable"])
            self.assertFalse(result["comfy"]["startable"])
            self.assertFalse(result["node"])
            self.assertTrue(all(not m["ok"] for m in result["methods"]))
            (C.COMFY_DIR / ".venv" / ("Scripts" if sys.platform == "win32" else "bin")).mkdir(parents=True)
            (C.COMFY_DIR / "main.py").write_text("")
            (C.COMFY_DIR / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")).write_text("")
            self.assertTrue(C.api_setup({})["comfy"]["startable"])
        with patch.object(C.X, "COMFY_URL", "http://192.0.2.1:9"), patch.object(C.X.Comfy, "object_info",
                                                                             side_effect=C.X.ExpandError("down")):
            self.assertFalse(C.api_setup({})["comfy"]["startable"])  # not this machine

    def test_photocraft_and_standalone(self):
        with patch.object(C.X, "COMFY_URL", "http://127.0.0.1:9"):
            with patch.object(C, "api_pc_status", return_value={"connected": False, "code": "control",
                                                                 "message": "no control token at X: missing"}):
                pc = C.api_setup({})["photocraft"]
            self.assertIn("Not set up yet", pc["message"])
            self.assertNotIn("control token at", pc["message"])
            C.api_connection({"connection": "standalone"})
            result = C.api_setup({})
        self.assertEqual(result["connection"], "standalone")
        self.assertEqual(result["photocraft"]["code"], "standalone")

    def test_page_has_tabs_and_settings_view(self):
        page = (ROOT / "src" / "shp_ai_fill" / "ui" / "index.html").read_text(encoding="utf-8")
        for view in ("expand", "patch", "settings"):
            self.assertIn(f'id="tab-{view}" role="tab"', page)
        settings = page[page.index('<section id="settingsView"'):page.index('<div id="app"')]
        # General settings live in Settings & Info, not in the work view's bar.
        for element in ('id="themeSettings"', 'id="xConnection"', 'id="xSetup"', 'id="aboutFacts"'):
            self.assertIn(element, settings)
        self.assertEqual(page.count('id="xConnection"'), 1)
        self.assertIn("api('/api/setup'", page)
        self.assertIn("api('/api/comfy/start'", page)
        # Mode switching finds the AI SETTINGS group as the first details.crop-section.
        self.assertEqual(page.index('<details class="crop-section"'),
                         page.rindex('<details class="crop-section"', 0, page.index("<summary>AI SETTINGS</summary>")))
        self.assertEqual(page.count('<details class="crop-section"'), 1)

    def test_setup_reports_version_and_data_folder(self):
        with patch.object(C.X, "COMFY_URL", "http://127.0.0.1:9"):
            app = C.api_setup({})["app"]
        self.assertEqual(app["data"], str(C.DATA))
        self.assertTrue(app["version"])


class ConfigureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "config" / "launcher.json"
        self.comfy = self.root / "ComfyUI"
        (self.comfy / "custom_nodes").mkdir(parents=True)
        (self.comfy / "main.py").write_text("")

    def run_main(self, *args):
        with patch("sys.stdout"), patch("sys.stderr"):
            return CF.main(["--config", str(self.config), *args])

    def test_creates_then_updates_config_keeping_other_keys(self):
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(L.read_config(self.config)["ports"], L.DEFAULT_PORTS)
        L.set_startup(self.config, "fill", False)
        self.assertEqual(self.run_main("--comfy", "http://127.0.0.1:8190", "--comfy-dir", str(self.comfy)), 0)
        config = L.read_config(self.config)
        self.assertEqual(config["comfy"], "http://127.0.0.1:8190")
        self.assertEqual(Path(config["comfy_dir"]), self.comfy.resolve())
        self.assertFalse(config["startup"]["fill"])
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(L.read_config(self.config)["comfy"], "http://127.0.0.1:8190")

    def test_refuses_bad_values_without_touching_config(self):
        self.assertEqual(self.run_main("--comfy", "127.0.0.1:8188"), 1)
        self.assertFalse(self.config.exists())
        self.assertEqual(self.run_main("--comfy-dir", str(self.root / "nowhere")), 1)
        self.assertEqual(self.run_main("--install-node"), 1)
        self.assertFalse(self.config.exists())

    def test_node_installed_present_and_never_overwritten(self):
        target = self.comfy / "custom_nodes" / CF.NODE
        self.assertEqual(self.run_main("--comfy-dir", str(self.comfy), "--install-node"), 0)
        self.assertEqual((target / "__init__.py").read_bytes(), (CF.NODE_SOURCE / "__init__.py").read_bytes())
        self.assertEqual(CF.install_node(self.comfy), "present")
        (target / "__pycache__").mkdir()
        self.assertEqual(CF.install_node(self.comfy), "present")
        (target / "__init__.py").write_bytes(b"# someone's own version\n")
        with self.assertRaisesRegex(CF.ConfigureError, "differs"):
            CF.install_node(self.comfy)
        self.assertEqual((target / "__init__.py").read_bytes(), b"# someone's own version\n")

    def test_portable_build_and_missing_custom_nodes(self):
        portable = self.root / "ComfyUI_windows_portable"
        shutil.move(self.comfy, portable / "ComfyUI")
        self.assertEqual(self.run_main("--comfy-dir", str(portable), "--install-node"), 0)
        self.assertTrue((portable / "ComfyUI" / "custom_nodes" / CF.NODE / "__init__.py").is_file())
        self.assertEqual(Path(L.read_config(self.config)["comfy_dir"]), portable.resolve())
        shutil.rmtree(portable / "ComfyUI" / "custom_nodes")
        with self.assertRaisesRegex(CF.ConfigureError, "does not exist"):
            CF.install_node(portable)


class InstallerScriptTests(unittest.TestCase):
    def test_both_installers_offer_the_same_choices(self):
        ps1 = (ROOT / "install.ps1").read_text(encoding="utf-8")
        sh = (ROOT / "install.sh").read_text(encoding="utf-8")
        for flag, param in (("--version", "$Version"), ("--install-dir", "$InstallDir"), ("--comfy", "$ComfyUrl"),
                            ("--comfy-dir", "$ComfyDir"), ("--install-node", "$InstallNode"),
                            ("--no-launch", "$NoLaunch"), ("--source-dir", "$SourceDir")):
            self.assertIn(f"{flag})", sh)
            self.assertIn(param, ps1)
        for text in (ps1, sh):
            self.assertIn('stefhartog/shp-ai-fill"', text)
            self.assertIn("shp_ai_fill.configure", text)
            self.assertIn("sync --locked", text)
            self.assertNotIn("--extra", text)

    def test_shell_installer_is_lf_and_parses(self):
        data = (ROOT / "install.sh").read_bytes()
        self.assertNotIn(b"\r\n", data)
        self.assertTrue(data.startswith(b"#!/bin/sh\n"))
        self.assertIn("*.sh text eol=lf", (ROOT / ".gitattributes").read_text())
        sh = shutil.which("sh")
        if sh:
            self.assertEqual(subprocess.run([sh, "-n", str(ROOT / "install.sh")]).returncode, 0)

    @unittest.skipUnless(shutil.which("pwsh") or shutil.which("powershell"), "PowerShell not available")
    def test_powershell_installer_parses(self):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        script = ("$e = $null; [System.Management.Automation.Language.Parser]::ParseFile($env:AIFILL_PS1, "
                  "[ref]$null, [ref]$e) | Out-Null; $e.Count")
        result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                                text=True, timeout=60, env={**__import__("os").environ, "AIFILL_PS1": str(ROOT / "install.ps1")})
        self.assertEqual(result.stdout.strip(), "0", result.stderr)


if __name__ == "__main__":
    unittest.main()
