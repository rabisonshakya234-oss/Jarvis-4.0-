"""3D head with skin and hair. Standalone: does not touch the Jarvis code.

pip install pyvista
python skin_hair_preview.py          (boy)
python skin_hair_preview.py girl
Keep face_model.obj in the same folder.
"""
import sys
from pathlib import Path

import numpy as np
import pyvista as pv

HAIR = "#5a3a22"
girl = "girl" in sys.argv
SKIN = "#d2a093" if girl else "#c79286"       # sampled from your two photos

face = pv.read(str(Path(__file__).with_name("face_model.obj"))).triangulate()
lo, hi = np.array(face.bounds[::2]), np.array(face.bounds[1::2])
mid, size = (lo + hi) / 2, hi - lo
w, h, d = size


def blob(cx, cy, cz, rx, ry, rz):
    """Ellipsoid placed relative to the face size (y is up, z is forward)."""
    s = pv.Sphere(radius=1, theta_resolution=80, phi_resolution=80)
    s.points = s.points * [rx * w, ry * h, rz * d] + mid + [cx * w, cy * h, cz * d]
    return s


skull = blob(0, 0.06, -0.95, 0.48, 0.51, 0.70)
neck = blob(0, -0.55, -0.90, 0.27, 0.35, 0.45)

# Hair: a shell around the skull with the face area cut away
shell = blob(0, 0.10, -0.95, 0.53, 0.56, 0.82)
x, y, z = ((shell.points - mid) / size).T
keep = (y > 0.36) | ((z < -0.85) & (y > -0.22)) | ((z < -0.45) & (y > 0.15))
hair = [shell.extract_points(keep, adjacent_cells=False).extract_surface(algorithm="dataset_surface")]
hair.append(blob(0, 0.47, -0.38, 0.47, 0.14, 0.50))             # front hairline
for i, fx in enumerate(np.linspace(-0.34, 0.34, 7)):          # locks on top
    hair.append(blob(fx, 0.52 - 0.1 * fx * fx + 0.015 * (i % 2), -0.22, 0.10, 0.11, 0.30))
if girl:
    hair.append(blob(0, -0.35, -1.30, 0.55, 0.75, 0.38))        # long back
    for side in (-1, 1):
        hair.append(blob(side * 0.50, -0.30, -0.80, 0.11, 0.70, 0.35))

plot = pv.Plotter(off_screen="shot" in sys.argv, window_size=(700, 800))
plot.set_background("#000d14")
for part in (face, skull, neck):
    plot.add_mesh(part, color=SKIN, smooth_shading=True, ambient=0.25)
for part in hair:
    plot.add_mesh(part, color=HAIR, smooth_shading=True, specular=0.3)

# Eyes and lips, using the face mesh's own landmark numbers
pts = face.points
lift = [0, 0, 0.02 * d]
for ring in ([33, 160, 158, 133, 153, 144], [362, 385, 387, 263, 373, 380]):
    c = pts[ring].mean(axis=0)
    plot.add_mesh(pv.Sphere(radius=0.035 * w, center=c + lift), color="#4a6a80")
lips = [61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291,
        375, 321, 405, 314, 17, 84, 181, 91, 146, 61]
plot.add_mesh(pv.lines_from_points(pts[lips] + lift).tube(radius=0.014 * w),
              color="#b5625f")

plot.camera_position = "xy"
plot.camera.zoom(1.1)
plot.show(screenshot="shot.png" if "shot" in sys.argv else None)
