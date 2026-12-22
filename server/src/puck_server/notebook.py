"""Puck's lab notebook: plain markdown, one file per day, easy to read for people and for AIs.

    ~/puck/notebook/2026/2026-12-09.md

    # Lab notebook: Wednesday 9 December 2026

    ## 14:32

    Spun the minipreps at 13,000 x g for one minute. Eluted in 30 microliters.

Said to Puck: "note that ..." (one entry), "start a lab entry" ... "end entry" (dictation), and
"read my last note". An entry that was cut off goes on as the next paragraph of the same one (dictation.py).
Lives wherever the server runs (PUCK_NOTEBOOK_DIR to move it).

The dashboard (dash/) changes or takes out a whole entry (change_entry). The version it replaced is kept in
.history/<day>/ beside the days, part of your notebook like the rest: forget.py counts it as yours, as it does the
day itself, a factory reset deletes it with everything else, and the dashboard can put it back or delete it for good.
"""

import hashlib
import json
import os
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

# (~ expanded, as PUCK_DATA_DIR's is: "~/notebook" in puck.env had made a folder called "~" beside the code)
NOTEBOOK_DIR = Path(os.environ.get("PUCK_NOTEBOOK_DIR") or Path.home() / "puck" / "notebook").expanduser()
_ENTRY = re.compile(r"(?m)^## ")
_DAY = re.compile(r"(\d{4})-\d{2}-\d{2}")
HISTORY = ".history"
_HISTORY_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
# One writer at a time in this process: a day rewritten because an entry was changed never loses one appended
# meanwhile (add_entry and go_on hold it too). Everything that writes the notebook runs in the server's process.
_lock = threading.RLock()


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


def _escaped(text: str) -> str:
    # (a lone CR is a line break the next time the day is read: "words\r## 08:15\r..." made a backdated entry)
    text = re.sub(r"\r\n?", "\n", text)
    return re.sub(r"(?m)^(\s*)#", r"\1\\#", text.strip())  # a "## ..." line would read as a new entry


def add_entry(text: str, when: datetime | None = None, root: Path | None = None) -> Path:
    """Append one entry (flushed to disk before returning: a note must never be lost). Raises
    OSError when it can't be written, so the caller can keep the text and say so."""
    when = when or datetime.now()
    text = text.strip()
    if not text:
        raise ValueError("empty note")
    text = _escaped(text)
    path = day_file(when, root)
    with _lock:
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
    text = _escaped(text)
    with _lock:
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


# ---- reading a day whole, and changing one entry of it (the dashboard) ----

@dataclass(frozen=True)
class Entry:
    index: int     # its place in the day, from 0
    heading: str   # "14:32"
    text: str
    sha: str       # of the entry as the file has it: a change is made only to the version that was read


class Changed(Exception):
    """The entry isn't as it was read any more: someone (Puck, still taking dictation) changed the day since."""


class Unreadable(Exception):
    """A day that isn't all UTF-8 (a hand edit in another encoding): rewritten whole, its other entries would come
    back damaged (a Latin-1 µ became U+FFFD in the review), so it isn't changed from here."""


