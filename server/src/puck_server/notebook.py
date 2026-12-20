"""Puck's lab notebook: plain markdown, one file per day, easy to read for people and for AIs.

    ~/puck/notebook/2026/2026-12-09.md

    # Lab notebook: Wednesday 9 December 2026

    ## 14:32

    Spun the minipreps at 13,000 x g for one minute. Eluted in 30 microliters.

Said to Puck: "note that ..." (one entry), "start a lab entry" ... "end entry" (dictation), and
"read my last note". An entry that was cut off goes on as the next paragraph of the same one (dictation.py).
Lives wherever the server runs (PUCK_NOTEBOOK_DIR to move it).
"""

import os
import re
from datetime import datetime
from pathlib import Path

# (~ expanded, as PUCK_DATA_DIR's is: "~/notebook" in puck.env had made a folder called "~" beside the code)
NOTEBOOK_DIR = Path(os.environ.get("PUCK_NOTEBOOK_DIR") or Path.home() / "puck" / "notebook").expanduser()
_ENTRY = re.compile(r"(?m)^## ")
_DAY = re.compile(r"(\d{4})-\d{2}-\d{2}")


def _fsync_dir(path: Path) -> None:
    """Make a new file's name durable too, not just its contents."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def day_file(when: datetime, root: Path | None = None) -> Path:
    return (root or NOTEBOOK_DIR) / f"{when:%Y}" / f"{when:%Y-%m-%d}.md"


def add_entry(text: str, when: datetime | None = None, root: Path | None = None) -> Path:
    """Append one entry (flushed to disk before returning: a note must never be lost). Raises
    OSError when it can't be written, so the caller can keep the text and say so."""
    when = when or datetime.now()
    text = text.strip()
    if not text:
        raise ValueError("empty note")
    text = re.sub(r"(?m)^(\s*)#", r"\1\\#", text)  # a "## ..." line would read as a new entry
    path = day_file(when, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", encoding="utf-8") as f:
        f.write((f"# Lab notebook: {when:%A} {when.day} {when:%B %Y}\n" if new else "") +
                f"\n## {when:%H:%M}\n\n{text}\n")
        f.flush()
        os.fsync(f.fileno())
    if new:
        _fsync_dir(path.parent)
    return path


def go_on(path: Path, heading: str, text: str) -> bool:
    """More of an entry that is already there, as its next paragraph. False where it isn't the last one in that
    file any more (then it needs an entry of its own). Raises OSError like add_entry."""
    text = re.sub(r"(?m)^(\s*)#", r"\1\\#", text.strip())
    try:
        there = path.read_text(encoding="utf-8-sig", errors="replace")
    except FileNotFoundError:
        return False
    entries = _ENTRY.split(there)[1:]
    if not text or not entries or entries[-1].partition("\n")[0].strip() != heading:
        return False
    with open(path, "a", encoding="utf-8") as f:
        f.write(("" if there.endswith("\n") else "\n") + f"\n{text}\n")
        f.flush()
        os.fsync(f.fileno())
    return True


def is_day_file(path: Path) -> bool:
    """YYYY/YYYY-MM-DD.md, a day of the notebook. Other files kept in the folder aren't notes:
    the nightly puck-review/ reports, for one, must never come back as something they wrote."""
    return bool(m := _DAY.fullmatch(path.stem)) and path.parent.name == m.group(1)


def last_entry(root: Path | None = None) -> tuple[str, str] | None:
    """(when, text) of the newest entry, e.g. ("2026-12-09 14:32", "Spun the minipreps..."), from
    the day files only (YYYY/YYYY-MM-DD.md): other notes kept in the folder are left alone."""
    days = [p for p in (root or NOTEBOOK_DIR).glob("*/*.md") if is_day_file(p)]
    for path in sorted(days, reverse=True):
        entries = _ENTRY.split(path.read_text(encoding="utf-8-sig", errors="replace"))[1:]
        if entries:
            heading, _, body = entries[-1].partition("\n")
            return f"{path.stem} {heading.strip()}", body.strip()
    return None
