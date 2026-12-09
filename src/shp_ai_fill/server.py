"""SHP AI Fill: local Crop & Expand and Patch Fill through ComfyUI.

Run: uv run shp-ai-fill [--port 8768] [--comfy URL] [--dir pictures ...]
Then open http://127.0.0.1:8768. The server only listens on 127.0.0.1.

The connection (PhotoCraft, Photoshop or Standalone, saved in $AIFILL_DATA/connection.json) decides where pictures
come from. PhotoCraft: Get Image takes the active document (merged); Send Result grows that document's canvas and adds
the generated area as one layer (one undo step). Photoshop (Windows): the paired "AI Fill Connector" panel talks to
this server's /api/photoshop/ routes (shared/photoshop.py); Get Image reads an sRGB copy of the active document and
Send Result changes its canvas and adds the layer as one history step (photoshop_bridge.py). Standalone: Get Image opens a local file (desktop file chooser, or the
--dir folders in a plain browser); Send Result saves a numbered PNG beside it.
"""
import argparse
import base64
import datetime
import io
import json
import os
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
from PIL import Image
from shp_ai_fill.shared.ui import stylesheet, theme_script
from shp_ai_fill.shared.health import identity
from shp_ai_fill.shared.lifecycle import BrowserHandler, BrowserServer, script
from shp_ai_fill.shared.local_output import write_local_result
from shp_ai_fill.shared.photoshop import Broker as PhotoshopBroker, CredentialStore, handle_http as photoshop_http
from shp_ai_fill.shared.platform_paths import data_folder, env

from . import comfy_process
from . import expand as X
from . import photocraft_bridge as PCB
from . import photoshop_bridge as PSB
from . import segment as SAM

HTML = Path(__file__).resolve().parent / "ui" / "index.html"
DATA = data_folder()
SETTINGS_FILE = DATA / "settings.json"
PRESETS_FILE = DATA / "presets.json"
CONNECTION_FILE = DATA / "connection.json"
CONNECTIONS = ("photocraft", "photoshop", "standalone")
PHOTOSHOP_AVAILABLE = sys.platform == "win32"  # Photoshop and its DPAPI pairing store are Windows-only here
IMG_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}
LOCK = threading.Lock()
DIRS = []
BRIDGE = {"b": None}
PHOTOSHOP = {"broker": None, "bridge": None}
STATE = {"img": None, "name": None, "doc": None, "job": X.Job(), "thread": None, "seq": 0, "imgs": {},
         "segment": X.Job(), "upload": {}}
SEGMENT_LOCK = threading.Lock()  # one Select detection at a time; it runs outside LOCK so the page stays responsive
PATCH_KEYS = ({key for key in X.DEFAULTS if key.startswith(("fill_", "patch3_"))} - {"fill_clip_device"}) | {
    "prompt", "patch_context"}
PATCH_DEFAULTS = {**X.DEFAULTS, **X.PATCH_DEFAULTS, "method": "flux1_fill"}


def crop_mode(req):
    mode = req.get("mode", "expand")
    if mode not in ("expand", "patch"):
        raise ValueError("unknown Crop mode")
    return mode


def patch_settings(values):
    method = values.get("method") if values.get("method") in X.PATCH_METHODS else "flux1_fill"
    return {**{key: values.get(key, PATCH_DEFAULTS[key]) for key in PATCH_KEYS}, "method": method}


def initialize_patch():
    """Snapshot pre-separation Fill values once, before either mode can edit them."""
    path = SETTINGS_FILE.with_name("patch-settings.json")
    if not path.exists():
        X.fill_settings(path, patch_settings(X.load_settings(SETTINGS_FILE)), defaults=PATCH_DEFAULTS)


def initialize_patch_presets():
    presets_path = PRESETS_FILE.with_name("patch-presets.json")
    if not presets_path.exists():
        old = read_presets()
        write_presets({"presets": {name: patch_settings(values) for name, values in old["presets"].items()},
                       "last": old["last"]}, presets_path)


