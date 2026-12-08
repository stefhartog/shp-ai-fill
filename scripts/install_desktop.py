"""Linux: install a per-user SHP AI Fill launcher, menu entry, desktop shortcut and icon.

Writes ~/.local/bin/shp-ai-fill (runs this checkout's .venv), shp-ai-fill.desktop in the applications folder
and on the desktop, and the icon in the hicolor theme. An existing file with different content is never
overwritten. launcher.json is created by the launcher itself on first start.
"""

import argparse
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "shp-ai-fill"

ENTRY = """[Desktop Entry]
Type=Application
Name=SHP AI Fill
Comment=Crop & Expand and Patch Fill through your own ComfyUI
Exec=@LAUNCHER@
Icon=shp-ai-fill
Terminal=false
Categories=Graphics;Photography;
StartupWMClass=shp-ai-fill
"""


def png(ink="white"):
    from shp_ai_fill.desktop.icons import icon_image
    buffer = io.BytesIO()
    icon_image(ink=ink, size=256).save(buffer, format="PNG")
    return buffer.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desktop-dir", type=Path, help="override xdg-user-dir DESKTOP")
    args = parser.parse_args(argv)
    if sys.platform == "win32":
        parser.error("This installer is for Linux (Windows: scripts/install_windows_shortcut.py)")
    python = ROOT / ".venv" / "bin" / "python"
    if not python.is_file():
        parser.error("Run `uv sync --locked` in this repository first")
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    launcher = home / ".local" / "bin" / NAME
    application = data / "applications" / f"{NAME}.desktop"
    icon = data / "icons" / "hicolor" / "256x256" / "apps" / f"{NAME}.png"
    if args.desktop_dir:
        desktop = args.desktop_dir.expanduser()
    else:
        desktop = Path(subprocess.run(["xdg-user-dir", "DESKTOP"], check=True, capture_output=True,
                                      text=True).stdout.strip())
    if not desktop.is_absolute() or desktop == home:
        parser.error("A distinct absolute desktop folder is required (use --desktop-dir)")
    wrapper = ("#!/bin/sh\n# Managed by SHP AI Fill scripts/install_desktop.py\n"
               f"exec {shlex.quote(str(python))} -m shp_ai_fill.launcher \"$@\"\n")
    quoted = '"' + str(launcher).replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace(
        "$", "\\$").replace("%", "%%") + '"'
    entry = ENTRY.replace("@LAUNCHER@", quoted)
    shortcut = desktop / f"{NAME}.desktop"
    icons = {icon: png(), icon.with_name(f"{NAME}-tray.png"): png()}  # ours to replace when the logo changes
    files = {launcher: wrapper.encode(), application: entry.encode(), shortcut: entry.encode(), **icons}
    for path, content in files.items():
        if path not in icons and path.exists() and path.read_bytes() != content:
            parser.error(f"Refusing to overwrite an existing different file: {path}. Review or remove it to reinstall.")
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    launcher.chmod(0o755)
    shortcut.chmod(0o755)
    if shutil.which("desktop-file-validate"):
        subprocess.run(["desktop-file-validate", str(application), str(shortcut)], check=True)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(application.parent)], check=True)
    if shutil.which("gio"):
        trusted = subprocess.run(["gio", "set", str(shortcut), "metadata::trusted", "true"],
                                 capture_output=True, text=True)
        if trusted.returncode:
            print(f"Desktop trust could not be set: {trusted.stderr.strip()}. "
                  "If needed, use Allow Launching on the shortcut.", file=sys.stderr)
    # The window and tray come from the project environment (pywebview + PySide6/Qt WebEngine).
    runtime = subprocess.run([str(python), "-m", "shp_ai_fill.desktop.qt_controller", "--check",
                              "--url", "http://127.0.0.1:18770/", "--data-dir", str(home)],
                             capture_output=True, text=True, timeout=60)
    if runtime.returncode:
        print("Desktop window runtime unavailable: " + (runtime.stderr or runtime.stdout).strip() +
              ". Run `uv sync --locked`, or start with `shp-ai-fill --no-browser` and open http://127.0.0.1:18770/.",
              file=sys.stderr)
    print(json.dumps({"launcher": str(launcher), "application": str(application), "desktop": str(shortcut),
                      "icon": str(icon)}, indent=2))


if __name__ == "__main__":
    main()
