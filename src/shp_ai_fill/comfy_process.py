"""The ComfyUI that AI Fill started itself.

It is remembered in the data folder, so the supervisor can stop it when AI Fill quits (also after a restart of the
worker, whose memory is gone). A ComfyUI that the user started is never recorded and never stopped. The record holds
the process identity (pid plus creation time), so a reused pid is not mistaken for ComfyUI.
"""

import json
import os
import signal
import subprocess
import sys
import time

from .shared.owned_process import process_identity

RECORD = "comfy-process.json"


def record(data, pid):
    """Remember a ComfyUI process that AI Fill just started."""
    path = data / RECORD
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": pid, "identity": list(process_identity(pid))}))


def recorded(data):
    """The pid of the recorded ComfyUI if it is still that same process; a stale record is removed."""
    path = data / RECORD
    try:
        saved = json.loads(path.read_text())
        pid, identity = int(saved["pid"]), list(saved["identity"])
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        path.unlink(missing_ok=True)
        return None
    try:
        if list(process_identity(pid)) == identity:
            return pid
    except (ProcessLookupError, FileNotFoundError, OSError):
        pass
    path.unlink(missing_ok=True)
    return None


def stop(data, wait=10):
    """Stop the recorded ComfyUI (with any child processes). True when one was stopped."""
    pid = recorded(data)
    if pid is None:
        return False
    if sys.platform == "win32":
        # Started detached without a console, so there is no Ctrl+C to send: end the process tree.
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=wait)
    else:
        try:  # started with start_new_session, so its process group is its own
            os.killpg(pid, signal.SIGTERM)
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline and recorded(data) == pid:
                time.sleep(0.2)
            if recorded(data) == pid:
                os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    (data / RECORD).unlink(missing_ok=True)
    return True