def mode_settings(req, values=None, reset=False):
    mode = crop_mode(req)
    if mode == "patch" or values or reset:
        initialize_patch()
    path = SETTINGS_FILE.with_name("patch-settings.json") if mode == "patch" else SETTINGS_FILE
    shared = X.load_settings(SETTINGS_FILE)["fill_clip_device"]
    values = dict(values or {})
    if mode == "patch":
        if values.keys() - PATCH_KEYS - {"fill_clip_device", "method"}:
            raise X.ExpandError("Patch Fill accepts only its own settings")
        if "method" in values and values["method"] not in X.PATCH_METHODS:
            raise X.ExpandError("Patch Fill uses FLUX.1 Fill or FLUX.3 Klein")
        if reset:
            values["method"] = "flux1_fill"
    elif values.keys() & X.PATCH_DEFAULTS.keys():
        raise X.ExpandError("patch context is only available in Patch Fill")
    result = X.fill_settings(path, values or None, reset, defaults=PATCH_DEFAULTS if mode == "patch" else None)
    if mode == "patch" and "fill_clip_device" in values:
        X.fill_settings(SETTINGS_FILE, {"fill_clip_device": result["fill_clip_device"]})
        shared = result["fill_clip_device"]
    if mode == "patch":
        result.update(method=result["method"] if result["method"] in X.PATCH_METHODS else "flux1_fill",
                      fill_clip_device=shared)
    elif reset:
        result = X.fill_settings(SETTINGS_FILE, {"fill_clip_device": shared})
    return result


def mode_presets_path(req):
    initialize_patch_presets()
    if crop_mode(req) == "patch":
        return PRESETS_FILE.with_name("patch-presets.json")
    return PRESETS_FILE


def connection():
    try:
        selected = json.loads(CONNECTION_FILE.read_text(encoding="utf-8")).get("connection")
    except (OSError, ValueError, AttributeError):
        selected = None
    return selected if selected in CONNECTIONS else "photocraft"


def api_connection(req):
    """Read or choose the connection. Changing it drops the editor binding of the loaded picture."""
    if "connection" not in req:
        return {"connection": connection(), "photoshop_available": PHOTOSHOP_AVAILABLE}
    selected = req["connection"]
    if selected not in CONNECTIONS:
        raise ValueError("connection must be photocraft, photoshop or standalone")
    if selected == "photoshop" and not PHOTOSHOP_AVAILABLE:
        raise ValueError("the Photoshop connection is only available on Windows")
    if running():
        raise ValueError("wait for the running generation to finish or cancel it")
    if selected != connection():
        CONNECTION_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONNECTION_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"connection": selected}), encoding="utf-8")
        tmp.replace(CONNECTION_FILE)
        if STATE.get("source_kind") in ("photocraft", "photoshop"):
            STATE.update(doc=None, source_kind=None)
    return {"connection": selected, "photoshop_available": PHOTOSHOP_AVAILABLE}


def photoshop_broker():
    """The pairing and job queue for the Photoshop panel; its token is kept DPAPI-protected in the data folder."""
    if PHOTOSHOP["broker"] is None:
        PHOTOSHOP["broker"] = PhotoshopBroker(CredentialStore(DATA / "photoshop" / "credential.dpapi"))
    return PHOTOSHOP["broker"]


def api_photoshop_pair(req):
    """A one-time code (2 minutes) to type into the AI Fill Connector panel."""
    if not PHOTOSHOP_AVAILABLE:
        raise ValueError("the Photoshop connection is only available on Windows")
    return photoshop_broker().pairing_code()


def api_photoshop_revoke(req):
    if STATE.get("source_kind") == "photoshop":
        STATE.update(doc=None, source_kind=None)
    return photoshop_broker().revoke()


def photoshop_status():
    broker = photoshop_broker()
    if not broker.connected():
        return {"connected": False, "code": "photoshop",
                "message": "Open the AI Fill Connector panel in Photoshop and pair it with AI Fill."}
    try:
        result = broker.execute("status", {})
    except PCB.ControlError as error:
        return {"connected": False, "message": str(error), "code": "photoshop"}
    return {"connected": True, "doc": result.get("doc")}


def bridge():
    if connection() == "standalone":
        raise ValueError("Standalone has no PhotoCraft connection; choose PhotoCraft as the connection")
    if connection() == "photoshop":
        broker = photoshop_broker()
        if PHOTOSHOP["bridge"] is None or PHOTOSHOP["bridge"].broker is not broker:
            PHOTOSHOP["bridge"] = PSB.Bridge(broker)
        return PHOTOSHOP["bridge"]
    if BRIDGE["b"] is None:
        BRIDGE["b"] = PCB.Bridge()
    return BRIDGE["b"]


