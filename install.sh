#!/bin/sh
# SHP AI Fill installer for Linux (current user, no root).
#
#   curl -LsSf https://github.com/stefhartog/shp-ai-fill/releases/latest/download/install.sh | sh
#
# With options (a specific release, your ComfyUI folder and its seam node, no launch at the end):
#
#   curl -LsSf https://github.com/stefhartog/shp-ai-fill/releases/latest/download/install.sh | sh -s -- --version v0.5.3 --comfy-dir ~/ComfyUI --install-node --no-launch
#
# Quit AI Fill from its tray menu and run it again to update to the newest release. It:
#   1. installs uv for the current user if it is missing;
#   2. downloads the release's source into the install folder (default ~/.local/share/shp-ai-fill-app);
#   3. installs Python 3.13 and the locked dependencies (including the Qt desktop window) with uv, and checks
#      that the window can start;
#   4. writes launcher.json if there is none, and with --comfy / --comfy-dir records your ComfyUI there;
#      --install-node copies the seam-color-correct node into that ComfyUI (never replacing an existing one);
#   5. installs the desktop launcher (scripts/install_desktop.py) and starts AI Fill.
# ComfyUI itself, its other custom nodes and the models are not installed (see MODELS.md).
# Settings, presets and results live in ~/.local/share and ~/.config/shp-ai-fill and survive updates.
set -eu

REPO="stefhartog/shp-ai-fill"
MARKER=".shp-ai-fill-install"
VERSION="${AIFILL_VERSION:-latest}"
INSTALL_DIR="${AIFILL_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/shp-ai-fill-app}"
LAUNCH=1
COMFY=""
COMFY_DIR=""
INSTALL_NODE=0
SOURCE_DIR=""         # development: install from a local checkout (git archive) instead of a release
SOURCE_REF="HEAD"

usage() {
    echo "Usage: install.sh [--version TAG] [--install-dir DIR] [--comfy URL] [--comfy-dir DIR] [--install-node] [--no-launch]"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --version) VERSION="$2"; shift 2 ;;
        --install-dir) INSTALL_DIR="$2"; shift 2 ;;
        --comfy) COMFY="$2"; shift 2 ;;
        --comfy-dir) COMFY_DIR="$2"; shift 2 ;;
        --install-node) INSTALL_NODE=1; shift ;;
        --no-launch) LAUNCH=0; shift ;;
        --source-dir) SOURCE_DIR="$2"; shift 2 ;;
        --source-ref) SOURCE_REF="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

step() { printf '\033[36m==> %s\033[0m\n' "$1"; }
warn() { printf '\033[33m    %s\033[0m\n' "$1"; }
fail() { printf '\033[31mERROR: %s\033[0m\n' "$1" >&2; exit 1; }

find_uv() {
    if command -v uv >/dev/null 2>&1; then command -v uv; return; fi
    if [ ! -x "$HOME/.local/bin/uv" ]; then
        step "Installing uv for the current user" >&2
        curl -LsSf https://astral.sh/uv/install.sh | sh >&2
    fi
    [ -x "$HOME/.local/bin/uv" ] || fail "uv was not installed to $HOME/.local/bin/uv."
    echo "$HOME/.local/bin/uv"
}

resolve_tag() {
    if [ -n "$SOURCE_DIR" ]; then echo "local-$(git -C "$SOURCE_DIR" rev-parse --short "$SOURCE_REF")"; return; fi
    if [ "$VERSION" != "latest" ]; then echo "$VERSION"; return; fi
    tag=$(curl -fsSL -H "User-Agent: shp-ai-fill-installer" "https://api.github.com/repos/$REPO/releases/latest" |
        sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -n 1)
    [ -n "$tag" ] || fail "Could not find the latest release of $REPO."
    echo "$tag"
}

