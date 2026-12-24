"""
JARVIS lock screen — face recognition + hand gesture to unlock the app.

A standalone gate that sits IN FRONT of main.py. It does not modify or patch any
JARVIS code; it only *imports* helpers from plugins/face_unlock.py (the face
profile you already enrolled, the same recognizer and thresholds) and launches
main.py once you have proven who you are.

  python jarvis_lock.py --setup        one-time: enroll face (if needed), record your
                                       secret hand gesture, and switch the lock ON
  python jarvis_lock.py                show the lock screen; on success open JARVIS
  python jarvis_lock.py --set-gesture  record a new secret gesture
  python jarvis_lock.py --reenroll     redo face enrollment + gesture
  python jarvis_lock.py --enable | --disable | --status

Unlock = (1) your FACE matches the enrolled profile, then (2) you hold your secret
GESTURE (a finger count, 0 = fist … 5 = open hand) steady for about a second.
Settings live in config/lock_config.json.

The shortcut / "Hey Jarvis" launcher (jarvis_start.pyw, jarvis_launcher.py) open
this lock screen automatically whenever the lock is enabled.

Honest limits: this is a convenience lock, not hardened security. Anyone who runs
`python main.py` directly bypasses it, and a printed photo may fool the built-in
lightweight face matcher (`pip install face_recognition` for better accuracy).
For the gesture, `pip install mediapipe` is strongly recommended; without it a
simpler skin-colour method is used, which is less accurate.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

CFG_PATH = HERE / "config" / "lock_config.json"
MAIN     = HERE / "main.py"

DEFAULT_CFG = {
    "enabled": False,
    "require_face": True,
    "require_gesture": True,
    "gesture_fingers": 5,        # secret gesture = this many raised fingers (0 = fist)
    "hold_seconds": 1.0,         # how long the gesture must be held steady
    "step_timeout_seconds": 25,  # time allowed for each step
}


# ── config ────────────────────────────────────────────────────────────────────

def load_cfg() -> dict:
    cfg = dict(DEFAULT_CFG)
    try:
        cfg.update(json.loads(CFG_PATH.read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


def save_cfg(cfg: dict) -> None:
    CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CFG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def lock_enabled() -> bool:
    return bool(load_cfg().get("enabled"))


# ── gesture reading ───────────────────────────────────────────────────────────

class GestureReader:
    """Returns the number of raised fingers (0-5) in a frame, or None if no hand.

    MediaPipe Hands when installed (accurate), otherwise a skin-colour contour +
    convexity-defect method (approximate; fist and open hand work best)."""

    def __init__(self, cv2, face_box_fn=None):
        self.cv2 = cv2
        self.face_box_fn = face_box_fn
        self.hands = None
        try:
            import mediapipe as mp
            self.hands = mp.solutions.hands.Hands(
                static_image_mode=False, max_num_hands=1,
                min_detection_confidence=0.6, min_tracking_confidence=0.5)
        except Exception:
            self.hands = None

    @property
    def engine(self) -> str:
        return "MediaPipe" if self.hands is not None else "skin-colour fallback"

    def count(self, frame):
        if self.hands is not None:
            return self._count_mediapipe(frame)
        return self._count_skin(frame)

    def _count_mediapipe(self, frame):
        cv2 = self.cv2
        res = self.hands.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        if not res.multi_hand_landmarks:
            return None
        lm = res.multi_hand_landmarks[0].landmark

        def d(a, b):
            return math.hypot(lm[a].x - lm[b].x, lm[a].y - lm[b].y)

        n = 0
        for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
            if d(tip, 0) > d(pip, 0) * 1.1:          # tip farther from wrist than knuckle
                n += 1
        if d(4, 17) > d(2, 17):                       # thumb tip away from the palm
            n += 1
        return n

    def _count_skin(self, frame):
        cv2 = self.cv2
        import numpy as np
        ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
        mask = cv2.inRange(ycrcb, np.array([0, 133, 77], "uint8"), np.array([255, 173, 127], "uint8"))
        # blank out the face and neck so they are not mistaken for the hand
        if self.face_box_fn is not None:
            try:
                box = self.face_box_fn(cv2, frame)
            except Exception:
                box = None
            if box is not None:
                x, y, w, h = box
                mask[max(0, y - int(.25 * h)): y + int(1.9 * h),
                     max(0, x - int(.3 * w)): x + int(1.3 * w)] = 0
        mask = cv2.GaussianBlur(mask, (7, 7), 0)
        _, mask = cv2.threshold(mask, 127, 255, cv2.THRESH_BINARY)
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k, iterations=2)
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not cnts:
            return None
        c = max(cnts, key=cv2.contourArea)
        area = cv2.contourArea(c)
        fa = frame.shape[0] * frame.shape[1]
        if not (fa * 0.02 < area < fa * 0.5):
            return None
        hull_pts = cv2.convexHull(c)
        hull_area = max(cv2.contourArea(hull_pts), 1.0)
        solidity = area / hull_area
        _, _, bw, bh = cv2.boundingRect(c)
        size = max(bw, bh)
        hull_idx = cv2.convexHull(c, returnPoints=False)
        gaps = 0
        try:
            defects = cv2.convexityDefects(c, hull_idx)
        except cv2.error:
            defects = None
        if defects is not None:
            for s, e, f, depth in defects.reshape(-1, 4):
                if depth / 256.0 < 0.12 * size:
                    continue
                sp, ep, fp = c.reshape(-1, 2)[s], c.reshape(-1, 2)[e], c.reshape(-1, 2)[f]
                a = math.dist(ep, sp); b = math.dist(fp, sp); cc = math.dist(fp, ep)
                if b * cc == 0:
                    continue
                ang = math.acos(max(-1, min(1, (b * b + cc * cc - a * a) / (2 * b * cc))))
                if ang <= math.radians(100):
                    gaps += 1
        if gaps > 0:
            return min(5, gaps + 1)
        aspect = max(bw, bh) / max(1, min(bw, bh))
        return 1 if (aspect > 1.45 or solidity < 0.9) else 0     # one finger vs fist


# ── launching JARVIS ──────────────────────────────────────────────────────────

def _pythonw() -> str:
    exe = Path(sys.executable)
    if os.name == "nt":
        w = exe.with_name("pythonw.exe")
        if w.exists():
            return str(w)
    return str(exe)


def launch_main() -> None:
    kw = dict(cwd=str(HERE), stdin=subprocess.DEVNULL,
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == "nt":
        kw["creationflags"] = 0x08000000 | 0x00000008     # no window + detached
    subprocess.Popen([_pythonw(), str(MAIN)], **kw)


# ── the worker that talks to the camera ───────────────────────────────────────

def build_worker_class():
    from PyQt6.QtCore import QThread, pyqtSignal
    from PyQt6.QtGui import QImage

    class Worker(QThread):
        frame_ready = pyqtSignal(QImage)
        status      = pyqtSignal(str)
        step        = pyqtSignal(str, str)          # step id, state: wait/active/ok/fail
        finished_ok = pyqtSignal(bool, str)

        def __init__(self, mode: str, reenroll: bool = False):
            super().__init__()
            self.mode = mode                         # "unlock" | "setup" | "gesture"
            self.reenroll = reenroll
            self._stop = False

        def stop(self):
            self._stop = True

        # -- helpers
        def _emit_frame(self, cv2, frame, label=None):
            img = cv2.flip(frame, 1)
            if label:
                cv2.putText(img, label, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 220, 0), 2)
            rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            self.frame_ready.emit(QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy())

        def _read(self, cap, cv2):
            ret, frame = cap.read()
            if not ret or frame is None:
                time.sleep(0.05)
                return None
            return frame

        # -- phases
        def _phase_face(self, cv2, cap, fu, profile, timeout):
            cfg = fu._load_config()
            tol = float(cfg.get("face_unlock_tolerance", 0.6))
            thr = float(cfg.get("face_unlock_threshold", 0.55))
            streak, end = 0, time.time() + timeout
            while time.time() < end and not self._stop:
                frame = self._read(cap, cv2)
                if frame is None:
                    continue
                try:
                    r = fu._verify_frame(cv2, frame, profile)
                except Exception:
                    r = None
                self._emit_frame(cv2, frame)
                if r is not None:
                    kind, val = r
                    ok = (val <= tol) if kind == "distance" else (val >= thr)
                    streak = streak + 1 if ok else max(0, streak - 1)
                    if streak >= 3:
                        return True
                time.sleep(0.02)
            return False

        def _phase_gesture(self, cv2, cap, fu, reader, target, hold, timeout):
            hold_start, last_seen_ok, end = None, 0.0, time.time() + timeout
            while time.time() < end and not self._stop:
                frame = self._read(cap, cv2)
                if frame is None:
                    continue
                n = reader.count(frame)
                self._emit_frame(cv2, frame, f"fingers: {n}" if n is not None else "no hand")
                now = time.time()
                if n == target:
                    last_seen_ok = now
                    hold_start = hold_start or now
                    if now - hold_start >= hold:
                        return True
                elif now - last_seen_ok > 0.35:
                    hold_start = None
                time.sleep(0.02)
            return False

        def _record_gesture(self, cv2, cap, fu, reader, seconds=3.0):
            readings, end = [], time.time() + 12
            window_start = None
            while time.time() < end and not self._stop:
                frame = self._read(cap, cv2)
                if frame is None:
                    continue
                n = reader.count(frame)
                self._emit_frame(cv2, frame, f"fingers: {n}" if n is not None else "no hand")
                if n is None:
                    readings, window_start = [], None
                else:
                    window_start = window_start or time.time()
                    readings.append(n)
                    if time.time() - window_start >= seconds and len(readings) >= 15:
                        top, cnt = Counter(readings).most_common(1)[0]
                        if cnt / len(readings) >= 0.7:
                            return top
                        readings, window_start = [], None      # not steady — start over
                time.sleep(0.02)
            return None

        # -- main
        def run(self):
            try:
                import cv2
                from plugins import face_unlock as fu
            except Exception as e:
                self.finished_ok.emit(False, f"Missing component: {e}")
                return

            cfg = load_cfg()
            cap = fu._open_camera(cv2)
            if cap is None:
                self.finished_ok.emit(False, "Could not open the camera.")
                return
            try:
                if self.mode == "setup":
                    self._run_setup(cv2, cap, fu, cfg)
                elif self.mode == "gesture":
                    self._run_gesture_only(cv2, cap, fu, cfg)
                else:
                    self._run_unlock(cv2, cap, fu, cfg)
            except Exception as e:
                self.finished_ok.emit(False, f"Error: {e}")
            finally:
                try:
                    cap.release()
                except Exception:
                    pass

        def _run_unlock(self, cv2, cap, fu, cfg):
            fu._save_state(False)
            timeout = float(cfg["step_timeout_seconds"])
            if cfg["require_face"]:
                profile = fu._load_profile()
                if not profile:
                    self.finished_ok.emit(False, "No face enrolled. Run:  python jarvis_lock.py --setup")
                    return
                self.step.emit("face", "active")
                self.status.emit("Look at the camera…")
                if not self._phase_face(cv2, cap, fu, profile, timeout):
                    self.step.emit("face", "fail")
                    self.finished_ok.emit(False, "Face not recognized. Access denied.")
                    return
                self.step.emit("face", "ok")
            if cfg["require_gesture"]:
                reader = GestureReader(cv2, fu._detect_face_box)
                target = int(cfg["gesture_fingers"])
                self.step.emit("gesture", "active")
                self.status.emit("Face recognized. Now show your secret hand gesture…")
                if not self._phase_gesture(cv2, cap, fu, reader, target,
                                           float(cfg["hold_seconds"]), timeout):
                    self.step.emit("gesture", "fail")
                    self.finished_ok.emit(False, "Gesture not recognized. Access denied.")
                    return
                self.step.emit("gesture", "ok")
            fu._save_state(True)
            self.finished_ok.emit(True, "ACCESS GRANTED — welcome back, sir.")

        def _run_gesture_only(self, cv2, cap, fu, cfg):
            reader = GestureReader(cv2, fu._detect_face_box)
            self.step.emit("gesture", "active")
            self.status.emit(f"Hold your NEW secret gesture steady for 3 seconds… ({reader.engine})")
            n = self._record_gesture(cv2, cap, fu, reader)
            if n is None:
                self.step.emit("gesture", "fail")
                self.finished_ok.emit(False, "I couldn't get a steady gesture. Try again with better light.")
                return
            cfg["gesture_fingers"] = int(n)
            save_cfg(cfg)
            self.step.emit("gesture", "ok")
            self.finished_ok.emit(True, f"Gesture saved: {n} finger{'s' if n != 1 else ''}.")

        def _run_setup(self, cv2, cap, fu, cfg):
            if self.reenroll or not fu._load_profile():
                self.step.emit("face", "active")
                self.status.emit("Enrolling your face — look at the camera and turn your head slowly…")
                got = []

                def log(m):
                    self.status.emit(m.replace("JARVIS: ", ""))
                method, samples = fu._enroll(cv2, cap, seconds=14.0, need_samples=8, log=log)
                if len(samples) < 3:
                    self.step.emit("face", "fail")
                    self.finished_ok.emit(False, "Couldn't capture enough clear views of your face.")
                    return
                fu._save_profile(method, samples)
            else:
                self.status.emit("Using the face you already enrolled.")
            self.step.emit("face", "ok")
            self._run_gesture_only(cv2, cap, fu, cfg)
            cfg = load_cfg()
            cfg["enabled"] = True
            save_cfg(cfg)
            self.status.emit("Lock enabled.")

    return Worker


# ── the lock-screen window ────────────────────────────────────────────────────

def run_window(mode: str, reenroll: bool = False) -> int:
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtGui import QPixmap
    from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton,
                                 QVBoxLayout, QWidget)

    Worker = build_worker_class()
    app = QApplication.instance() or QApplication(sys.argv)

    CYAN, GREEN, RED, DIM = "#00d4ff", "#00ff88", "#ff3355", "#4a7f8f"
    win = QWidget()
    win.setWindowTitle("JARVIS — LOCKED" if mode == "unlock" else "JARVIS — SETUP")
    win.setStyleSheet(f"background:#000d14; color:{CYAN}; font-family:Consolas,'Courier New',monospace;")
    win.setFixedSize(640, 640)
    win.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

    lay = QVBoxLayout(win)
    title = QLabel("J A R V I S"); title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    title.setStyleSheet(f"font-size:26px; font-weight:bold; color:{CYAN};")
    sub = QLabel("SECURITY LOCK" if mode == "unlock" else "LOCK SETUP")
    sub.setAlignment(Qt.AlignmentFlag.AlignCenter); sub.setStyleSheet(f"color:{DIM}; font-size:12px;")
    preview = QLabel("starting camera…"); preview.setFixedSize(600, 400)
    preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
    preview.setStyleSheet(f"border:1px solid {CYAN}; color:{DIM};")
    steps_row = QHBoxLayout()
    labels = {}
    names = {"face": "① FACE", "gesture": "② GESTURE"}
    for k in ("face", "gesture"):
        lb = QLabel(names[k]); lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lb.setStyleSheet(f"color:{DIM}; font-size:14px;")
        labels[k] = lb; steps_row.addWidget(lb)
    status = QLabel("…"); status.setWordWrap(True); status.setAlignment(Qt.AlignmentFlag.AlignCenter)
    status.setStyleSheet("font-size:14px;"); status.setMinimumHeight(48)
    btn_row = QHBoxLayout()
    retry = QPushButton("RETRY"); quit_b = QPushButton("EXIT")
    for b in (retry, quit_b):
        b.setStyleSheet(f"border:1px solid {CYAN}; padding:8px 18px; color:{CYAN}; background:#001a26;")
    retry.hide()
    btn_row.addStretch(); btn_row.addWidget(retry); btn_row.addWidget(quit_b); btn_row.addStretch()
    for w in (title, sub, preview):
        lay.addWidget(w)
    lay.addLayout(steps_row); lay.addWidget(status); lay.addLayout(btn_row)

    state = {"worker": None}

    def on_frame(img):
        preview.setPixmap(QPixmap.fromImage(img).scaled(
            preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def on_step(k, s):
        col = {"wait": DIM, "active": CYAN, "ok": GREEN, "fail": RED}[s]
        mark = {"wait": "", "active": "  …", "ok": "  ✔", "fail": "  ✘"}[s]
        labels[k].setText(names[k] + mark)
        labels[k].setStyleSheet(f"color:{col}; font-size:14px; font-weight:bold;")

    def on_done(ok, msg):
        status.setText(msg)
        status.setStyleSheet(f"font-size:15px; font-weight:bold; color:{GREEN if ok else RED};")
        if ok and mode == "unlock":
            QTimer.singleShot(900, lambda: (launch_main(), app.quit()))
        elif ok:
            QTimer.singleShot(2200, app.quit)
        else:
            retry.show()

    def start():
        retry.hide()
        status.setStyleSheet("font-size:14px;")
        for k in labels:
            on_step(k, "wait")
        w = Worker(mode, reenroll)
        w.frame_ready.connect(on_frame); w.status.connect(status.setText)
        w.step.connect(on_step); w.finished_ok.connect(on_done)
        state["worker"] = w
        w.start()

    def shutdown():
        w = state["worker"]
        if w is not None:
            w.stop(); w.wait(3000)
        app.quit()

    retry.clicked.connect(lambda: (state["worker"].wait(3000), start()))
    quit_b.clicked.connect(shutdown)
    app.aboutToQuit.connect(lambda: state["worker"] and (state["worker"].stop(), state["worker"].wait(3000)))
    win.show()
    QTimer.singleShot(150, start)
    return app.exec()


# ── CLI ───────────────────────────────────────────────────────────────────────

def main(argv: list[str]) -> int:
    if "--status" in argv:
        c = load_cfg()
        try:
            from plugins import face_unlock as fu
            enrolled = bool(fu._load_profile())
        except Exception:
            enrolled = False
        print(f"Lock enabled : {c['enabled']}\nFace required: {c['require_face']} (enrolled: {enrolled})\n"
              f"Gesture      : {'required' if c['require_gesture'] else 'off'}  "
              f"({c['gesture_fingers']} finger(s), hold {c['hold_seconds']}s)")
        return 0
    if "--disable" in argv:
        c = load_cfg(); c["enabled"] = False; save_cfg(c); print("Lock disabled."); return 0
    if "--enable" in argv:
        c = load_cfg(); c["enabled"] = True; save_cfg(c); print("Lock enabled."); return 0
    if "--setup" in argv or "--reenroll" in argv:
        return run_window("setup", reenroll="--reenroll" in argv)
    if "--set-gesture" in argv:
        return run_window("gesture")
    if not lock_enabled():            # lock off → behave like a plain launcher
        launch_main()
        return 0
    return run_window("unlock")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
