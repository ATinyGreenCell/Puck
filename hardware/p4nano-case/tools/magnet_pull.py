#!/usr/bin/env python3
"""magnet_pull.py: how hard two permanent magnets pull, face to face, at a list of gaps.

    magnet_pull.py block 11.49 5.79 2.76                    two identical blocks (L W T, magnetised through T), N42
    magnet_pull.py disc 10 3 --grade N52 --gaps 0 0.5 1 2   two 10x3 discs
    magnet_pull.py ring 12 6 3 --with disc 12 3             a ring magnet (OD ID T) against a disc
    magnet_pull.py block 20 10 3 --steel                    one magnet on a thick steel plate (an upper bound)
    magnet_pull.py block 11.49 5.79 2.76 --pairs 3 --offset 0.25 0

Prints a table: gap, pull per pair (N), for all pairs, and as a share of the pull at contact.

The model is the Coulomb surface-charge one: each pole face carries Br/mu0, and the force is the sum, over the four
face pairs, of one face's charge times the field of the other's (the solid angle it subtends, integrated). It is
exact for ideal magnets (mu_r = 1, uniform magnetisation) and is what magnet vendors' calculators use. Real pulls
come out 10-30 % lower: nickel plating, chipped corners, faces that are not flat, misalignment. Use it for the
SHAPE of the pull against gap - which is what a design decision needs (how much plastic you can afford between two
magnets) - and measure the real number with a hanging weight before trusting a margin.

Gap rules of thumb it reproduces: the pull falls off over a distance comparable to the magnet's THICKNESS and its
smaller face dimension, not its length. For an 11.5 x 5.8 x 2.8 block pair: 90 % of contact at 0.08 mm, 58 % at
0.6 mm, 29 % at 2 mm. A printed floor between magnets costs pull fast; through-pockets that let them meet face to
face cost nothing.

--steel is the image method: a magnet on an infinitely thick, infinitely permeable plate pulls like a pair at twice
the gap. Real steel (thin, saturating) gives less; under ~1 mm of mild steel, a lot less.
"""
import argparse
import math
import sys

import numpy as np

MU0 = 4e-7 * math.pi
GRADES = {"N35": 1.19, "N38": 1.23, "N40": 1.27, "N42": 1.30, "N45": 1.34, "N48": 1.38, "N50": 1.42, "N52": 1.45}


