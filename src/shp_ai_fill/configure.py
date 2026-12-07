"""Installer helper: put the ComfyUI address/folder into launcher.json and install the seam-color-correct node.

    python -m shp_ai_fill.configure [--config PATH] [--comfy URL] [--comfy-dir DIR] [--install-node]

launcher.json is created with defaults when missing; other keys are kept. The node is copied into
<ComfyUI>/custom_nodes/seam-color-correct only when nothing is there yet; an identical copy counts as installed,
a different one is left alone and reported.
"""

import argparse
import filecmp
import shutil
import sys
from pathlib import Path

from .launcher import LaunchError, default_config_path, update_config, write_default_config
from .expand import comfy_home

NODE = "seam-color-correct"
NODE_SOURCE = Path(__file__).resolve().parents[2] / "comfyui" / "custom_nodes" / NODE


class ConfigureError(Exception):
    pass


def comfy_folder(folder):
    """The folder as given (absolute), after checking it holds ComfyUI (or the portable build's ComfyUI)."""
    folder = Path(folder).expanduser().resolve()
    if not (comfy_home(folder) / "main.py").is_file():
        raise ConfigureError(f"No ComfyUI in {folder} (main.py not found there or in its ComfyUI subfolder)")
    return folder


def configure(config_path, comfy=None, comfy_dir=None):
    created = write_default_config(config_path)

    def change(config):
        if comfy is not None:
            config["comfy"] = comfy
        if comfy_dir is not None:
            config["comfy_dir"] = str(comfy_dir)

    if comfy is not None or comfy_dir is not None:
        update_config(config_path, change)
    return created


def _same_tree(a, b):
    compare = filecmp.dircmp(a, b, ignore=["__pycache__"])
    if compare.left_only or compare.right_only or compare.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(a, b, compare.common_files, shallow=False)
    return not mismatch and not errors and all(_same_tree(a / d, b / d) for d in compare.common_dirs)


def install_node(comfy_dir, source=NODE_SOURCE):
    """'installed' or 'present'. Never overwrites."""
    if not (source / "__init__.py").is_file():
        raise ConfigureError(f"The {NODE} node is not in this copy of AI Fill ({source})")
    nodes = comfy_home(comfy_dir) / "custom_nodes"
    if not nodes.is_dir():
        raise ConfigureError(f"{nodes} does not exist; is {comfy_dir} a ComfyUI folder?")
    target = nodes / NODE
    if target.exists() or target.is_symlink():
        if target.is_dir() and _same_tree(source, target):
            return "present"
        raise ConfigureError(f"{target} already exists and differs from this release's node. It was left alone: "
                             f"review it, then remove or replace it yourself.")
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
    return "installed"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=default_config_path())
    parser.add_argument("--comfy", help="ComfyUI address, e.g. http://127.0.0.1:8188")
    parser.add_argument("--comfy-dir", help="ComfyUI folder (or the portable build's folder)")
    parser.add_argument("--install-node", action="store_true", help=f"copy the {NODE} node into that ComfyUI")
    args = parser.parse_args(argv)
    try:
        if args.comfy is not None and not args.comfy.startswith(("http://", "https://")):
            raise ConfigureError("--comfy must be an http(s) address")
        folder = comfy_folder(args.comfy_dir) if args.comfy_dir else None
        if args.install_node and folder is None:
            raise ConfigureError("--install-node needs --comfy-dir")
        if configure(args.config, args.comfy, folder):
            print(f"Wrote {args.config}")
        elif args.comfy or folder:
            print(f"Updated {args.config}")
        if args.install_node:
            result = install_node(folder)
            print(f"The {NODE} node is {'already installed' if result == 'present' else 'installed'} in "
                  f"{comfy_home(folder) / 'custom_nodes' / NODE}" + ("; restart ComfyUI to load it" if result == "installed" else ""))
    except (ConfigureError, LaunchError, OSError) as error:
        print(f"SHP AI Fill: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
