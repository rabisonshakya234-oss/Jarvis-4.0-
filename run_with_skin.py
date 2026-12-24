"""Start Jarvis with skin and hair on the 3D heads:   python run_with_skin.py
"Hey Jarvis" listener:          python run_with_skin.py --listen

No existing file is edited. This swaps the head drawing functions while the app
runs; start it with `python main.py` to get the original hologram back.
"""
import math
import os
import sys
from pathlib import Path

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QBrush, QColor, QPainterPath, QPen, QRadialGradient

from core import girl_model
from core.avatar import HoloAvatar

HAIR = QColor("#7a5032")
SKIN = {False: QColor("#c79286"), True: QColor("#d2a093")}      # boy, girl
LIPS = {False: QColor("#a8635f"), True: QColor("#bb6468")}
EYES = QColor("#5b7f99")

_surface = HoloAvatar._paint_surface
_features = HoloAvatar._paint_features


def _is_girl(self):
    return hasattr(self, "_sheet")


def _fill(self, p, xs, ys, norms, verts, colour, amp):
    """The app's own lighting, shading from a dark to a full tone of `colour`."""
    _surface(self, p, xs, ys, norms, verts, colour.lighter(112), colour.darker(128), amp)


def paint_surface(self, p, xs, ys, norms, verts, primary, bg, amp):
    saved = (self._fa, self._fb, self._fc, self._fgroup)
    girl = _is_girl(self)
    try:
        if girl:
            two_sided = norms.copy()
            two_sided[self._n_body:] = (0.0, 0.0, 1.0)
            groups = [(self._sheet, HAIR, two_sided),
                      (self._skin, SKIN[True], norms),
                      (self._cap, HAIR, norms)]
        else:
            # The boy mesh has no hair parts: pick the crown and back of head
            a, b, c = saved[:3]
            mid = (self._v0[a] + self._v0[b] + self._v0[c]) / 3.0
            x, y, z = mid[:, 0], mid[:, 1], mid[:, 2]
            hair = (y > 0.66 - 0.25 * x * x) | ((z < 0.02) & (y > 0.02))
            hair &= saved[3] == saved[3].max()          # never the neck
            pick = lambda m: (a[m], b[m], c[m], saved[3][m])
            groups = [(pick(~hair), SKIN[False], norms), (pick(hair), HAIR, norms)]
        for group, colour, normals in groups:
            self._fa, self._fb, self._fc, self._fgroup = group
            _fill(self, p, xs, ys, normals, verts, colour, amp)
    finally:
        self._fa, self._fb, self._fc, self._fgroup = saved


