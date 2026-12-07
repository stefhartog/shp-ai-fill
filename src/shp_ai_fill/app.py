"""`shp-ai-fill` entry point: move the pre-rename data folder once, then start the AI Fill web UI.

The server module resolves its data folder when it is imported, so the one-time migration has to run
before that import.
"""

import os

from .shared.platform_paths import migrate_legacy_data


def main():
    if not os.environ.get("SHPC_DATA"):
        migrate_legacy_data()
    from .server import main as serve
    serve()


if __name__ == "__main__":
    main()
