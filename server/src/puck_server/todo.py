"""Puck's to-do list: one plain markdown checklist beside the lab notebook, easy to read and edit
for people and for AIs (anything else in the file, headings or notes, is left alone).

    ~/puck/notebook/todo.md

    # To-do

    - [ ] Order more ampicillin (added 2026-12-09)
    - [x] Pour LB plates (added 2026-12-08, done 2026-12-09)

Said to Puck: "add order ampicillin to my to-do list", "what's on my to-do list?",
"cross off pour plates" / "cross off number 2", "remove X from my to-do list".
"""

import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from . import notebook
from .quickparse import normalize

HEADER = "# To-do\n"
_ITEM = re.compile(r"^(?P<lead>\s*[-*] \[)(?P<done>[ xX])(?P<mid>\] )(?P<text>.*?)\s*$")
_META = re.compile(r"\s*\((?:added|done)\b[^)]*\)\s*$")
_STOP_WORDS = {"the", "a", "an", "my", "to", "of", "for", "on", "in", "and", "some", "more", "it", "that",
               "this", "with", "from", "off", "up", "item", "thing", "task", "one", "1"}
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
             "eighth": 8, "ninth": 9, "tenth": 10, "last": -1}
_lock = threading.Lock()


def path() -> Path:
    return notebook.NOTEBOOK_DIR / "todo.md"


def _lines() -> list[str]:
    p = path()
    return p.read_text(encoding="utf-8-sig", errors="replace").splitlines() if p.exists() else []


def _write(lines: list[str]) -> None:
    """Atomically: a crash mid-write never leaves half a list."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines).rstrip("\n") + "\n"
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".todo-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _open_items(lines: list[str]) -> list[tuple[int, str]]:
    """(line number, item text without its dates) of every unchecked item, in file order."""
    out = []
    for i, line in enumerate(lines):
        m = _ITEM.match(line)
        if m and m["done"] == " ":
            out.append((i, _META.sub("", m["text"]).strip()))
    return out


def clean(text: str) -> str:
    """What was said, as a list item: no trailing punctuation, first letter capital."""
    text = re.sub(r"\s+", " ", text).strip(" .,;:!?-\"'")
    return text[:1].upper() + text[1:]


def open_items() -> list[str]:
    with _lock:
        return [text for _, text in _open_items(_lines())]


def items() -> list[dict]:
    """Every item, open and done, in file order: {text, done, dates} (dates as the file says them: "added 2026-12-09,
    done 2026-12-10"). For the dashboard, which shows the done ones too."""
    out = []
    with _lock:
        for line in _lines():
            if m := _ITEM.match(line):
                meta = _META.search(m["text"])
                out.append({"text": _META.sub("", m["text"]).strip(), "done": m["done"] != " ",
                            "dates": meta.group(0).strip()[1:-1] if meta else ""})
    return out


def add(text: str, when: datetime | None = None) -> int:
    """Add an item; returns how many open items there are now."""
    item = clean(text)
    if not item:
        raise ValueError("empty to-do")
    when = when or datetime.now()
    with _lock:
        lines = _lines() or [HEADER.rstrip("\n"), ""]
        lines.append(f"- [ ] {item} (added {when:%Y-%m-%d})")
        _write(lines)
        return len(_open_items(lines))


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP_WORDS}


def find(query: str) -> tuple[str, list[str]]:
    """Which open item `query` means: ("one", [item]), ("several", items), or ("none", [])."""
    items = open_items()
    q = normalize(query).lower().strip(" .,!?")
    n = None
    m = re.fullmatch(r"(?:the\s+)?(?:number\s+|item\s+|#\s*)?(?P<n>\d+)(?:st|nd|rd|th)?(?:\s+(?:one|1))?", q)
    if m:
        n = int(m["n"])
    elif m := re.fullmatch(r"(?:the\s+)?(?P<word>" + "|".join(_ORDINALS) + r")(?:\s+(?:one|1|item|thing))?", q):
        n = _ORDINALS[m["word"]]
    if n is not None:  # "number 2", "the first one", "the last one": as read out
        if n == -1:
            n = len(items)
        return ("one", [items[n - 1]]) if 1 <= n <= len(items) else ("none", [])
    want = _words(query)
    if not want:
        return "none", []
    scored = []
    for item in items:
        have = _words(item)
        overlap = len(want & have)
        if overlap:
            scored.append((overlap / len(want), overlap / max(len(have), 1), item))
    if not scored:
        return "none", []
    scored.sort(reverse=True)
    best = [s for s in scored if s[:2] == scored[0][:2]]
    if scored[0][0] < 0.5:
        return "none", []
    if len(best) > 1:
        return "several", [s[2] for s in best]
    return "one", [scored[0][2]]


def complete(item: str, when: datetime | None = None) -> bool:
    """Check off the first open item with exactly this text (as returned by find)."""
    when = when or datetime.now()
    with _lock:
        lines = _lines()
        for i, text in _open_items(lines):
            if text == item:
                m = _ITEM.match(lines[i])
                meta = _META.search(m["text"])
                dates = meta.group(0).strip()[1:-1] + ", " if meta else ""
                lines[i] = f"{m['lead']}x{m['mid']}{text} ({dates}done {when:%Y-%m-%d})"
                _write(lines)
                return True
    return False


def remove(item: str) -> bool:
    """Delete the first open item with exactly this text."""
    with _lock:
        lines = _lines()
        for i, text in _open_items(lines):
            if text == item:
                del lines[i]
                _write(lines)
                return True
    return False
