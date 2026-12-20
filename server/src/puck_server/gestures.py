"""Wrist movements, kept so the flick detector's limits can be judged against real ones.

A flick of the wrist is the next step of a protocol, or a ringing timer's "stop" -- for hands in
gloves. It is not a model: `Motion.kt`'s `Flick` is **nine constants** (how fast counts as moving, how
fast as a turn, how far it has to travel, how symmetric the way back has to be, how long it may take,
how still it has to be either side) and a handful of ratios. They were set by hand.

So "training" this is not training at all: it is **measuring the limits against movements that really
happened**, and the thing to measure is not how often a flick is missed -- that costs a repeat -- but
how often something else is taken for one, because a false flick advances a protocol a step or
silences a timer that was ringing for a reason.

What is kept is the **raw gyroscope samples**, not the summary the detector computed from them. The
summary is produced *by* the constants being judged: with it alone, how fast counts as moving and how
still is still enough could never be changed, because the segmentation they drive has already
happened. The traces are small -- a flick is under a second at 50 Hz, so about 150 numbers.

    data/training/flick/YYYYMMDD-HHMMSS-NN.json   one movement: its samples, and what was made of it
    data/training/flick/manifest.tsv              time, file, label, seen, decided, seconds, device

`label` is what the scientist was asked for when it was recorded ("a flick", "raising to look",
"shaking a tube"); `decided` is what the detector made of it at the time. The two disagreeing is the
whole point of the file.
"""

import json
import logging
import threading
from datetime import datetime
from pathlib import Path

from .audio_archive import create_new, only_mine, tsv_field
from .training import TRAINING_DIR

log = logging.getLogger(__name__)

FOLDER = "flick"
#: What a movement may be recorded as. "check" is the detector and the label disagreeing in a way that
#: wants a person's eye, not a trainer's.
LABELS = ("a flick", "raising to look", "shaking a tube", "pipetting", "walking", "reaching",
          "turning a page", "something else", "check")
MOST_SAMPLES = 400      # 8 seconds at 50 Hz: past that it is not one movement
_lock = threading.Lock()


def save(samples: list[tuple[int, float, float, float]], label: str, seen: str, decided: bool,
         root: Path | None = None, when: datetime | None = None, device: str = "") -> Path:
    """One movement: its samples (the sensor's own nanosecond clock, then x, y, z in radians a
    second), what it was asked for, and what the detector made of it."""
    if not samples:
        raise ValueError("a movement with no samples")
    if len(samples) > MOST_SAMPLES:
        raise ValueError(f"{len(samples)} samples is not one movement")
    root, when = root or TRAINING_DIR, when or datetime.now()
    folder = root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    path, f = create_new(folder, f"{when:%Y%m%d-%H%M%S}", suffix="-{n:02d}", extension=".json")
    with f:
        f.write(json.dumps({"at": when.isoformat(timespec="seconds"), "label": label, "seen": seen,
                            "decided": decided, "device": device or "watch",
                            "hz": _hz(samples), "samples": [list(s) for s in samples]}).encode("utf-8"))
    seconds = (samples[-1][0] - samples[0][0]) / 1e9 if len(samples) > 1 else 0.0
    line = (f"{when:%Y-%m-%d %H:%M:%S}\t{FOLDER}/{path.name}\t{tsv_field(label)}\t{tsv_field(seen)}\t"
            f"{'flick' if decided else 'not a flick'}\t{seconds:.2f}\t{tsv_field(device or 'watch')}\n")
    manifest = root / FOLDER / "manifest.tsv"
    with _lock:
        new = not manifest.exists()
        with open(manifest, "a", encoding="utf-8", opener=only_mine) as m:
            m.write(("time\tfile\tlabel\tseen\tdecided\tseconds\tdevice\n" if new else "") + line)
    log.info("wrist movement saved: %s (%s, the detector said %s)", path.name, label,
             "a flick" if decided else "not a flick")
    return path


def _hz(samples: list[tuple[int, float, float, float]]) -> float:
    """What rate it really came in at, which is not what was asked for: Android gives what it gives."""
    if len(samples) < 2:
        return 0.0
    span = (samples[-1][0] - samples[0][0]) / 1e9
    return round((len(samples) - 1) / span, 1) if span > 0 else 0.0


def clean(raw) -> list[tuple[int, float, float, float]]:
    """The samples a watch may report, as they arrive over the network: a nanosecond timestamp and
    three rates. Anything else in the list is dropped rather than trusted."""
    if not isinstance(raw, list):
        return []
    out: list[tuple[int, float, float, float]] = []
    for row in raw[:MOST_SAMPLES]:
        if not isinstance(row, list) or len(row) != 4:
            continue
        ns, *rates = row
        if not isinstance(ns, int) or isinstance(ns, bool) or ns < 0:
            continue
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) or abs(v) > 100 for v in rates):
            continue   # a gyroscope does not turn at 100 radians a second; that is noise or a lie
        out.append((ns, *(round(float(v), 4) for v in rates)))
    return out


def counted(root: Path | None = None) -> dict[str, int]:
    """How many of each label there are, for "how many have we got?"."""
    manifest = (root or TRAINING_DIR) / FOLDER / "manifest.tsv"
    found: dict[str, int] = {}
    try:
        lines = manifest.read_text(encoding="utf-8").splitlines()[1:]
    except OSError:
        return {}
    for line in lines:
        parts = line.split("\t")
        if len(parts) >= 3:
            found[parts[2]] = found.get(parts[2], 0) + 1
    return found
