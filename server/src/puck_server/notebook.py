"""Puck's lab notebook: plain markdown, one file per day, easy to read for people and for AIs.

    ~/puck/notebook/2026/2026-12-09.md

    # Lab notebook: Wednesday 9 December 2026

    ## 14:32

    Spun the minipreps at 13,000 x g for one minute. Eluted in 30 microliters.

Said to Puck: "note that ..." (one entry), "start a lab entry" ... "end entry" (dictation), and
"read my last note". An entry that was cut off goes on as the next paragraph of the same one (dictation.py).
Lives wherever the server runs (PUCK_NOTEBOOK_DIR to move it).

On top of an entry Puck may put lines of its own (entries.py): a short version, a number put right, what is to be checked.
They stand in a block quote that says it is Puck's; the words they dictated stay below it as they are, and only those
count as the entry wherever it is read back or gone on with (parted).

The dashboard (dash/) changes or takes out a whole entry (change_entry). The version it replaced is kept in
.history/<day>/ beside the days, part of your notebook like the rest: forget.py counts it as yours, as it does the
day itself, a factory reset deletes it with everything else, and the dashboard can put it back or delete it for good.
"""

import codecs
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
# An entry begins a line, whichever way the file ends them: "\n", or "\r\n" in a page saved on Windows.
_ENTRY = re.compile(r"(?<![^\r\n])## ")
_LINE_END = re.compile(r"\r\n|\r|\n")
_KEPT = re.compile(r"(?m)^## (\d{4}-\d\d-\d\d \d\d:\d\d)$")
_DAY = re.compile(r"(\d{4})-\d{2}-\d{2}")
HISTORY = ".history"
_HISTORY_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
# One writer at a time in this process: a day rewritten because an entry was changed never loses one appended
# meanwhile (add_entry and go_on hold it too). Everything that writes the notebook runs in the server's process.
_lock = threading.RLock()

AS_SAVED = "puck-as-saved"   # (errors=, for reading a file they write in too)


def _old_letters(e: UnicodeError) -> tuple[str, int]:
    """What isn't UTF-8 in such a file is in Windows' old alphabet: an editor of theirs saved it so. With
    errors="replace" each "µ" and "°" of a to-do list was gone for good the next time Puck wrote a line into it, and the
    "5 µL" of a protocol, or of a day of the notebook, was read out without its unit (2026-12-22). What is UTF-8 in the
    same file, as Puck adds it, is read as that."""
    if not isinstance(e, UnicodeDecodeError):
        raise e
    return e.object[e.start:e.end].decode("cp1252", "replace"), e.end


codecs.register_error(AS_SAVED, _old_letters)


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


def go_on(path: Path, heading: str, text: str, after: str = "") -> bool:
    """More of an entry that is already there, as its next paragraph. False where it isn't the last one in that
    file any more (then it needs an entry of its own). `after`: the end of it, for a note made since may be of the
    same minute, and what followed stood under that one (2026-12-22). Raises OSError like add_entry."""
    text = _escaped(text)
    with _lock:
        try:
            there = path.read_text(encoding="utf-8-sig", errors=AS_SAVED)
        except FileNotFoundError:
            return False
        entries = _ENTRY.split(there)[1:]
        if not text or not entries or entries[-1].partition("\n")[0].strip() != heading \
                or not entries[-1].strip().endswith(_escaped(after)):
            return False
        with open(path, "a", encoding="utf-8") as f:
            f.write(("" if there.endswith("\n") else "\n") + f"\n{text}\n")
            f.flush()
            os.fsync(f.fileno())
    return True


