"""meshlib.py: read STL (ASCII or binary) and 3MF meshes, split them into solids, measure them, cut them.

Shared by the other scripts in this folder. Everything is numpy; meshes are (n, 3, 3) float arrays of triangles in mm.

    from meshlib import load, shells, volume, bbox, open_edges, section
"""
import re
import struct
import zipfile

import numpy as np

WELD = 1e-4   # mm: vertices closer than this are the same vertex


# ---- reading -------------------------------------------------------------------------------------------------------
def load(path):
    """Triangles of an .stl (ASCII or binary) or a .3mf (every build item, with its transform)."""
    return load_3mf(path) if str(path).lower().endswith(".3mf") else load_stl(path)


def load_stl(path):
    data = open(path, "rb").read()
    # Some binary STLs also start with "solid", so look for facet text before trusting the header.
    if data[:5].lower() == b"solid" and b"facet" in data[:4096]:
        nums = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        if nums:
            return np.array(nums, dtype=float).reshape(-1, 3, 3)
    if len(data) < 84:
        return np.zeros((0, 3, 3))
    n = struct.unpack_from("<I", data, 80)[0]
    rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                        count=n, offset=84)
    return rec["v"].astype(float)


def _matrix(text):
    """A 3MF transform: 12 numbers, row-vector convention (p' = p @ M[:3] + M[3])."""
    return np.array(text.split(), dtype=float).reshape(4, 3)


def load_3mf(path):
    """The mesh exactly as a slicer has it: each build item's object (and its components), transformed."""
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".model"))
        x = z.read(name).decode("utf8", "replace")
    meshes, comps = {}, {}
    for m in re.finditer(r"<object\b([^>]*)>(.*?)</object>", x, re.S):
        oid = re.search(r'\bid="(\d+)"', m.group(1)).group(1)
        body = m.group(2)
        vs = np.array(re.findall(r'<vertex\s+x="([^"]+)"\s+y="([^"]+)"\s+z="([^"]+)"', body), dtype=float)
        ts = [[int(re.search(r'\b%s="(\d+)"' % k, t).group(1)) for k in ("v1", "v2", "v3")]
              for t in re.findall(r"<triangle\b([^>]*)/>", body)]
        if len(vs) and ts:
            meshes[oid] = vs[np.array(ts, dtype=int)]
        comps[oid] = [(re.search(r'objectid="(\d+)"', c).group(1),
                       re.search(r'transform="([^"]+)"', c).group(1) if 'transform="' in c else None)
                      for c in re.findall(r"<component\b([^>]*)/?>", body)]

    def resolve(oid, depth=0):
        if depth > 8:
            raise ValueError("3MF components nest too deep")
        parts = [meshes[oid]] if oid in meshes else []
        for cid, tf in comps.get(oid, []):
            for t in resolve(cid, depth + 1):
                if tf:
                    k = _matrix(tf)
                    t = t @ k[:3] + k[3]
                parts.append(t)
        return parts

    tris = []
    for m in re.finditer(r"<item\b([^>]*)/?>", x):
        oid = re.search(r'objectid="(\d+)"', m.group(1)).group(1)
        tf = re.search(r'transform="([^"]+)"', m.group(1))
        for t in resolve(oid):
            if tf:
                k = _matrix(tf.group(1))
                t = t @ k[:3] + k[3]
            tris.append(t)
    return np.concatenate(tris) if tris else np.zeros((0, 3, 3))


def write_stl(path, tris):
    """Binary STL, for fixtures and for passing meshes between tools."""
    tris = np.asarray(tris, dtype=np.float32).reshape(-1, 3, 3)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    rec = np.zeros(len(tris), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rec["n"], rec["v"] = n, tris
    with open(path, "wb") as f:
        f.write(b"meshlib".ljust(80, b" ") + struct.pack("<I", len(tris)) + rec.tobytes())


# ---- topology ------------------------------------------------------------------------------------------------------
def weld(tris, tol=WELD):
    """Shared vertices and faces (index triples); degenerate faces dropped."""
    P = tris.reshape(-1, 3)
    _, first, inv = np.unique(np.round(P / tol).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    F = inv.reshape(-1, 3)
    ok = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])
    return P[first], F[ok]


def _components(n, pairs):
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


