"""TrackKit – look at, check, clean and analyse pose-tracking data (DeepLabCut, SLEAP, YOLO pose, …)
on top of the raw videos. Runs on your computer; the browser is only its window (http://127.0.0.1:5057).

Start:  python app.py            (or double-click start.command / start.bat)
Options: --port N   --no-browser
"""
from __future__ import annotations

import argparse
import base64
import re
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path


# ---------------------------------------------------------------------------- started without a window
# From the TrackKit icon / the installed app's Start button / at login there is no Terminal: everything TrackKit prints
# goes to ~/.trackkit/trackkit.log, and if its libraries are missing or broken it opens start.command / start.bat in a
# window (they install / repair them) instead of failing silently.
def _no_console() -> bool:
    try:
        return sys.stdout is None or not sys.stdout.isatty()
    except (AttributeError, ValueError):
        return True


if sys.stdout is None or sys.stderr is None:  # pythonw.exe on Windows
    try:
        (Path.home() / ".trackkit").mkdir(parents=True, exist_ok=True)
        _log = open(Path.home() / ".trackkit" / "trackkit.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or _log
        sys.stderr = sys.stderr or _log
    except OSError:
        pass


def _setup_window(problem: str):
    here = Path(__file__).resolve().parent
    print(f"TrackKit could not start: {problem}", file=sys.stderr)
    try:
        if os.name == "nt":
            import ctypes  # noqa: PLC0415
            ctypes.windll.user32.MessageBoxW(
                None, "TrackKit needs to install or repair its libraries first.\n\n"
                f"({problem})\n\nA window opens and does it now (1-3 minutes).", "TrackKit", 0x40)
            subprocess.Popen(["cmd.exe", "/c", "start", "TrackKit", str(here / "start.bat")], cwd=str(here))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", "Terminal", str(here / "start.command")])
    except Exception:  # noqa: BLE001
        pass
    sys.exit(1)


try:
    import numpy as np
    from flask import Flask, Response, jsonify, request, send_from_directory

    import exports
    import launcher
    import processing as pr
    import reference
    import trackio
    import updater
    import video
except ImportError as _exc:
    if _no_console() and __name__ == "__main__":
        _setup_window(str(_exc))
    raise
from launcher import open_ui

APP_DIR = Path(__file__).resolve().parent
VERSION = updater.read_version()
DATA_DIR = Path.home() / ".trackkit"
SETTINGS_FILE = DATA_DIR / "settings.json"
BACKUP_DIR = DATA_DIR / "backups"          # app backups made before each update
LOG_PATH = DATA_DIR / "trackkit.log"         # output when started from the app icon (no Terminal)
DEFAULT_PORT = 5057

DEFAULTS = {
    "recent_folders": [],
    "frame_width": 1280,          # frames are sent to the window at most this wide (pixels)
    "jpeg_quality": 82,
    "likelihood_threshold": 0.6,  # for the check (problems) and the first cleaning recipe
    "export_format": "same",      # same | dlc | long
    "export_likelihood": "mark",  # keep | mark
    "export_long": False,         # also a long table (one row per frame and point)
    "export_virtual": True,       # add your centroid points to the cleaned file
    "export_decimals": 3,
    "export_ego": False,          # also a table of egocentric coordinates
    "export_heatmap": True,       # also a heatmap picture
    "update_check": True,
    "update_auto": True,
    "update_cache": {},
    "just_updated": {},
}

app = Flask(__name__, static_folder=str(APP_DIR / "static"), static_url_path="/static")
app.json.sort_keys = False


def _no_window():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


# ============================================================================ settings
def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        s.update(json.loads(SETTINGS_FILE.read_text()))
    except Exception:
        pass
    return s


def save_settings(s: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2))
    os.replace(tmp, SETTINGS_FILE)


def clean_settings(new: dict, old: dict) -> dict:
    s = dict(old)

    def num(k, lo, hi, cast=float):
        if k in new:
            try:
                s[k] = min(hi, max(lo, cast(new[k])))
            except (TypeError, ValueError):
                pass
    num("frame_width", 320, 4096, int); num("jpeg_quality", 40, 98, int)
    num("likelihood_threshold", 0, 1); num("export_decimals", 0, 8, int)
    for k, opts in (("export_format", ("same", "dlc", "long", "nwb")), ("export_likelihood", ("keep", "mark"))):
        if new.get(k) in opts:
            s[k] = new[k]
    for k in ("export_long", "export_virtual", "export_ego", "export_heatmap", "update_check", "update_auto"):
        if k in new:
            s[k] = bool(new[k])
    return s


SETTINGS = load_settings()
SETTINGS_LOCK = threading.Lock()


def _set(**kw):
    with SETTINGS_LOCK:
        SETTINGS.update(kw)
        save_settings(SETTINGS)


@app.errorhandler(Exception)
def on_error(e):
    code = 404 if isinstance(e, FileNotFoundError) else getattr(e, "code", 500)
    if not isinstance(code, int):
        code = 500
    if code == 500 and not isinstance(e, (trackio.ReadError, ValueError, RuntimeError, OSError)):
        traceback.print_exc()
    return jsonify(error=str(e)), code


# ============================================================================ native dialogs
def pick_folder_dialog(prompt="Choose a folder") -> str:
    if sys.platform == "darwin":
        r = subprocess.run(["osascript", "-e", "activate", "-e",
                            f'POSIX path of (choose folder with prompt "{prompt}")'], capture_output=True, text=True)
        return r.stdout.strip().rstrip("/") if r.returncode == 0 else ""
    code = ("import tkinter as tk; from tkinter import filedialog; r = tk.Tk(); r.withdraw(); "
            "r.attributes('-topmost', True); "
            f"print(filedialog.askdirectory(title={prompt!r})); r.destroy()")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, **_no_window())
    return r.stdout.strip()


def pick_file_dialog(prompt="Choose a file", kind="data") -> str:
    if sys.platform == "darwin":
        types = '{"public.movie"}' if kind == "video" else '{"public.comma-separated-values-text", "public.data", "public.plain-text", "public.item"}'
        r = subprocess.run(["osascript", "-e", "activate", "-e",
                            f'POSIX path of (choose file with prompt "{prompt}" of type {types})'],
                           capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else ""
    if kind == "video":
        ft = [("Videos", " ".join("*" + e for e in sorted(trackio.VIDEO_EXTS))), ("All files", "*")]
    else:
        ft = [("Tracking data", "*.csv *.xlsx *.h5 *.hdf5 *.tsv *.txt *.nwb *.mat *.json *.npy *.npz"), ("All files", "*")]
    code = ("import tkinter as tk; from tkinter import filedialog; r = tk.Tk(); r.withdraw(); "
            "r.attributes('-topmost', True); "
            f"print(filedialog.askopenfilename(title={prompt!r}, filetypes={ft!r})); r.destroy()")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, **_no_window())
    return r.stdout.strip()


def reveal(path: Path):
    path = Path(path)
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)] if path.is_file() else ["open", str(path)])
    elif os.name == "nt":
        if path.is_file():
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path))  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])


# ============================================================================ routes: basics
@app.get("/")
def index():
    return send_from_directory(APP_DIR / "static", "index.html")


@app.get("/api/ping")
def ping():
    return jsonify(app="TrackKit", version=VERSION)


OPTIONAL_LIBS = {"h5py": "SLEAP .h5, DeepLabCut .h5, Facemap, idtracker.ai .h5 and NWB files",
                 "pynwb": "saving as NWB", "ndx_pose": "saving as NWB"}


def missing_libs() -> list:
    """Optional libraries that could not be installed (e.g. no ready-made version for a very new Python)."""
    import importlib.util
    return [{"name": k, "for": v} for k, v in OPTIONAL_LIBS.items() if importlib.util.find_spec(k) is None]


@app.get("/api/state")
def state():
    ucfg = updater.config()
    return jsonify(version=VERSION, settings=SETTINGS, update_repo=ucfg["repo"], git_copy=updater.is_git_checkout(),
                   shortcut=launcher.shortcut_exists(), defaults=DEFAULTS, platform=sys.platform,
                   python=sys.version.split()[0], step_info=pr.STEP_INFO, step_defaults=pr.DEFAULTS,
                   var_info=pr.VAR_INFO, formats=trackio.FORMAT_NAMES,
                   formula_funcs=[k for k in pr.SAFE_FUNCS if k != "pi"], missing=missing_libs())


@app.post("/api/settings")
def set_settings():
    global SETTINGS
    with SETTINGS_LOCK:
        SETTINGS = clean_settings(request.get_json(force=True) or {}, SETTINGS)
        save_settings(SETTINGS)
    return jsonify(settings=SETTINGS)


@app.post("/api/pick-folder")
def pick_folder():
    prompt = (request.get_json(silent=True) or {}).get("prompt", "Choose a folder")
    return jsonify(path=pick_folder_dialog(prompt))