class Face:
    """A pole face: convex polygons (outer, and optional holes) in mm, centred on the axis."""

    def __init__(self, kind, dims):
        self.kind, self.dims = kind, dims
        if kind == "block":
            L, W = dims
            self.outer = np.array([[-L / 2, -W / 2], [L / 2, -W / 2], [L / 2, W / 2], [-L / 2, W / 2]])
            self.holes = []
            self.area = L * W
        elif kind == "disc":
            self.outer, self.holes = _ngon(dims[0] / 2), []
            self.area = math.pi * dims[0] ** 2 / 4
        elif kind == "ring":
            self.outer, self.holes = _ngon(dims[0] / 2), [_ngon(dims[1] / 2)]
            self.area = math.pi * (dims[0] ** 2 - dims[1] ** 2) / 4
        else:
            raise ValueError(kind)

    def points(self, n=260):
        """Quadrature points and weights covering the face (mm, mm2)."""
        if self.kind == "block":
            L, W = self.dims
            nx = n
            ny = max(8, int(round(n * W / L))) if L >= W else n
            nx = max(8, int(round(n * L / W))) if W > L else nx
            xs = (np.arange(nx) + 0.5) / nx * L - L / 2
            ys = (np.arange(ny) + 0.5) / ny * W - W / 2
            X, Y = np.meshgrid(xs, ys)
            return np.c_[X.ravel(), Y.ravel()], np.full(X.size, L * W / X.size)
        r1 = self.dims[0] / 2
        r0 = self.dims[1] / 2 if self.kind == "ring" else 0.0
        n = min(n, 160)                      # a 64-gon at 160 points matches a 192-gon at 260 to 0.01 %
        nr, nt = max(12, n // 2), n
        r = r0 + (np.arange(nr) + 0.5) / nr * (r1 - r0)
        t = (np.arange(nt) + 0.5) / nt * 2 * math.pi
        R, Tt = np.meshgrid(r, t)
        w = R * ((r1 - r0) / nr) * (2 * math.pi / nt)
        return np.c_[(R * np.cos(Tt)).ravel(), (R * np.sin(Tt)).ravel()], w.ravel()


def _ngon(r, n=64):
    """A regular polygon with the same AREA as the circle of radius r."""
    re = r * math.sqrt(2 * math.pi / (n * math.sin(2 * math.pi / n)))
    t = np.arange(n) * 2 * math.pi / n
    return np.c_[re * np.cos(t), re * np.sin(t)]


def _solid_angle(poly, P, h):
    """Solid angle (sr) a convex polygon in z = 0 subtends at points P (k, 2) at height h > 0 above it."""
    v = np.c_[poly, np.zeros(len(poly))]
    tris = np.stack([np.repeat(v[:1], len(v) - 2, 0), v[1:-1], v[2:]], axis=1)       # fan from vertex 0
    om = np.zeros(len(P))
    for s in range(0, len(P), 4000):
        p = np.c_[P[s:s + 4000], np.full(min(4000, len(P) - s), h)][:, None, None, :]
        r = tris[None] - p                                                           # (k, m, 3, 3)
        r1, r2, r3 = r[..., 0, :], r[..., 1, :], r[..., 2, :]
        n1, n2, n3 = (np.linalg.norm(x, axis=-1) for x in (r1, r2, r3))
        num = np.einsum("...i,...i", r1, np.cross(r2, r3))
        den = n1 * n2 * n3 + (r1 * r2).sum(-1) * n3 + (r1 * r3).sum(-1) * n2 + (r2 * r3).sum(-1) * n1
        om[s:s + 4000] = np.abs(2 * np.arctan2(num, den)).sum(1)
    return om


def _I(fa, fb, d, offset, n):
    """Integral over face a of the solid angle face b subtends, faces parallel and d apart (mm -> m2 sr)."""
    P, w = fa.points(n)
    P = P + np.asarray(offset)
    h = max(d, 1e-6)
    om = _solid_angle(fb.outer, P, h) - sum(_solid_angle(hole, P, h) for hole in fb.holes)
    return float((om * w).sum()) * 1e-6


def pull(a, ta, b, tb, gap, br_a, br_b, offset=(0.0, 0.0), n=260):
    """Attraction (N) between magnet a above magnet b, coaxial (plus offset), both magnetised the same way along z."""
    k = br_a * br_b / (4 * math.pi * MU0)
    g = gap
    return k * (_I(a, b, g, offset, n) - _I(a, b, g + ta, offset, n) - _I(a, b, g + tb, offset, n)
                + _I(a, b, g + ta + tb, offset, n))


def parse_shape(tokens):
    kind = tokens[0]
    need = {"block": 3, "disc": 2, "ring": 3}.get(kind)
    if need is None or len(tokens) != need + 1:
        raise SystemExit(f"shape: block L W T | disc D T | ring OD ID T (got {' '.join(tokens)})")
    v = [float(x) for x in tokens[1:]]
    return Face(kind, v[:-1]), v[-1]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("shape", nargs="+", help="block L W T | disc D T | ring OD ID T (mm; T is the magnetised axis)")
    ap.add_argument("--with", dest="other", nargs="+", help="the partner magnet, if not the same")
    ap.add_argument("--steel", action="store_true", help="against a thick steel plate instead of a magnet")
    ap.add_argument("--grade", default="N42", help="N35..N52 (default N42)")
    ap.add_argument("--br", type=float, help="remanence in tesla, instead of --grade")
    ap.add_argument("--gaps", type=float, nargs="+", default=[0, 0.1, 0.25, 0.5, 1, 1.5, 2, 3, 5])
    ap.add_argument("--offset", type=float, nargs=2, default=[0.0, 0.0], metavar=("DX", "DY"),
                    help="sideways misalignment of the pair (mm)")
    ap.add_argument("--pairs", type=int, default=1, help="how many such pairs share the load")
    ap.add_argument("--n", type=int, default=260, help="quadrature points across a face (accuracy vs time)")
    a = ap.parse_args()
    br = a.br if a.br else GRADES.get(a.grade.upper())
    if br is None:
        sys.exit(f"unknown grade {a.grade}: one of {', '.join(GRADES)} or give --br")
    fa, ta = parse_shape(a.shape)
    if a.steel:
        fb, tb = fa, ta
        force = lambda g: pull(fa, ta, fb, tb, 2 * g, br, br, a.offset, a.n)
        what = "on thick steel (image method: an upper bound)"
    else:
        fb, tb = parse_shape(a.other) if a.other else (fa, ta)
        force = lambda g: pull(fa, ta, fb, tb, g, br, br, a.offset, a.n)
        what = "against " + (" ".join(a.other) if a.other else "an identical magnet")
    f0 = force(0.0)
    print(f"{' '.join(a.shape)} {what}, Br {br:.2f} T ({a.grade if not a.br else 'given'})"
          + (f", offset {a.offset[0]:g},{a.offset[1]:g} mm" if any(a.offset) else ""))
    print(f"{'gap mm':>8} {'N per pair':>11} {('x' + str(a.pairs)) if a.pairs > 1 else '':>8} {'of contact':>11}")
    for g in a.gaps:
        f = f0 if g == 0 else force(g)
        tot = f"{f * a.pairs:8.1f}" if a.pairs > 1 else ""
        print(f"{g:8.2f} {f:11.2f} {tot:>8} {100 * f / f0:10.0f}%")
    print("ideal magnets; real pulls run 10-30 % lower - hang a weight before trusting a margin")


if __name__ == "__main__":
    main()
