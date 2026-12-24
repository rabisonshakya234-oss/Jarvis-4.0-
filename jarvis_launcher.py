"""
JARVIS background launcher — say "Hey Jarvis" and the app opens.

This is a tiny, standalone listener. It does NOT modify or import the main app;
it only reuses core/wake_word.py (the same local, offline openwakeword detector
the app already ships with) to hear the phrase while JARVIS is closed.

  python jarvis_launcher.py                  run the listener (console)
  pythonw jarvis_launcher.py                 run silently in the background
  python jarvis_launcher.py --install-startup    start it automatically at login (Windows)
  python jarvis_launcher.py --remove-startup     undo that

Behaviour
  * Listens on the microphone using the on-device "hey_jarvis" model (no cloud).
  * On detection, launches main.py — unless JARVIS is already running.
  * While JARVIS is running the launcher RELEASES the microphone so the app can
    use it, and resumes listening automatically after the app is closed.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "main.py"
LOG  = HERE / "launcher.log"
sys.path.insert(0, str(HERE))

SAMPLE_RATE = 16000
BLOCK       = 1280          # 80 ms — the frame size openwakeword expects
COOLDOWN_S  = 8.0           # ignore repeat triggers right after a launch
STARTUP_NAME = "JarvisLauncher.vbs"


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}"
    try:
        if sys.stdout:
            print(line, flush=True)
    except Exception:
        pass
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ── Is JARVIS already running? ───────────────────────────────────────────────

def jarvis_running() -> bool:
    """True if a python process is running this folder's main.py."""
    try:
        import psutil
    except Exception:
        return False
    me = os.getpid()
    target = str(MAIN).lower()
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            if p.info["pid"] == me:
                continue
            cmd = [str(c).lower() for c in (p.info["cmdline"] or [])]
            if any(c == target or c.endswith(("main.py", "jarvis_lock.py")) and str(HERE).lower() in c for c in cmd):
                return True
            # launched with a relative path from inside the folder
            if len(cmd) >= 2 and cmd[1].endswith(("main.py", "jarvis_lock.py")):
                try:
                    if Path(p.cwd()).resolve() == HERE:
                        return True
                except Exception:
                    pass
        except Exception:
            continue
    return False


def _python_exe() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":          # launcher itself is windowless
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return str(exe)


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


def launch_jarvis() -> None:
    if jarvis_running():
        log("Hey Jarvis heard — JARVIS is already running.")
        return
    log("Hey Jarvis heard — opening JARVIS…")
    kwargs = {"cwd": str(HERE)}
    try:
        out = open(HERE / "jarvis_stdout.log", "a", encoding="utf-8")
        kwargs.update(stdout=out, stderr=out, stdin=subprocess.DEVNULL)
    except Exception:
        pass
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000        # CREATE_NO_WINDOW (no black console)
    subprocess.Popen([_python_exe(), str(_entry())], **kwargs)


# ── Listener ─────────────────────────────────────────────────────────────────

class Listener:
    def __init__(self):
        self._fired = threading.Event()
        self._detector = None
        self._stream = None

    def _on_detect(self):
        self._fired.set()

    def _open(self) -> bool:
        import sounddevice as sd
        from core.wake_word import WakeWordDetector
        dev = None
        try:                                      # honour the mic chosen in JARVIS settings
            from memory.config_manager import get_input_device
            from core import audio_devices
            dev = audio_devices.resolve(get_input_device(), "input")
        except Exception:
            dev = None
        self._detector = WakeWordDetector(self._on_detect, logger=log, notify=log)
        if not self._detector.start():
            self._detector = None
            return False
        det = self._detector

        def cb(indata, frames, t, status):
            det.feed(indata)

        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                      blocksize=BLOCK, device=dev, callback=cb)
        self._stream.start()
        return True

    def _close(self):
        try:
            if self._stream:
                self._stream.stop(); self._stream.close()
        except Exception:
            pass
        try:
            if self._detector:
                self._detector.stop()
        except Exception:
            pass
        self._stream = self._detector = None

    def run(self):
        from core import wake_word
        if not wake_word.is_ready():
            log("Wake word model missing — installing (one-time, needs internet)…")
            ok, msg = wake_word.install_and_download(logger=log)
            log(msg)
            if not ok:
                return
        last_launch = 0.0
        log("Launcher active. Say 'Hey Jarvis' to open the app.")
        while True:
            try:
                if jarvis_running():
                    if self._stream:
                        log("JARVIS is open — releasing the microphone.")
                        self._close()
                    time.sleep(3)
                    continue
                if not self._stream:
                    if not self._open():
                        time.sleep(10); continue
                    log("Listening for 'Hey Jarvis'…")
                if self._fired.wait(timeout=1.0):
                    self._fired.clear()
                    if time.time() - last_launch > COOLDOWN_S:
                        last_launch = time.time()
                        self._close()               # free the mic BEFORE the app starts
                        launch_jarvis()
                        time.sleep(5)               # give the app time to appear
            except KeyboardInterrupt:
                break
            except Exception as e:
                log(f"Launcher error: {e}")
                self._close()
                time.sleep(5)
        self._close()


# ── Autostart (Windows) ──────────────────────────────────────────────────────

def _startup_file() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup" / STARTUP_NAME


def install_startup() -> None:
    if os.name != "nt":
        print("Autostart helper is Windows-only. On macOS/Linux add this to your login items:\n"
              f'  {sys.executable} "{Path(__file__).resolve()}"'); return
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
    vbs = (f'CreateObject("WScript.Shell").Run """{pyw}"" ""{Path(__file__).resolve()}""", 0, False\r\n')
    _startup_file().write_text(vbs, encoding="utf-8")
    print(f"Done. JARVIS will now listen for 'Hey Jarvis' every time you log in.\n  {_startup_file()}")


def remove_startup() -> None:
    f = _startup_file()
    if f.exists():
        f.unlink(); print("Autostart removed.")
    else:
        print("Autostart was not installed.")


if __name__ == "__main__":
    if "--install-startup" in sys.argv:
        install_startup()
    elif "--remove-startup" in sys.argv:
        remove_startup()
    else:
        Listener().run()
