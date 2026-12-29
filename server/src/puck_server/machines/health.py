"""A maintenance and diagnostics log for a machine: snapshots recorded over time, so part lifespan, voltage drift and
faults can be seen to trend. Telemetry only -- numbers, firmware and part serials, never anyone's words -- kept per
machine under <data>/machine-health/<id>.jsonl.

A run of ten or more digits in any stored value is masked (SIMPLIAMP_SERIAL_RE): an instrument's full serial is part of
the key that lets Puck in, and it turns up inside its hostname and OS build string. Shorter part serials (a board's) are
kept: they are what maintenance is about, and they are not a credential.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .. import config

MOST = 500                    # snapshots kept per machine
_LONG_DIGITS = re.compile(r"\d{10,}")
_MASK = "[serial]"            # what a long serial-like run becomes: nothing of it is kept


def _file(mid: str) -> Path:
    return config.DATA_DIR / "machine-health" / f"{mid}.jsonl"


def _redact(value):
    """Mask any run of 10+ digits (an instrument serial) wherever it sits, through nested dicts/lists. The whole run is
    replaced -- no digits kept -- because the serial is part of the key that lets Puck in. Shorter runs (a board's part
    serial) are left: they are what maintenance is about, and they are not a credential. The serial is only known to
    appear as one contiguous run (in the hostname and OS build string); one split across fields, or stored as a number
    rather than text, would not be caught."""
    if isinstance(value, str):
        return _LONG_DIGITS.sub(_MASK, value)
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def record(mid: str, kind: str, data: dict, note: str = "") -> dict:
    """Append one snapshot (kind: 'diagnostics' | 'selftest' | 'note') and keep only the most recent MOST. The trim
    rewrites through a temporary file and an atomic rename, so a crash mid-write can't truncate the history."""
    p = _file(mid)
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "note": _redact(note[:300]), "data": _redact(data)}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
        if len(lines) > MOST:
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text("\n".join(lines[-MOST:]) + "\n", encoding="utf-8")
            tmp.replace(p)
    except OSError:
        pass
    return rec


def history(mid: str, limit: int = 20, kind: str | None = None) -> list[dict]:
    """The most recent snapshots, newest first."""
    try:
        lines = _file(mid).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for ln in reversed(lines):
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if kind and rec.get("kind") != kind:
            continue
        out.append(rec)
        if len(out) >= limit:
            break
    return out


def last(mid: str, kind: str | None = None) -> dict | None:
    got = history(mid, 1, kind)
    return got[0] if got else None
