#!/usr/bin/env python3
"""overhangs.py FILE.stl|FILE.3mf [...]: will it print without supports, the way it sits in the file?

Every surface that faces down into air more steeply than --angle from vertical (default 55) is an overhang. A short
one is fine: a slicer lays a few millimetres of perimeter out over air and it holds. A long one sags, and a long one
with holes in it comes out as spaghetti. So each connected overhang is measured by its REACH - how far its farthest
point lies from anything holding it up. Held up means the bed, or an edge where the surface meets material below it:
a wall going down, or a face with material under it. Seen from the air under the overhang that edge is concave;
an edge where a wall goes UP from the overhang (a hole, the tip of a tab) holds nothing.

  reach <= --warn (2 mm)   prints
  reach <= --fail (6 mm)   prints, sags a little: WARN, with where (short bridges land here, and print)
  reach >  --fail          FAIL: needs supports, or a shape that has something under it

Why it exists: fit checks say nothing about printability. Two parts that passed every fit check came off a bed as
spaghetti - a 92 mm disc floor held only round its rim, and spring arms ramping 3 mm over 28 mm off a ring with
nothing under them. Run this on every part, as it lies on the bed, before slicing.

One line per piece, ok / WARN / FAIL, then each overhang past --warn (a plate's pieces are told apart by where they
sit); exit status 1 if any piece FAILs. A .3mf is read with its build transforms, so a slicer project checks exactly
what was sliced.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshlib import load, weld  # noqa: E402

BED_TOL = 0.02     # mm: a face this close to the lowest point is on the bed


def union_find(n, pairs):
    parent = np.arange(n)

    def find(a):
        root = a
        while parent[root] != root:
            root = parent[root]
        while parent[a] != root:
            parent[a], a = root, parent[a]
        return root

    for a, b in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    return np.array([find(i) for i in range(n)])


def seg_dist(P, A, B, chunk=4000):
    """Distance from each point to the nearest of the segments A-B."""
    AB = B - A
    L2 = np.maximum((AB * AB).sum(1), 1e-12)
    out = np.empty(len(P))
    for s in range(0, len(P), chunk):
        p = P[s:s + chunk, None, :]
        t = np.clip(((p - A) * AB).sum(-1) / L2, 0, 1)
        d = ((p - (A + t[..., None] * AB)) ** 2).sum(-1)
        out[s:s + chunk] = np.sqrt(d.min(1))
    return out


def sample(tris, h, budget=300000):
    """Points over the triangles, about h apart (coarser if there would be more than budget of them)."""
    longest = np.max(np.linalg.norm(tris - np.roll(tris, 1, axis=1), axis=2), axis=1)
    while True:
        n = np.clip(np.ceil(longest / h), 1, 400).astype(int)
        if ((n + 1) * (n + 2) // 2).sum() <= budget:
            break
        h *= 1.3
    pts = []
    for tri, k in zip(tris, n):
        i, j = np.meshgrid(np.arange(k + 1), np.arange(k + 1))
        keep = i + j <= k
        a, b = i[keep] / k, j[keep] / k
        pts.append(a[:, None] * tri[0] + b[:, None] * tri[1] + (1 - a - b)[:, None] * tri[2])
    return np.concatenate(pts)


def analyse(T, angle, h=0.5):
    V, F = weld(T)
    zbed = V[:, 2].min()
    tri = V[F]
    nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area2 = np.linalg.norm(nrm, axis=1)
    keep = area2 > 1e-12
    F, tri, nrm, area2 = F[keep], tri[keep], nrm[keep], area2[keep]
    nrm = nrm / area2[:, None]
    m = len(F)

    piece = union_find(len(V), [(a, b) for f in F for a, b in ((f[0], f[1]), (f[0], f[2]))])[F[:, 0]]
    on_bed = tri[:, :, 2].max(1) <= zbed + BED_TOL
    over = (nrm[:, 2] < -math.sin(math.radians(angle))) & ~on_bed

    # Edges: each face's three, with the vertex opposite; faces sharing an edge are neighbours.
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    opp = np.concatenate([F[:, 2], F[:, 0], F[:, 1]])
    fid = np.tile(np.arange(m), 3)
    Es = np.sort(E, axis=1)
    key = Es[:, 0] * len(V) + Es[:, 1]
    order = np.argsort(key, kind="stable")
    key, Es, opp, fid = key[order], Es[order], opp[order], fid[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    groups = np.split(np.arange(len(key)), starts[1:])

    links, anchors = [], {}
    for g in groups:
        faces = fid[g]
        ov = over[faces]
        if not ov.any():
            continue
        a, b = Es[g[0]]
        for i in np.flatnonzero(ov):
            f = faces[i]
            held = False
            for j in range(len(g)):
                if j == i:
                    continue
                if ov[j]:
                    links.append((f, faces[j]))
                elif np.dot(V[opp[g[j]]] - V[a], nrm[f]) > 1e-5:     # concave, seen from the air: held
                    held = True
            if V[a, 2] <= zbed + BED_TOL and V[b, 2] <= zbed + BED_TOL:
                held = True
            if held:
                anchors.setdefault(f, []).append((a, b))

    idx = np.flatnonzero(over)
    if not len(idx):
        return V, F, piece, []
    pos = {f: k for k, f in enumerate(idx)}
    patch = union_find(len(idx), [(pos[a], pos[b]) for a, b in links])
    out = []
    for p in np.unique(patch):
        faces = idx[patch == p]
        segs = [s for f in faces for s in anchors.get(f, [])]
        pts = sample(tri[faces], h)
        if segs:
            A = V[[s[0] for s in segs]]
            B = V[[s[1] for s in segs]]
            d = seg_dist(pts, A, B)
            k = int(np.argmax(d))
            reach, where = float(d[k]), pts[k]
        else:
            reach, where = math.inf, pts[np.argmin(pts[:, 2])]
        out.append({
            "piece": int(piece[faces[0]]),
            "z": [round(float(tri[faces][:, :, 2].min() - zbed), 2), round(float(tri[faces][:, :, 2].max() - zbed), 2)],
            "area_mm2": round(float((area2[faces] / 2 * -nrm[faces, 2]).sum()), 1),
            "reach_mm": round(reach, 2) if math.isfinite(reach) else "floating",
            "at": [round(float(c), 1) for c in where],
            "reach": reach,
        })
    return V, F, piece, out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--angle", type=float, default=55.0, help="steepest overhang that needs nothing, deg from vertical")
    ap.add_argument("--warn", type=float, default=2.0, help="reach (mm) past which an overhang is reported")
    ap.add_argument("--fail", type=float, default=6.0, help="reach (mm) past which the part fails")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    bad = False
    report = {}
    for path in a.files:
        T = load(path)
        P, F, piece, patches = analyse(T, a.angle)
        pieces = []
        for pid in np.unique(piece):
            pts = P[np.unique(F[piece == pid])]
            lo, hi = pts.min(0), pts.max(0)
            mine = sorted((q for q in patches if q["piece"] == pid), key=lambda q: -q["reach"])
            worst = mine[0]["reach"] if mine else 0.0
            verdict = "FAIL" if worst > a.fail else "WARN" if worst > a.warn else "ok"
            bad |= verdict == "FAIL"
            pieces.append({"centre": [round(float(c), 1) for c in (lo + hi)[:2] / 2],
                           "size": [round(float(c), 1) for c in hi - lo], "verdict": verdict,
                           "overhangs": [{k: v for k, v in q.items() if k not in ("piece", "reach")}
                                         for q in mine if q["reach"] > a.warn]})
        report[path] = pieces
        if a.json:
            continue
        for q in pieces:
            name = path if len(pieces) == 1 else f"{path} @ ({q['centre'][0]}, {q['centre'][1]})"
            print(f"{q['verdict']:4}  {name}, {q['size'][0]} x {q['size'][1]} x {q['size'][2]}")
            # Patterned features repeat: say "3 x" once rather than three identical lines.
            seen = {}
            for o in q["overhangs"]:
                seen.setdefault((tuple(o["z"]), o["area_mm2"], o["reach_mm"]), []).append(o["at"])
            for (z, area, r), ats in seen.items():
                zs = f"z {z[0]}" if z[0] == z[1] else f"z {z[0]}-{z[1]}"
                n = f"{len(ats)} x " if len(ats) > 1 else ""
                reach = f"reaching {r} mm from any support" if r != "floating" else "starting in mid-air"
                print(f"        {zs}: {n}{area} mm2 facing down, {reach} (worst at {', '.join(map(str, ats[0]))})")
    if a.json:
        print(json.dumps(report))
    elif bad:
        print(f"FAIL means a surface faces down into air past {a.angle:g} deg and reaches more than {a.fail:g} mm "
              "from anything under it: give it something to stand on, turn it over, or split it")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