def list_images():
    out = []
    for d in DIRS:
        for p in sorted(Path(d).expanduser().glob("*")):
            if p.suffix.lower() in IMG_EXT:
                out.append({"name": p.name, "path": str(p)})
    return out


def jpeg_bytes(im, q=90, max_side=None):
    im = im.convert("RGB")
    if max_side and max(im.size) > max_side:
        k = max_side / max(im.size)
        im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=q)
    return buf.getvalue()


def running():
    return STATE["thread"] is not None and STATE["thread"].is_alive()


def api_load(req):
    path = Path(req["path"]).expanduser().absolute()
    if path.suffix.lower() not in IMG_EXT or not path.is_file():
        raise ValueError(f"not an image file: {path}")
    if running():
        raise ValueError("wait for the running expansion to finish or cancel it")
    with Image.open(path) as im:
        im.load()
        rgb = X.to_srgb(im)
    directory = path.parent.stat()
    preview = jpeg_bytes(rgb, 92, 2400)
    STATE.update(img=rgb, name=path.name, doc=None, seq=STATE["seq"] + 1, job=X.Job(),
                 path=str(path), source_kind="local", source_directory=(directory.st_dev, directory.st_ino))
    STATE["imgs"]["xorig"] = preview
    for k in [k for k in STATE["imgs"] if k.startswith("xvar")]:
        del STATE["imgs"][k]
    STATE["imgs"].pop("xresult", None)
    return {"name": path.name, "width": rgb.width, "height": rgb.height, "seq": STATE["seq"],
            "ratios": X.RATIOS, "limit": X.EXPAND_LIMIT, "source_kind": "local"}


def api_fetch(req):
    if running():
        raise ValueError("wait for the running expansion to finish or cancel it")
    kind = "photoshop" if connection() == "photoshop" else "photocraft"
    if kind == "photoshop" and not photoshop_broker().connected():
        raise ValueError("Open the AI Fill Connector panel in Photoshop and pair it with AI Fill")
    path, doc = bridge().fetch(DATA / "inbox")
    res = api_load({"path": str(path)})
    STATE["doc"] = doc
    STATE["source_kind"] = res["source_kind"] = kind
    res["pc_doc"] = doc
    return res


def api_run(req):
    if STATE["img"] is None:
        raise ValueError("load a picture first")
    if running():
        raise ValueError("Crop generation is already running")
    img = STATE["img"]
    if "seq" in req and req["seq"] != STATE["seq"]:
        raise ValueError("the loaded image changed; paint the patch again")
    mode = crop_mode(req)
    if mode == "patch" and req.get("seq") != STATE["seq"]:
        raise ValueError("the loaded image changed; paint the patch again")
    mask = X.patch_mask(req.get("mask"), img.size) if mode == "patch" else None
    margins, size = ((0, 0, 0, 0), img.size) if mask is not None else X.frame_margins(
        img.width, img.height, req.get("ratio"), req["x"], req["y"], req["w"], req.get("h"))
    settings = mode_settings(req)
    prompt, seed = str(req.get("prompt", settings["prompt"])), int(req.get("seed", -1))
    variations = int(req.get("variations", 1))
    if not 1 <= variations <= X.MAX_VARIATIONS:
        raise ValueError(f"variations must be between 1 and {X.MAX_VARIATIONS}")
    job = X.Job()
    job.state, job.text = "running", "Contacting ComfyUI..."
    STATE["job"] = job
    STATE["imgs"].pop("xresult", None)
    for k in [k for k in STATE["imgs"] if k.startswith("xvar")]:
        del STATE["imgs"][k]

    def publish(index, result):
        preview = jpeg_bytes(result["canvas"], 92, 2400)
        STATE["imgs"][f"xvar{index}"] = preview
        if index == 0:
            STATE["imgs"]["xresult"] = preview

    def work():
        try:
            if mask is not None:
                X.patch_variations(img, mask, prompt, job, seed, settings, variations, on_result=publish)
            else:
                X.expand_variations(img, margins, prompt, job, seed, settings, variations, on_result=publish)
            with job.lock:
                job.state, job.fraction, job.text, job.message = "done", 1.0, "Done", ""
        except Exception as e:  # shown on the page
            cancelled = job.cancel or isinstance(e, X.Cancelled)
            with job.lock:
                job.state = "cancelled" if cancelled else "error"
                if cancelled:
                    job.message = (f"Cancelled. Kept {len(job.results)} completed result(s)." if job.results
                                   else "Cancelled: nothing was changed.")
                else:
                    job.message = str(e) if isinstance(e, X.ExpandError) else f"{type(e).__name__}: {e}"

    STATE["thread"] = threading.Thread(target=work, daemon=True)
    STATE["thread"].start()
    return {"margins": margins, "size": size}


