"""
JARVIS shortcut starter — opens the app AND keeps "Hey Jarvis" working afterwards.

Point your JARVIS shortcut at this file (see --make-shortcut below). Double-clicking
the shortcut then:
  1. opens JARVIS (unless it is already running), and
  2. makes sure the background "Hey Jarvis" launcher (jarvis_launcher.py) is running.

Nothing in main.py / ui.py / jarvis_launcher.py is changed by this file.

  pythonw jarvis_start.pyw                  open JARVIS + ensure the launcher is running
  pythonw jarvis_start.pyw --make-shortcut  re-point your JARVIS shortcut(s) to this file (Windows)
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE     = Path(__file__).resolve().parent
MAIN     = HERE / "main.py"
LAUNCHER = HERE / "jarvis_launcher.py"
ICON     = HERE / "config" / "jarvis.ico"


def _pythonw() -> str:
    exe = Path(sys.executable)
    if os.name == "nt":
        w = exe.with_name("pythonw.exe")
        if w.exists():
            return str(w)
    return str(exe)


def _running(script_name: str) -> bool:
    try:
        import psutil
    except Exception:
        return False
    me = os.getpid()
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            if p.info["pid"] == me:
                continue
            cmd = [str(c).lower() for c in (p.info["cmdline"] or [])]
            if any(c.endswith(script_name) for c in cmd[1:]):
                if any(str(HERE).lower() in c for c in cmd) or _cwd_is_here(p):
                    return True
        except Exception:
            continue
    return False


def _cwd_is_here(p) -> bool:
    try:
        return Path(p.cwd()).resolve() == HERE
    except Exception:
        return False


def _spawn(script: Path) -> None:
    kw = dict(cwd=str(HERE), stdin=subprocess.DEVNULL,
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == "nt":
        kw["creationflags"] = 0x08000000 | 0x00000008     # no window + detached
    subprocess.Popen([_pythonw(), str(script)], **kw)


def _entry() -> Path:
    """main.py, or the face+gesture lock screen first when the lock is enabled."""
    try:
        import json
        cfg = json.loads((HERE / "config" / "lock_config.json").read_text(encoding="utf-8"))
        if cfg.get("enabled") and (HERE / "jarvis_lock.py").exists():
            return HERE / "jarvis_lock.py"
    except Exception:
        pass
    return MAIN


def start() -> None:
    if not _running("main.py") and not _running("jarvis_lock.py"):
        _spawn(_entry())
    if LAUNCHER.exists() and not _running("jarvis_launcher.py"):
        _spawn(LAUNCHER)


# ── Re-point existing JARVIS shortcut(s) to this starter (Windows) ───────────

def _lnk_candidates() -> list[Path]:
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    appdata = Path(os.environ.get("APPDATA", ""))
    dirs = [home / "Desktop", home / "OneDrive" / "Desktop",
            appdata / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar",
            appdata / "Microsoft/Windows/Start Menu/Programs"]
    found = []
    for d in dirs:
        if d.exists():
            for f in d.glob("*.lnk"):
                if "j.a.r.v.i.s" in f.name.lower() or "jarvis" in f.name.lower():
                    found.append(f)
    return found


def make_shortcut() -> None:
    if os.name != "nt":
        print("Shortcut helper is Windows-only. Point your launcher at:\n"
              f'  {sys.executable} "{Path(__file__).resolve()}"')
        return
    lnks = _lnk_candidates()
    desktop_lnk = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "J.A.R.V.I.S.lnk"
    if desktop_lnk not in lnks and not any(l.parent == desktop_lnk.parent for l in lnks):
        lnks.append(desktop_lnk)                      # create one if none exists
    target = _pythonw()
    lines = ['Set ws = CreateObject("WScript.Shell")']
    for l in lnks:
        lines += [f'Set sc = ws.CreateShortcut("{l}")',
                  f'sc.TargetPath = "{target}"',
                  f'sc.Arguments = """{Path(__file__).resolve()}"""',
                  f'sc.WorkingDirectory = "{HERE}"']
        if ICON.exists():
            lines.append(f'sc.IconLocation = "{ICON}"')
        lines += ['sc.Description = "J.A.R.V.I.S. (opens the app and enables Hey Jarvis)"', 'sc.Save']
    fd, tmp = tempfile.mkstemp(suffix=".vbs")
    os.close(fd)
    Path(tmp).write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    try:
        subprocess.run(["cscript", "//nologo", tmp], creationflags=0x08000000, check=False)
    finally:
        try: os.unlink(tmp)
        except Exception: pass
    print("Updated shortcut(s):\n  " + "\n  ".join(map(str, lnks)))


if __name__ == "__main__":
    if "--make-shortcut" in sys.argv:
        make_shortcut()
    else:
        start()
