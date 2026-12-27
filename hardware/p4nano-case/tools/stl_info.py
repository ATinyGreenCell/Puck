#!/usr/bin/env python3
"""stl_info.py FILE.stl|FILE.3mf [...]: one line of JSON per file - how many separate solids, size, volume.

    {"file": "part.stl", "pieces": 1, "volume": 4712.0, "size": [46.0, 46.0, 9.9], "min": [...], "max": [...],
     "open_edges": 0, "triangles": 12540, "piece_volumes": [4712.0]}

What to look at:
  pieces      a part that should be one solid but reads 2+ has a floating feature (a label that cut a sealed void,
              a rib that misses its wall). A print plate should read exactly as many pieces as it has parts.
  open_edges  0 for a closed mesh. Anything else and the volume is not to be trusted.
  volume      mm3; grams = volume * density/1000 (PLA 1.24, PETG 1.27, ABS 1.04, at 100 % infill).
Exit status 1 if any file cannot be read or has no triangles.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshlib import bbox, load, open_edges, shells, volume  # noqa: E402


def info(path):
    T = load(path)
    if len(T) == 0:
        return {"file": path, "pieces": 0, "volume": 0.0, "size": [0, 0, 0], "triangles": 0}
    lo, hi = bbox(T)
    parts = shells(T)
    return {"file": path, "pieces": len(parts), "volume": round(volume(T), 3),
            "size": [round(float(v), 3) for v in hi - lo], "min": [round(float(v), 3) for v in lo],
            "max": [round(float(v), 3) for v in hi], "open_edges": open_edges(T), "triangles": int(len(T)),
            "piece_volumes": sorted((round(volume(s), 3) for s in parts), reverse=True)}


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    bad = False
    for p in sys.argv[1:]:
        try:
            r = info(p)
        except Exception as e:          # report, keep going with the others
            r, bad = {"file": p, "error": str(e)}, True
        bad |= r.get("triangles", 0) == 0
        print(json.dumps(r))
    sys.exit(1 if bad else 0)