def api_job(req):
    return STATE["job"].snapshot()


def api_cancel(req):
    for job in (STATE["job"], STATE.get("segment")):
        if job is None:
            continue
        with job.lock:
            job.cancel = True
            job.text = "Cancelling..."
    return {}


def api_select(req):
    """Choose which finished variation Send and Save use; the main view shows it."""
    job = STATE["job"]
    i = int(req.get("index", -1))
    with job.lock:
        if not job.results or not 0 <= i < len(job.results):
            raise ValueError("no such variation")
        job.selected, job.result = i, job.results[i]
        canvas = job.result["canvas"]
    STATE["imgs"]["xresult"] = jpeg_bytes(canvas, 92, 2400)
    return {"selected": i}


def api_send(req):
    res = STATE["job"].result
    if res is None:
        raise ValueError("generate a result first")
    if STATE["doc"] is None:
        raise ValueError("get a picture from PhotoCraft first")
    if res.get("mode") == "patch":
        return {"sent": True, **bridge().send_patch(np.asarray(res["layer"], np.uint8), STATE["doc"])}
    return {"sent": True, **bridge().send_expand(np.asarray(res["layer"], np.uint8), STATE["doc"], res["margins"])}


def api_segment_status(req):
    """Can Select run: SAM nodes and model in ComfyUI, and the SAM checkpoints to choose from."""
    return {**SAM.status(req.get("model") or None), "model": SAM.MODEL, "defaults": SAM.DEFAULTS,
            "max_detections": SAM.MAX_DETECTIONS}


def api_segment(req):
    """Detect `prompt` in the loaded picture with SAM; answers the mask as a PNG (red, alpha = selected)."""
    img, seq = STATE["img"], STATE["seq"]
    if img is None:
        raise ValueError("load a picture first")
    if req.get("seq") != seq:
        raise ValueError("the loaded image changed; select again")
    if not SEGMENT_LOCK.acquire(blocking=False):
        raise ValueError("a selection is already being made")
    try:
        job = STATE["segment"] = X.Job()
        upload = STATE.setdefault("upload", {})
        if upload.get("seq") != seq:
            upload.clear()
            upload["seq"] = seq
        mask = SAM.detect(img, str(req.get("prompt", "")), req.get("model") or None,
                          {key: req[key] for key in SAM.SETTINGS if key in req}, job=job, upload=upload)
    finally:
        SEGMENT_LOCK.release()
    if STATE["seq"] != seq:
        raise ValueError("the loaded image changed; select again")
    rgba = Image.merge("RGBA", (Image.new("L", mask.size, 255), Image.new("L", mask.size, 60),
                                Image.new("L", mask.size, 90), mask))
    buffer = io.BytesIO()
    rgba.save(buffer, "PNG", compress_level=6)
    return {"mask": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
            "selected": int(np.count_nonzero(np.asarray(mask))), "seq": seq}


def api_selection_send(req):
    """Use the Select mask outside AI Fill: as the selection of the source document in PhotoCraft or Photoshop, or,
    for a local picture, as a PNG mask beside it."""
    if running():
        raise ValueError("wait for the running generation to finish or cancel it")
    if STATE["img"] is None or req.get("seq") != STATE["seq"]:
        raise ValueError("the loaded image changed; select again")
    mask = SAM.feather(X.patch_mask(req.get("mask"), STATE["img"].size), int(req.get("feather", 0)))
    values = np.ascontiguousarray(np.asarray(mask, np.uint8))
    kind = STATE.get("source_kind")
    if kind in ("photocraft", "photoshop"):
        if kind == "photoshop" and connection() != "photoshop":
            raise ValueError("this picture came from Photoshop; choose Photoshop as the connection")
        if kind == "photoshop" and not photoshop_broker().connected():
            raise ValueError("Photoshop is disconnected; open the AI Fill Connector panel to send the selection")
        if kind == "photocraft" and connection() == "standalone":
            raise ValueError("this picture came from PhotoCraft; choose PhotoCraft as the connection")
        if STATE["doc"] is None:
            raise ValueError("get the picture from the editor again")
        return {"sent": True, **bridge().send_selection(values, STATE["doc"])}
    if kind != "local" or not STATE.get("path"):
        raise ValueError("Get Image again to establish the output destination")
    buffer = io.BytesIO()
    Image.fromarray(values, "L").save(buffer, "PNG")
    return {"saved": True, "path": write_local_result(STATE["path"], "shpmask", buffer.getvalue(),
                                                      STATE["source_directory"])}


