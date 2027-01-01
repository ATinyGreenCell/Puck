"""Everything that was said to Puck and by it, one file per day, kept for good (the user's choice,
2026-12-16: "save everything").

    data/record/2026-12-15.jsonl     one exchange a line: when, what was heard, the recording, what
                                     Puck did and said, what it searched for, whether it was cut off

The server's log has all of it but is cleaned up by the system in time, and the recordings are
capped (audio_archive.MAX_BYTES). This is written from the log each night (memory.py), with the same
reading of it as the review's. Private: this machine only, readable by this user only.
"""

import itertools
import json
import os
import tempfile
import time
from datetime import date
from pathlib import Path

from .config import DATA_DIR

RECORD_DIR = DATA_DIR / "record"


def exchange(t) -> dict:
    """One review.Turn as it is kept: what is empty is left out."""
    all_of_it = {
        "at": t.at.isoformat(timespec="seconds"), "turn": getattr(t, "turn", ""),   # (its id: forget.py finds it by it)
        "heard": t.heard, "seconds": t.speech_s, "audio": Path(t.audio).name,
        "device": t.device, "device_known": getattr(t, "device_known", False), "did": "not_them" if t.not_answered is not None else t.command or t.route, "searches": t.searches, "their_notes": t.own, "said": t.said,
        "first_word_s": t.latency, "interrupted": t.interrupted, "cut": t.cut, "said_again": t.again is not None,
        "warnings": t.warnings, "errors": t.errors}
    return {k: v for k, v in all_of_it.items() if v}


def path(day: date, root: Path | None = None) -> Path:
    return (root or RECORD_DIR) / f"{day:%Y-%m-%d}.jsonl"


def read(day: date, root: Path | None = None) -> list[dict]:
    """The day's exchanges; [] if there is no record. A damaged line is left out."""
    out = []
    try:
        lines = path(day, root).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("heard"), str) and isinstance(e.get("at"), str):
            out.append(e)
    return out


def write(day: date, turns: list, root: Path | None = None) -> Path | None:
    """Atomically. None, and nothing changed, when there is nothing, or when the record there has
    more in it: the log it came from may have been cleaned up since."""
    if not turns or len(turns) < len(read(day, root)):
        return None
    to = path(day, root)
    to.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_private(to, "".join(json.dumps(exchange(t), ensure_ascii=False) + "\n" for t in turns))
    return to


JUST_NOW_NS = 50_000_000
_like_nothing = itertools.count()


def looks(file: Path, st: os.stat_result | None = None) -> tuple:
    """Which file this is, how long it is and when it was changed: as long as that stays the same, what was read of it holds.
    OSError where there is none, as from Path.stat.

    Changed only just now, it looks like nothing else, itself included. The clock that files are dated by goes in steps, of
    4 ms on the Tiiny box, and whoever read one between two changes within a step kept the first for good: a fact taught in
    the place of another wasn't there (the tests found it, run on the box itself, 2026-12-24)."""
    st = file.stat() if st is None else st
    seen = (str(file), st.st_ino, st.st_size, st.st_mtime_ns)
    return (*seen, next(_like_nothing)) if abs(time.time_ns() - st.st_mtime_ns) < JUST_NOW_NS else seen


def write_private(to: Path, text: str, mode: int = 0o600, on_disk: bool = True) -> None:
    """The whole file or the old one, never half; on disk before the name changes. (on_disk=False: whenever the system writes it.)"""
    fd, tmp = tempfile.mkstemp(prefix=f".{to.name}.", dir=to.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            if on_disk:
                os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, to)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