def paint_features(self, p, xs, ys, norms, r, primary, accent, bg, amp):
    girl = _is_girl(self)
    lip = LIPS[girl]
    _features(self, p, xs, ys, norms, r, lip, EYES, QColor("#3a1718"), amp)
    face = max(0.0, math.cos(self._yaw) * math.cos(self._pitch)) ** 2
    if face < 0.02:
        return
    lm, vis = self._lm, 1.0 - self._blink

    def tint(i, size, colour, alpha):        # soft colour patch on a face point
        c = QPointF(float(xs[i]), float(ys[i]))
        g = QRadialGradient(c, r * size)
        solid, clear = QColor(colour), QColor(colour)
        solid.setAlpha(int(alpha * face))
        clear.setAlpha(0)
        g.setColorAt(0.0, solid)
        g.setColorAt(1.0, clear)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(c, r * size, r * size)

    for cheek in (50, 280):
        tint(cheek, 0.24, "#d9606a", 80 if girl else 50)
    tint(4, 0.11, "#d9706a", 55)             # nose tip
    for i in (6, 197, 195, 5, 101, 330, 118, 347, 36, 266):     # light freckles
        for dx, dy in ((0.00, 0.00), (0.035, 0.022), (-0.028, 0.030)):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(140, 85, 65, int((70 if girl else 45) * face)))
            p.drawEllipse(QPointF(float(xs[i]) + dx * r, float(ys[i]) + dy * r),
                          r * 0.007, r * 0.007)

    lips = QPainterPath()                    # fill between outer and inner lip
    lips.addPolygon(self._ring(xs, ys, lm["lips_out"]))
    lips.closeSubpath()
    hole = QPainterPath()
    hole.addPolygon(self._ring(xs, ys, lm["lips_in"]))
    hole.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(lip))
    p.drawPath(lips.subtracted(hole))

    for key in ("eye_l", "eye_r"):
        idx = lm[key]
        ex, ey = xs[idx], ys[idx]
        mid_y = float(ey.mean())
        ey = mid_y + (ey - mid_y) * max(0.04, vis)
        eye = QPainterPath()
        eye.addPolygon(self._ring(xs, ys, idx) if vis > 0.999 else
                       type(self._ring(xs, ys, idx))(
                           [QPointF(float(a), float(b)) for a, b in zip(ex, ey)]))
        eye.closeSubpath()
        box = eye.boundingRect()
        p.save()
        p.fillPath(eye, QColor("#e9e2dc") if vis > 0.35 else SKIN[girl])
        if vis > 0.35:
            p.setClipPath(eye, Qt.ClipOperation.IntersectClip)
            c = QPointF(box.center().x() + self._gaze[0] * box.width() * 0.16,
                        box.center().y() + self._gaze[1] * box.height() * 0.20)
            rad = box.height() * 0.55
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(EYES)
            p.drawEllipse(c, rad, rad)
            p.setBrush(QColor("#111418"))
            p.drawEllipse(c, rad * 0.45, rad * 0.45)
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#3b2418"), max(1.0, r * (0.018 if girl else 0.011))))
        p.drawPath(eye)

    p.setPen(QPen(HAIR.darker(125), max(2.0, r * (0.022 if girl else 0.034))))
    for key in ("brow_l", "brow_r"):
        p.drawPolyline(self._ring(xs, ys, lm[key]))


def patch_shortcut_button():
    """Make the app's CREATE DESKTOP SHORTCUT button (Windows) open this file."""
    import ui
    original = ui.MainWindow._create_lnk_windows

    def create(lnk, target, args, work_dir, icon_loc):
        original(lnk, target, str(Path(__file__).resolve()), work_dir, icon_loc)

    ui.MainWindow._create_lnk_windows = staticmethod(create)


def install():
    patch_shortcut_button()
    girl_cls = girl_model._girl_class()
    for cls in (HoloAvatar, girl_cls):
        cls._paint_surface = paint_surface
        cls._paint_features = paint_features
        cls._paint_wire = lambda self, *args: None       # no hologram lines


def hey_jarvis(install_startup):
    """'Hey Jarvis' listener that opens this file instead of main.py."""
    import psutil
    import jarvis_launcher as jl

    here = Path(__file__).resolve()
    if install_startup:                                  # listen after every login
        pyw = Path(sys.executable).with_name("pythonw.exe")
        jl._startup_file().write_text(
            f'CreateObject("WScript.Shell").Run """{pyw}"" ""{here}"" --listen", 0, False\r\n',
            encoding="utf-8")
        print("Done. 'Hey Jarvis' will open the skin version after you log in.")
        return
    original = jl.jarvis_running

    def running():
        if original():
            return True
        for proc in psutil.process_iter(["pid", "cmdline"]):
            cmd = proc.info["cmdline"] or []
            if proc.info["pid"] == os.getpid() or "--listen" in cmd:
                continue
            for arg in cmd[1:]:
                if Path(arg).name.lower() == here.name.lower():
                    return True
        return False

    jl.jarvis_running = running
    jl._entry = lambda: here
    jl.Listener().run()


if __name__ == "__main__":
    here = Path(__file__).resolve()
    os.chdir(here.parent)
    if "--listen" in sys.argv or "--install-startup" in sys.argv:
        hey_jarvis("--install-startup" in sys.argv)
        sys.exit()
    # Keep the face + gesture lock in front, if it is switched on
    if not os.environ.get("JARVIS_UNLOCKED") and (here.parent / "jarvis_lock.py").exists():
        import jarvis_lock
        if jarvis_lock.lock_enabled():
            os.environ["JARVIS_UNLOCKED"] = "1"
            jarvis_lock.MAIN = here
            sys.exit(jarvis_lock.run_window("unlock"))
    import main
    install()
    main.main()