def api_pc_status(req):
    if connection() == "standalone":
        return {"connected": False, "message": "Standalone has no PhotoCraft connection.", "code": "standalone"}
    if connection() == "photoshop":
        return photoshop_status()
    try:
        return bridge().status()
    except PCB.ControlError as error:
        return {"connected": False, "message": str(error), "code": error.code}


def api_send_result(req):
    if running():
        raise ValueError("wait for the running expansion to finish or cancel it")
    if req.get("seq", STATE["seq"]) != STATE["seq"]:
        raise ValueError("the loaded image changed; select its result again before sending")
    res = STATE["job"].result
    if res is None:
        raise ValueError("generate a result first")
    if STATE.get("source_kind") == "photoshop":
        if connection() != "photoshop":
            raise ValueError("this picture came from Photoshop; choose Photoshop as the connection to send it")
        if not photoshop_broker().connected():
            raise ValueError("Photoshop is disconnected; open the AI Fill Connector panel to send this picture")
        return api_send(req)
    if STATE.get("source_kind") == "photocraft":
        if connection() == "standalone":
            raise ValueError("this picture came from PhotoCraft; choose PhotoCraft as the connection to send it")
        if not api_pc_status({})["connected"]:
            raise ValueError("PhotoCraft is disconnected; reconnect to send this PhotoCraft source")
        return api_send(req)
    if STATE.get("source_kind") != "local" or not STATE.get("path"):
        raise ValueError("Get Image again to establish the output destination")
    buffer = io.BytesIO()
    res["canvas"].save(buffer, "PNG")
    path = write_local_result(STATE["path"], "shpcrop", buffer.getvalue(), STATE["source_directory"])
    return {"saved": True, "path": path}


def api_save(req):
    res = STATE["job"].result
    if res is None:
        raise ValueError("generate a result first")
    mode = "patch" if res.get("mode") == "patch" else "expand"
    out = DATA / "results" / f"{Path(STATE['name']).stem}_{mode}_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    res["canvas"].save(out)
    return {"path": str(out)}


def api_status(req):
    """Is ComfyUI reachable and complete; plus the settings and the model lists for the page."""
    settings = mode_settings(req)
    defaults = PATCH_DEFAULTS if crop_mode(req) == "patch" else X.DEFAULTS
    return {**X.status(settings, mode=crop_mode(req)), "settings": settings, "defaults": defaults, "comfy": X.COMFY_URL}


def api_comfy_free(req):
    if running():
        raise ValueError("Crop is generating; finish or cancel it before freeing Comfy memory")
    comfy = X.Comfy()
    try:
        queue = json.loads(comfy._req("GET", "/queue", timeout=5))
    except ValueError as error:
        raise ValueError("Could not verify the Comfy queue; memory release was not requested") from error
    if not isinstance(queue, dict) or any(
            not isinstance(queue.get(key), list) for key in ("queue_running", "queue_pending")):
        raise ValueError("Could not verify the Comfy queue; memory release was not requested")
    if queue["queue_running"] or queue["queue_pending"]:
        raise ValueError("Comfy has running or queued work; wait until its queue is empty before freeing memory")
    if running():
        raise ValueError("Crop is generating; memory release was not requested")
    comfy._req("POST", "/free", json.dumps({"unload_models": True, "free_memory": True}).encode(),
               {"Content-Type": "application/json"}, timeout=10)
    return {"requested": True, "message": "Memory release requested"}


COMFY_DIR = Path(env("COMFY_DIR", "~/ComfyUI")).expanduser()
COMFY_PROC = {"p": None}


