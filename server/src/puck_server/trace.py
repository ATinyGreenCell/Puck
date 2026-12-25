"""The rich log: every exchange whole, for finding out what went wrong and for making Puck better.

    data/rich/2026-12-20.jsonl        one exchange a line: what was heard, the recording's name, what it was taken
                                      for, everything the model was shown and what it wrote back, every search and
                                      what came of it, every page found, what was said, and how long each part took
    data/rich/prompts/<id>.txt        the system prompts those exchanges point to, each kept once

**It stays on this machine.** Nothing here is ever sent anywhere; only you can read it (it is yours, and readable by
your user alone). It is there for you: give a day of it to a coding assistant of your own, and it can see exactly
why Puck answered as it did. PUCK_RICH_LOG=off keeps none of it; forget.py deletes any of it, and checks.

A trace starts when the session starts to listen (begin), and everything that happens in that turn adds to it,
from wherever it happens, through the context it runs in (CURRENT): the session, the brain, the searches. It is
written when the turn is over (finish).
"""

import contextvars
import hashlib
import json
import logging
import os
import secrets
import sys
import threading
import time
import weakref
from datetime import datetime
from pathlib import Path

from . import privlog
from .config import DATA_DIR

RICH_DIR = DATA_DIR / "rich"
CURRENT: contextvars.ContextVar["Trace | None"] = contextvars.ContextVar("puck_trace", default=None)
MAX_BYTES = 400_000          # one exchange at most; a page or a prompt beyond that is cut, and says so
MAX_TEXT = 40_000            # one field at most
# A turn's own words and what it did (Trace.private keeps only these): what was heard and said, how it was understood
OWN_KINDS = frozenset({"listen", "heard", "dictated", "typed", "audio", "understood", "say", "end", "cut"})
_write = threading.Lock()
_going_on: "weakref.WeakSet[Trace]" = weakref.WeakSet()   # (only_own_words)


def enabled() -> bool:
    setting = os.environ.get("PUCK_RICH_LOG", "").strip().lower()
    if not setting and _under_test():
        return False   # the test suite runs real sessions: their exchanges are nobody's, and not for data/rich
    return setting not in ("0", "off", "no", "false")


def _under_test() -> bool:
    main = sys.modules.get("__main__")
    return getattr(main, "__package__", None) == "unittest"


def new_id(now: float | None = None) -> str:
    """When it began, and a few random letters: sortable, and nothing of what was said."""
    return f"{datetime.fromtimestamp(now or time.time()):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"


