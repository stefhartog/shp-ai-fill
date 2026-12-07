"""Per-user data and config locations, and the one-time move from the pre-rename folder.

AI Fill's data lives in its own `shp-ai-fill` folder. Before it became a separate app it lived in
`shp-photocraft-tools/crop`; lookups prefer the new folder and fall back to the old one, so an install
that has not been migrated (or whose migration was refused because files were in use) keeps working.
`migrate_legacy_data()` renames the old folder and is called explicitly by the entry point, never at
import time (the server resolves its data folder when it is imported).

Not moved, on purpose: the PhotoCraft control folder (`photocraft_config_dir()`), which PhotoCraft is
configured against, and the watch folder default.
"""

import os
import sys
from pathlib import Path

APP = "shp-ai-fill"
LEGACY_APP = "shp-photocraft-tools"
LEGACY_MODULE = "crop"
MIGRATION_NOTE = "MOVED-crop-TO-shp-ai-fill.txt"
LINUX_INBOX_ROOT = Path("/home/stef/shp-photocraft-tools")


def _windows_dir(variable, fallback):
    value = os.environ.get(variable)
    return Path(value) if value else Path.home() / "AppData" / fallback


def _data_base():
    if sys.platform == "win32":
        return _windows_dir("LOCALAPPDATA", "Local")
    return Path.home() / ".local" / "share"


def _config_base():
    if sys.platform == "win32":
        return _windows_dir("APPDATA", "Roaming")
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def legacy_data():
    return _data_base() / LEGACY_APP / LEGACY_MODULE


def data_root():
    new, old = _data_base() / APP, legacy_data()
    return old if old.is_dir() and not new.exists() else new


def global_config_dir():
    return _config_base() / APP


def photocraft_config_dir():
    """PhotoCraft token/exchange folders keep the old name: PhotoCraft is set up against them."""
    if sys.platform == "win32":
        return _config_base() / LEGACY_APP
    return Path.home() / ".config" / LEGACY_APP


def env(name, default=None):
    """`AIFILL_<name>`, falling back to the pre-rename `SHPC_<name>`, then `default`."""
    value = os.environ.get(f"AIFILL_{name}")
    if value is None:
        value = os.environ.get(f"SHPC_{name}")
    return default if value is None else value


def data_folder():
    value = env("DATA")
    return Path(value).expanduser() if value else data_root()


def watch_directory(module_env, linux_name, windows_name):
    """Inbox for one service: its own variable, then the generic WATCH_DIRECTORY, then a platform default."""
    value = os.environ.get(module_env) or os.environ.get("WATCH_DIRECTORY")
    if value:
        return Path(value).expanduser()
    if sys.platform == "win32":
        return _data_base() / LEGACY_APP / windows_name  # unchanged by the rename; PhotoCraft exports there
    return LINUX_INBOX_ROOT / linux_name


def migrate_legacy_data(log=lambda message: print(message, file=sys.stderr, flush=True)):
    """Rename `shp-photocraft-tools/crop` to `shp-ai-fill` once. Returns True when it moved."""
    old, new = legacy_data(), _data_base() / APP
    if new.exists() or not old.is_dir():
        return False
    try:
        os.rename(old, new)
    except OSError as error:
        log(f"Kept using {old}: could not move it to {new} ({error}). "
            "Close every SHP AI Fill window and start it again.")
        return False
    try:
        (old.parent / MIGRATION_NOTE).write_text(
            f"SHP AI Fill moved its data (the former crop folder) to {new}.\n", encoding="utf-8")
    except OSError:
        pass  # the move itself succeeded; the note is only a courtesy
    log(f"Moved {old} to {new}")
    return True