def shells(tris):
    """One triangle array per connected solid (triangles that share vertices belong together)."""
    if len(tris) == 0:
        return []
    V, F = weld(tris)
    root = _components(len(V), [(f[0], f[1]) for f in F] + [(f[0], f[2]) for f in F])
    lab = root[F[:, 0]]
    return [V[F[lab == r]] for r in np.unique(lab)]


def volume(tris):
    """Enclosed volume (mm3), by the divergence theorem. Correct only for closed, consistently wound meshes."""
    if len(tris) == 0:
        return 0.0
    return float(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum() / 6.0)


def bbox(tris):
    P = tris.reshape(-1, 3)
    return P.min(0), P.max(0)


def open_edges(tris):
    """How many edges are not shared by exactly two faces: 0 for a closed (watertight) mesh."""
    V, F = weld(tris)
    E = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    _, counts = np.unique(E, axis=0, return_counts=True)
    return int((counts != 2).sum())


# ---- cutting -------------------------------------------------------------------------------------------------------
def _frame(axis):
    """Rotation taking the cut plane's normal to +z, and the in-plane axes the 2-D result is drawn in."""
    if axis == "z":
        return np.eye(3)
    if axis == "x":                       # seen from +x: y right, z up
        return np.array([[0, 1, 0], [0, 0, 1], [1, 0, 0]], dtype=float)
    if axis == "y":                       # seen from -y: x right, z up
        return np.array([[1, 0, 0], [0, 0, 1], [0, 1, 0]], dtype=float)
    raise ValueError("axis must be x, y or z")


def section(tris, axis="z", at=0.0):
    """Segments (n, 2, 2) where the plane axis = at cuts the mesh, in the plane's own 2-D coordinates."""
    R = _frame(axis)
    p = tris @ R.T
    d = p[:, :, 2] - at
    d = np.where(np.abs(d) < 1e-9, 1e-9, d)          # nudge vertices that lie exactly on the plane
    s = np.sign(d)
    cross = (s[:, 0] != s[:, 1]) | (s[:, 1] != s[:, 2])
    p, d = p[cross], d[cross]
    out = []
    for k in range(len(p)):
        q = []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            if (d[k, i] < 0) != (d[k, j] < 0):
                f = d[k, i] / (d[k, i] - d[k, j])
                q.append(p[k, i, :2] + f * (p[k, j, :2] - p[k, i, :2]))
        if len(q) == 2:
            out.append(q)
    return np.array(out).reshape(-1, 2, 2)


def loops(segs, tol=1e-3):
    """Chain cut segments into closed loops, whatever direction each segment runs. Returns (m, 2) point arrays."""
    if len(segs) == 0:
        return []
    key = lambda p: (int(round(p[0] / tol)), int(round(p[1] / tol)))
    ends = [(key(a), key(b)) for a, b in segs]
    at = {}
    for i, (ka, kb) in enumerate(ends):
        at.setdefault(ka, []).append(i)
        at.setdefault(kb, []).append(i)
    used = np.zeros(len(segs), dtype=bool)
    out = []
    for s0 in range(len(segs)):
        if used[s0]:
            continue
        used[s0] = True
        start, cur = ends[s0]
        ring = [segs[s0][0], segs[s0][1]]
        while cur != start:
            nxt = [j for j in at.get(cur, []) if not used[j]]
            if not nxt:
                break
            j = nxt[0]
            used[j] = True
            ka, kb = ends[j]
            if ka == cur:
                cur, pt = kb, segs[j][1]
            else:
                cur, pt = ka, segs[j][0]
            ring.append(pt)
        if cur == start and len(ring) >= 4:
            out.append(np.array(ring[:-1]))
    return out


def contains(poly, p):
    """Point in polygon (even-odd)."""
    x, y = p
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, np.roll(poly, -1, axis=0)):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-15) + x1:
            inside = not inside
    return inside


def nested_area(rings):
    """Material area of a cut: outlines add, holes in them subtract (by how deeply each loop is nested)."""
    total = 0.0
    for r in rings:
        depth = sum(1 for o in rings if o is not r and abs(loop_area(o)) > abs(loop_area(r)) and contains(o, r[0]))
        total += abs(loop_area(r)) * (1 if depth % 2 == 0 else -1)
    return total


def loop_area(pts):
    """Signed area (shoelace)."""
    x, y = pts[:, 0], pts[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))