def add_kept(kept: Path) -> list[tuple[str, str]]:
    """What the notebook couldn't take when it was said (session.UNSAVED_NOTES) goes in now, each note in its own day
    under its own time, and out of that file. What still has to wait: [(when, text)], as last_entry() gives one."""
    waiting: list[tuple[str, str]] = []
    with _lock:
        try:
            rest, *notes = _KEPT.split(kept.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        for when, text in zip(notes[::2], notes[1::2]):
            text = text.strip()
            try:
                at = datetime.strptime(when, "%Y-%m-%d %H:%M")
                if text and not _is_there(text, at):
                    add_entry(text, at)
            except (OSError, ValueError):
                waiting.append((when, text))
        if len(waiting) < len(notes) // 2:
            rest = rest.strip() + "".join(f"\n## {when}\n\n{text}\n" for when, text in waiting)
            if rest:
                _write_whole(kept, rest)
            else:
                kept.unlink()
    return waiting


def _is_there(text: str, when: datetime) -> bool:
    """Written already, and then the power went before it was out of the file it waited in: never twice."""
    try:
        return (f"{when:%H:%M}", _escaped(text)) in {(e.heading, e.text) for e in read_day(day_file(when))[1]}
    except FileNotFoundError:
        return False


def is_day_file(path: Path) -> bool:
    """YYYY/YYYY-MM-DD.md, a day of the notebook. Other files kept in the folder aren't notes:
    the nightly puck-review/ reports, for one, must never come back as something they wrote."""
    return bool(m := _DAY.fullmatch(path.stem)) and path.parent.name == m.group(1)


# ---- Puck's lines on top of an entry (entries.py) ----

IN_SHORT, BY_PUCK = "**In short, by Puck:**", "**By Puck:**"


def parted(text: str) -> tuple[str, str]:
    """(Puck's lines on top of an entry, the words of the entry itself). The first are "" where there are none."""
    if not text.startswith((f"> {IN_SHORT}", f"> {BY_PUCK}")):
        return "", text
    lines = _LINE_END.split(text)
    n = next((i for i, line in enumerate(lines) if not line.startswith(">")), len(lines))
    return "\n".join(lines[:n]), "\n".join(lines[n:]).strip()


_TO_CHECK = "**To check:**"


def without_pucks(page: str, but_to_check: bool = False) -> str:
    """A day's page in their words: without the lines Puck put on top of an entry, for they say it all a second time, and
    aren't theirs to learn from. but_to_check: what Puck marked there as something to check stays, named as Puck's."""
    out, within = [], False
    for line in page.splitlines():
        within = line.startswith((f"> {IN_SHORT}", f"> {BY_PUCK}")) or within and line.startswith(">")
        if not within:
            out.append(line)
        elif but_to_check and _TO_CHECK in line:
            out.append(f"(Puck's remark, to check: {line.partition(_TO_CHECK)[2].strip()})")
    return "\n".join(out)


def pucks(block: str) -> dict:
    """What stands in the lines on top of an entry: {"title", "lines", "notes"}, the notes as [what, the rest] ("To
    check", "Put right", "Later")."""
    said: dict = {"title": "", "lines": [], "notes": []}
    for line in block.splitlines():
        if line.startswith(f"> {IN_SHORT}"):
            said["title"] = line.partition(IN_SHORT)[2].strip()
        elif (m := re.match(r">\s*- \*\*([^*:]+):\*\* (.+)", line)) is not None:
            said["notes"].append([m[1], m[2].strip()])
        elif not line.startswith(f"> {BY_PUCK}") and (text := re.sub(r"^>\s*(?:- )?", "", line).strip()):
            said["lines"].append(text)
    return said


def put_on_top(path: Path, index: int, sha: str, block: str, root: Path | None = None) -> None:
    """Puck's lines on top of one entry of a day, in place of those it had there ("": none). The words of the entry stay
    to the letter, so no earlier version is kept. Changed, Unreadable, OSError: as change_entry."""
    if any(not line.startswith(">") for line in block.splitlines()):
        raise ValueError("a line that would count as theirs")
    with _lock:
        parts = _ENTRY.split(_read_strict(path))
        chunks = parts[1:]
        if not 0 <= index < len(chunks) or _sha(chunks[index]) != sha:
            raise Changed(path.stem)
        old = chunks[index]
        end, heading, body = _line_end(old), _LINE_END.split(old, maxsplit=1)[0], old[len(_LINE_END.split(old, maxsplit=1)[0]):]
        blank = body[:len(body) - len(body.lstrip("\r\n"))]
        rest = body[len(blank):]
        if (was := parted(rest)[0]):
            for _ in was.split("\n"):
                m = _LINE_END.search(rest)
                rest = rest[m.end():] if m else ""
            rest = rest.lstrip("\r\n")
        if not rest.strip():
            raise Changed(path.stem)   # (no words of theirs under it: nothing to stand on top of)
        top = block.replace("\n", end) + 2 * end if block else ""
        chunks[index] = heading + (blank or 2 * end) + top + rest
        _write_whole(path, parts[0] + "".join(f"## {c}" for c in chunks))


def last_entry(root: Path | None = None) -> tuple[str, str] | None:
    """(when, text) of the newest entry, e.g. ("2026-12-09 14:32", "Spun the minipreps..."), from
    the day files only (YYYY/YYYY-MM-DD.md): other notes kept in the folder are left alone. Their words, without the
    lines of Puck's on top of them."""
    days = [p for p in (root or NOTEBOOK_DIR).glob("*/*.md") if is_day_file(p)]
    for path in sorted(days, reverse=True):
        entries = _ENTRY.split(path.read_text(encoding="utf-8-sig", errors=AS_SAVED))[1:]
        if entries:
            heading, _, body = entries[-1].partition("\n")
            return f"{path.stem} {heading.strip()}", parted(body.strip())[1]
    return None


def last_in_short(root: Path | None = None) -> tuple[str, list[str]] | None:
    """(when, the short version Puck put on top of it, and its remarks) of the newest entry, for reading them out. None
    without an entry; no lines where there is no short version (remarks alone are none)."""
    for path in days(root):
        if entries := read_day(path)[1]:
            said = pucks(parted(entries[-1].text)[0])
            lines = [said["title"], *said["lines"], *(f"{what}: {x}" for what, x in said["notes"])] if said["lines"] else []
            return f"{path.stem} {entries[-1].heading}", [x for x in lines if x]
    return None


# ---- reading a day whole, and changing one entry of it (the dashboard) ----

_HUM = r"(?:[Uu]m+|[Uu]h+|[Uu]hm+|[Ee]rm|[Hh]mm+)"   # (not "UM", "ER")
_HUM_FIRST = re.compile(rf"(^|[.!?]\s+)(?:{_HUM}\b[.,!?…]*\s+)+(\w+)")
_HUM_LAST = re.compile(rf"(?:^|(?<=[.!?]))\s*{_HUM}\b[.,!?…]*\s*$")
# (nor "a 0.2 um filter": right behind a number it is a unit)
_HUM_WITHIN = re.compile(rf"(?:,\s*|(?<!\d)\s+){_HUM}\b,?(?=[\s.!?;:])")


def aloud(text: str) -> str:
    """An entry as it is read back: without the "um" and "uh" it was dictated with, each of which was read out with care
    (2026-12-24). The notebook keeps every word."""
    text = _HUM_FIRST.sub(lambda m: m[1] + (m[2].capitalize() if m[2].islower() else m[2]), re.sub(r"\s+", " ", text.strip()))
    return _HUM_WITHIN.sub("", _HUM_LAST.sub("", text)).strip()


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
    """Of the entry's own words. Not of the blank lines behind it: they come with the next entry, and the day's last one,
    which nobody had touched, counted as changed as soon as anything else was noted. Nor of how the file ends its lines:
    no entry of a page saved on Windows could be changed at all, being read one way and written another (2026-12-22)."""
    return hashlib.sha256(_LINE_END.sub("\n", chunk.rstrip()).encode("utf-8")).hexdigest()[:16]


def _line_end(text: str) -> str:
    """How this text ends its lines, for what is put into it to end them the same way."""
    m = _LINE_END.search(text)
    return m[0] if m else "\n"


def _blank_line_behind(text: str) -> str:
    end = _line_end(text)
    return text if text.endswith(2 * end) else text.rstrip() + 2 * end


def day_of(day: date, root: Path | None = None) -> Path:
    return (root or NOTEBOOK_DIR) / f"{day:%Y}" / f"{day:%Y-%m-%d}.md"


def days(root: Path | None = None) -> list[Path]:
    """Every day of the notebook, newest first."""
    return sorted((p for p in (root or NOTEBOOK_DIR).glob("*/*.md") if is_day_file(p)), key=lambda p: p.stem,
                  reverse=True)


def read_day(path: Path) -> tuple[str, list[Entry]]:
    """(its title line, its entries). FileNotFoundError when there is no such day."""
    parts = _ENTRY.split(path.read_text(encoding="utf-8-sig", errors=AS_SAVED))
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


def write_list(path: Path, lines: list[str]) -> None:
    """A list that lies beside the days (reminders.md, usual.md): whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_whole(path, "\n".join(lines).rstrip("\n") + "\n")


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
                end, heading = _line_end(old), _LINE_END.split(old, maxsplit=1)[0]
                trailing = old[len(old.rstrip()):]
                chunks[index] = (heading + 2 * end + text.replace("\n", end)
                                 + (trailing if _LINE_END.search(trailing) else end))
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
    first, _, rest = p.read_bytes().decode("utf-8", errors="replace").partition("\n")   # (its lines ended as they were)
    try:
        about = json.loads(first.removeprefix("<!-- ").removesuffix(" -->"))
        index = int(about.get("index", 0))
    except (ValueError, TypeError, AttributeError):
        index = 0
    chunk = rest.removeprefix("## ").rstrip() + _line_end(rest)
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
        if index < len(chunks):
            chunk = _blank_line_behind(chunk)
        elif chunks:
            chunks[-1] = _blank_line_behind(chunks[-1])
        chunks.insert(index, chunk)
        _write_whole(path, _blank_line_behind(parts[0]) + "".join(f"## {c}" for c in chunks))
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
    """Entries with all of these words in them, wherever they are (case and line breaks aside): those that have them as
    they were typed, side by side, first. Newest day first in each: {day, index, heading, text}."""
    typed = " ".join(words.lower().split())
    together: list[dict] = []
    apart: list[dict] = []
    if not typed:
        return together
    for path in days(root):
        try:
            _, found = read_day(path)
        except OSError:
            continue
        for e in found:
            has = " ".join(f"{e.heading} {e.text}".lower().split())
            if typed in has:
                into = together
            elif all(word in has for word in typed.split()):
                into = apart
            else:
                continue
            into.append({"day": path.stem, "index": e.index, "heading": e.heading, "text": e.text})
            if len(together) >= most:
                return together
    return (together + apart)[:most]
