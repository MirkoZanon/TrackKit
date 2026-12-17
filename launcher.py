"""Open TrackKit in its own window: a Chrome / Edge / Brave "app window" (no address bar) if one of
them is installed, otherwise the default browser."""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

MAC_BROWSERS = ["Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium", "Vivaldi", "Arc"]
WIN_BROWSERS = [
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
]
LINUX_BROWSERS = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"]


def app_browser() -> str | None:
    if sys.platform == "darwin":
        for name in MAC_BROWSERS:
            for base in (Path("/Applications"), Path.home() / "Applications"):
                if (base / f"{name}.app").exists():
                    return name
        return None
    if os.name == "nt":
        for p in WIN_BROWSERS:
            path = os.path.expandvars(p)
            if os.path.exists(path):
                return path
        return None
    for name in LINUX_BROWSERS:
        if shutil.which(name):
            return shutil.which(name)
    return None


# ---------------------------------------------------------------------------- installed app (PWA)
# Chrome, Edge and Brave can install TrackKit as a real app ("Install TrackKit"): it gets its own icon in the Dock /
# taskbar, its own window and Quit in its menu, and opening it never shows the normal browser windows.
# When it is installed, TrackKit always opens that app.
_APP_NAME = re.compile(r"^TrackKit(?: [^/\\]*)?\.(?:app|lnk)$")


def _is_browser_app(c: Path) -> bool:
    """An app installed by the browser – never TrackKit's own launcher (that one starts TrackKit: a loop)."""
    if c.suffix != ".app":
        return True
    try:
        with open(c / "Contents" / "Info.plist", "rb") as f:
            info = plistlib.load(f)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False
    return bool(info.get("CrAppModeShortcutID")) and not str(info.get("CFBundleIdentifier", "")).startswith("io.github.mirkozanon")


def _pick(cands) -> str | None:
    cands = [c for c in cands if _APP_NAME.match(c.name) and c.exists() and _is_browser_app(c)]
    if not cands:
        return None
    exact = [c for c in cands if c.stem == "TrackKit"]
    if exact:
        return str(exact[0])
    try:
        return str(max(cands, key=lambda c: c.stat().st_mtime))
    except OSError:
        return str(cands[0])


def installed_app() -> str | None:
    home = Path.home()
    if sys.platform == "darwin":
        return _pick([a for d in sorted((home / "Applications").glob("*Apps*")) for a in d.glob("TrackKit*.app")])
    if os.name == "nt":
        progs = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        return _pick([l for sub in ("Chrome Apps", "Brave Apps", "Chromium Apps", "Microsoft Edge Apps", "Edge Apps")
                      for l in (progs / sub).glob("TrackKit*.lnk")])
    for f in (home / ".local" / "share" / "applications").glob("*-Default.desktop"):
        try:
            if "Name=TrackKit" in f.read_text(encoding="utf-8", errors="ignore"):
                return str(f)
        except OSError:
            continue
    return None


