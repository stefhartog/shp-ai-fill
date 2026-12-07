"""`shp-ai-fill`: start or reuse the AI Fill supervisor and show its single-instance desktop window.

Adapted from shp-portrait-tools' launcher. The supervisor (`shp_ai_fill.supervisor`) owns one AI Fill worker
(`shp_ai_fill.server`); the desktop host (`desktop.windows_controller` / `desktop.qt_controller`) shows the
worker page and the tray. `--no-browser` starts or reuses the services and prints the loopback URL.
"""

import argparse
import errno
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from .shared.filelock import file_lock
from .shared.health import identity
from .shared.platform_paths import data_folder, env, global_config_dir, migrate_legacy_data, state_root

APP = "SHP AI Fill"
MODULE = "fill"  # the one supervised service: the AI Fill web UI
SERVER_MODULE = "shp_ai_fill.server"
DEFAULT_PORTS = {MODULE: 18768}
SHELL_PORT = 18770


class LaunchError(RuntimeError):
    """Actionable startup or identity failure."""


def _port(value):
    return type(value) is int and 1024 <= value <= 65535


def read_config(path):
    try:
        config = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise LaunchError(f"Cannot read launcher configuration {path}: {error}") from error
    if not isinstance(config, dict):
        raise LaunchError(f"Launcher configuration must be a JSON object: {path}")
    startup = config.get("startup", {})
    if not isinstance(startup, dict) or set(startup) - {MODULE} or any(type(v) is not bool for v in startup.values()):
        raise LaunchError(f"'startup' must map {MODULE} to a boolean in {path}")
    config["startup"] = {MODULE: startup.get(MODULE, True)}
    ports = config.get("ports", DEFAULT_PORTS)
    if not isinstance(ports, dict) or set(ports) != {MODULE} or not all(_port(port) for port in ports.values()):
        raise LaunchError(f"'ports' must map {MODULE} to a port between 1024 and 65535 in {path}")
    config["ports"] = ports
    shell_port = config.get("shell_port", SHELL_PORT)
    if not _port(shell_port) or shell_port in ports.values():
        raise LaunchError("'shell_port' must be a distinct integer port between 1024 and 65535")
    config["shell_port"] = shell_port
    comfy = config.get("comfy")
    if comfy is not None and (not isinstance(comfy, str) or not comfy.startswith(("http://", "https://"))):
        raise LaunchError(f"'comfy' must be a ComfyUI http(s) address in {path}")
    if type(config.get("manage_comfy", True)) is not bool:
        raise LaunchError(f"'manage_comfy' must be true or false in {path}")
    comfy_dir = config.get("comfy_dir")
    if comfy_dir is not None and (not isinstance(comfy_dir, str) or not Path(comfy_dir).is_absolute()):
        raise LaunchError(f"'comfy_dir' must be an absolute ComfyUI folder in {path}")
    pc = config.get("photocraft")
    pc_paths = {"token_file", "exchange", "read_root", "executable", "editor_config"}
    if pc is not None and (
        not isinstance(pc, dict) or set(pc) != pc_paths | {"port"} or not _port(pc["port"])
        or any(not isinstance(pc[key], str) or not Path(pc[key]).is_absolute() for key in pc_paths)
    ):
        raise LaunchError(f"Invalid saved PhotoCraft connection settings in {path}")
    return config


def service_environment(config, environ):
    """Configured defaults for the worker; an explicit process environment always wins."""
    result = dict(environ)
    pc = config.get("photocraft")
    if pc is not None:
        for key, name in (("port", "SHP_PC_PORT"), ("token_file", "SHP_PC_TOKEN_FILE"),
                          ("exchange", "SHP_PC_EXCHANGE"), ("read_root", "SHP_PC_READ_ROOT"),
                          ("executable", "PHOTOCRAFT_BIN"), ("editor_config", "PHOTOCRAFT_CONFIG_DIR")):
            result.setdefault(name, str(pc[key]))
    for key, name in (("comfy", "COMFY"), ("comfy_dir", "COMFY_DIR")):
        if config.get(key) and f"AIFILL_{name}" not in result and f"SHPC_{name}" not in result:
            result[f"AIFILL_{name}"] = config[key]
    # manage_comfy (default on): start ComfyUI with AI Fill; the supervisor stops the one it started on Quit.
    result.setdefault("AIFILL_COMFY_AUTOSTART", "1" if manage_comfy(config) else "0")
    return result


def manage_comfy(config):
    return config.get("manage_comfy", True)


def update_config(path, change):
    """Apply change(config) to launcher.json under its lock. The result is validated before it replaces the file."""
    temporary = None
    with file_lock(path.with_suffix(path.suffix + ".lock")):
        config = read_config(path)
        change(config)
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=path.name + ".", delete=False) as out:
                temporary = Path(out.name)
                json.dump(config, out, indent=2)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
            read_config(temporary)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return config