def comfy_command(folder, port, windows=None):
    """(working folder, command) that starts a local ComfyUI, or None. Its own venv/.venv first; on Windows also
    the portable build's python_embeded beside the ComfyUI folder."""
    windows = sys.platform == "win32" if windows is None else windows
    home = X.comfy_home(folder)
    if not (home / "main.py").is_file():
        return None
    for venv in ("venv", ".venv"):
        python = home / venv / ("Scripts/python.exe" if windows else "bin/python")
        if python.is_file():
            return home, [str(python), "main.py", "--port", str(port)]
    if windows:
        python = home.parent / "python_embeded" / "python.exe"
        if python.is_file():
            # The portable build's own flag, minus its browser tab: AI Fill starts ComfyUI in the background.
            return home, [str(python), "-s", "main.py", "--windows-standalone-build", "--disable-auto-launch",
                          "--port", str(port)]
    return None


def spawn_comfy(command, cwd, log):
    """ComfyUI outlives this worker: it keeps running when the worker stops or AI Fill restarts (on Windows it
    leaves the worker's job object and gets no console window). With manage_comfy the supervisor stops it on Quit,
    found through comfy_process's record."""
    options = {"cwd": cwd, "stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        from shp_ai_fill.shared.windows_process import popen_outside_job
        return popen_outside_job(command, **options)
    return subprocess.Popen(command, start_new_session=True, **options)


def api_comfy_start(req):
    """Start the local ComfyUI in the background (own session, so it keeps running if this page's server stops)
    and record it as started by AI Fill."""
    state = X.status(X.load_settings(SETTINGS_FILE))
    if state["reachable"]:
        return {"started": False, "message": "ComfyUI is already running"}
    if state.get("busy"):  # a second copy would compete for the same GPU and port
        raise ValueError(state["message"])
    p = COMFY_PROC["p"]
    if p and p.poll() is None:
        return {"started": False, "message": "ComfyUI is still starting"}
    u = urllib.parse.urlparse(X.COMFY_URL)
    if u.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError(f"ComfyUI at {X.COMFY_URL} is not on this machine; start it there")
    found = comfy_command(COMFY_DIR, u.port or 8188)
    if found is None:
        raise ValueError(f"no ComfyUI found in {COMFY_DIR} (set comfy_dir in launcher.json or AIFILL_COMFY_DIR)")
    DATA.mkdir(parents=True, exist_ok=True)
    with open(DATA / "comfy.log", "ab") as log:
        COMFY_PROC["p"] = spawn_comfy(found[1], found[0], log)
    try:
        comfy_process.record(DATA, COMFY_PROC["p"].pid)  # so Quit can stop it (manage_comfy)
    except Exception as error:  # best effort: without a record, Quit just leaves this ComfyUI running
        print(f"Could not record the started ComfyUI: {error}", flush=True)
    return {"started": True, "message": "Starting ComfyUI"}


def autostart_comfy():
    """Start ComfyUI along with AI Fill (launcher setting manage_comfy). Reports instead of raising: AI Fill still
    opens when ComfyUI cannot be started here (not installed, remote address, or busy)."""
    try:
        with LOCK:
            print(f"ComfyUI autostart: {api_comfy_start({})['message']}", flush=True)
    except Exception as error:
        print(f"ComfyUI autostart skipped: {error}", flush=True)


SETUP_METHODS = (("expand", "flux2", "Crop & Expand: FLUX.2 dev"),
                 ("expand", "flux1_fill", "Crop & Expand: FLUX.1 Fill"),
                 ("expand", "flux2_klein", "Crop & Expand: FLUX.2 Klein"),
                 ("expand", "flux3_klein", "Crop & Expand: FLUX.3 Klein"),
                 ("patch", "flux1_fill", "Patch Fill: FLUX.1 Fill"),
                 ("patch", "flux3_klein", "Patch Fill: FLUX.3 Klein"))


def app_version():
    try:
        from importlib.metadata import version
        return version("shp-ai-fill")
    except Exception:  # running from a tree that is not installed
        return "unknown"


def api_setup(req):
    """First-start checklist: ComfyUI reachable (or startable here), each method's nodes and models, PhotoCraft."""
    try:
        info, error, busy = X.Comfy().object_info(), "", False
    except X.ExpandError as e:
        info, error, busy = None, str(e), isinstance(e, X.ComfyBusy)
    methods = []
    for mode, method, label in SETUP_METHODS:
        if info is None:
            ok, message = False, "ComfyUI is not responding" if busy else "ComfyUI is not reachable"
        else:
            try:
                result = X.status({**mode_settings({"mode": mode}), "method": method}, info=info, mode=mode)
                ok, message = result["ok"], result["message"]
            except (X.ExpandError, ValueError, KeyError) as e:
                ok, message = False, str(e)
        methods.append({"mode": mode, "method": method, "label": label, "ok": ok, "message": message})
    if info is None:
        ok, message = False, "ComfyUI is not responding" if busy else "ComfyUI is not reachable"
    else:
        result = SAM.status(info=info)
        ok, message = result["ok"], result["message"]
    methods.append({"mode": "select", "method": "sam3", "label": "Select: SAM 3.1", "ok": ok, "message": message})
    u = urllib.parse.urlparse(X.COMFY_URL)
    local = u.hostname in ("127.0.0.1", "localhost")
    return {"comfy": {"url": X.COMFY_URL, "reachable": info is not None, "busy": busy, "message": error,
                      "folder": str(COMFY_DIR),
                      "startable": local and not busy and comfy_command(COMFY_DIR, u.port or 8188) is not None},
            "node": info is not None and "SeamColorCorrect" in info,
            "methods": methods, "connection": connection(), "photocraft": setup_photocraft(),
            "photoshop_available": PHOTOSHOP_AVAILABLE,
            "app": {"version": app_version(), "data": str(DATA)}}


def setup_photocraft():
    """Editor status in setup words: a missing control token means 'not set up yet', not a file error.

    For Photoshop only the panel's heartbeat is checked: no command is sent to Photoshop from the setup check."""
    if connection() == "photoshop":
        if photoshop_broker().connected():
            return {"connected": True}
        return {"connected": False, "code": "photoshop", "message": "Not connected: install the AI Fill Connector "
                "in Photoshop, open it (Plugins menu), and pair it with the code from Settings & Info."}
    result = api_pc_status({})
    if not result.get("connected") and str(result.get("message", "")).startswith("no control token"):
        result = {**result, "message": "Not set up yet: PhotoCraft has not given AI Fill a control token. Start "
                                       "PhotoCraft with its AI Fill connection enabled, or choose Standalone."}
    return result


def api_settings(req):
    if (req.get("values") or req.get("reset")) and running():
        raise ValueError("wait for the running expansion to finish or cancel it")
    return mode_settings(req, req.get("values") or None, bool(req.get("reset")))


def read_presets(path=None):
    try:
        d = json.loads((path or PRESETS_FILE).read_text())
    except (OSError, ValueError):
        d = {}
    presets = d.get("presets") if isinstance(d.get("presets"), dict) else {}
    last = d.get("last") if d.get("last") in presets else None
    return {"presets": presets, "last": last}


def write_presets(d, path=None):
    path = path or PRESETS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2))
    tmp.replace(path)


