"""Puck as a swarm: every expression as the same 256 glowing points, for the "swarm" screen style.

    uv run --with numpy --with scipy python tools/swarm_shapes.py      # from the repository's top

Writes firmware/main/boards/puck/swarm_shapes.h (the firmware, a fork of xiaozhi-esp32, is not included in
this repository: the folder has to exist). The geometry is the phage of render_phage.py
(viewBox 0..200 x -30..250), drawn as dots on black instead of filled shapes: on an AMOLED only lit
pixels draw current, and a few hundred dots light a few percent of the screen.

Slots: in every phage expression the body keeps the same points in the same places, so changing
expression moves only the eyes, the mouth and the extras (ears, thought bubbles, zzz, a tear...).
That is what keeps an expression change to a small patch of the screen. The two icon shapes
(searching: a magnifier; updating: a spinner) use all the points, reassigned to travel the least
from the phage (an optimal assignment), so the swarm visibly pours from one into the other.

A point whose brightness is 0 is parked: invisible, waiting where it will appear from.
"""

import math
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

OUT = Path(__file__).resolve().parents[1] / "firmware/main/boards/puck/swarm_shapes.h"

N = 320
SCALE = 1.1                     # viewBox units -> pixels
W, H = 224, 308                 # the canvas, in pixels (even: the panel takes 2-pixel steps)
VB_X0, VB_Y0 = 100 - (W / 2) / SCALE, -30.0

# Slots (identical in every phage shape)
BODY = 230
EYES = (230, 270)               # left eye 230..249, right 250..269
MOUTH = (270, 288)
EXTRA = (288, 320)              # 32 points, meaning depends on the shape's effect

# Brightness (0-255) by part
OUTLINE, FACET, SHEATH, STRIPE, FOOT, FACE, EXTRA_A = 255, 110, 190, 140, 255, 255, 210


def px(x, y):
    """viewBox -> canvas pixels."""
    return ((x - VB_X0) * SCALE, (y - VB_Y0) * SCALE)


def resample(poly, n, closed=False):
    """n points evenly spaced along a polyline (by arc length)."""
    pts = np.asarray(poly, dtype=float)
    if closed:
        pts = np.vstack([pts, pts[:1]])
    seg = np.hypot(*np.diff(pts, axis=0).T)
    cum = np.concatenate([[0], np.cumsum(seg)])
    total = cum[-1]
    ts = np.linspace(0, total, n, endpoint=not closed) if not closed else np.arange(n) * total / n
    out = []
    for t in ts:
        k = min(np.searchsorted(cum, t, side="right") - 1, len(seg) - 1)
        f = 0 if seg[k] == 0 else (t - cum[k]) / seg[k]
        out.append(pts[k] + f * (pts[k + 1] - pts[k]))
    return np.array(out)


def quad(p0, c, p1, steps=40):
    t = np.linspace(0, 1, steps)[:, None]
    p0, c, p1 = map(np.asarray, (p0, c, p1))
    return (1 - t) ** 2 * p0 + 2 * (1 - t) * t * c + t ** 2 * p1


def ellipse(cx, cy, rx, ry, n, start=0.0):
    a = start + np.arange(n) * 2 * math.pi / n
    return np.stack([cx + rx * np.cos(a), cy + ry * np.sin(a)], axis=1)


def filled_eye(cx, cy, rx, ry, n=20):
    """An eye that reads as one round pupil: n points on a hexagonal grid inside the ellipse,
    closer than a dot's glow, so they merge instead of showing as a ring (or a block) of dots."""
    for step in np.arange(3.2, 1.0, -0.05):         # viewBox units
        grid = []
        for row, y in enumerate(np.arange(-ry, ry + 1e-6, step * 0.866)):
            for x in np.arange(-rx - step, rx + step, step):
                x += step / 2 if row % 2 else 0.0
                if (x / rx) ** 2 + (y / ry) ** 2 <= 1.0:
                    grid.append((cx + x, cy + y))
        if len(grid) >= n:
            grid.sort(key=lambda q: ((q[0] - cx) / rx) ** 2 + ((q[1] - cy) / ry) ** 2)
            return np.array(grid[:n])
    raise ValueError("eye too small for its points")


# ---- the body (slots 0..181) ---------------------------------------------------------------

