"""One-time move from the pre-rename `shp-photocraft-tools/crop` data folder. Uses only temporary folders."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shp_ai_fill import app
from shp_ai_fill.shared import platform_paths as P
from shp_ai_fill.shared.photocraft.bridge import detect_config


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "local"
        patcher = patch.object(P, "_data_base", lambda: self.base)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.old_root = self.base / P.LEGACY_APP
        self.old = self.old_root / "crop"
        self.new = self.base / P.APP
        self.messages = []

    def legacy_install(self):
        for path, content in {"crop/settings.json": "{}", "crop/presets.json": "{}", "crop/results/a.png": "png",
                              "skin/presets.json": "skin", "watchfolder_crop/x.png": "x"}.items():
            file = self.old_root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(content)

    def test_moves_crop_folder_and_leaves_the_rest(self):
        self.legacy_install()
        self.assertEqual(P.data_root(), self.old)
        self.assertTrue(P.migrate_legacy_data(self.messages.append))
        self.assertEqual(P.data_root(), self.new)
        self.assertEqual((self.new / "results" / "a.png").read_text(), "png")
        self.assertFalse(self.old.exists())
        self.assertTrue((self.old_root / "skin" / "presets.json").exists())
        self.assertTrue((self.old_root / "watchfolder_crop" / "x.png").exists())
        self.assertTrue((self.old_root / P.MIGRATION_NOTE).exists())
        self.assertFalse(P.migrate_legacy_data(self.messages.append))  # second run does nothing

    def test_existing_new_folder_wins_and_nothing_moves(self):
        self.legacy_install()
        self.new.mkdir(parents=True)
        self.assertFalse(P.migrate_legacy_data(self.messages.append))
        self.assertEqual(P.data_root(), self.new)
        self.assertTrue((self.old / "settings.json").exists())

    def test_fresh_install_uses_new_folder(self):
        self.assertFalse(P.migrate_legacy_data(self.messages.append))
        self.assertEqual(P.data_root(), self.new)

    def test_refused_move_keeps_using_old_folder(self):
        self.legacy_install()
        with patch.object(P.os, "rename", side_effect=PermissionError("in use")):
            self.assertFalse(P.migrate_legacy_data(self.messages.append))
        self.assertEqual(P.data_root(), self.old)
        self.assertIn("Kept using", self.messages[0])

    def test_data_variable_overrides_and_skips_migration(self):
        self.legacy_install()
        env = {k: v for k, v in os.environ.items() if k != "AIFILL_DATA"}
        with patch.dict(os.environ, {**env, "SHPC_DATA": str(self.base / "custom")}, clear=True), \
                patch("shp_ai_fill.server.main") as serve:
            self.assertEqual(P.data_folder(), self.base / "custom")
            app.main()
        serve.assert_called_once()
        self.assertTrue(self.old.is_dir())

    def test_entry_point_migrates_before_serving(self):
        self.legacy_install()
        env = {k: v for k, v in os.environ.items() if k not in ("SHPC_DATA", "AIFILL_DATA")}
        migrate = P.migrate_legacy_data
        with patch.dict(os.environ, env, clear=True), patch("shp_ai_fill.server.main") as serve, \
                patch.object(app, "migrate_legacy_data", lambda: migrate(self.messages.append)):
            app.main()
        serve.assert_called_once()
        self.assertTrue(self.new.is_dir())

    def test_new_variable_wins_over_legacy_one(self):
        with patch.dict(os.environ, {"AIFILL_COMFY": "http://new", "SHPC_COMFY": "http://old", "SHPC_LIMIT": "500"}):
            self.assertEqual(P.env("COMFY"), "http://new")
            self.assertEqual(P.env("LIMIT"), "500")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(P.env("COMFY", "default"), "default")

    def test_photocraft_control_folder_keeps_old_name(self):
        self.assertEqual(P.photocraft_config_dir().name, P.LEGACY_APP)
        self.assertEqual(detect_config("SHPC", "crop", environ={})["config_dir"], P.photocraft_config_dir() / "crop")


if __name__ == "__main__":
    unittest.main()