def api_presets(req):
    return read_presets(mode_presets_path(req))


def api_preset_save(req):
    """Store the current settings under a name (new or overwrite) and make it the selected preset."""
    name = str(req.get("name", "")).strip()
    if not name or len(name) > 60:
        raise ValueError("give the preset a name (1-60 characters)")
    path = mode_presets_path(req)
    settings = mode_settings(req)
    d = read_presets(path)
    d["presets"][name] = patch_settings(settings) if crop_mode(req) == "patch" else settings
    d["presets"][name].pop("fill_clip_device", None)
    d["last"] = name
    write_presets(d, path)
    return d


def api_preset_load(req):
    """Make a saved preset the current settings (None = factory settings)."""
    if running():
        raise ValueError("wait for the running expansion to finish or cancel it")
    initialize_patch()
    path = mode_presets_path(req)
    d = read_presets(path)
    name = req.get("name")
    if name is None:
        mode_settings(req, reset=True)
    elif name in d["presets"]:
        values = patch_settings(d["presets"][name]) if crop_mode(req) == "patch" else {**X.DEFAULTS, **d["presets"][name]}
        values.pop("fill_clip_device", None)
        mode_settings(req, values)
    else:
        raise ValueError("no such preset")
    d["last"] = name
    write_presets(d, path)
    return d


def api_preset_delete(req):
    path = mode_presets_path(req)
    d = read_presets(path)
    if req.get("name") not in d["presets"]:
        raise ValueError("no such preset")
    del d["presets"][req["name"]]
    if d["last"] == req["name"]:
        d["last"] = None
    write_presets(d, path)
    return d