install_source() {
    tag="$1"
    temp=$(mktemp -d)
    trap 'rm -rf "$temp"' EXIT
    if [ -n "$SOURCE_DIR" ]; then
        step "Packing the local checkout $SOURCE_DIR"
        git -C "$SOURCE_DIR" archive --format=tar.gz --prefix=local/ -o "$temp/source.tar.gz" "$SOURCE_REF"
    else
        step "Downloading SHP AI Fill $tag"
        curl -fsSL -o "$temp/source.tar.gz" "https://github.com/$REPO/archive/refs/tags/$tag.tar.gz"
    fi
    mkdir "$temp/x"
    tar -xzf "$temp/source.tar.gz" -C "$temp/x"
    set -- "$temp"/x/*
    [ $# -eq 1 ] && [ -f "$1/pyproject.toml" ] || fail "Unexpected archive layout for $tag."
    source="$1"
    if [ -d "$INSTALL_DIR" ]; then
        if [ ! -f "$INSTALL_DIR/$MARKER" ] && [ -n "$(ls -A "$INSTALL_DIR")" ]; then
            fail "$INSTALL_DIR exists and was not made by this installer. Choose another folder with --install-dir."
        fi
        if pgrep -f "$INSTALL_DIR/.venv/bin/python" >/dev/null 2>&1; then
            fail "SHP AI Fill is running from $INSTALL_DIR. Let any generation finish, choose Quit in its tray menu, then run this again."
        fi
        # Replace the previous release's files; keep the environment so uv only applies the differences.
        find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
    else
        mkdir -p "$INSTALL_DIR"
    fi
    cp -a "$source"/. "$INSTALL_DIR"/
    printf '%s\n' "$tag" > "$INSTALL_DIR/$MARKER"
    rm -rf "$temp"
    trap - EXIT
}

[ "$(uname -s)" = "Linux" ] || fail "This installer is for Linux; on Windows use install.ps1."
case "$(uname -m)" in x86_64|aarch64) ;; *) fail "SHP AI Fill needs a 64-bit Linux system (x86_64 or aarch64)." ;; esac
for tool in curl tar; do command -v "$tool" >/dev/null 2>&1 || fail "$tool is required."; done
[ "$INSTALL_NODE" -eq 0 ] || [ -n "$COMFY_DIR" ] || fail "--install-node needs --comfy-dir (the ComfyUI folder to put the node in)."
case "$INSTALL_DIR" in /*) ;; *) INSTALL_DIR="$(pwd)/$INSTALL_DIR" ;; esac

step "Checking the system"
UV=$(find_uv)
TAG=$(resolve_tag)
install_source "$TAG"

step "Installing Python 3.13 and dependencies"
"$UV" python install 3.13 --no-bin
"$UV" --directory "$INSTALL_DIR" sync --locked

step "Checking the desktop window"
if ! check=$("$INSTALL_DIR/.venv/bin/python" -m shp_ai_fill.desktop.qt_controller --check \
        --url http://127.0.0.1:18770/ --data-dir "$HOME" 2>&1); then
    printf '%s\n' "$check" >&2
    warn "The Qt window cannot start here (see above). Most often a system library is missing; install it and run this again:"
    warn "  Fedora:        sudo dnf install nspr nss nss-util libxkbfile"
    warn "  Debian/Ubuntu: sudo apt install libnspr4 libnss3 libxkbfile1"
    warn "Until then, start AI Fill with '~/.local/bin/shp-ai-fill --no-browser' and open http://127.0.0.1:18770/ in a browser."
    LAUNCH=0
fi

CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/shp-ai-fill/launcher.json"
step "Configuring $CONFIG"
set -- --config "$CONFIG"
[ -n "$COMFY" ] && set -- "$@" --comfy "$COMFY"
[ -n "$COMFY_DIR" ] && set -- "$@" --comfy-dir "$COMFY_DIR"
[ "$INSTALL_NODE" -eq 1 ] && set -- "$@" --install-node
if ! "$UV" --directory "$INSTALL_DIR" run --no-sync python -m shp_ai_fill.configure "$@"; then
    warn "The ComfyUI settings above were not completed; AI Fill is installed anyway. Fix the folder and run this again, or edit launcher.json."
fi
if [ -z "$COMFY_DIR" ] && [ -z "${AIFILL_COMFY_DIR:-}" ] && [ ! -d "$HOME/ComfyUI" ]; then
    warn "No ComfyUI folder given. To let AI Fill start ComfyUI and install its seam node, run this again with --comfy-dir DIR --install-node."
fi

step "Installing the desktop launcher"
if ! "$UV" --directory "$INSTALL_DIR" run --no-sync python scripts/install_desktop.py; then
    warn "The launcher was not installed (see above). An older install's launcher files may be in the way;"
    warn "rename the file it names and run this again."
    LAUNCH=0
fi

printf '\n\033[32mSHP AI Fill %s is installed in %s\033[0m\n' "$TAG" "$INSTALL_DIR"
if [ "$LAUNCH" -eq 1 ]; then
    step "Starting SHP AI Fill"
    nohup "$HOME/.local/bin/shp-ai-fill" --config "$CONFIG" >/dev/null 2>&1 &
fi
echo "Open Settings & Info in AI Fill to see which ComfyUI nodes and models are still missing (MODELS.md lists them)."
echo "GNOME needs the AppIndicator extension for the tray icon (Fedora: sudo dnf install gnome-shell-extension-appindicator)."
