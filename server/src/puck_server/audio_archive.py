"""Every utterance the puck sends, kept on disk: for diagnosing the microphone path, and as real
training data for Puck's own wake word detector (it hears exactly this, through the same mics).

    data/audio/2026-12-09/131915-028.3s.wav    16 kHz mono 16-bit
    data/audio/2026-12-09/index.tsv            time, file, seconds, level dBFS, peak, what was heard,
                                               and (since 2026-12-19) which body heard it: watch, puck, sim

Capped at MAX_BYTES: the oldest days go first, never today's. PUCK_SAVE_AUDIO=0 turns it off.
Saves run on executor threads, so file names are claimed atomically (two utterances in the same
second each get their own file) and index lines are appended one at a time.
"""

import logging
import os
import re
import shutil
import threading
import wave
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

import numpy as np

from .config import DATA_DIR

log = logging.getLogger(__name__)

ARCHIVE_DIR = DATA_DIR / "audio"
MAX_BYTES = 2 * 1024 ** 3
RATE = 16000
ENABLED = os.environ.get("PUCK_SAVE_AUDIO", "1") != "0"
PRUNE_EVERY = 50
_saves = 0
_lock = threading.Lock()        # index appends and the save counter
_prune_lock = threading.Lock()  # one prune at a time
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def level_dbfs(audio: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64)))) if len(audio) else 0.0
    return 20 * np.log10(rms) if rms > 0 else -120.0


def tsv_field(text: str) -> str:
    """One TSV cell: tabs, line breaks and other control characters become spaces."""
    return re.sub(r"[\x00-\x1f\x7f\x85  ]+", " ", text).strip()


def only_mine(path: str, flags: int) -> int:
    """For open(): a new file only this user can read. What is said at the bench is nobody else's business."""
    return os.open(path, flags, 0o600)


def create_new(folder: Path, stem: str, suffix: str = "-{n}",
               extension: str = ".wav") -> tuple[Path, BinaryIO]:
    """A file named `stem`.wav, or `stem`-1.wav..., created only if it doesn't exist yet (O_EXCL),
    so two savers never write the same file. `extension`: for what isn't audio (gestures.py keeps
    wrist movements as JSON, and wants the same claiming)."""
    n = 0
    while True:
        path = folder / (f"{stem}{extension}" if n == 0 else f"{stem}{suffix.format(n=n)}{extension}")
        try:
            return path, open(path, "xb", opener=only_mine)
        except FileExistsError:
            n += 1


def write_wav(f: BinaryIO, audio: np.ndarray) -> None:
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


def save(audio: np.ndarray, heard: str, root: Path | None = None, when: datetime | None = None,
         device: str = "") -> Path | None:
    """Write one utterance (float32 in [-1, 1] at 16 kHz). Never raises: a full disk must not
    break a conversation. `device`: which body heard it ("watch", "puck", or "sim" for the test
    puck's synthesised voice), last on the line so that readers by position are unchanged."""
    global _saves
    if not ENABLED or audio is None or len(audio) == 0:
        return None
    root, when = root or ARCHIVE_DIR, when or datetime.now()
    try:
        day = root / f"{when:%Y-%m-%d}"
        day.mkdir(parents=True, exist_ok=True)
        seconds = len(audio) / RATE
        path, f = create_new(day, f"{when:%H%M%S}-{seconds:05.1f}s")
        with f:
            write_wav(f, audio)
        peak = float(np.max(np.abs(audio)))
        line = (f"{when:%H:%M:%S}\t{path.name}\t{seconds:.2f}\t{level_dbfs(audio):.1f}\t"
                f"{peak:.3f}\t{tsv_field(heard)}\t{tsv_field(device)}\n")
        index = day / "index.tsv"
        with _lock:
            new = not index.exists()
            with open(index, "a", encoding="utf-8", opener=only_mine) as idx:
                idx.write(("time\tfile\tseconds\tlevel_dbfs\tpeak\theard\tdevice\n" if new else "") + line)
            _saves += 1
            due = _saves % PRUNE_EVERY == 1
        if due:
            prune(root, keep=day.name)
        return path
    except OSError as e:
        log.warning("couldn't save the utterance audio: %s", e)
        return None


def row_device(row: dict) -> str:
    """Which body heard an index row read with csv.DictReader: "" for a line from before devices were
    written down. A day begun before then has no "device" in its header, so the reader files the
    extra cell under None."""
    device = row.get("device")
    if device is None:
        extra = row.get(None)
        device = extra[0] if isinstance(extra, list) and extra else ""
    return (device or "").strip()


def _size(folder: Path) -> int:
    total = 0
    for f in folder.iterdir():
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:  # deleted meanwhile
            pass
    return total


def prune(root: Path | None = None, max_bytes: int = MAX_BYTES, keep: str | None = None) -> None:
    """Delete the oldest days until the archive fits in max_bytes. Never today's folder or `keep`
    (the day just written), whatever the size: they'd go on the next prune once they're old."""
    root = root or ARCHIVE_DIR
    if not _prune_lock.acquire(blocking=False):
        return  # another thread is already pruning
    try:
        protected = {f"{datetime.now():%Y-%m-%d}", keep}
        days = sorted(p for p in root.glob("????-??-??")
                      if _DAY.fullmatch(p.name) and p.is_dir() and not p.is_symlink())
        sizes = {d: _size(d) for d in days}
        total = sum(sizes.values())
        for oldest in days:
            if total <= max_bytes:
                break
            if oldest.name in protected:
                continue
            shutil.rmtree(oldest, ignore_errors=True)
            total -= sizes[oldest]
            log.info("audio archive over its cap: removed %s", oldest.name)
    finally:
        _prune_lock.release()