def body(dy=0.0):
    hexagon = [(100, 14), (148, 40), (148, 100), (100, 126), (52, 100), (52, 40)]
    cx, cy = 100, 70
    head = [(cx + (x - cx) * 1.13, cy + (y - cy) * 1.13 + dy) for x, y in hexagon]
    parts = [
        (resample(head, 96, closed=True), OUTLINE),
        (resample([(62, 42 + dy), (100, 51 + dy), (138, 42 + dy)], 12), FACET),     # the top facet
        (resample([(84, 133 + dy), (116, 133 + dy)], 10), SHEATH),                  # collar
        (resample([(90, 140), (90, 192)], 16), SHEATH),                             # sheath sides
        (resample([(110, 140), (110, 192)], 16), SHEATH),
    ]
    for y in (148, 160, 172, 184):                                                  # its rings
        parts.append((resample([(94, y), (106, y)], 5), STRIPE))
    parts.append((resample([(78, 197), (122, 197)], 12), SHEATH))                  # baseplate
    for leg in ([(86, 200), (58, 212), (38, 238)], [(92, 203), (74, 222), (66, 244)],
                [(114, 200), (142, 212), (162, 238)], [(108, 203), (126, 222), (134, 244)]):
        parts.append((resample(leg, 11), SHEATH))
        parts.append((np.array([leg[-1]]), FOOT))
    pts = np.vstack([p for p, _ in parts])
    a = np.concatenate([[v] * len(p) for p, v in parts])
    assert len(pts) == BODY, len(pts)
    return pts, a


# ---- eyes (24), mouth (14), extras (36) ----------------------------------------------------

def eyes(kind="open", dx=0.0, dy=0.0, scale=1.0):
    out = []
    for cx in (82, 118):
        cx, cy = cx + dx, 74 + dy
        if kind == "open":
            out.append(filled_eye(cx, cy, 5.5 * scale, 7.5 * scale))
        elif kind == "happy":
            out.append(resample(quad((cx - 10, cy + 4), (cx, cy - 10), (cx + 10, cy + 4)), 20))
        elif kind == "closed":
            out.append(resample(quad((cx - 10, cy), (cx, cy + 8), (cx + 10, cy)), 20))
        elif kind == "sad":
            s = -1 if cx < 100 else 1
            out.append(resample(quad((cx - 10, cy + 6 - 2 * s), (cx, cy - 2), (cx + 10, cy + 6 + 2 * s)), 20))
        elif kind == "x":
            d = 7
            out.append(np.vstack([resample([(cx - d, cy - d), (cx + d, cy + d)], 10),
                                  resample([(cx - d, cy + d), (cx + d, cy - d)], 10)]))
    return np.vstack(out)


def mouth(kind="smile"):
    if kind == "smile":
        return resample(quad((90, 94), (100, 106), (110, 94)), 18)
    if kind == "grin":
        return np.vstack([resample(quad((88, 93), (100, 114), (112, 93)), 12),
                          resample([(90, 93), (110, 93)], 6)])
    if kind == "o":
        return ellipse(100, 98, 5, 6, 18)
    if kind == "talk":    # an ellipse the voice opens (effect: talk)
        return ellipse(100, 98, 8, 4, 18)
    if kind == "flat":
        return resample([(93, 98), (107, 98)], 18)
    if kind == "frown":
        return resample(quad((90, 103), (100, 91), (110, 103)), 18)
    raise ValueError(kind)


PARK = (100, 70)    # extras not in use wait (invisible) in the middle of the head