@app.post("/api/pick-file")
def pick_file():
    b = request.get_json(silent=True) or {}
    return jsonify(path=pick_file_dialog(b.get("prompt", "Choose a file"), b.get("kind", "data")))


@app.post("/api/reveal")
def reveal_route():
    p = Path((request.get_json(force=True) or {}).get("path", "")).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"{p} does not exist (yet)")
    reveal(p)
    return jsonify(ok=True)


@app.post("/api/shortcut")
def make_shortcut():
    port = _port_of_request()
    desktop = (request.get_json(silent=True) or {}).get("desktop", True) is not False
    try:
        res = launcher.create_shortcut(port, LOG_PATH, VERSION, desktop=desktop)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise RuntimeError(f"The icon could not be created: {exc}") from exc
    return jsonify(res)


# ---------------------------------------------------------------------------- installable app (PWA)
SW_JS = r"""// TrackKit service worker: only shows a "TrackKit isn't running" page when the installed app is opened
// while TrackKit is stopped. Nothing is cached: the app always loads fresh from this computer.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
const OFFLINE = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TrackKit</title><style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#f3f5f5;color:#1d2330;
font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;text-align:center}
.box{max-width:430px;padding:24px}h1{font-size:20px;margin:10px 0 8px}p{color:#6b7280;margin:6px 0 18px}
a.btn{display:inline-block;background:#128a86;color:#fff;text-decoration:none;font-weight:600;padding:10px 20px;border-radius:10px}
.small{font-size:12.5px}</style></head><body><div class="box"><img src="/static/icons/icon-180.png" width="64" alt="">
<h1>TrackKit isn't running</h1><p>TrackKit just needs to be started on this computer.</p>
<a class="btn" href="trackkit://start">▶ Start TrackKit</a>
<p class="small">If nothing happens within a few seconds: double-click <b>__STARTER__</b> in the TrackKit folder<br>
<code style="user-select:all;background:#e6eaea;padding:2px 6px;border-radius:5px">__APPDIR__</code><br>
It also installs anything TrackKit is missing. This window opens TrackKit as soon as it is running.</p></div>
<script>setInterval(()=>fetch('/api/ping',{cache:'no-store'}).then(r=>{if(r.ok)location.reload()}).catch(()=>{}),2000)</script>
</body></html>`;
self.addEventListener('fetch', e => {
  if (e.request.mode !== 'navigate') return;
  e.respondWith(fetch(e.request).catch(() => new Response(OFFLINE, {headers: {'Content-Type': 'text/html; charset=utf-8'}})));
});
"""