ROUTES = {"/api/connection": api_connection, "/api/comfy/start": api_comfy_start, "/api/comfy/free": api_comfy_free, "/api/presets": api_presets, "/api/presets/save": api_preset_save, "/api/presets/load": api_preset_load, "/api/presets/delete": api_preset_delete, "/api/select": api_select, "/api/settings": api_settings, "/api/status": api_status, "/api/setup": api_setup, "/api/load": api_load, "/api/fetch": api_fetch, "/api/run": api_run, "/api/job": api_job,
          "/api/cancel": api_cancel, "/api/send": api_send, "/api/save": api_save,
          "/api/pc/status": api_pc_status, "/api/send-result": api_send_result,
          "/api/connection/pair": api_photoshop_pair, "/api/connection/revoke": api_photoshop_revoke,
          "/api/segment": api_segment, "/api/segment/status": api_segment_status,
          "/api/selection/send": api_selection_send}
NO_LOCK = {"/api/job", "/api/cancel", "/api/segment"}  # must answer while a run is going; Select has SEGMENT_LOCK


class Handler(BrowserHandler, BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        # The Photoshop panel's own routes: outside LOCK (they must answer while Get/Send waits for Photoshop) and
        # outside owner/lifetime accounting (its polling is not user work and must not block Quit or Restart).
        if self.path.startswith("/api/photoshop/"):
            photoshop_http(self, photoshop_broker())
            return
        super().do_POST()

    def do_GET(self):
        if self.path.startswith("/api/photoshop/"):
            photoshop_http(self, photoshop_broker())
            return
        path = self.path.split("?")[0]
        if path == "/api/health":
            return self.send(200, json.dumps({**identity("fill", DATA),
                "ui_lifecycle": 1 if getattr(self.server, "lifetime", None) else 0}).encode(), "application/json")
        if path == "/static/lifecycle.js":
            return self.send(200, script(), "text/javascript; charset=utf-8")
        if path in ("/", "/index.html"):
            return self.send(200, HTML.read_bytes(), "text/html; charset=utf-8")
        if path == "/static/shp-ui.css":
            return self.send(200, stylesheet(), "text/css; charset=utf-8")
        if path == "/static/theme.js":
            return self.send(200, theme_script(), "text/javascript; charset=utf-8")
        if path == "/api/images":
            return self.send(200, json.dumps(list_images()).encode(), "application/json")
        if path in ("/img/xorig", "/img/xresult") or (path.startswith("/img/xvar") and path[9:].isdigit()):
            data = STATE["imgs"].get(path[5:])
            if data is None:
                return self.send(404, b"no image yet", "text/plain")
            return self.send(200, data, "image/jpeg")
        self.send(404, b"not found", "text/plain")

    def do_api_POST(self):
        try:
            if (self.path in ("/api/send-result", "/api/comfy/free", "/api/selection/send") or self.path.startswith("/api/connection")) and (
                    self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}"
                    or self.headers.get("Content-Type", "").split(";")[0] != "application/json"):
                return self.send(403, b'{"error":"Same-origin JSON requests required"}', "application/json")
            n = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(n) or b"{}")
            fn = ROUTES.get(self.path)
            if fn is None:
                return self.send(404, b"not found", "text/plain")
            if self.path in NO_LOCK:
                res = fn(req)
            else:
                with LOCK:
                    res = fn(req)
            self.send(200, json.dumps(res).encode(), "application/json")
        except Exception as e:  # report to the page instead of crashing the server
            self.send(400, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(), "application/json")


def main():
    ap = argparse.ArgumentParser(description="SHP AI Fill web UI")
    ap.add_argument("--port", type=int, default=8768)
    ap.add_argument("--close-with-ui", action="store_true", help="stop after the last UI tab closes (launcher use)")
    ap.add_argument("--comfy", default=None, help="ComfyUI address (default http://127.0.0.1:8188 or $AIFILL_COMFY)")
    ap.add_argument("--dir", nargs="*", default=[], help="folders whose pictures can be opened from the page")
    a = ap.parse_args()
    DIRS.extend(a.dir)
    if a.comfy:
        X.COMFY_URL = a.comfy.rstrip("/")
    srv = BrowserServer(("127.0.0.1", a.port), Handler, close_with_ui=a.close_with_ui,
                        busy=running, loaded=lambda: STATE["img"] is not None)
    print(f"SHP AI Fill: http://127.0.0.1:{srv.server_port}  (Ctrl+C to stop)", flush=True)
    if env("COMFY_AUTOSTART") == "1":
        threading.Thread(target=autostart_comfy, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
