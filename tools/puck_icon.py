"""Puck's icon for the watch, drawn in dots like the cloud the app shows (watch Cloud.kt, its first frame).

    python3 tools/puck_icon.py            # writes watch/app/src/main/res/drawable/ic_puck.xml
    python3 tools/puck_icon.py --preview DIR   # and PNGs of it at the sizes the watch shows it, to look at

One drawing for everything the watch shows of Puck outside its own screen: the launcher, the screen it opens
on, the timer notification, the ongoing-activity mark on the watch face, the complication. Most of those tint it
one colour and keep only how opaque each dot is, so the shape is all in the dots: the head's far edges fainter
than its near ones, the eyes the brightest. Few dots and big ones, the cloud's own being far too fine at 24 dp.
"""

import math
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "watch/app/src/main/res/drawable/ic_puck.xml"
VIEW = 48.0
TEAL, WHITE = "#5EF2D6", "#FFFFFF"
PITCH = 0.2   # Cloud: the phage leans back this far; at its first frame it looks straight out


def project(x, y, z):
    """Cloud.show(), yaw 0: tipped back by PITCH, nearer is bigger. Returns screen x, y (y up) and depth."""
    cp, sp = math.cos(PITCH), math.sin(PITCH)
    y1 = y * cp - z * sp
    z2 = z * cp + y * sp
    near = 1 / (1 - 0.35 * max(-1.5, min(1.5, z2)))
    return x * near, y1 * near, z2


def corners():
    out = [(0.0, 1.0, 0.0)]
    for k in range(5):
        th = k * 2 * math.pi / 5 + math.pi / 2
        out.append((0.894 * math.cos(th), 0.447, 0.894 * math.sin(th)))
    for k in range(5):
        th = (k + 0.5) * 2 * math.pi / 5 + math.pi / 2
        out.append((0.894 * math.cos(th), -0.447, 0.894 * math.sin(th)))
    out.append((0.0, -1.0, 0.0))
    return out


def head(c):   # Cloud.phage(): the head's corners, squashed and raised
    return c[0] * 0.31, 0.27 + c[1] * 0.37, c[2] * 0.31


def dots():
    """(x, y, radius, opacity, colour) in the cloud's own units, before fitting into the icon."""
    out = []
    cs = corners()
    edges = [(i, j) for i in range(12) for j in range(i + 1, 12)
             if sum((cs[i][k] - cs[j][k]) ** 2 for k in range(3)) < 1.3]
    for i, j in edges:   # the head: dots along each edge, the far ones fainter
        a, b = head(cs[i]), head(cs[j])
        pa, pb = project(*a), project(*b)
        length = math.dist(pa[:2], pb[:2])
        n = max(2, round(length / 0.085))
        for k in range(n + 1):
            t = k / n
            p = project(*(a[m] + (b[m] - a[m]) * t for m in range(3)))
            front = p[2] > -0.02
            out.append((p[0], p[1], 0.026 if front else 0.02, 1.0 if front else 0.42, TEAL))
    for side in (-1, 1):  # the eyes, on the front face
        p = project(side * 0.1, 0.26, 0.21)
        out.append((p[0], p[1], 0.05, 1.0, WHITE))
    for y, r, n in ((-0.125, 0.105, 10), (-0.42, 0.125, 12)):   # the collar and the base plate
        for k in range(n):
            th = k / n * 2 * math.pi
            p = project(r * math.cos(th), y, r * math.sin(th))
            out.append((p[0], p[1], 0.022, 1.0 if p[2] > 0 else 0.45, TEAL))
    for k in range(5):   # the tail, in rings
        y = -0.17 - k * 0.055
        for side in (-1, 1):
            p = project(side * 0.05, y, 0.0)
            out.append((p[0], p[1], 0.022, 0.85, TEAL))
    for leg in range(6):  # six legs, bent at the knee
        th = (leg + 0.5) / 6 * 2 * math.pi
        joints = [(0.11, -0.42), (0.36, -0.22), (0.49, -0.59)]
        pts = [(r * math.cos(th), y, r * math.sin(th)) for r, y in joints]
        for a, b in zip(pts, pts[1:]):
            pa, pb = project(*a), project(*b)
            n = max(2, round(math.dist(pa[:2], pb[:2]) / 0.085))
            for k in range(1, n + 1):
                t = k / n
                p = project(*(a[m] + (b[m] - a[m]) * t for m in range(3)))
                out.append((p[0], p[1], 0.022, 1.0 if p[2] > -0.1 else 0.45, TEAL))
    return out


def fitted():
    ds = dots()
    xs = [d[0] for d in ds]; ys = [d[1] for d in ds]
    margin = 3.5
    scale = (VIEW - 2 * margin) / max(max(xs) - min(xs), max(ys) - min(ys))
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    return [(VIEW / 2 + (x - cx) * scale, VIEW / 2 - (y - cy) * scale, max(0.9, r * scale), o, c) for x, y, r, o, c in ds]


def vector(ds):
    groups = {}
    for x, y, r, o, c in ds:
        groups.setdefault((c, round(o, 2)), []).append(
            f"M{x - r:.2f},{y:.2f}a{r:.2f},{r:.2f} 0,1 1,{2 * r:.2f},0a{r:.2f},{r:.2f} 0,1 1,{-2 * r:.2f},0z")
    paths = "\n".join(
        f'    <path android:fillColor="{c}" android:fillAlpha="{o}" android:pathData="{"".join(p)}" />'
        for (c, o), p in sorted(groups.items(), key=lambda g: (g[0][0] == WHITE, g[0][1])))
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!-- Puck in dots, as the app draws it: made by tools/puck_icon.py, change it there. -->
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="48dp" android:height="48dp" android:viewportWidth="{VIEW:g}" android:viewportHeight="{VIEW:g}">
{paths}
</vector>
"""


def preview(ds, folder):
    from PIL import Image, ImageDraw
    for size, tint in ((144, None), (48, None), (48, (255, 255, 255)), (24, (255, 255, 255))):
        k = 4   # drawn big, then shrunk: smooth edges
        img = Image.new("RGB", (size * k, size * k), (0, 0, 0))
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        s = size * k / VIEW
        for x, y, r, o, c in ds:
            rgb = tint or tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
            d.ellipse([(x - r) * s, (y - r) * s, (x + r) * s, (y + r) * s], fill=rgb + (int(255 * o),))
        img.paste(layer, (0, 0), layer)
        img.resize((size, size), Image.LANCZOS).save(Path(folder) / f"ic_puck-{size}{'-tinted' if tint else ''}.png")


if __name__ == "__main__":
    ds = fitted()
    OUT.write_text(vector(ds))
    print(f"{OUT}: {len(ds)} dots")
    if "--preview" in sys.argv:
        preview(ds, sys.argv[sys.argv.index("--preview") + 1])
