#!/usr/bin/env python3
"""holes.py MESH [--need X Y D]... [--layer 0.2] [--at Z ...]: the clear diameter of a part's holes, off the mesh.

A round hole is drawn as a polygon, and OpenSCAD puts the polygon's corners ON the circle you asked for, so its
flats sit inside it: a 25.1 mm bore on $fn = 30 is only 24.96 across its flats - and a tube has to pass the flats.
section.py reports radii at the corners; this reports what passes. It cuts the mesh at every layer's mid-height
(where a slicer samples it) and, for each hole in each cut, measures the CLEAR diameter - twice the least distance
from the hole's centre to its wall - and the corner-to-corner diameter.

  --need X Y D   the hole centred nearest (X, Y), within 1 mm, must be at least D across at every layer it spans.
                 FAIL if it is narrower anywhere, and FAIL if no such hole is found at all: a gate that cannot find
                 its hole must not pass. Repeatable.
  --layer H      layer height for the cuts (default 0.2: cuts at 0.1, 0.3, ... above the mesh's lowest point)
  --at Z ...     cut only at these heights instead
  --tol T        slack for float rounding in the STL (default 0.001 mm)

Prints one line per hole (holes are grouped by centre), then one PASS/FAIL line per --need.
Exit status 1 if any --need fails.
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshlib import bbox, contains, load, loop_area, loops, section  # noqa: E402


def centroid(p):
    x, y = p[:, 0], p[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    cr = x * y1 - x1 * y
    a = cr.sum() / 2
    return np.array([((x + x1) * cr).sum() / (6 * a), ((y + y1) * cr).sum() / (6 * a)])


def clear_radius(p, c):
    """Least distance from c to the polygon's edges (not just its corners)."""
    a, b = p, np.roll(p, -1, axis=0)
    ab = b - a
    t = np.clip(((c - a) * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-18), 0, 1)
    q = a + ab * t[:, None]
    return float(np.hypot(*(q - c).T).min())


def holes_in_cut(segs):
    rings = loops(segs)
    out = []
    for i, ring in enumerate(rings):
        depth = sum(1 for j, o in enumerate(rings)
                    if j != i and abs(loop_area(o)) > abs(loop_area(ring)) and contains(o, ring[0]))
        if depth % 2 == 1:   # inside an odd number of outlines: a hole
            c = centroid(ring)
            out.append((c, 2 * clear_radius(ring, c), 2 * float(np.hypot(*(ring - c).T).max())))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mesh")
    ap.add_argument("--need", nargs=3, type=float, action="append", default=[], metavar=("X", "Y", "D"))
    ap.add_argument("--layer", type=float, default=0.2)
    ap.add_argument("--at", type=float, nargs="+")
    ap.add_argument("--tol", type=float, default=0.001)
    a = ap.parse_args()
    T = load(a.mesh)
    if len(T) == 0:
        sys.exit(f"{a.mesh}: no triangles")
    lo, hi = bbox(T)
    zs = a.at or list(np.arange(lo[2] + a.layer / 2, hi[2], a.layer))
    groups = []   # [centre, [(z, clear, corners), ...]]
    for z in zs:
        for c, clear, corners in holes_in_cut(section(T, "z", z)):
            g = next((g for g in groups if np.hypot(*(g[0] - c)) < 0.5), None)
            if g is None:
                groups.append([c, []])
                g = groups[-1]
            g[1].append((float(z), clear, corners))
    for c, rows in groups:
        z, clear, corners = min(rows, key=lambda r: r[1])
        print(f"hole at ({c[0]:.2f}, {c[1]:.2f}): z {rows[0][0]:.2f}-{rows[-1][0]:.2f} ({len(rows)} cuts), "
              f"tightest {clear:.3f} across at z {z:.2f} (corners {corners:.3f})")
    ok = True
    for x, y, d in a.need:
        g = min(groups, key=lambda g: np.hypot(g[0][0] - x, g[0][1] - y), default=None)
        if g is None or np.hypot(g[0][0] - x, g[0][1] - y) > 1.0:
            print(f"FAIL  need a hole at ({x:g}, {y:g}) >= {d:g}: no hole there - the gate cannot see it")
            ok = False
            continue
        z, clear, _ = min(g[1], key=lambda r: r[1])
        good = clear >= d - a.tol
        ok &= good
        print(f"{'PASS' if good else 'FAIL'}  need the hole at ({x:g}, {y:g}) >= {d:g}: tightest {clear:.3f} at z {z:.2f}"
              + ("" if good else f", {d - clear:.3f} short"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
