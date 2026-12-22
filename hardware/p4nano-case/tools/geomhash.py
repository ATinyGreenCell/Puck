#!/usr/bin/env python3
"""geomhash.py MESH.stl|.3mf [...]: an order-independent fingerprint of a mesh, plus its volume and size.

    9f3c21a0b4e17d55 vol=4712.0 size=46.00x46.00x9.90 tris=12540 part.stl

Triangles are rounded to 1 um and sorted, so the same geometry written in a different order hashes the same. Use it
to freeze parts that have been printed: record the line, and a later change that moves any surface shows up as a
different hash. A new OpenSCAD version can triangulate the same shape differently, so when a hash changes, compare
the shapes with shapediff.py before concluding the geometry moved.
"""
import hashlib
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshlib import load, volume  # noqa: E402


def fingerprint(path):
    t = np.round(load(path), 3)
    tris = sorted(tuple(map(tuple, sorted(map(tuple, tri)))) for tri in t)   # each triangle's corners sorted
    h = hashlib.sha256(repr(tris).encode()).hexdigest()[:16]
    v = t.reshape(-1, 3)
    size = v.max(0) - v.min(0) if len(v) else np.zeros(3)
    return f"{h} vol={volume(t):.1f} size={size[0]:.2f}x{size[1]:.2f}x{size[2]:.2f} tris={len(t)}"


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    for p in sys.argv[1:]:
        print(fingerprint(p), os.path.basename(p))
