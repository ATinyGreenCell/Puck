#!/usr/bin/env python3
"""shapediff.py A.stl B.stl: how different two meshes are as SHAPES - the volume of A-B and of B-A, in mm3.

    A-B 0.000 mm3, B-A 0.000 mm3   (same shape)

Two renders of one part agree when both are ~0, whatever their triangulation, triangle order or OpenSCAD version.
Use it to guard parts that have been printed: keep their STLs in a frozen/ folder and require 0/0 after every
change, unless the change was meant - then say so, and re-freeze. Exit status 1 when either volume is over --tol.
"""
import argparse
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshlib import load, volume  # noqa: E402
from openscad_cli import is_empty, problems, run_scad  # noqa: E402


def diff(a, b):
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for p, q in ((a, b), (b, a)):
            scad = os.path.join(tmp, "d.scad")
            open(scad, "w").write('difference() { import("%s"); import("%s"); }\n'
                                  % (os.path.abspath(p), os.path.abspath(q)))
            stl = os.path.join(tmp, "d.stl")
            if os.path.exists(stl):
                os.remove(stl)
            rc, log = run_scad(scad, stl, extra=["--export-format", "binstl"])
            if is_empty(log):
                out.append(0.0)
            elif rc != 0 or [l for l in problems(log) if "empty" not in l.lower()]:
                raise RuntimeError(log[-400:])
            else:
                out.append(abs(volume(load(stl))))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--tol", type=float, default=0.01, help="mm3 either way that still counts as the same shape")
    x = ap.parse_args()
    ab, ba = diff(x.a, x.b)
    print(f"A-B {ab:.3f} mm3, B-A {ba:.3f} mm3")
    sys.exit(0 if ab <= x.tol and ba <= x.tol else 1)