@app.get("/sw.js")
def service_worker():
    import html  # noqa: PLC0415
    js = SW_JS.replace("__APPDIR__", html.escape(str(APP_DIR)).replace("\\", "\\\\").replace("`", "'").replace("${", "$ {"))
    js = js.replace("__STARTER__", "start.bat" if os.name == "nt" else "start.command")
    return Response(js, mimetype="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def web_manifest():
    data = {"name": "TrackKit", "short_name": "TrackKit", "id": "/", "start_url": "/", "scope": "/",
            "display": "standalone", "launch_handler": {"client_mode": ["focus-existing", "auto"]},
            "background_color": "#f3f5f5", "theme_color": "#f3f5f5",
            "description": "Look at, check, clean and analyse pose-tracking data",
            "icons": [{"src": f"/static/icons/icon-{n}.png?v={VERSION}", "sizes": f"{n}x{n}", "type": "image/png",
                       "purpose": "any"} for n in (192, 512)]}
    return Response(json.dumps(data), mimetype="application/manifest+json", headers={"Cache-Control": "no-cache"})


def _port_of_request() -> int:
    return int(request.host.rsplit(":", 1)[-1]) if ":" in (request.host or "") else DEFAULT_PORT


@app.get("/api/app-status")
def app_status():
    b = launcher.app_browser()
    return jsonify(installed=launcher.installed_app(), autostart=launcher.autostart_enabled(),
                   launcher=launcher.shortcut_exists(), browser=b and Path(str(b)).stem)


@app.post("/api/install-app")
def install_app():
    port = _port_of_request()
    try:
        launcher.create_shortcut(port, LOG_PATH, VERSION, desktop=False, reveal=False)
    except Exception:  # noqa: BLE001 - not essential for installing
        pass
    used = launcher.open_in_browser_tab(f"http://127.0.0.1:{port}/#install-app")
    return jsonify(ok=True, browser=used)


@app.post("/api/autostart")
def autostart():
    on = bool((request.get_json(silent=True) or {}).get("on"))
    try:
        res = launcher.set_autostart(on, _port_of_request(), LOG_PATH)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Could not change it: {exc}") from exc
    return jsonify(autostart=res)


@app.post("/api/quit")
def quit_app():
    JOBS["cancel"] = True
    threading.Timer(0.3, lambda: os._exit(0)).start()
    return jsonify(ok=True)


# ============================================================================ sessions (one opened dataset)
class Session:
    """One tracking file in memory: the original data, the cleaned copy and the computed variables."""

    def __init__(self, entry: dict):
        self.entry = entry
        self.lock = threading.RLock()
        self.video = None
        self.vinfo = {}
        if entry.get("video") and Path(entry["video"]).exists():
            self.set_video(entry["video"], save=False)
        size = (self.vinfo["width"], self.vinfo["height"]) if self.vinfo.get("width") else None
        self.ds = trackio.read(entry["path"], entry["fmt"], video_size=size)
        self.tracks = self.ds.tracks
        self.state = self.load_state()
        if self.ds.dims == 3:                   # 3D coordinates don't sit on a camera picture
            self.video, self.vinfo = None, {}
        elif self.state.get("video") and not self.video and Path(self.state["video"]).exists():
            self.set_video(self.state["video"], save=False)
        if not self.state.get("skeleton"):
            self.state["skeleton"] = self.ds.skeleton
        self.clean = None
        self.vars = None
        self.ref = None                         # your own file to compare with (see load_reference)
        self.recompute()
        r = self.state.get("reference") or {}
        if r.get("path") and Path(r["path"]).exists():
            try:
                self.load_reference(r["path"], save=False)
            except Exception as exc:  # noqa: BLE001 - shown when you open the comparison
                self.ref = {"error": str(exc), "path": r["path"]}

    def load_reference(self, path, save=True) -> dict:
        """Read your own file (any format TrackKit reads, also Excel .xlsx) and line it up with the original."""
        p = Path(path).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"{p} does not exist.")
        size = (self.vinfo["width"], self.vinfo["height"]) if self.vinfo.get("width") else None
        rds = trackio.read(p, None, video_size=size)
        res = reference.compare(self.ds, rds)
        if not res["matched"]:
            raise trackio.ReadError(res["findings"][0]["text"])
        fmt_name = "Excel table" if p.suffix.lower() in (".xlsx", ".xlsm") else trackio.FORMAT_NAMES.get(rds.fmt, rds.fmt)
        res.update(path=str(p), name=p.name, format=fmt_name, frames=rds.n,
                   points=len(rds.tracks))
        self.ref = res
        if save:
            self.state["reference"] = {"path": str(p)}
            self.save_state()
        return res

    def reference_summary(self) -> dict | None:
        r = self.ref
        if not r:
            return None
        if "error" in r:
            return {"error": r["error"], "path": r["path"], "name": Path(r["path"]).name}
        return {k: r[k] for k in ("path", "name", "format", "frames", "points", "findings", "level", "matched",
                                  "frames_matched", "info")}

    # ---- where the work is saved: <data folder>/trackkit/<name>.trackkit.json
    @property
    def stem(self) -> str:
        p = Path(self.entry["path"])
        if "*" in p.name:                       # file sets (YOLO labels, TRex): <video>_*.txt, <video>_fish*.npz
            return re.sub(r"_?\*.*$", "", p.name) or "data"
        return p.stem

    @property
    def out_dir(self) -> Path:
        p = Path(self.entry["path"]).parent
        if self.entry["fmt"] == "yolo" and p.name == "labels":
            p = p.parent
        return p / trackio.OUT_DIR_NAME

    @property
    def state_file(self) -> Path:
        return self.out_dir / f"{self.stem}.trackkit.json"

    def load_state(self) -> dict:
        st = {"steps": [], "manual": [], "variables": [], "display": {}, "calib": {}, "skeleton": [], "analysis": {}}
        try:
            st.update(json.loads(self.state_file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        return st

    def save_state(self):
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            data = dict(self.state, app=f"TrackKit {VERSION}", saved=datetime.now().isoformat(timespec="seconds"),
                        source=str(self.entry["path"]))
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(tmp, self.state_file)
            return True
        except OSError:
            return False          # read-only folder: the work stays in memory until TrackKit is closed

    def set_video(self, path, save=True):
        r = video.reader(str(path))
        self.video = str(path)
        self.vinfo = r.info()
        if save:
            self.state["video"] = str(path)

    # ---- derived quantities
    @property
    def fps(self):
        c = self.state.get("calib") or {}
        try:
            f = float(c.get("fps") or 0)
        except (TypeError, ValueError):
            f = 0
        return f or self.vinfo.get("fps") or self.ds.meta.get("fps") or None

    @property
    def scale(self):
        c = self.state.get("calib") or {}
        try:
            return float(c.get("px_per_unit") or 0) or None
        except (TypeError, ValueError):
            return None

    @property
    def size(self):
        if self.vinfo.get("width"):
            return (self.vinfo["width"], self.vinfo["height"])
        return None

    def edges(self):
        out = []
        sk = self.state.get("skeleton") or []
        nb = len(self.ds.bodyparts)
        for a, b in sk:
            if a in self.ds.bodyparts and b in self.ds.bodyparts:
                ia, ib = self.ds.bodyparts.index(a), self.ds.bodyparts.index(b)
                for k in range(len(self.ds.individuals)):
                    out.append((k * nb + ia, k * nb + ib))
        return out

    @property
    def plane(self) -> str:
        p = (self.state.get("display") or {}).get("plane") or "xy"
        return p if p in ("xy", "xz", "yz") and self.ds.dims == 3 else "xy"

    def proj(self, x, y, z):
        """The two coordinates shown for the current view (3D data); x, y for 2D data."""
        ax = {"x": x, "y": y, "z": z}
        a, b = ax[self.plane[0]], ax[self.plane[1]]
        if self.plane[1] == "z" and b is not None:        # side views: z points up on the screen
            b = -b
        return a, b

    def ctx(self):
        return {"tracks": self.tracks, "edges": self.edges(), "size": self.size, "individuals": self.ds.individuals,
                "bodyparts": self.ds.bodyparts}

    def recompute(self):
        with self.lock:
            self.clean = pr.run_pipeline({"x": self.ds.x, "y": self.ds.y, "p": self.ds.p, "z": self.ds.z},
                                         self.state.get("steps") or [], self.state.get("manual") or [], self.ctx())
            self.compute_vars()

    def compute_vars(self):
        c = self.state.get("calib") or {}
        vals, pts, info = pr.compute_variables(self.state.get("variables") or [], self.clean["x"], self.clean["y"],
                                               self.tracks, fps=self.fps, scale=self.scale, unit=c.get("unit") or "cm",
                                               Z=self.clean.get("z"))
        self.vars = {"values": vals, "points": pts, "info": info}

    def time(self):
        return self.ds.frames / self.fps if self.fps else None

    def meta(self) -> dict:
        ds = self.ds
        return {"id": self.entry["id"], "path": self.entry["path"], "fmt": self.entry["fmt"],
                "format": trackio.FORMAT_NAMES.get(ds.fmt, ds.fmt), "label": self.entry["label"],
                "n": ds.n, "frames": ds.frames.tolist() if not np.array_equal(ds.frames, np.arange(ds.n)) else None,
                "tracks": self.tracks, "individuals": ds.individuals, "bodyparts": ds.bodyparts,
                "has_likelihood": ds.has_likelihood, "scorer": ds.scorer, "notes": ds.notes,
                "video": self.vinfo or None, "fps": self.fps, "state": self.state,
                "default_skeleton": ds.skeleton, "out_dir": str(self.out_dir),
                "extent": _extent(*self.proj(ds.x, ds.y, ds.z)), "dims": ds.dims, "plane": self.plane,
                "coord_unit": ds.meta.get("coord_unit") or "px", "dlc_config": str(exports.find_dlc_config(ds.path) or "") or None,
                "reference": self.reference_summary()}

    def reports(self) -> dict:
        return {"reports": self.clean["reports"], "manual_count": self.clean["manual"],
                "summary": _status_summary(self.clean["s"], self.tracks)}


def _extent(x, y):
    with np.errstate(all="ignore"):
        if not np.isfinite(x).any():
            return [0, 0, 100, 100]
        return [float(np.nanpercentile(x, 0.5)), float(np.nanpercentile(y, 0.5)),
                float(np.nanpercentile(x, 99.5)), float(np.nanpercentile(y, 99.5))]


def _status_summary(S, tracks):
    tot = S.size or 1
    out = {}
    for bit, name in pr.STATUS_NAMES.items():
        m = (S & bit) > 0
        out[name] = {"total": int(m.sum()), "frac": float(m.sum() / tot), "per_track": m.sum(0).astype(int).tolist()}
    return out


FOLDER = {"path": None, "scan": None}
SESSIONS: dict[str, Session] = {}
SLOCK = threading.Lock()


def session(sid: str) -> Session:
    s = SESSIONS.get(sid)
    if s is None:
        raise FileNotFoundError("This dataset is not open (TrackKit was restarted?) – open it again from the list.")
    return s


def _entry_of(sid: str) -> dict:
    for d in (FOLDER["scan"] or {}).get("datasets", []):
        if d["id"] == sid:
            return d
    raise FileNotFoundError("Dataset not found – open the folder again.")


def _remember_folder(path: str):
    rec = [path] + [r for r in SETTINGS.get("recent_folders", []) if r != path]
    _set(recent_folders=rec[:10])


# ============================================================================ routes: folders & datasets
@app.post("/api/open")
def open_path():
    """A folder (searched with its subfolders) or one tracking file."""
    p = Path((request.get_json(force=True) or {}).get("path", "")).expanduser()
    if not str(p).strip() or not p.exists():
        raise FileNotFoundError(f"{p} was not found.")
    if p.is_file():
        fmt = trackio.sniff(p)
        trex = trackio._TREX_NAME.match(p.name) and (trackio._is_trex_npz(p) if p.suffix.lower() == ".npz" else trackio._is_trex_csv(p))
        if not fmt and not trex:
            raise trackio.ReadError(f"{p.name} is not a tracking file TrackKit knows (DeepLabCut, SLEAP, YOLO pose, Anipose, "
                                    "DANNCE, Facemap, MMPose, idtracker.ai, TRex, NWB or a table with x / y columns).")
        if trex:                                    # one file of a TRex set: the set is in its folder
            res = trackio.scan(p.parent)
            stem = trackio._TREX_NAME.match(p.name)
            res["datasets"] = [d for d in res["datasets"] if d["fmt"] == "trex" and Path(d["path"]).name.startswith(stem.group(1) + "_")]
        else:
            res = trackio.scan(p.parent, single_file=p)
        folder = p.parent
    else:
        res = trackio.scan(p)
        folder = p
    FOLDER.update(path=str(folder), scan=res)
    for d in res["datasets"]:
        d.update(trackio.quick_info(d))
        st = Path(d["path"]).parent / trackio.OUT_DIR_NAME
        d["saved"] = any(st.glob(f"{Path(d['path']).stem}.trackkit.json")) if st.exists() and d["fmt"] != "yolo" else False
        try:
            d["rel_video"] = str(Path(d["video"]).relative_to(folder)) if d["video"] else None
        except ValueError:
            d["rel_video"] = Path(d["video"]).name if d["video"] else None
    _remember_folder(str(p))
    return jsonify(folder=str(folder), opened=str(p), **res)


@app.post("/api/load")
def load():
    sid = (request.get_json(force=True) or {}).get("id")
    with SLOCK:
        s = SESSIONS.get(sid)
        if s is None:
            s = Session(_entry_of(sid))
            SESSIONS[sid] = s
            while len(SESSIONS) > 6:                  # keep memory in check
                SESSIONS.pop(next(iter(SESSIONS)))
    return jsonify(meta=s.meta(), **s.reports())


@app.post("/api/close")
def close():
    SESSIONS.pop((request.get_json(force=True) or {}).get("id"), None)
    return jsonify(ok=True)


def _bin(*arrays) -> Response:
    data = b"".join(np.ascontiguousarray(a).tobytes() for a in arrays)
    return Response(data, mimetype="application/octet-stream", headers={"Cache-Control": "no-store"})


@app.get("/api/raw/<sid>")
def raw(sid):
    """Original x, y, likelihood as float32, frames × tracks × 3."""
    s = session(sid)
    ds = s.ds
    a, b = s.proj(ds.x, ds.y, ds.z)
    return _bin(np.stack([a, b, ds.p], axis=2).astype(np.float32))


@app.get("/api/clean/<sid>")
def clean_bin(sid):
    """Cleaned x, y as float32 (frames × tracks × 2), then the status of each point (uint8, frames × tracks)."""
    s = session(sid)
    with s.lock:
        c = s.clean
        a, b = s.proj(c["x"], c["y"], c.get("z"))
        return _bin(np.stack([a, b], axis=2).astype(np.float32), c["s"].astype(np.uint8))


@app.get("/api/compare/<sid>")
def compare_step(sid):
    """What one step of the recipe does: the data just before it (x, y, likelihood: float32 frames × tracks × 3),
    just after it (x, y: frames × tracks × 2) and per point what this step did (uint8 status bits it added, plus
    MISSING where there is no position after it). Numbers in the X-Compare header."""
    s = session(sid)
    sid_step = request.args.get("step", "")
    with s.lock:
        steps = s.state.get("steps") or []
        if not any(st.get("id") == sid_step for st in steps):
            return jsonify(error="This step is not in the recipe (any more)."), 404
        r = pr.run_pipeline({"x": s.ds.x, "y": s.ds.y, "p": s.ds.p, "z": s.ds.z}, steps, [], s.ctx(), stop_after=sid_step)
    b = r["before"]
    ba, bb = s.proj(b["x"], b["y"], b.get("z"))
    aa, ab = s.proj(r["x"], r["y"], r.get("z"))
    new = (r["s"] & ~b["s"]) & ~np.uint8(pr.MISSING)
    gone = ~(np.isfinite(r["x"]) & np.isfinite(r["y"]))
    st = (new | np.where(gone, pr.MISSING, 0)).astype(np.uint8)
    rep = r["reports"][-1] if r["reports"] else {}
    hdr = {k: rep.get(k) for k in ("moved", "removed", "filled", "mean_move", "max_move", "max_frame", "max_track", "text", "off")}
    resp = _bin(np.stack([ba, bb, b["p"]], axis=2).astype(np.float32), np.stack([aa, ab], axis=2).astype(np.float32), st)
    resp.headers["X-Compare"] = json.dumps(hdr)
    return resp


@app.post("/api/reference/<sid>")
def set_reference(sid):
    """Load your own file to compare with the original ({"path": ...}), or forget it ({"path": null})."""
    s = session(sid)
    path = (request.get_json(force=True) or {}).get("path")
    with s.lock:
        if not path:
            s.ref = None
            s.state.pop("reference", None)
            s.save_state()
            return jsonify(reference=None)
        s.load_reference(path)
        return jsonify(reference=s.reference_summary())


@app.get("/api/reference/<sid>")
def get_reference(sid):
    """Original (x, y, likelihood: float32 frames × tracks × 3), your file (x, y: frames × tracks × 2) and per point what
    differs (uint8 status bits: removed / filled / moved, MISSING where your file has no position). Like /api/compare."""
    s = session(sid)
    with s.lock:
        r = s.ref
        if not r or "error" in r:
            return jsonify(error=(r or {}).get("error") or "No file to compare with is loaded."), 404
        ds = s.ds
        oa, ob = s.proj(ds.x, ds.y, ds.z)
        z = r["z"] if r.get("z") is not None else ds.z
        ra, rb = s.proj(r["x"], r["y"], z)
        resp = _bin(np.stack([oa, ob, ds.p], axis=2).astype(np.float32), np.stack([ra, rb], axis=2).astype(np.float32),
                    r["st"].astype(np.uint8))
        resp.headers["X-Compare"] = json.dumps(r["info"])
        return resp


@app.post("/api/steps/<sid>")
def set_steps(sid):
    s = session(sid)
    b = request.get_json(force=True) or {}
    with s.lock:
        if "steps" in b:
            s.state["steps"] = _clean_steps(b["steps"])
        if "manual" in b:
            s.state["manual"] = b["manual"]
        t = time.time()
        s.recompute()
        saved = s.save_state()
    return jsonify(saved=saved, ms=round((time.time() - t) * 1000), **s.reports(), vars=s.vars["info"])


def _clean_steps(steps):
    out = []
    for st in steps or []:
        if st.get("type") not in pr.DEFAULTS:
            continue
        out.append({"id": st.get("id") or uuid.uuid4().hex[:8], "type": st["type"], "on": st.get("on", True) is not False,
                    "tracks": st.get("tracks") or "all", "params": st.get("params") or {}, "note": st.get("note", "")})
    return out


@app.post("/api/manual/<sid>")
def manual_edit(sid):
    """One hand correction (or several), added to the list. Quicker than resending everything."""
    s = session(sid)
    b = request.get_json(force=True) or {}
    with s.lock:
        man = s.state.setdefault("manual", [])
        for e in b.get("add", []):
            man[:] = [m for m in man if not (m["row"] == e["row"] and m["track"] == e["track"])]
            if e.get("action") != "forget":
                m = {k: e[k] for k in ("row", "track", "action", "x", "y") if k in e}
                if s.ds.dims == 3 and m.get("action") == "move":
                    m["plane"] = s.plane
                    if s.plane[1] == "z":
                        m["y"] = -float(m["y"])
                man.append(m)
        if b.get("undo") and man:
            man.pop()
        if b.get("clear"):
            man.clear()
        s.recompute()
        s.save_state()
    return jsonify(manual=s.state["manual"], **s.reports(), vars=s.vars["info"])


@app.post("/api/check/<sid>")
def check(sid):
    s = session(sid)
    b = request.get_json(force=True) or {}
    thr = float(b.get("threshold", SETTINGS.get("likelihood_threshold", 0.6)))
    jump = b.get("jump") or None
    which = b.get("which", "raw")
    with s.lock:
        if which == "clean":
            X, Y, P, Z = s.clean["x"], s.clean["y"], s.clean["p"], s.clean.get("z")
        else:
            X, Y, P, Z = s.ds.x, s.ds.y, s.ds.p, s.ds.z
        q = pr.check(X, Y, P, s.tracks, thr=thr, jump=float(jump) if jump else None, edges=s.edges(), fps=s.fps, Z=Z)
        # plain-language diagnosis of the ORIGINAL data, with what to do about each problem
        q0 = q if which != "clean" else pr.check(s.ds.x, s.ds.y, s.ds.p, s.tracks, thr=thr, edges=s.edges(), fps=s.fps, Z=s.ds.z)
        q["diagnosis"] = pr.diagnose(q0, s.ds.x, s.ds.y, s.ds.p, s.tracks, s.ds.individuals, s.ds.bodyparts,
                                     s.ds.has_likelihood, thr, s.fps, size=s.size, edges=s.edges(), Z=s.ds.z,
                                     steps=s.state.get("steps"))
    pf = np.minimum(q.pop("perframe"), 255).astype(np.uint8)
    return jsonify(**q, perframe=base64.b64encode(pf.tobytes()).decode())


@app.post("/api/suggest/<sid>")
def suggest(sid):
    s = session(sid)
    thr = float((request.get_json(force=True) or {}).get("threshold", SETTINGS.get("likelihood_threshold", 0.6)))
    q = pr.check(s.ds.x, s.ds.y, s.ds.p, s.tracks, thr=thr, edges=s.edges(), fps=s.fps, Z=s.ds.z)
    steps = pr.suggest(q["tracks"], s.ds.has_likelihood, thr, s.fps)
    if s.size:
        steps.insert(1 if s.ds.has_likelihood else 0, {"type": "bounds", "params": {"use_video": True}})
    for st in steps:
        st["id"] = uuid.uuid4().hex[:8]
        st["on"] = True
        st["tracks"] = "all"
    return jsonify(steps=steps)


@app.post("/api/config/<sid>")
def config(sid):
    """Display options, skeleton, calibration (frame rate, pixels per cm), variables."""
    s = session(sid)
    b = request.get_json(force=True) or {}
    recalc = False
    with s.lock:
        old_plane = s.plane
        for k in ("display", "analysis"):
            if k in b:
                s.state[k] = b[k]
        plane_changed = s.plane != old_plane     # the page then fetches the data again in the new view
        if "skeleton" in b:
            s.state["skeleton"] = [list(e) for e in b["skeleton"] if len(e) == 2]
            recalc = any(st.get("type") == "skeleton" for st in s.state.get("steps", []))
        if "calib" in b:
            s.state["calib"] = b["calib"]
        if "variables" in b:
            s.state["variables"] = b["variables"]
        if recalc:
            s.recompute()
        elif "variables" in b or "calib" in b:
            s.compute_vars()
        saved = s.save_state()
    return jsonify(saved=saved, vars=s.vars["info"], fps=s.fps, **(s.reports() if recalc else {}),
                   **({"meta": s.meta()} if plane_changed else {}))


@app.get("/api/vars/<sid>")
def vars_bin(sid):
    """Values of the variables (float32, frames × variables, in the order of the list) and then the new points
    (float32, frames × points × 2). The JSON header says the order: X-Vars header."""
    s = session(sid)
    with s.lock:
        ids = [d["id"] for d in s.state.get("variables", []) if d["id"] in s.vars["values"]]
        pts = list(s.vars["points"])
        n = s.ds.n
        V = np.stack([s.vars["values"][i] for i in ids], axis=1).astype(np.float32) if ids else np.zeros((n, 0), np.float32)
        Pt = (np.stack([np.stack(s.proj(*s.vars["points"][p]), axis=1) for p in pts], axis=1).astype(np.float32)
              if pts else np.zeros((n, 0, 2), np.float32))
    r = _bin(V, Pt)
    r.headers["X-Vars"] = json.dumps({"ids": ids, "points": pts})
    return r


@app.post("/api/video/<sid>")
def set_video(sid):
    s = session(sid)
    p = (request.get_json(force=True) or {}).get("path", "")
    if not p or not Path(p).exists():
        raise FileNotFoundError("Video not found.")
    with s.lock:
        s.set_video(p)
        if s.entry["fmt"] == "yolo":           # YOLO coordinates are relative to the frame size
            s.ds = trackio.read(s.entry["path"], "yolo", video_size=s.size)
        s.recompute()
        s.save_state()
    return jsonify(meta=s.meta(), **s.reports())


@app.get("/api/frame/<sid>")
def frame(sid):
    s = session(sid)
    if not s.video:
        raise FileNotFoundError("No video for this dataset.")
    i = int(request.args.get("i", 0))
    w = int(request.args.get("w", SETTINGS.get("frame_width", 1280)))
    data = video.reader(s.video).jpeg(i, w, SETTINGS.get("jpeg_quality", 82), gray=request.args.get("g") == "1",
                                      contrast=float(request.args.get("c", 1)), bright=float(request.args.get("b", 0)))
    if data is None:
        return Response(status=404)
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/background/<sid>")
def background(sid):
    s = session(sid)
    if not s.video:
        raise FileNotFoundError("No video for this dataset.")
    data = video.background(s.video, max_w=int(request.args.get("w", 1280)))
    return Response(data or b"", mimetype="image/jpeg")


# ============================================================================ export
def export_session(s: Session, opts: dict) -> dict:
    """Write the cleaned data, the variables, and a report of everything that was done. Returns the files."""
    fmt = opts.get("format", SETTINGS["export_format"])
    pol = opts.get("likelihood", SETTINGS["export_likelihood"])
    dec = int(opts.get("decimals", SETTINGS["export_decimals"]))
    virtual = opts.get("virtual", SETTINGS["export_virtual"])
    longt = opts.get("long", SETTINGS["export_long"])
    ego = opts.get("ego", SETTINGS.get("export_ego"))
    heat = opts.get("heatmap", SETTINGS.get("export_heatmap", True))
    out = s.out_dir
    out.mkdir(parents=True, exist_ok=True)
    stem = s.stem
    files = []
    notes = []
    with s.lock:
        c = s.clean
        Z = c.get("z")
        P = pr.likelihood_for_export(c["p"], c["s"], pol)
        extra = s.vars["points"] if virtual else {}
        ds = s.ds
        if fmt == "same" and ds.fmt == "sleap-h5":
            base = stem[: -len(".analysis")] if stem.endswith(".analysis") else stem
            f = out / f"{base}_clean.analysis.h5"
            trackio.write_sleap_h5(f, ds, c["x"], c["y"], P)
            files.append(f)
        elif fmt == "same" and ds.fmt in ("generic", "anipose"):
            f = out / f"{stem}_clean.csv"
            trackio.write_table_like(f, ds, c["x"], c["y"], P, Z, decimals=dec)
            files.append(f)
            if extra:
                notes.append("New points (centroids) are not added to a table in its own layout: use the long table "
                             "or the DeepLabCut format to have them in the file.")
        elif fmt == "nwb" or (fmt == "same" and ds.fmt == "nwb"):
            f = out / f"{stem}_clean.nwb"
            trackio.write_nwb(f, ds, c["x"], c["y"], P, Z, fps=s.fps, video=s.video, size=s.size,
                              skeleton=s.state.get("skeleton"), source=str(s.entry["path"]))
            files.append(f)
        elif fmt in ("same", "dlc"):
            f = out / f"{stem}_clean.csv"
            trackio.write_dlc_csv(f, ds, c["x"], c["y"], P, extra_points=extra, decimals=dec, z=Z)
            files.append(f)
        if fmt == "long" or longt:
            f = out / f"{stem}_clean_long.csv"
            trackio.write_long_csv(f, ds, c["x"], c["y"], P, c["s"], s.time(), extra_points=extra, decimals=dec, z=Z)
            files.append(f)
        info = [i for i in s.vars["info"] if i["id"] in s.vars["values"]]
        if info:
            f = out / f"{stem}_variables.csv"
            _write_vars(f, s, info, dec)
            files.append(f)
        zr = zone_results(s)
        if zr["zones"]:
            f = out / f"{stem}_zones.csv"
            _write_zones(f, zr)
            files.append(f)
        if heat and s.ds.dims == 2:
            try:
                png = heatmap_image(s)
                if png:
                    f = out / f"{stem}_heatmap.png"
                    f.write_bytes(png)
                    files.append(f)
            except (ValueError, KeyError) as exc:
                notes.append(f"Heatmap not made: {exc}")
        if ego:
            try:
                f = out / f"{stem}_egocentric.csv"
                _write_ego(f, s, dec)
                files.append(f)
            except (ValueError, KeyError) as exc:
                notes.append(f"Egocentric table not made: {exc}")
        rep = out / f"{stem}_report.md"
        rep.write_text(report_text(s, list(files), opts, pol, notes), encoding="utf-8")
        files.append(rep)
        recipe = out / f"{stem}_recipe.json"
        recipe.write_text(json.dumps(recipe_of(s), indent=1), encoding="utf-8")
        files.append(recipe)
        s.save_state()
    return {"files": [str(f) for f in files], "folder": str(out), "notes": notes}


# ---------------------------------------------------------------------------- zones, heatmap, egocentric
def _all_points(s: Session) -> dict:
    """Every point by name (tracks, short body part names for one animal, new points): (x, y, z|None)."""
    c = s.clean
    Z = c.get("z")
    pts = {}
    for t, name in enumerate(s.tracks):
        pts[name] = (c["x"][:, t], c["y"][:, t], Z[:, t] if Z is not None else None)
        pts.setdefault(name.split("/")[-1], pts[name])
    for k, v in s.vars["points"].items():
        pts[k] = v
    return pts


def zone_results(s: Session) -> dict:
    an = s.state.get("analysis") or {}
    mf = int(an.get("min_frames") or 1)
    out = []
    for d in s.state.get("variables") or []:
        if d.get("type") != "zone" or d["id"] not in s.vars["values"]:
            continue
        st = pr.zone_stats(s.vars["values"][d["id"]], s.fps, mf)
        out.append({"id": d["id"], "name": d["name"], "point": (d.get("params") or {}).get("a"), **st})
    return {"zones": out, "min_frames": mf, "unit": "s" if s.fps else "frames"}


def _write_zones(path: Path, zr: dict):
    import csv
    u = zr["unit"]
    cols = [("zone", "name"), ("point", "point"), (f"time_inside_{u}", "time_inside"), ("fraction_of_time", "fraction"),
            ("entries", "entries"), ("visits", "visits"), ("starts_inside", "starts_inside"), (f"latency_first_inside_{u}", "latency"),
            (f"latency_first_entry_{u}", "latency_entry"), (f"mean_visit_{u}", "mean_visit"), (f"longest_visit_{u}", "longest_visit"),
            ("frames_inside", "frames_inside"), ("frames_with_position", "valid_frames")]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([c for c, _ in cols] + ["min_visit_frames"])
        for z in zr["zones"]:
            w.writerow([("" if z[k] is None else (f"{z[k]:.4f}" if isinstance(z[k], float) else z[k])) for _, k in cols] + [zr["min_frames"]])


def _heat_point(s: Session, name=None):
    an = s.state.get("analysis") or {}
    name = name or an.get("heat_point")
    pts = _all_points(s)
    if not name or name not in pts:
        name = next(iter(s.vars["points"]), None) or (s.tracks[0] if s.tracks else None)
    if name is None:
        raise ValueError("no point")
    return name, pts[name]


def heatmap_image(s: Session, name=None, bins=None, sigma=None) -> bytes | None:
    an = s.state.get("analysis") or {}
    name, (x, y, _) = _heat_point(s, name)
    if s.size:
        size = s.size
    else:
        e = _extent(x, y)
        size = (max(1.0, e[2] + 10), max(1.0, e[3] + 10))
    bg = video.background(s.video) if s.video else None
    zones = [(d["name"], d.get("params") or {}) for d in s.state.get("variables") or [] if d.get("type") == "zone"]
    return exports.heatmap_png(x, y, size, bg, bins=int(bins or an.get("heat_bins") or 64),
                               sigma=float(sigma if sigma is not None else an.get("heat_sigma", 1.5)), zones=zones)


def _ego_settings(s: Session):
    e = (s.state.get("display") or {}).get("ego") or {}
    o, h = e.get("origin"), e.get("heading")
    pts = _all_points(s)
    if not o or not h or o not in pts or h not in pts or o == h:
        raise ValueError("choose the centre point and the head point (Display → Align to the animal)")
    return o, h, pts


def _write_ego(path: Path, s: Session, dec: int):
    import csv
    o, h, pts = _ego_settings(s)
    names = [n for n in s.tracks] + list(s.vars["points"])
    ego, ang = pr.egocentric({n: pts[n] for n in names + [o, h]}, o, h)
    t = s.time()
    fmt = lambda a: trackio._fmt_col(np.asarray(a, float), dec)  # noqa: E731
    cols = [fmt(pts[o][0]), fmt(pts[o][1]), fmt(ang)]
    head = ["origin_x_px", "origin_y_px", "heading_deg"]
    for n in names:
        head += [f"{n}_forward", f"{n}_left"]
        cols += [fmt(ego[n][0]), fmt(ego[n][1])]
    tt = trackio._fmt_col(t, 4) if t is not None else None
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["frame"] + (["time_s"] if tt is not None else []) + head)
        for r in range(s.ds.n):
            w.writerow([int(s.ds.frames[r])] + ([tt[r]] if tt is not None else []) + [c[r] for c in cols])


@app.get("/api/zones/<sid>")
def zones_route(sid):
    s = session(sid)
    with s.lock:
        an = s.state.get("analysis") or {}
        try:
            hp = _heat_point(s)[0]
        except ValueError:
            hp = None
        return jsonify(**zone_results(s), heat_point=hp, heat_bins=an.get("heat_bins", 64), heat_sigma=an.get("heat_sigma", 1.5),
                       points=list(_all_points(s)))


@app.get("/api/heatmap/<sid>")
def heatmap_route(sid):
    s = session(sid)
    with s.lock:
        png = heatmap_image(s, request.args.get("point") or None, request.args.get("bins"),
                            float(request.args["sigma"]) if request.args.get("sigma") else None)
    return Response(png or b"", mimetype="image/png", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------- video with labels, frames for DeepLabCut
RENDER = {"running": False, "done": 0, "total": 0, "result": None, "error": None, "cancel": False, "what": ""}


def _start_job(what, fn):
    if RENDER["running"]:
        raise RuntimeError("TrackKit is already making a video or frames – wait until it is finished.")
    RENDER.update(running=True, done=0, total=0, result=None, error=None, cancel=False, what=what)

    def run():
        try:
            RENDER["result"] = fn()
        except InterruptedError:
            RENDER["error"] = "cancelled"
        except Exception as exc:  # noqa: BLE001 - shown to the user
            traceback.print_exc()
            RENDER["error"] = str(exc)
        finally:
            RENDER["running"] = False
    threading.Thread(target=run, daemon=True).start()


def _prog(k, total):
    RENDER["done"], RENDER["total"] = k, total


@app.post("/api/render/<sid>")
def render_route(sid):
    """A copy of the video with the points drawn on it (in the background). Body: start, end (rows), which
    (clean|raw), size, trail, names, skeleton, scale, colors[], visible[]."""
    s = session(sid)
    if not s.video:
        raise FileNotFoundError("A labelled video needs the raw video of this dataset.")
    b = request.get_json(force=True) or {}
    with s.lock:
        n = s.ds.n
        a0, a1 = max(0, int(b.get("start", 0))), min(n - 1, int(b.get("end", n - 1)))
        if a1 < a0:
            raise ValueError("The end frame is before the start frame.")
        raw = b.get("which") == "raw"
        X = (s.ds.x if raw else s.clean["x"]).copy(); Y = (s.ds.y if raw else s.clean["y"]).copy()
        St = None if raw else s.clean["s"].copy()
        vis = b.get("visible")
        if vis is not None:
            hide = [t for t in range(len(s.tracks)) if t not in set(vis)]
            X[:, hide] = np.nan
        if raw and b.get("hide_low"):
            thr = float(SETTINGS.get("likelihood_threshold", 0.6))
            with np.errstate(invalid="ignore"):
                X[s.ds.p < thr] = np.nan
        edges = s.edges() if b.get("skeleton", True) else []
        extra = {k: (v[0], v[1]) for k, v in s.vars["points"].items()} if b.get("new_points", True) else {}
        zones = [(d["name"], d.get("params") or {}) for d in s.state.get("variables") or []
                 if d.get("type") == "zone"] if b.get("zones", True) else []
        colors = b.get("colors") or ["#ffcf3f"] * len(s.tracks)
        names = [t.split("/")[-1] for t in s.tracks]
        frames = s.ds.frames.copy()
        out = s.out_dir
        out.mkdir(parents=True, exist_ok=True)
        tag = "original" if raw else "clean"
        f = out / f"{s.stem}_labeled_{tag}_{int(frames[a0])}-{int(frames[a1])}.mp4"
        opts = {k: b.get(k) for k in ("size", "trail", "names", "scale", "speed", "dim")}
        opts["fps"] = s.fps
        rows = np.arange(a0, a1 + 1)
        vpath = s.video

    def job():
        return exports.render_video(f, vpath, rows, frames, X, Y, St, colors, opts, edges=edges, names=names, extra=extra,
                                    zones=zones, progress=_prog, cancelled=lambda: RENDER["cancel"])
    _start_job("video", job)
    return jsonify(started=True, frames=len(rows), path=str(f))


@app.post("/api/dlcframes/<sid>")
def dlcframes_route(sid):
    """The frames where the tracking was worst, as images + CollectedData csv for DeepLabCut (in the background)."""
    s = session(sid)
    if not s.video:
        raise FileNotFoundError("Extracting frames needs the raw video of this dataset.")
    b = request.get_json(force=True) or {}
    nfr = max(1, min(500, int(b.get("n", 20))))
    gap = max(1, int(b.get("min_gap", 30)))
    thr = float(b.get("threshold", SETTINGS.get("likelihood_threshold", 0.6)))
    with s.lock:
        q = pr.check(s.ds.x, s.ds.y, s.ds.p, s.tracks, thr=thr, edges=s.edges(), fps=s.fps)
        a0, a1 = int(b.get("start", 0)), int(b.get("end", s.ds.n - 1))
        rows = np.arange(max(0, a0), min(s.ds.n, a1 + 1))
        chosen = pr.worst_frames(s.ds.x, s.ds.y, s.ds.p, thr, nfr, gap, q["perframe"], rows)
        if not chosen:
            raise ValueError("No frames with problems were found – nothing to label again.")
        use_clean = b.get("prefill", "clean") == "clean"
        X = (s.clean["x"] if use_clean else s.ds.x).copy(); Y = (s.clean["y"] if use_clean else s.ds.y).copy()
        if b.get("prefill") == "none":
            X[:] = np.nan; Y[:] = np.nan
        ds, vpath, frames = s.ds, s.video, s.ds.frames.copy()
        out = s.out_dir / "for_deeplabcut"
    rlist = [r for r, _ in chosen]

    def job():
        res = exports.export_dlc_frames(out, vpath, rlist, frames, X, Y, ds, progress=_prog)
        res["frames"] = [int(frames[r]) for r in rlist]
        return res
    _start_job("frames", job)
    return jsonify(started=True, n=len(rlist), frames=[int(frames[r]) for r in rlist])


@app.get("/api/job")
def job_status():
    return jsonify({k: RENDER[k] for k in ("running", "done", "total", "result", "error", "what")})


@app.post("/api/job/cancel")
def job_cancel():
    RENDER["cancel"] = True
    return jsonify(ok=True)


def _write_vars(path: Path, s: Session, info, dec):
    import csv
    t = s.time()
    cols = [trackio._fmt_col(s.vars["values"][i["id"]].astype(float), dec) for i in info]
    tt = trackio._fmt_col(t, 4) if t is not None else None
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["frame"] + (["time_s"] if tt is not None else []) +
                   [f"{i['name']} ({i['units']})" if i["units"] else i["name"] for i in info])
        for r in range(s.ds.n):
            w.writerow([int(s.ds.frames[r])] + ([tt[r]] if tt is not None else []) + [c[r] for c in cols])


def recipe_of(s: Session) -> dict:
    return {"trackkit_recipe": 1, "app": f"TrackKit {VERSION}", "steps": s.state.get("steps", []),
            "variables": s.state.get("variables", []), "skeleton": s.state.get("skeleton", []),
            "calib": {k: v for k, v in (s.state.get("calib") or {}).items() if k in ("px_per_unit", "unit", "fps")},
            "display": s.state.get("display", {})}


def describe_step(st: dict) -> str:
    p = {**pr.DEFAULTS.get(st["type"], {}), **(st.get("params") or {})}
    t = st["type"]
    if t == "likelihood":
        return f"Likelihood filter: points with likelihood < {p['threshold']} were removed."
    if t == "jumps":
        return (f"Jump filter: a point was removed when it was more than {p['max_dist']} px away from the running median "
                f"of its own trajectory (window {p['window']} frames).")
    if t == "speed":
        return (f"Speed limit: a point was removed when it moved more than {p['max_speed']} px per frame away from the "
                f"last good point (checked over gaps of up to {p['reset_after']} frames).")
    if t == "bounds":
        return ("Outside the frame: points outside the video picture were removed." if p.get("use_video", True)
                else f"Outside a box: points outside x {p['x0']}–{p['x1']}, y {p['y0']}–{p['y1']} px were removed.")
    if t == "skeleton":
        return (f"Skeleton check: when a body segment was longer/shorter than its median by more than {p['k']}× its "
                f"robust spread (MAD, at least {p['min_tol']} px), the point with the lower likelihood was removed.")
    if t == "interpolate":
        return (f"Interpolation ({p['method']}): gaps of up to {p['max_gap']} frames between two valid points were filled. "
                "Longer gaps and gaps at the start/end stay empty.")
    if t == "smooth":
        m = {"median": f"running median over {p['window']} frames", "savgol": f"Savitzky–Golay filter, window {p['window']} frames, polynomial order {p['order']}",
             "gaussian": f"Gaussian filter, sigma {p['sigma']} frames", "mean": f"running mean over {p['window']} frames"}[p["method"]]
        return f"Smoothing: {m}, applied to each continuous stretch separately (gaps are never bridged). " \
            "A point counts as changed when it moved by more than 0.01 px."
    if t == "swap":
        return f"Identity swap: {p['a']} and {p['b']} exchanged in frames {p['start']}–{p['end']}."
    if t == "kalman":
        return (f"Kalman filter and Rauch–Tung–Striebel smoother (constant-velocity model, each coordinate separately): "
                f"measurement noise {p['noise']} px (standard deviation), random acceleration {p['accel']} px/frame²"
                + (", measurement noise divided by the likelihood (unsure points count less)" if p.get("use_p", True) else "")
                + f". Gaps of up to {p['max_gap']} frames between valid points were filled with the smoothed estimate"
                + (f"; points more than {p['gate']} standard deviations from the prediction were treated as wrong and replaced"
                   if float(p.get("gate") or 0) > 0 else "") + ".")
    return t


def report_text(s: Session, files, opts, pol, notes=None) -> str:
    ds, c = s.ds, s.clean
    L = [f"# TrackKit report – {s.stem}", "",
         f"- Source: `{s.entry['path']}` ({trackio.FORMAT_NAMES.get(ds.fmt, ds.fmt)})",
         f"- Video: `{s.video}`" if s.video else "- Video: none",
         f"- Frames: {ds.n}" + (f" · frame rate {s.fps:g} fps" if s.fps else ""),
         f"- Points: {len(s.tracks)} ({len(ds.bodyparts)} body parts × {len(ds.individuals)} individual(s))",
         f"- Made with TrackKit {VERSION} on {datetime.now():%Y-%m-%d %H:%M}", "",
         "## What was done, in this order", ""]
    steps = [st for st in s.state.get("steps", []) if st.get("on", True)]
    if not steps and not c["manual"]:
        L.append("Nothing: the data was exported as it was.")
    for k, (st, rep) in enumerate(zip(steps, [r for r in c["reports"] if not r.get("off")]), 1):
        which = "all points" if st.get("tracks") in (None, "all", []) else ", ".join(st["tracks"])
        L.append(f"{k}. {describe_step(st)} Applied to: {which}. **Points changed: {rep['changed']}**"
                 f" ({rep['changed'] / max(1, c['x'].size) * 100:.2f}%).")
    if c["manual"]:
        L.append(f"{len(steps) + 1}. Manual corrections: {c['manual']} points moved, deleted or restored by hand (applied last).")
    L += ["", "## Points per body part (cleaned data)", "",
          "| point | original missing | removed | interpolated | smoothed | manual | missing now |",
          "|---|---|---|---|---|---|---|"]
    S = c["s"]
    for t, name in enumerate(s.tracks):
        col = S[:, t]
        miss_now = int((~np.isfinite(c["x"][:, t])).sum())
        L.append(f"| {name} | " + " | ".join(str(int(((col & b) > 0).sum())) for b in pr.STATUS_NAMES) + f" | {miss_now} |")
    L += ["", "## Files", ""] + [f"- `{Path(f).name}`" for f in files] + [
        f"- `{s.stem}_report.md` (this report)",
        f"- `{s.stem}_recipe.json` (the same cleaning and variables, to load in TrackKit for other files)"]
    zr = zone_results(s)
    if zr["zones"]:
        u = zr["unit"]
        L += ["", "## Zones", "",
              f"An entry counts when the point stays inside for at least {zr['min_frames']} frame(s); absences shorter "
              "than that do not end a visit.", "",
              f"| zone | point | time inside ({u}) | % of time | entries | first time inside ({u}) | first entry ({u}) | mean visit ({u}) |",
              "|---|---|---|---|---|---|---|---|"]
        f_ = lambda v, k=2: "–" if v is None else (f"{v:.{k}f}" if isinstance(v, float) else str(v))  # noqa: E731
        for z in zr["zones"]:
            L.append(f"| {z['name']} | {z['point']} | {f_(z['time_inside'])} | {f_(z['fraction'] * 100 if z['fraction'] is not None else None, 1)} "
                     f"| {z['entries']} | {f_(z['latency'])} | {f_(z['latency_entry'])} | {f_(z['mean_visit'])} |")
    if any(Path(f).name.endswith("_egocentric.csv") for f in files):
        o, h = ((s.state.get("display") or {}).get("ego") or {}).get("origin"), ((s.state.get("display") or {}).get("ego") or {}).get("heading")
        L += ["", "## Egocentric coordinates", "",
              f"`{s.stem}_egocentric.csv`: every point relative to the animal: origin at **{o}**, *forward* = the direction "
              f"from {o} to **{h}**, *left* = 90° to the animal's left (pixels). heading_deg is the direction of the body "
              "in the video (0° = to the right, 90° = up)."]
    if any(Path(f).name.endswith("_heatmap.png") for f in files):
        try:
            hp = _heat_point(s)[0]
        except ValueError:
            hp = "?"
        L += ["", "## Heatmap", "", f"`{s.stem}_heatmap.png`: where **{hp}** spent its time (share of frames per square, "
              "smoothed), over the median picture of the video."]
    if notes:
        L += ["", "## Remarks", ""] + [f"- {n}" for n in notes]
    L += ["", "## Notes on the files", "",
          ("- Coordinates are in pixels of the original video (x to the right, y down, origin at the top-left corner)."
           if s.ds.dims == 2 else "- 3D coordinates (x, y, z) in the units of the source file."),
          "- Empty cells = no position (missing in the original, or removed and not interpolated).",
          ("- Likelihood: original values were kept everywhere." if pol == "keep" else
           "- Likelihood: removed points have likelihood 0; interpolated and hand-corrected points have likelihood 1; "
           "all other points keep the tracker's value. (Tools that filter by likelihood will skip removed points and use filled ones.)")]
    if s.vars["info"]:
        c_ = s.state.get("calib") or {}
        L += ["", "## Variables", ""]
        if s.scale:
            L.append(f"Calibration: {s.scale:g} px = 1 {c_.get('unit') or 'cm'}.")
        for d, i in zip(s.state.get("variables", []), s.vars["info"]):
            st = i.get("stats") or {}
            desc = pr.VAR_INFO.get(d["type"], d["type"])
            prm = ", ".join(f"{k}={v}" for k, v in (d.get("params") or {}).items())
            line = f"- **{d['name']}** ({i['units']}): {desc} [{prm}]"
            if st.get("mean") is not None:
                line += f" – mean {st['mean']:.3g}, median {st['median']:.3g}, sd {st['sd']:.3g}"
            if i.get("error"):
                line += f" – ERROR: {i['error']}"
            L.append(line)
    return "\n".join(L) + "\n"


@app.post("/api/export/<sid>")
def export(sid):
    s = session(sid)
    opts = request.get_json(force=True) or {}
    return jsonify(export_session(s, opts))


@app.get("/api/recipe/<sid>")
def get_recipe(sid):
    return jsonify(recipe_of(session(sid)))


@app.post("/api/recipe/<sid>")
def apply_recipe(sid):
    """Load a recipe (from a file or another dataset) into this dataset."""
    s = session(sid)
    b = request.get_json(force=True) or {}
    rec = b.get("recipe")
    if not rec and b.get("path"):
        rec = json.loads(Path(b["path"]).read_text(encoding="utf-8"))
    if not rec and b.get("from"):
        rec = recipe_of(session(b["from"]))
    if not isinstance(rec, dict) or not ("steps" in rec or "variables" in rec):
        raise ValueError("This is not a TrackKit recipe.")
    with s.lock:
        _apply_recipe(s, rec, b.get("parts", ["steps", "variables", "skeleton", "calib", "display"]))
        s.recompute()
        s.save_state()
    return jsonify(meta=s.meta(), **s.reports(), vars=s.vars["info"])


def _apply_recipe(s: Session, rec: dict, parts):
    if "steps" in parts:
        steps = [st for st in _clean_steps(rec.get("steps")) if st["type"] != "swap"]      # swaps belong to one video
        s.state["steps"] = steps
    if "variables" in parts and rec.get("variables") is not None:
        s.state["variables"] = rec["variables"]
    if "skeleton" in parts and rec.get("skeleton"):
        s.state["skeleton"] = [e for e in rec["skeleton"] if e[0] in s.ds.bodyparts and e[1] in s.ds.bodyparts]
    if "calib" in parts and rec.get("calib"):
        s.state["calib"] = {**(s.state.get("calib") or {}), **rec["calib"]}
    if "display" in parts and rec.get("display"):
        s.state["display"] = rec["display"]


# ---------------------------------------------------------------------------- the same for many datasets
JOBS = {"running": False, "items": [], "cancel": False}


@app.post("/api/batch")
def batch():
    """Apply the recipe of one dataset to many others and export each (in the background)."""
    b = request.get_json(force=True) or {}
    if JOBS["running"]:
        raise RuntimeError("A batch is already running.")
    src = session(b["from"])
    rec = recipe_of(src)
    ids = b.get("ids") or []
    opts = b.get("options") or {}
    items = [{"id": i, "label": _entry_of(i)["label"], "rel": _entry_of(i)["rel"], "status": "waiting", "text": ""} for i in ids]
    JOBS.update(running=True, items=items, cancel=False)

    def work():
        try:
            for it in items:
                if JOBS["cancel"]:
                    it.update(status="cancelled"); continue
                it["status"] = "running"
                try:
                    s = SESSIONS.get(it["id"]) if it["id"] in SESSIONS else Session(_entry_of(it["id"]))
                    with s.lock:
                        keep_manual = s.state.get("manual", []) if it["id"] != src.entry["id"] else s.state["manual"]
                        _apply_recipe(s, rec, ["steps", "variables", "skeleton", "calib"])
                        s.state["manual"] = keep_manual
                        s.recompute()
                    res = export_session(s, opts)
                    rem = int(((s.clean["s"] & pr.REMOVED) > 0).sum())
                    it.update(status="done", files=res["files"], folder=res["folder"],
                              text=f"{rem} points removed, {int(((s.clean['s'] & pr.INTERP) > 0).sum())} interpolated")
                except Exception as exc:  # noqa: BLE001 - shown per file
                    it.update(status="failed", text=str(exc)[:300])
        finally:
            JOBS["running"] = False
    threading.Thread(target=work, daemon=True).start()
    return jsonify(started=True, n=len(items))


@app.get("/api/batch")
def batch_status():
    return jsonify(running=JOBS["running"], items=JOBS["items"])


@app.post("/api/batch/cancel")
def batch_cancel():
    JOBS["cancel"] = True
    return jsonify(ok=True)


# ============================================================================ updates (see updater.py)
UPDATE_CACHE_HOURS = 12
SERVER = {"srv": None, "restart": False}
UPDATE_JOB = {"running": False, "result": None, "error": None}


@app.get("/api/update/check")
def update_check():
    force = request.args.get("force") == "1"
    if not force and request.args.get("auto") == "1" and not SETTINGS.get("update_check"):
        return jsonify(skipped=True, current=VERSION)
    cached = SETTINGS.get("update_cache") or {}
    if not force and cached.get("current") == VERSION and time.time() - cached.get("ts", 0) < UPDATE_CACHE_HOURS * 3600:
        return jsonify({**cached, "cached_result": True})
    try:
        info = updater.check(current=VERSION)
    except updater.UpdateError as exc:
        return jsonify(error=str(exc)), 502
    info["ts"] = time.time()
    _set(update_cache=info)
    return jsonify(info)


def _remember_update(res, notes=""):
    _set(just_updated={"version": res.get("installed"), "previous": res.get("previous"),
                       "notes": notes or "", "warning": res.get("warning", "")}, update_cache={})


def _update_job(info):
    try:
        res = updater.install(info, BACKUP_DIR)
        _remember_update(res, info.get("notes", ""))
        res["restart"] = res.get("installed") != VERSION or bool(res.get("git"))
        UPDATE_JOB["result"] = res
    except updater.UpdateError as exc:
        UPDATE_JOB["error"] = str(exc)
    except Exception as exc:  # noqa: BLE001 - shown in the Updates window
        UPDATE_JOB["error"] = f"The update failed: {exc}"
    finally:
        updater._progress("done")
        UPDATE_JOB["running"] = False


@app.post("/api/update/install")
def update_install():
    if UPDATE_JOB["running"]:
        return jsonify(started=True, already=True)
    if JOBS["running"]:
        raise RuntimeError("A batch export is running – wait for it to finish (or cancel it) before updating.")
    try:
        info = updater.check(current=VERSION)
    except updater.UpdateError as exc:
        return jsonify(error=str(exc)), 502
    if not info.get("available"):
        return jsonify(error=f"You already have the latest version ({VERSION})."), 400
    updater.PROGRESS.clear()
    updater._progress("start")
    UPDATE_JOB.update(running=True, result=None, error=None, latest=info.get("latest"))
    threading.Thread(target=_update_job, args=(info,), daemon=True).start()
    return jsonify(started=True, latest=info.get("latest"))


@app.get("/api/update/progress")
def update_progress():
    return jsonify(running=UPDATE_JOB["running"], result=UPDATE_JOB["result"], error=UPDATE_JOB["error"],
                   latest=UPDATE_JOB.get("latest"), **{k: v for k, v in updater.PROGRESS.items() if k != "t"})


@app.post("/api/update/seen")
def update_seen():
    _set(just_updated={})
    return jsonify(ok=True)


@app.post("/api/update/restart")
def update_restart():
    if SERVER["srv"] is None:
        raise RuntimeError("Restart TrackKit yourself: close its Terminal window and open the start file again.")
    JOBS["cancel"] = True
    SERVER["restart"] = True
    threading.Timer(0.6, SERVER["srv"].shutdown).start()
    return jsonify(ok=True)


def startup_update(open_browser: bool):
    """Install a new version before the app starts, when "Install updates automatically" is on.
    Quick and silent when offline. Git copies are updated by the start file (git pull) instead."""
    if updater.is_git_checkout() or not (SETTINGS.get("update_auto") and SETTINGS.get("update_check")):
        return
    cached = SETTINGS.get("update_cache") or {}
    if cached.get("current") == VERSION and not cached.get("available") and time.time() - cached.get("ts", 0) < 6 * 3600:
        return
    try:
        info = updater.check(current=VERSION, timeout=6)
        info["ts"] = time.time()
        _set(update_cache=info)
        if not info.get("available"):
            return
        print(f"  Installing TrackKit {info['latest']} (you had {VERSION})...")
        res = updater.install(info, BACKUP_DIR)
        _remember_update(res, info.get("notes", ""))
    except Exception as exc:  # noqa: BLE001 - an update problem must never stop the app from starting
        print(f"  (Update check skipped: {exc})")
        return
    print("  Done - starting the new version.\n")
    updater.relaunch(browser=open_browser)


# ============================================================================ start
def running_version(port) -> str | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            d = json.loads(r.read())
            return d.get("version") or "?" if d.get("app") == "TrackKit" else None
    except Exception:
        return None


def stop_old_version(port) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/batch", timeout=2) as r:
            if json.loads(r.read()).get("running"):
                print("  An older TrackKit is still exporting files – it keeps running until it is done.")
                return False
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        return False
    for _ in range(50):
        if port_free(port):
            return True
        time.sleep(0.2)
    return False


def port_free(port) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def main():
    ap = argparse.ArgumentParser(description="TrackKit")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}"
    if os.environ.pop("TRACKKIT_WAIT_PORT", ""):
        for _ in range(150):
            if port_free(a.port):
                break
            time.sleep(0.2)
    old = running_version(a.port)
    if old and old != VERSION:
        print(f"  TrackKit {old} is still running – replacing it with {VERSION}...")
        if stop_old_version(a.port):
            old = None
    if old:
        print(f"TrackKit is already running - opening {url}")
        if not a.no_browser:
            open_ui(url)
        return
    if not port_free(a.port):
        sys.exit(f"Port {a.port} is used by another program. Start with: python app.py --port {a.port + 1}")
    startup_update(open_browser=not a.no_browser)
    print(f"\n  TrackKit {VERSION} is running – {url}")
    print("  Close this window (or use Quit in the app) to stop TrackKit.\n")
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    if not a.no_browser:
        threading.Timer(0.8, lambda: open_ui(url)).start()

    def _refresh_icons():
        try:
            launcher.refresh_launchers(a.port, LOG_PATH, VERSION)
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=_refresh_icons, daemon=True).start()
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", a.port, app, threaded=True)
    SERVER["srv"] = srv
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        return
    finally:
        srv.server_close()
    if SERVER["restart"]:
        print("\n  Restarting TrackKit with the new version...\n")
        if os.name == "nt" and updater.spawn_detached():
            print("  TrackKit restarted in the background with the new version – you can close this window.\n")
            sys.stdout.flush()
            os._exit(0)
        updater.relaunch()
    print("\n  TrackKit has stopped. You can close this window.\n")


if __name__ == "__main__":
    main()