def set_startup(path, name, enabled):
    if name != MODULE or type(enabled) is not bool:
        raise LaunchError("Startup preference requires a known module and a boolean")
    return update_config(path, lambda config: config["startup"].__setitem__(name, enabled))["startup"]


def probe(port):
    """None means no listener; an occupied but wrong/unhealthy port is an explicit failure."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5 if sys.platform == "win32" else 1):
            pass
    except OSError as error:
        if isinstance(error, ConnectionRefusedError) or error.errno == errno.ECONNREFUSED:
            return None
        raise LaunchError(f"Cannot check local port {port}: {error}") from error
    try:
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            result = json.loads(response.read(16384))
    except (OSError, URLError, ValueError) as error:
        raise LaunchError(f"Port {port} is occupied but is not a healthy AI Fill server: {error}. "
                          "No process was stopped. Choose different ports in launcher.json.") from error
    if not isinstance(result, dict):
        raise LaunchError(f"Port {port} returned an invalid server identity")
    return result


def interpreter_key(path):
    """python.exe and pythonw.exe of one venv are the same interpreter for identity purposes."""
    value = str(path or "")
    return value[:-len("pythonw.exe")] + "python.exe" if value.lower().endswith("pythonw.exe") else value


def verify(found, expected, port):
    for key in ("application", "module", "package", "python", "data"):
        same = (interpreter_key(found.get(key)) == interpreter_key(expected.get(key)) if key == "python"
                else found.get(key) == expected.get(key))
        if not same:
            raise LaunchError(f"Port {port} belongs to a different server/configuration ({key} mismatch). "
                              "No process was stopped; choose different ports in launcher.json.")


def ensure_shell(config_path, data, config, logs):
    port = config["shell_port"]
    expected = identity("shell", data)

    def check(found):
        verify(found, expected, port)
        if found.get("shell_protocol") != 1 or found.get("ports") != config["ports"]:
            raise LaunchError(f"Port {port} belongs to an incompatible AI Fill supervisor. "
                              "Close its work before changing launcher configuration.")

    found = probe(port)
    if found is not None:
        check(found)
        accepted = False
        if not found.get("draining"):
            try:
                with build_opener(ProxyHandler({})).open(
                        Request(f"http://127.0.0.1:{port}/api/ui/reserve", data=b"{}", method="POST",
                                headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}),
                        timeout=3) as response:
                    accepted = json.load(response)["accepted"]
            except HTTPError as error:
                if error.code != 409:
                    raise
        if accepted:
            return found
        from .shared.owned_process import process_identity
        try:
            old_identity = found.get("process_identity")
            ticks = (old_identity if old_identity is not None else process_identity(found["pid"]))[1]
            wait_for_exit(found["pid"], ticks)
        except (FileNotFoundError, ProcessLookupError):
            pass
        # A draining supervisor must fully exit before any new listener is created.
        if probe(port) is not None:
            raise LaunchError("Another supervisor acquired the port during shutdown. Relaunch AI Fill.")
    environment = dict(os.environ)
    environment["SHP_SERVER_INSTANCE"] = uuid.uuid4().hex
    log_path = logs / "shell.log"
    with log_path.open("ab") as log:
        process = subprocess.Popen(
            [background_python(), "-u", "-m", "shp_ai_fill.supervisor",
             "--config", str(config_path.resolve()), "--data", str(data), "--state", str(logs)],
            env=environment, cwd=str(data), stdout=log, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, **detached_options(),
        )
    deadline = time.monotonic() + 40
    failure = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise LaunchError(f"AI Fill supervisor exited with status {process.returncode}. See {log_path}")
        try:
            found = probe(port)
            if found is not None:
                check(found)
                # The Windows venv python.exe is a launcher whose child is the real server, so the pid differs;
                # the per-start random instance id (known only to this launcher) is the identity there.
                if found.get("instance") != environment["SHP_SERVER_INSTANCE"] or (
                        sys.platform != "win32" and found.get("pid") != process.pid):
                    raise LaunchError(f"Another process acquired port {port} while AI Fill was starting")
                threading.Thread(target=process.wait, daemon=True).start()
                return found
        except LaunchError as error:
            failure = error
        time.sleep(0.15)
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    raise LaunchError(f"AI Fill supervisor did not become ready. See {log_path}. {failure or ''}")


def background_python():
    """Interpreter for processes that must never own a console window (pythonw.exe on Windows)."""
    if sys.platform == "win32":
        from .shared.windows_process import background_python as windows_python
        return windows_python()
    return sys.executable


def detached_options():
    if sys.platform == "win32":
        from .shared.windows_process import detached_options as windows_options
        return windows_options()
    return {"start_new_session": True}


def app_dirs():
    """(data, state): the AI Fill data folder (honours AIFILL_DATA) and its log folder."""
    return data_folder(), state_root()


def default_config_path():
    return global_config_dir() / "launcher.json"


def log_line(message):
    """Notes go to the console when there is one, and always to launcher.log."""
    if sys.stderr is not None:
        print(message, file=sys.stderr, flush=True)
    try:
        state = app_dirs()[1]
        state.mkdir(parents=True, exist_ok=True)
        with (state / "launcher.log").open("a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {message}\n")
    except OSError:
        pass


def write_default_config(path):
    """A default launcher.json on first start. Never overwrites."""
    config = {"ports": DEFAULT_PORTS, "shell_port": SHELL_PORT, "startup": {MODULE: True}}
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as out:
            out.write(json.dumps(config, indent=2) + "\n")
    except FileExistsError:
        return False
    return True


def desktop_command(url, data):
    if sys.platform == "win32":
        command = [background_python(), "-m", "shp_ai_fill.desktop.windows_controller",
                   "--url", url, "--data-dir", str(data / "webview")]
        checked = subprocess.run([*command, "--check"], capture_output=True, text=True, timeout=30,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        if checked.returncode:
            raise LaunchError(f"Desktop runtime unavailable: {(checked.stderr or checked.stdout).strip()}. "
                              "Run `uv sync --locked` (installs pywebview/pystray) and install the "
                              "Microsoft Edge WebView2 Runtime, or use --no-browser and the loopback URL.")
        return command
    command = [background_python(), "-m", "shp_ai_fill.desktop.qt_controller",
               "--url", url, "--data-dir", str(data / "webview")]
    checked = subprocess.run([*command, "--check"], capture_output=True, text=True, timeout=30)
    if checked.returncode:
        raise LaunchError(f"Desktop runtime unavailable: {(checked.stderr or checked.stdout).strip()}. "
                          "Run `uv sync --locked` (installs pywebview/PySide6), or use --no-browser and the "
                          "loopback URL.")
    return command


def wait_for_exit(pid, start_ticks, timeout=90):
    from .shared.owned_process import process_identity
    deadline = time.monotonic() + timeout
    while True:
        try:
            current = process_identity(pid)
        except (FileNotFoundError, ProcessLookupError):
            return
        if current[1] != start_ticks:
            return
        if time.monotonic() >= deadline:
            raise LaunchError(f"Previous AI Fill process {pid} has not exited. Restart aborted; no duplicate started.")
        time.sleep(.1)


def launch(config_path, no_browser=False):
    config = read_config(config_path)
    data, state = app_dirs()
    state.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    urls = [f"http://127.0.0.1:{config['shell_port']}/"]
    command = None if no_browser else desktop_command(urls[0], data)
    if command:
        command.extend(["--launcher-python", background_python(), "--launcher-config", str(config_path.resolve())])
    with file_lock(state / "launcher.lock"):
        shell = ensure_shell(config_path, data, config, state)
    if command:
        with (state / "desktop.log").open("ab") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, **detached_options())
        try:
            code = process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            code = None  # The owning desktop process remains attached while running.
            threading.Thread(target=process.wait, daemon=True).start()
        if code not in (0, None):
            raise LaunchError(f"AI Fill window exited with status {code}. Servers remain available; "
                              f"see {state / 'desktop.log'}")
    return {"urls": urls, "servers": {"shell": shell["pid"]}, "logs": str(state)}


def has_console():
    return sys.stderr is not None and os.path.basename(sys.executable).lower() != "pythonw.exe"


def report_failure(message):
    """Startup failures under pythonw have no console: always log them and show a MessageBox there."""
    log_line(message)
    if sys.platform == "win32" and not has_console():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message[:1500], APP, 0x10)  # MB_ICONERROR


def main():
    parser = argparse.ArgumentParser(description=f"Show the {APP} desktop window and tray")
    parser.add_argument("--config", type=Path, default=default_config_path())
    parser.add_argument("--wait-for-exit", nargs=2, type=int, action="append", default=[], metavar=("PID", "START_TICKS"))
    parser.add_argument("--no-browser", action="store_true", help="start/reuse the services without opening a window")
    args = parser.parse_args()
    try:
        if not env("DATA"):
            migrate_legacy_data(log_line)
        if write_default_config(args.config):
            log_line(f"Wrote default launcher configuration {args.config}")
        for pid, ticks in args.wait_for_exit:
            wait_for_exit(pid, ticks)
        result = launch(args.config, args.no_browser)
    except (LaunchError, OSError) as error:
        report_failure(f"{APP}: {error}")
        if sys.platform != "win32" and shutil.which("notify-send"):
            subprocess.run(["notify-send", "--urgency=critical", APP, str(error)], check=False)
        raise SystemExit(1)
    except Exception:
        import traceback
        report_failure(f"{APP}: unexpected startup error\n\n{traceback.format_exc()}")
        raise SystemExit(1)
    if sys.stdout is not None:
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
