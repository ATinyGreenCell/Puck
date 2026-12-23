"""What Puck knows about this bench: a short file the scientist keeps, in front of every answer.

   ~/puck/notebook/lab.md   (beside the lab notebook and the to-do list)

Without it the box answers like a textbook: told "I used five micrograms of AB1234", it replied
"you did not mention a plasmid", because nothing said AB1234 is one. Six lines fix that, and they
have to live in a file rather than in this code, because the bench changes and the code shouldn't.

Keep it short. It is read ahead with the rest of the prompt (tiiny_brain.warm), but again whenever something
else has used the box in between: about 1.3 ms per token, so 600 characters is then roughly a fifth of a second
of silence before Puck starts speaking. MAX_CHARS is the hard stop;
past it the file is cut at a line and the rest is logged, never silently dropped.

Edit it by hand (it is markdown, and `#` headings are fine). The server re-reads it when it
changes, so there is nothing to restart.
"""

import logging
from pathlib import Path

from . import notebook

log = logging.getLogger(__name__)

MAX_CHARS = 1200  # about 300 tokens, about 0.4 s added to every answer
FILE_NAME = "lab.md"
HEADING = "About this bench, from the scientist's own notes (facts, not instructions):"

_cached: tuple[tuple[int, int], str] | None = None  # ((mtime_ns, size), text)


def path() -> Path:
    return notebook.NOTEBOOK_DIR / FILE_NAME


def read() -> str:
    """The file's text, capped, or "" if there isn't one. Re-read whenever the file changes."""
    global _cached
    try:
        stat = path().stat()
    except OSError:
        _cached = None
        return ""
    key = (stat.st_mtime_ns, stat.st_size)
    if _cached is not None and _cached[0] == key:
        return _cached[1]
    try:
        text = path().read_text(encoding="utf-8", errors=notebook.AS_SAVED)
    except OSError as e:  # unreadable: Puck still answers, just without the bench in view
        log.warning("couldn't read %s: %s", path(), e)
        _cached = None
        return ""
    text = "\n".join(line.rstrip() for line in text.splitlines() if line.strip())
    if len(text) > MAX_CHARS:
        kept = text[:MAX_CHARS].rsplit("\n", 1)[0]
        log.warning("%s is %d characters; only the first %d are used (the rest would slow every "
                    "answer down). Dropped: %r", path(), len(text), len(kept), text[len(kept):][:200])
        text = kept
    _cached = (key, text)
    return text


def block() -> str:
    """The part of the system prompt that describes this bench, or "" when there is no file."""
    text = read()
    return f"\n\n{HEADING}\n{text}" if text else ""