def _read_strict(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise Unreadable(path.stem) from e


def _sha(chunk: str) -> str:
    return hashlib.sha256(chunk.encode("utf-8")).hexdigest()[:16]


def day_of(day: date, root: Path | None = None) -> Path:
    return (root or NOTEBOOK_DIR) / f"{day:%Y}" / f"{day:%Y-%m-%d}.md"


def days(root: Path | None = None) -> list[Path]:
    """Every day of the notebook, newest first."""
    return sorted((p for p in (root or NOTEBOOK_DIR).glob("*/*.md") if is_day_file(p)), key=lambda p: p.stem,
                  reverse=True)


def read_day(path: Path) -> tuple[str, list[Entry]]:
    """(its title line, its entries). FileNotFoundError when there is no such day."""
    parts = _ENTRY.split(path.read_text(encoding="utf-8-sig", errors="replace"))
    title = next((line[2:].strip() for line in parts[0].splitlines() if line.startswith("# ")), "")
    out = []
    for i, chunk in enumerate(parts[1:]):
        heading, _, body = chunk.partition("\n")
        out.append(Entry(i, heading.strip(), body.strip(), _sha(chunk)))
    return title, out


def _write_whole(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(path.parent)


def _keep_old(path: Path, chunk: str, index: int, op: str, root: Path | None) -> str:
    """The version an entry had, into the day's history: its id."""
    day = path.stem
    folder = (root or NOTEBOOK_DIR) / HISTORY / day
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    hid = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
    about = {"day": day, "index": index, "heading": chunk.partition("\n")[0].strip(), "op": op,
             "at": datetime.now().isoformat(timespec="seconds")}
    _write_whole(folder / f"{hid}.md", f"<!-- {json.dumps(about)} -->\n## {chunk.rstrip()}\n")
    return hid


def change_entry(path: Path, index: int, sha: str, text: str | None, root: Path | None = None) -> str:
    """Put new words into one entry of a day (text None: take it out), its heading kept. The version it had goes into
    the day's history first: the history's id. Changed when the entry isn't the one that was read; ValueError for
    empty words; OSError when it can't be written (then nothing changed)."""
    if text is not None:
        text = _escaped(text)
        if not text:
            raise ValueError("empty entry: take it out instead")
    with _lock:
        chunks = _ENTRY.split(_read_strict(path))[1:]
        if not 0 <= index < len(chunks) or _sha(chunks[index]) != sha:
            raise Changed(path.stem)
        old = chunks[index]
    # The version it had goes into the day's history outside the lock: its writes and syncs are the slow part, and Puck
    # taking a note waits on that lock on its event loop (the review). Checked again before the day is rewritten.
    hid = _keep_old(path, old, index, "take out" if text is None else "change", root)
    try:
        with _lock:
            parts = _ENTRY.split(_read_strict(path))
            chunks = parts[1:]
            if not 0 <= index < len(chunks) or _sha(chunks[index]) != sha:
                raise Changed(path.stem)
            if text is None:
                del chunks[index]
            else:
                heading = old.partition("\n")[0]
                trailing = old[len(old.rstrip()):]
                chunks[index] = f"{heading}\n\n{text}" + (trailing if "\n" in trailing else "\n")
            _write_whole(path, parts[0] + "".join(f"## {c}" for c in chunks))
    except BaseException:
        drop_history(path.stem, hid, root)   # (nothing was changed: no earlier version to keep)
        raise
    return hid


def _history_folder(day: str, root: Path | None = None) -> Path:
    if not _DAY.fullmatch(day):
        raise ValueError("not a day")
    return (root or NOTEBOOK_DIR) / HISTORY / day


def history(day: str, root: Path | None = None) -> list[dict]:
    """The day's earlier versions of entries, newest first: {id, op, index, heading, at, text}."""
    folder = _history_folder(day, root)
    out = []
    for p in sorted(folder.glob("*.md"), reverse=True) if folder.is_dir() else []:
        if not _HISTORY_ID.fullmatch(p.stem):
            continue
        try:
            first, _, rest = p.read_text(encoding="utf-8", errors="replace").partition("\n")
            about = json.loads(first.removeprefix("<!-- ").removesuffix(" -->"))
        except (OSError, ValueError):
            continue
        if not isinstance(about, dict):
            continue
        heading, _, body = rest.removeprefix("## ").partition("\n")
        out.append({"id": p.stem, "op": str(about.get("op", "")), "index": about.get("index"),
                    "heading": heading.strip(), "at": str(about.get("at", "")), "text": body.strip()})
    return out


def put_back(day: str, hid: str, root: Path | None = None) -> int:
    """An earlier version back into its day, as an entry of its own where it was (nothing there now is changed): the
    place it went to. KeyError when there is no such version."""
    if not _HISTORY_ID.fullmatch(hid):
        raise KeyError(hid)
    p = _history_folder(day, root) / f"{hid}.md"
    if not p.is_file():
        raise KeyError(hid)
    first, _, rest = p.read_text(encoding="utf-8", errors="replace").partition("\n")
    try:
        about = json.loads(first.removeprefix("<!-- ").removesuffix(" -->"))
        index = int(about.get("index", 0))
    except (ValueError, TypeError, AttributeError):
        index = 0
    chunk = rest.removeprefix("## ").rstrip() + "\n"
    path = day_of(date.fromisoformat(day), root)
    with _lock:
        if path.exists():
            parts = _ENTRY.split(_read_strict(path))
        else:
            when = date.fromisoformat(day)
            parts = [f"# Lab notebook: {when:%A} {when.day} {when:%B %Y}\n"]
            path.parent.mkdir(parents=True, exist_ok=True)
        chunks = parts[1:]
        index = max(0, min(index, len(chunks)))
        if index < len(chunks) and not chunk.endswith("\n\n"):
            chunk += "\n"
        elif index == len(chunks) and chunks and not chunks[-1].endswith("\n\n"):
            chunks[-1] = chunks[-1].rstrip() + "\n\n"
        chunks.insert(index, chunk)
        head = parts[0] if parts[0].endswith("\n\n") or not chunks else parts[0].rstrip("\n") + "\n\n"
        _write_whole(path, head + "".join(f"## {c}" for c in chunks))
    return index


def drop_history(day: str, hid: str | None = None, root: Path | None = None) -> int:
    """Delete earlier versions for good: one (hid), or all of the day's. How many went."""
    folder = _history_folder(day, root)
    if hid is not None and not _HISTORY_ID.fullmatch(hid):
        return 0
    gone = 0
    with _lock:
        for p in ([folder / f"{hid}.md"] if hid else sorted(folder.glob("*.md")) if folder.is_dir() else []):
            try:
                p.unlink()
                gone += 1
            except FileNotFoundError:
                pass
        if gone:
            _fsync_dir(folder)
        try:
            folder.rmdir()   # (only when it is empty)
        except OSError:
            pass
    return gone


def search(words: str, root: Path | None = None, most: int = 100) -> list[dict]:
    """Entries with these words in them (case aside), newest day first: {day, index, heading, text}."""
    want = words.strip().lower()
    out: list[dict] = []
    if not want:
        return out
    for path in days(root):
        try:
            _, found = read_day(path)
        except OSError:
            continue
        for e in found:
            if want in e.text.lower() or want in e.heading.lower():
                out.append({"day": path.stem, "index": e.index, "heading": e.heading, "text": e.text})
                if len(out) >= most:
                    return out
    return out