def extras(kind=None):
    """36 points: (positions, brightness). Unused ones parked, brightness 0."""
    used = []
    if kind == "ears":         # listening: sound arcs either side, brightened by the voice
        for s in (-1, 1):
            for r, n in ((14, 4), (27, 5)):
                cx = 100 + s * 62
                used.append(resample(quad((cx + s * (r * 0.4), 54), (cx + s * r, 72), (cx + s * (r * 0.4), 90)), n))
    elif kind == "think":      # three thought bubbles, small to large, lit one after another
        for (cx, cy, r), n in zip([(146, 8, 4), (160, -4, 6), (176, -16, 8)], (4, 5, 6)):
            used.append(ellipse(cx, cy, r, r, n))
    elif kind == "brows":
        used.append(resample([(70, 56), (91, 64)], 5))
        used.append(resample([(130, 56), (109, 64)], 5))
    elif kind == "tear":       # the effect drops it from under the eye
        used.append(np.array([[84, 86], [84, 89]]))
    elif kind == "zzz":
        for x, y, s in ((140, 14, 1.0), (158, -8, 0.75)):
            z = [(0, 0), (12, 0), (0, 14), (12, 14)]
            used.append(resample([(x + s * a, y + s * b) for a, b in z], 7 if s == 1 else 6))
    elif kind == "dots":       # searching: three dots above the head, stepped by the effect
        for x in (84, 100, 116):
            used.append(ellipse(x, -14, 2.5, 2.5, 3))
    elif kind == "arrow":      # updating: an arrow coming down into the head (moved by the effect)
        used.append(resample([(100, -24), (100, -2)], 6))
        used.append(resample([(88, -14), (100, -2), (112, -14)], 7))
    pts = np.vstack(used) if used else np.zeros((0, 2))
    n_used = len(pts)
    assert n_used <= EXTRA[1] - EXTRA[0], (kind, n_used)
    park = np.tile(PARK, (EXTRA[1] - EXTRA[0] - n_used, 1))
    return np.vstack([pts, park]) if n_used else park, np.array([EXTRA_A] * n_used + [0] * len(park)), n_used


# ---- shapes ----------------------------------------------------------------------------------

def phage(eye="open", eye_dx=0.0, eye_dy=0.0, eye_scale=1.0, mouth_kind="smile", extra=None, dim=1.0):
    b, ba = body()
    e = eyes(eye, eye_dx, eye_dy, eye_scale)
    m = mouth(mouth_kind)
    x, xa, n_extra = extras(extra)
    pts = np.vstack([b, e, m, x])
    a = np.concatenate([ba, [FACE] * len(e), [FACE] * len(m), xa]) * dim
    assert len(pts) == N
    return pts, a, n_extra


def icon_magnifier():
    lens = ellipse(88, 76, 38, 38, 180)
    rim = ellipse(88, 76, 30, 30, 60, start=0.06)
    handle = np.vstack([resample([(116, 104), (150, 140)], 40), resample([(122, 100), (154, 134)], 40)])
    pts = np.vstack([lens, rim, handle])
    a = np.array([230] * len(lens) + [110] * len(rim) + [230] * len(handle))
    return pts, a


def icon_spinner():
    ring = ellipse(100, 76, 46, 46, 260, start=-math.pi / 2)
    a = np.linspace(40, 255, 260)                       # a tail fading in: it reads as turning
    head = np.vstack([resample([(88, 30 - 12), (100, 30), (88, 30 + 12)], 60)])
    return np.vstack([ring, head]), np.concatenate([a, [255] * len(head)])


# name -> (points, brightness, effect, blink, n_extra)
def build():
    s = {}

    def ph(name, effect="none", blink=True, **kw):
        p, a, n_extra = phage(**kw)
        s[name] = (p, a, effect, blink, n_extra)

    ph("neutral")
    ph("happy", blink=False, eye="happy", mouth_kind="grin")
    ph("sad", blink=False, eye="sad", eye_dy=3, mouth_kind="frown")
    ph("crying", "tear", blink=False, eye="sad", eye_dy=3, mouth_kind="frown", extra="tear")
    ph("angry", eye="open", eye_scale=0.85, mouth_kind="flat", extra="brows")
    ph("surprised", "listen", eye_scale=1.25, mouth_kind="o", extra="ears")
    ph("listening", "listen", eye_scale=1.12, mouth_kind="o", extra="ears")
    ph("talking", "talk", mouth_kind="talk")
    ph("thinking", "think", eye_dy=-5, eye_dx=3, mouth_kind="flat", extra="think")
    ph("sleepy", blink=False, eye="closed", mouth_kind="flat", extra="zzz", dim=0.6)
    ph("offline", blink=False, eye="x", mouth_kind="flat", dim=0.55)
    ph("searching", "scan", eye_scale=0.9, mouth_kind="flat", extra="dots")
    ph("updating", "arrow", blink=False, eye_dy=-3, mouth_kind="o", extra="arrow")

    # Icons: all 256 points, assigned to the neutral phage's points to travel the least.
    ref = s["neutral"][0]
    for name, (pts, a), effect in (("magnifier", icon_magnifier(), "spin_slow"),
                                   ("spinner", icon_spinner(), "spin")):
        assert len(pts) == N, (name, len(pts))
        cost = np.hypot(*(ref[:, None, :] - pts[None, :, :]).transpose(2, 0, 1))
        rows, cols = linear_sum_assignment(cost)
        order = cols[np.argsort(rows)]
        s[name] = (pts[order], a[order], effect, False, 0)
    return s


