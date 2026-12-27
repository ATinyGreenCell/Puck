#!/usr/bin/env python3
"""section.py MESH.stl|.3mf [--axis z] [--at 12.5] [--sector A0 A1] [--png out.png]: cut a mesh and report the cut.

Measure the part as it will print, not the model you believe you drew. Prints one line of JSON:

    {"axis": "z", "at": 12.5, "loops": 3, "area_mm2": 812.4, "extent": [[-23.0, 23.0], [-23.0, 23.0]],
     "radii": [9.0, 12.85, 14.5]}

  --at        where to cut, in model coordinates (default: the middle of the part along --axis)
  --sector    only for --axis z: report the radii where the cut crosses, between angles A0..A1 degrees (0 = +x,
              counter-clockwise). Pick a sector clear of slots and pockets and you get the part's real radii at
              that height - a nose's outer cone, a bore, a groove's walls - read off the mesh.
  --png       draw the section (filled, with a 1 mm / 10 mm grid) to look at by eye: slots that closed up, ribs
              that miss their wall, a pocket floor thinner than drawn. Needs Pillow.

`loops` counts closed outlines in the cut (a ring is 2: outside and bore). If a feature that should be open reads
as one fewer loop, it closed up; one more, and something separated.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshlib import bbox, contains, load, loop_area, loops, nested_area, section  # noqa: E402


def radii_in_sector(segs, a0, a1, tol=0.02):
    if len(segs) == 0:
        return []
    p = segs.reshape(-1, 2)
    r = np.hypot(p[:, 0], p[:, 1])
    a = np.degrees(np.arctan2(p[:, 1], p[:, 0])) % 360
    lo, hi = a0 % 360, a1 % 360
    m = (a >= lo) & (a <= hi) if lo <= hi else (a >= lo) | (a <= hi)
    out = []
    for v in sorted(r[m]):
        if not out or v - out[-1] > tol:
            out.append(round(float(v), 3))
    return out


def draw(segs, path, title):
    from PIL import Image, ImageDraw
    rings = loops(segs)
    if not rings:
        return False
    pts = np.concatenate(rings)
    lo, hi = pts.min(0) - 2, pts.max(0) + 2
    span = max(hi - lo)
    scale = 1000 / span
    W, H = int((hi[0] - lo[0]) * scale) + 1, int((hi[1] - lo[1]) * scale) + 40
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    for x in range(int(math.floor(lo[0])), int(math.ceil(hi[0])) + 1):   # 1 mm grid, 10 mm darker
        px = (x - lo[0]) * scale
        d.line([(px, 0), (px, H - 40)], fill=(225, 225, 225) if x % 10 else (180, 180, 180))
    for y in range(int(math.floor(lo[1])), int(math.ceil(hi[1])) + 1):
        py = H - 40 - (y - lo[1]) * scale
        d.line([(0, py), (W, py)], fill=(225, 225, 225) if y % 10 else (180, 180, 180))
    # Outermost loops first, so holes drawn after them punch through (even-odd by area order).
    for ring in sorted(rings, key=lambda r: -abs(loop_area(r))):
        xy = [((x - lo[0]) * scale, H - 40 - (y - lo[1]) * scale) for x, y in ring]
        inside = sum(1 for other in rings if other is not ring and abs(loop_area(other)) > abs(loop_area(ring))
                     and contains(other, ring[0]))
        d.polygon(xy, fill=(60, 90, 110) if inside % 2 == 0 else "white", outline=(20, 20, 20))
    d.text((6, H - 34), title + f"   (grid 1 mm, bold every 10 mm; {span:.1f} mm across)", fill="black")
    img.save(path)
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mesh")
    ap.add_argument("--axis", default="z", choices=["x", "y", "z"])
    ap.add_argument("--at", type=float)
    ap.add_argument("--sector", type=float, nargs=2, metavar=("A0", "A1"))
    ap.add_argument("--png")
    a = ap.parse_args()
    T = load(a.mesh)
    lo, hi = bbox(T)
    k = "xyz".index(a.axis)
    at = a.at if a.at is not None else float((lo[k] + hi[k]) / 2)
    segs = section(T, a.axis, at)
    rings = loops(segs)
    out = {"axis": a.axis, "at": round(at, 4), "loops": len(rings),
           "area_mm2": round(nested_area(rings), 2)}
    if rings:
        pts = np.concatenate(rings)
        out["extent"] = [[round(float(pts[:, 0].min()), 3), round(float(pts[:, 0].max()), 3)],
                         [round(float(pts[:, 1].min()), 3), round(float(pts[:, 1].max()), 3)]]
    if a.sector:
        if a.axis != "z":
            sys.exit("--sector needs --axis z")
        out["radii"] = radii_in_sector(segs, *a.sector)
    if a.png:
        out["png"] = a.png if draw(segs, a.png, f"{os.path.basename(a.mesh)}: {a.axis} = {at:g}") else None
    print(json.dumps(out))
    sys.exit(0 if len(segs) else 1)