class Trace:
    def __init__(self, device: str, session: str, via: str = "") -> None:
        self.started = time.time()
        self.id = new_id(self.started)
        self.device, self.session, self.via = device, session, via
        self.events: list[dict] = []
        self.done = False
        self._size = 0
        self._own_only = False   # private(): what this turn was shown or found is left out
        self.questions: dict[str, str] = {}   # what the model was shown -> the question in it (asked())
        _going_on.add(self)

    def add(self, kind: str, **fields) -> None:
        """Never raises: the rich log must not cost anyone an answer (a numpy number once did, in a test)."""
        if self.done or (self._own_only and kind not in OWN_KINDS):
            return
        try:
            self._add(kind, fields)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).debug("couldn't add %s to the trace", kind, exc_info=True)

    def _add(self, kind: str, fields: dict) -> None:
        event = {"t": round(time.time() - self.started, 3), "kind": kind,
                 **{k: _short(_plain(v)) for k, v in fields.items() if not _empty(v)}}
        size = len(json.dumps(event, ensure_ascii=False, default=str))
        if self._size + size > MAX_BYTES:
            if not any(e["kind"] == "cut" for e in self.events):
                self.events.append({"t": event["t"], "kind": "cut", "why": f"over {MAX_BYTES} bytes"})
            return
        self._size += size
        self.events.append(event)

    def private(self) -> None:
        """Only this turn's own words, and nothing it was shown: the turn that deletes an exchange for good
        (forget.py). Its line is written after the check, and a reply made for it during a pause ("Delete... it for
        good") was shown the whole conversation, the deleted exchange in it."""
        self._own_only = True
        self.events = [e for e in self.events if e.get("kind") in OWN_KINDS]

    def heard_anything(self) -> bool:
        return any(e["kind"] in ("heard", "dictated", "typed") for e in self.events)

    def finish(self, folder: Path | None = None) -> Path | None:
        """Written once, and only an exchange with something heard in it (a tap and nothing said is no exchange)."""
        if self.done:
            return None
        self.done = True
        if privlog.TURN.get() == self.id:   # (in this turn's own context: nothing logged after it is part of it)
            privlog.TURN.set(None)
            privlog.DEVICE.set(None)
        # (the simulator's are tests, not anyone's exchanges: kept out, as from the record and the memory)
        if not enabled() or not self.heard_anything() or self.device.startswith("sim:"):
            return None
        record = {"id": self.id, "at": datetime.fromtimestamp(self.started).isoformat(timespec="seconds"),
                  "device": self.device, "session": self.session, "via": self.via, "events": self.events}
        folder = folder or RICH_DIR
        line = (json.dumps(record, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        to = folder / f"{datetime.fromtimestamp(self.started):%Y-%m-%d}.jsonl"
        try:
            with _write, privlog.Locked(folder):
                fd = os.open(to, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
                try:
                    privlog.append_line(fd, line)   # (whole, and never glued onto a line cut short before it)
                finally:
                    os.close(fd)
        except OSError as e:
            logging.getLogger(__name__).warning("couldn't keep the exchange in the rich log: %s", e)
            return None
        return to


def _empty(v) -> bool:
    return v is None or (isinstance(v, (str, bytes, list, tuple, dict, set)) and len(v) == 0)


def _plain(v):
    """numpy's numbers as Python's (json can't take them, and comparing them to [] is an error)."""
    if hasattr(v, "item") and not isinstance(v, (str, bytes)) and getattr(v, "shape", None) == ():
        return v.item()
    return v


def _short(v):
    if isinstance(v, str) and len(v) > MAX_TEXT:
        return v[:MAX_TEXT] + f"… [{len(v) - MAX_TEXT} more characters left out]"
    return v


def begin(device: str, session: str, via: str = "") -> Trace:
    """A new turn: the one before it in this context is finished first, if nothing finished it."""
    if (old := CURRENT.get()) is not None and not old.done:
        old.finish()
    t = Trace(device, session, via)
    go_on_with(t)
    return t


def go_on_with(t: Trace) -> None:
    """What happens in this context from here on is part of that turn."""
    CURRENT.set(t)
    privlog.TURN.set(t.id)
    privlog.DEVICE.set(t.device)   # (on its lines with its id: which device it was said to, known, never guessed)


def only_own_words() -> None:
    """Something is being deleted for good (forget.strip_conversations), and every turn going on now may have been shown
    it. Their lines are written when they end, after the check: only their own words go into them (Trace.private)."""
    for t in list(_going_on):
        if not t.done:
            t.private()


def current() -> Trace | None:
    t = CURRENT.get()
    return t if t is not None and not t.done else None


def add(kind: str, **fields) -> None:
    """To the turn going on, if there is one; nothing otherwise (a read ahead, the nightly jobs)."""
    if (t := current()) is not None:
        t.add(kind, **fields)


def prompt_ref(text: str, folder: Path | None = None) -> str:
    """A system prompt, kept once under its fingerprint; the exchanges say which one they were shown."""
    fp = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    if enabled():
        where = (folder or RICH_DIR) / "prompts"
        p = where / f"{fp}.txt"
        if not p.exists():
            try:
                where.mkdir(parents=True, exist_ok=True, mode=0o700)
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
            except FileExistsError:
                pass
            except OSError as e:
                logging.getLogger(__name__).warning("couldn't keep a prompt for the rich log: %s", e)
    return fp


def asked(shown: str, question: str) -> None:
    """The model is shown a question with something added to it -- what was said just before it ("look that up"),
    its thoughts so far: the rich log keeps the two apart ("content" and "added"), so what was added is never taken
    for that exchange's own words (forget.py deletes an exchange from what others were shown of it)."""
    if (t := current()) is not None and shown != question and shown.startswith(question):
        t.questions[shown] = question


def messages(msgs: list[dict], theirs: bool = False) -> list[dict]:
    """What the model was shown, as kept: each system message by its fingerprint, the rest whole, and a question
    with something added to it (asked()) as the question and what was added, apart. `theirs`: a skill wrote the system
    message, and may have put what was said into it. Kept whole, it is deleted with its exchange; the prompts' folder
    is for Puck's own instructions, which nobody's words go into."""
    out = []
    questions = t.questions if (t := current()) is not None else {}
    for m in msgs:
        if m.get("role") == "system" and isinstance(m.get("content"), str) and not theirs:
            out.append({"role": "system", "prompt": prompt_ref(m["content"])})
            continue
        kept = {k: v for k, v in m.items() if k in ("role", "content", "query", "found", "own")}
        if isinstance(content := kept.get("content"), str) and content in questions:
            kept["content"], kept["added"] = questions[content], content[len(questions[content]):]
        out.append(kept)
    return out


class WarningsToTrace(logging.Handler):
    """What went wrong during a turn is part of it: every warning and error logged while it goes on."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if (t := current()) is not None:
                t.add("log", level=record.levelname, logger=record.name, message=record.getMessage())
        except Exception:  # noqa: BLE001
            self.handleError(record)

    def handleError(self, record: logging.LogRecord) -> None:
        """Nothing to stderr (the system journal): logging's own would print the message's arguments, the words."""


def begun_with(days: int = 21, most: int = 40) -> list[str]:
    """The first sentences of Puck's answers that were said on two or more of the last days, the most said first."""
    on: dict[str, set[str]] = {}
    said: dict[str, int] = {}
    if not RICH_DIR.is_dir():
        return []
    for p in sorted(RICH_DIR.glob("[0-9]*.jsonl"))[-days:]:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                first = next((e["text"] for e in json.loads(line)["events"] if e.get("kind") == "say"), "")
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if isinstance(first, str) and 0 < len(first) <= 200:
                on.setdefault(first, set()).add(p.stem)
                said[first] = said.get(first, 0) + 1
    return sorted((t for t in on if len(on[t]) > 1), key=lambda t: -said[t])[:most]