def open_installed(path: str) -> bool:
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-a", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif os.name == "nt":
            os.startfile(path)  # noqa: S606 - the app's own shortcut
        else:
            exec_line = next((l[5:] for l in Path(path).read_text(encoding="utf-8").splitlines() if l.startswith("Exec=")), "")
            if not exec_line:
                return False
            subprocess.Popen(exec_line.replace("%U", "").replace("%u", "").split(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def open_in_browser_tab(url: str) -> str:
    """Open the page in a normal tab of a browser that can install apps (to install TrackKit)."""
    b = app_browser()
    try:
        if b and sys.platform == "darwin":
            subprocess.Popen(["open", "-a", b, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return b
        if b:
            subprocess.Popen([b, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return Path(b).stem
    except OSError:
        pass
    webbrowser.open(url)
    return ""


def open_ui(url: str, own_window: bool = True) -> str:
    """Open TrackKit: the installed app if there is one, else an app window, else a browser tab.
    Returns 'app', 'window' or 'browser'."""
    inst = installed_app() if own_window else None
    if inst and open_installed(inst):
        return "app"
    b = app_browser() if own_window else None
    if b:
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", "-na", b, "--args", f"--app={url}", "--window-size=1500,950"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen([b, f"--app={url}", "--window-size=1500,950"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "window"
        except OSError:
            pass
    webbrowser.open(url)
    return "browser"


# ============================================================================ app icon / shortcut
# A clickable TrackKit icon that starts TrackKit in the background (no Terminal window) and opens its window:
#   Mac: ~/Applications/TrackKit.app (+ a copy on the Desktop) – drag it to the Dock to keep it there
#   Windows: shortcuts on the Desktop and in the Start menu – right-click → Pin to taskbar
#   Linux: an entry in the applications menu
# While running in the background, TrackKit is stopped with ⏻ Quit in its window.

APP_DIR = Path(__file__).resolve().parent
ICONS = APP_DIR / "static" / "icons"
LSREGISTER = ("/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/"
              "Support/lsregister")

MAC_SCRIPT = r"""#!/bin/bash
# TrackKit launcher – created by TrackKit (Home → Create app icon).
# Starts TrackKit in the background (or just opens its window if it is already running).
# If something must be installed or repaired first, it opens start.command in a Terminal window so you can see it.
APP_DIR={app_dir}
PORT={port}
LOG={log}
OKVER='import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,14) else 1)'
if [ ! -f "$APP_DIR/app.py" ]; then
  osascript -e 'display alert "TrackKit" message "The TrackKit folder was moved or deleted. Start it once with start.command in its new place, then create the icon again (Home → Create app icon)."'
  exit 1
fi
cd "$APP_DIR" || exit 1
mkdir -p "$(dirname "$LOG")"
echo "--- $(date '+%Y-%m-%d %H:%M:%S') started from the TrackKit icon" >> "$LOG"
setup() {{ echo "    setup needed: $1 - opening start.command" >> "$LOG"; open -a Terminal "$APP_DIR/start.command"; exit 0; }}
# first start, a Python that is missing / unsuitable, or new libraries to install: do it where you can see it
[ -x .venv/bin/python ] || setup "no environment yet"
./.venv/bin/python -c "$OKVER" >/dev/null 2>&1 || setup "the environment's Python does not work"
cmp -s requirements.txt .venv/requirements.installed || setup "libraries to install"
# a git copy fetches the latest version, like start.command does
if [ -d .git ] && command -v git >/dev/null 2>&1; then
  GIT_TERMINAL_PROMPT=0 git pull --ff-only --quiet >/dev/null 2>&1
  cmp -s requirements.txt .venv/requirements.installed || setup "libraries to install after the update"
fi
nohup ./.venv/bin/python app.py --port "$PORT" >> "$LOG" 2>&1 &
PID=$!
# TrackKit stopped within a few seconds: tell you instead of doing nothing
for i in 1 2 3 4 5 6 7 8; do
  sleep 1
  kill -0 "$PID" 2>/dev/null || break
done
if ! kill -0 "$PID" 2>/dev/null && ! curl -s -m 2 "http://127.0.0.1:$PORT/api/ping" >/dev/null 2>&1; then
  MSG=$(tail -n 4 "$LOG" | tr '"\\' "'/" | cut -c1-300)
  BTN=$(osascript -e "button returned of (display alert \"TrackKit could not start\" message \"Last lines of the log ($LOG):\n\n$MSG\" buttons {{\"Close\", \"Open start.command\"}} default button 2)" 2>/dev/null)
  [ "$BTN" = "Open start.command" ] && open -a Terminal "$APP_DIR/start.command"
fi
exit 0
"""


def _q(s) -> str:
    return "'" + str(s).replace("'", "'\"'\"'") + "'"


def _psq(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _mac_bundle(dest: Path, port: int, log: Path, version: str) -> Path:
    """The launcher app. Written in place, so an icon already in the Dock keeps working."""
    app = dest / "TrackKit.app"
    (app / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Resources").mkdir(parents=True, exist_ok=True)
    script = app / "Contents" / "MacOS" / "TrackKit"
    script.write_text(MAC_SCRIPT.format(app_dir=_q(APP_DIR), port=int(port), log=_q(log)), encoding="utf-8")
    script.chmod(0o755)
    shutil.copyfile(ICONS / "TrackKit.icns", app / "Contents" / "Resources" / "TrackKit.icns")
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump({
            "CFBundleName": "TrackKit", "CFBundleDisplayName": "TrackKit",
            "CFBundleIdentifier": "io.github.mirkozanon.trackkit.launcher",
            "CFBundleExecutable": "TrackKit", "CFBundleIconFile": "TrackKit",
            "CFBundlePackageType": "APPL", "CFBundleShortVersionString": version, "CFBundleVersion": version,
            "LSMinimumSystemVersion": "10.13", "NSHighResolutionCapable": True,
            # trackkit://start – the "Start TrackKit" button of the installed app when TrackKit isn't running
            "CFBundleURLTypes": [{"CFBundleURLName": "TrackKit", "CFBundleURLSchemes": ["trackkit"]}],
        }, f)
    os.utime(app, None)  # Finder refreshes the icon
    if os.path.exists(LSREGISTER):
        subprocess.run([LSREGISTER, "-f", str(app)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    return app


def _win_pythonw() -> Path:
    """The windowless Python of the environment TrackKit is running in (start.bat keeps it in
    %USERPROFILE%\\.trackkit\\venv, versions before 1.9.1 in .venv inside the TrackKit folder)."""
    for p in (Path(sys.executable).with_name("pythonw.exe"), APP_DIR / ".venv" / "Scripts" / "pythonw.exe"):
        if p.exists():
            return p
    return Path(sys.executable)


# Windows: every launcher (icon, Start menu, the installed app's Start button, start at login) runs start.bat with
# --quiet. start.bat checks Python and the libraries each time: when all is ready it starts TrackKit in the background
# with no window; when something must be installed or repaired (e.g. after an update with new libraries, or a new
# Python) it opens in a normal window so you see what happens. Before 0.3.0 the icon started Python directly, which
# failed silently whenever the libraries were out of date.
def _win_cmd() -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")


def _win_start_args(extra: str = "") -> str:
    return f'/c ""{APP_DIR / "start.bat"}" --quiet{(" " + extra) if extra else ""}"'


def _win_lnk(path: str | Path, args: str, icon: bool = True) -> str:
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(%s);"
        "$s.TargetPath=%s;$s.Arguments=%s;$s.WorkingDirectory=%s;%s$s.WindowStyle=7;"
        "$s.Description='TrackKit – view, check and clean pose-tracking data';$s.Save();Write-Output %s"
    ) % (_psq(path), _psq(_win_cmd()), _psq(args), _psq(APP_DIR),
         ("$s.IconLocation=%s;" % _psq(ICONS / "TrackKit.ico")) if icon else "", _psq(path))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise OSError((r.stderr or "PowerShell could not create the shortcut").strip()[:300])
    return str(path)


def _win_folder(name: str) -> Path:
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        f"[Environment]::GetFolderPath('{name}')"], capture_output=True, text=True, timeout=60)
    return Path(r.stdout.strip())


def _win_shortcuts(port: int) -> list[str]:
    made = []
    for folder in ("Desktop", "Programs"):
        try:
            made.append(_win_lnk(_win_folder(folder) / "TrackKit.lnk", _win_start_args()))
        except (OSError, subprocess.SubprocessError):
            continue
    if not made:
        raise OSError("Windows did not allow creating the shortcuts.")
    try:
        _win_url_scheme(port)
    except OSError:
        pass
    return made


def _win_url_scheme(port: int):
    """trackkit://start starts TrackKit (used by the installed app when TrackKit isn't running)."""
    import winreg  # noqa: PLC0415 - Windows only
    cmd = f'"{_win_cmd()}" /c start "TrackKit" /min "{APP_DIR / "start.bat"}" --quiet'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\trackkit") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:TrackKit")
        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\trackkit\shell\open\command") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)


def _win_has_url_scheme() -> bool:
    try:
        import winreg  # noqa: PLC0415 - Windows only
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\trackkit\shell\open\command"):
            return True
    except OSError:
        return False


def _linux_entry(port: int) -> list[str]:
    d = Path.home() / ".local" / "share" / "applications"
    d.mkdir(parents=True, exist_ok=True)
    py = APP_DIR / ".venv" / "bin" / "python"
    entry = d / "trackkit.desktop"
    entry.write_text("[Desktop Entry]\nType=Application\nName=TrackKit\n"
                     "Comment=View, check and clean pose-tracking data\n"
                     f"Exec=\"{py if py.exists() else sys.executable}\" \"{APP_DIR / 'app.py'}\" --port {int(port)}\n"
                     f"Path={APP_DIR}\nIcon={ICONS / 'icon-512.png'}\nTerminal=false\nCategories=Science;Education;\n",
                     encoding="utf-8")
    entry.chmod(0o755)
    return [str(entry)]


def shortcut_exists() -> bool:
    if sys.platform == "darwin":
        return (Path.home() / "Applications" / "TrackKit.app").exists()
    if os.name == "nt":
        return (Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "TrackKit.lnk").exists()
    return (Path.home() / ".local" / "share" / "applications" / "trackkit.desktop").exists()


def create_shortcut(port: int, log: Path, version: str, desktop: bool = True, reveal: bool = True) -> dict:
    """Create the TrackKit icon for this computer. Returns {"made": [paths], "hint": text}."""
    if sys.platform == "darwin":
        apps = Path.home() / "Applications"
        apps.mkdir(exist_ok=True)
        made = [str(_mac_bundle(apps, port, log, version))]
        warn = ""
        if desktop:
            try:
                made.append(str(_mac_bundle(Path.home() / "Desktop", port, log, version)))
            except OSError as exc:
                warn = f" (The Desktop copy could not be created: {exc.strerror or exc}.)"
        if reveal:
            try:
                subprocess.Popen(["open", "-R", made[0]])
            except OSError:
                pass
        return {"made": made, "hint": "A Finder window shows TrackKit in your Applications folder: drag it onto the "
                                      "Dock to keep it there. You can also find it with Spotlight (⌘ Space → TrackKit)." + warn}
    if os.name == "nt":
        return {"made": _win_shortcuts(port),
                "hint": "TrackKit is on your Desktop and in the Start menu. To keep it in the taskbar: open the Start "
                        "menu, right-click TrackKit → Pin to taskbar."}
    return {"made": _linux_entry(port), "hint": "TrackKit is now in your applications menu."}


def refresh_launchers(port: int, log: Path, version: str) -> list[str]:
    """After an update: give the Mac launcher icons you already have the new version / icon."""
    done = []
    if os.name == "nt":
        mark = log.parent / "launchers.version"
        try:
            if mark.exists() and mark.read_text(encoding="utf-8").strip() == version:
                return done
            if shortcut_exists():
                done += _win_shortcuts(port)           # (also the trackkit:// link of the installed app)
            elif _win_has_url_scheme():
                _win_url_scheme(port)
            if autostart_enabled():
                set_autostart(True, port, log)
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(version, encoding="utf-8")
        except (OSError, subprocess.SubprocessError):
            pass
        return done
    if sys.platform != "darwin":
        return done
    for dest in (Path.home() / "Applications", Path.home() / "Desktop"):
        app = dest / "TrackKit.app"
        script = app / "Contents" / "MacOS" / "TrackKit"
        try:
            if script.exists() and "TrackKit launcher" in script.read_text(encoding="utf-8", errors="ignore"):
                with open(app / "Contents" / "Info.plist", "rb") as f:
                    old = plistlib.load(f)
                same_icon = (ICONS / "TrackKit.icns").read_bytes() == (app / "Contents" / "Resources" / "TrackKit.icns").read_bytes()
                want = MAC_SCRIPT.format(app_dir=_q(APP_DIR), port=int(port), log=_q(log))
                if (old.get("CFBundleShortVersionString") != version or not same_icon or "CFBundleURLTypes" not in old
                        or script.read_text(encoding="utf-8", errors="ignore") != want):
                    _mac_bundle(dest, port, log, version)
                    done.append(str(app))
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
    return done


# ============================================================================ start at login
AGENT = Path.home() / "Library" / "LaunchAgents" / "io.github.mirkozanon.trackkit.plist"


def _autostart_path() -> Path:
    if sys.platform == "darwin":
        return AGENT
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "TrackKit.lnk"
    return Path.home() / ".config" / "autostart" / "trackkit.desktop"


def autostart_enabled() -> bool:
    return _autostart_path().exists()


def set_autostart(on: bool, port: int, log: Path) -> bool:
    """Start TrackKit quietly in the background when you log in (no window), so the app opens instantly."""
    path = _autostart_path()
    if not on:
        if path.exists():
            path.unlink()
        return False
    py = APP_DIR / ".venv" / "bin" / "python"
    if sys.platform == "darwin":
        path.parent.mkdir(parents=True, exist_ok=True)
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            plistlib.dump({"Label": "io.github.mirkozanon.trackkit",
                           "ProgramArguments": [str(py if py.exists() else sys.executable), str(APP_DIR / "app.py"),
                                                "--port", str(int(port)), "--no-browser"],
                           "WorkingDirectory": str(APP_DIR), "RunAtLoad": True,
                           "StandardOutPath": str(log), "StandardErrorPath": str(log)}, f)
        return True
    if os.name == "nt":
        _win_lnk(path, _win_start_args(f"--port {int(port)} --no-browser"), icon=False)
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[Desktop Entry]\nType=Application\nName=TrackKit (background)\n"
                    f"Exec=\"{py if py.exists() else sys.executable}\" \"{APP_DIR / 'app.py'}\" --port {int(port)} --no-browser\n"
                    f"Path={APP_DIR}\nTerminal=false\nX-GNOME-Autostart-enabled=true\n", encoding="utf-8")
    return True
