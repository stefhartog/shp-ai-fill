"""Finding a local ComfyUI to start: its own venv on Linux/Windows, or the Windows portable build."""

import tempfile
import unittest
from pathlib import Path

from shp_ai_fill import expand as X
from shp_ai_fill import server as S


class ComfyCommandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def touch(self, *parts):
        path = self.root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
        return path

    def test_venv_per_platform(self):
        self.touch("ComfyUI", "main.py")
        self.assertIsNone(S.comfy_command(self.root / "ComfyUI", 8188, windows=False))
        linux = self.touch("ComfyUI", ".venv", "bin", "python")
        self.assertEqual(S.comfy_command(self.root / "ComfyUI", 8188, windows=False),
                         (self.root / "ComfyUI", [str(linux), "main.py", "--port", "8188"]))
        self.assertIsNone(S.comfy_command(self.root / "ComfyUI", 8188, windows=True))
        windows = self.touch("ComfyUI", "venv", "Scripts", "python.exe")
        self.assertEqual(S.comfy_command(self.root / "ComfyUI", 8190, windows=True)[1],
                         [str(windows), "main.py", "--port", "8190"])

    def test_windows_portable_from_its_root_or_its_comfyui_folder(self):
        self.touch("portable", "ComfyUI", "main.py")
        embedded = self.touch("portable", "python_embeded", "python.exe")
        expected = (self.root / "portable" / "ComfyUI",
                    [str(embedded), "-s", "main.py", "--windows-standalone-build", "--disable-auto-launch",
                     "--port", "8188"])
        for folder in (self.root / "portable", self.root / "portable" / "ComfyUI"):
            self.assertEqual(S.comfy_command(folder, 8188, windows=True), expected)
        self.assertIsNone(S.comfy_command(self.root / "portable", 8188, windows=False))
        self.assertEqual(X.comfy_home(self.root / "portable"), self.root / "portable" / "ComfyUI")
        self.assertIsNone(S.comfy_command(self.root / "missing", 8188, windows=True))


if __name__ == "__main__":
    unittest.main()
