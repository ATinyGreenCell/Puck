"""Whether someone is talking to Puck now: said by the server in a file, for the night's jobs, which run apart from it.

The box's model answers one request at a time. A night job asking it for a draft (fixes/_night.py, skills/_draft.py)
holds it for a minute or two, and a question asked meanwhile waits behind that -- and someone may well talk to Puck at
two in the morning. So the server touches data/talking while a conversation is open (app.py: when one opens,
and every TOUCH_S while any is), and a job reading the model's answer looks at it between the pieces of that answer and
stops: leaving the stream makes the bridge stop the box (skills._draft.ask_model), and the job waits for a quiet box
(memory._wait_for_quiet) before it asks again.

Nothing of what is said is in the file: only when it was last touched.

A box lent to somebody's coding model (swap.py) is taken just the same: to the night's jobs that is a conversation, too.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from . import swap
from .config import DATA_DIR

PATH = DATA_DIR / "talking"
_REAL = PATH
TOUCH_S = 5.0      # how often the server touches it while a conversation is open
FRESH_S = 20.0     # older than this, the conversation is over (or the server is gone, and nobody is answered anyway)
LOOK_EVERY_S = 0.5  # how often a job reading an answer looks
GIVE_WAY_TIMES = 3  # a night job asks again after giving way at most this often, each time after a quiet box


class GaveWay(Exception):
    """A night job's question to the model, stopped because someone started talking to Puck. Not a RuntimeError:
    the handlers of a failed question must not take it for one, which would give the case up for the night."""


def _real_under_test(p: Path) -> bool:
    """The test suite runs real sessions and real voice channels: they must not tell the real night's jobs that someone
    is talking, nor write into the real data folder (tests/run.py looks whether any did). As trace.enabled()."""
    return p == _REAL and getattr(sys.modules.get("__main__"), "__package__", None) == "unittest"


def touch(path: Path | None = None) -> None:
    """A conversation is open: now."""
    p = path or PATH
    if _real_under_test(p):
        return
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
        os.utime(p)
    except OSError:
        pass   # (a full disk or a missing folder costs the night jobs their manners, never a conversation)


def clear(path: Path | None = None) -> None:
    """No conversation is open (the server starting, or the last one closing)."""
    p = path or PATH
    if _real_under_test(p):
        return
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass


def now(path: Path | None = None, at: float | None = None) -> bool:
    """Whether a conversation is open, as far as the server last said; or the box is lent."""
    if path is None and swap.now() is not None:
        return True
    try:
        touched = (path or PATH).stat().st_mtime
    except OSError:
        return False
    return (time.time() if at is None else at) - touched < FRESH_S


def wait_until_quiet(most_s: float = 900.0, every_s: float = 5.0, sleep=time.sleep) -> bool:
    """For a run asked for by hand (fixes try, --now): wait until nobody is talking to Puck, at most most_s. True if
    they stopped."""
    waited = 0.0
    while now():
        if waited >= most_s:
            return False
        sleep(every_s)
        waited += every_s
    return True


class Watch:
    """For a job reading a long answer: `check()` between its pieces raises GaveWay once someone is talking, looking at
    the file at most every LOOK_EVERY_S."""

    def __init__(self, path: Path | None = None, looks=lambda: time.monotonic()) -> None:
        self.path, self._clock, self._next = path, looks, 0.0

    def check(self) -> None:
        t = self._clock()
        if t < self._next:
            return
        self._next = t + LOOK_EVERY_S
        if now(self.path):
            raise GaveWay("someone is talking to Puck")