EFFECTS = ["none", "talk", "listen", "think", "tear", "scan", "arrow", "spin", "spin_slow"]


def emit(shapes):
    lines = [
        "// Generated by tools/swarm_shapes.py from the phage of render_phage.py. Do not edit:",
        "// change the script and run it again (uv run --with numpy --with scipy python tools/swarm_shapes.py).",
        "#pragma once",
        "#include <cstdint>",
        "",
        "namespace swarm {",
        "",
        f"inline constexpr int kPoints = {N};",
        f"inline constexpr int kCanvasW = {W};",
        f"inline constexpr int kCanvasH = {H};",
        "// Slots shared by every phage shape: the body never moves between them.",
        f"inline constexpr int kBodyEnd = {BODY};",
        f"inline constexpr int kEyesBegin = {EYES[0]}, kEyesEnd = {EYES[1]};",
        f"inline constexpr int kMouthBegin = {MOUTH[0]}, kMouthEnd = {MOUTH[1]};",
        f"inline constexpr int kExtraBegin = {EXTRA[0]}, kExtraEnd = {EXTRA[1]};",
        "",
        "// x, y in quarter pixels on the canvas; a: brightness (0: parked, invisible).",
        "struct ShapePoint {",
        "    int16_t x, y;",
        "    uint8_t a;",
        "};",
        "enum class Effect : uint8_t { " + ", ".join(f"k{e.title().replace('_', '')}" for e in EFFECTS) + " };",
        "struct ShapeDef {",
        "    const char* name;",
        "    const ShapePoint* points;",
        "    Effect effect;",
        "    bool blinks;       // its eyes are open: it blinks now and then",
        "    uint8_t extras;    // how many extra slots it lights (from kExtraBegin)",
        "};",
        "",
    ]
    for name, (pts, a, effect, blink, n_extra) in shapes.items():
        lines.append(f"inline constexpr ShapePoint k{name.title()}[kPoints] = {{")
        row = []
        for (x, y), v in zip(pts, a):
            row.append(f"{{{int(round(x * 4))}, {int(round(y * 4))}, {int(round(v))}}}")
            if len(row) == 8:
                lines.append("    " + ", ".join(row) + ",")
                row = []
        if row:
            lines.append("    " + ", ".join(row) + ",")
        lines.append("};")
    lines.append("")
    lines.append("inline constexpr ShapeDef kShapes[] = {")
    for name, (pts, a, effect, blink, n_extra) in shapes.items():
        e = "k" + effect.title().replace("_", "")
        lines.append(f'    {{"{name}", k{name.title()}, Effect::{e}, {str(blink).lower()}, {n_extra}}},')
    lines.append("};")
    lines.append("inline constexpr int kShapeCount = sizeof(kShapes) / sizeof(kShapes[0]);")
    lines.append("")
    lines.append("}  // namespace swarm")
    return "\n".join(lines) + "\n"


def main():
    shapes = {}
    for name, (pts, a, effect, blink, n_extra) in build().items():
        canvas = np.array([px(x, y) for x, y in pts])
        assert canvas[:, 0].min() >= 2 and canvas[:, 0].max() <= W - 3, (name, canvas[:, 0].min(), canvas[:, 0].max())
        assert canvas[:, 1].min() >= 2 and canvas[:, 1].max() <= H - 3, (name, canvas[:, 1].min(), canvas[:, 1].max())
        shapes[name] = (canvas, np.clip(a, 0, 255), effect, blink, n_extra)
    OUT.write_text(emit(shapes))
    print(f"{len(shapes)} shapes x {N} points -> {OUT} ({OUT.stat().st_size // 1024} KB of source)")


if __name__ == "__main__":
    main()
