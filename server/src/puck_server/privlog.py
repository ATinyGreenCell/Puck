"""Puck's own log: everything the server writes down goes to its own private files, and nothing anyone said goes
to the system's journal.

    data/log/2026-12-20.jsonl     one log line a line, in journalctl's JSON (review.py reads it like the journal)

Why its own files: what was said to Puck has to be deletable for good, one exchange at a time (forget.py), and a
line can't be taken out of the system journal -- only whole files, of every service on the machine at once. So the
journal gets each line's shape with the words left out ("heard 2.1s of speech at -36 dBFS: …"): enough to see that
Puck is up and what it is doing. What was said goes here, readable by this user only, for PUCK_LOG_DAYS days (30).
PUCK_JOURNAL_DETAIL=full writes everything to the journal as before; deletion can't promise the journal then.

Each line written while a turn is going on carries that turn's id (TURN, set by the session as it starts to listen),
so one exchange's lines can be found, and taken out, by its id.
"""

import contextvars
import fcntl
import functools
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

from .config import DATA_DIR

LOG_DIR = DATA_DIR / "log"
RESET_FILE = DATA_DIR / "reset.json"   # when Puck's memory was last reset (forget.py), no words: reset_at()
TURN: contextvars.ContextVar[str | None] = contextvars.ContextVar("puck_turn", default=None)
DEVICE: contextvars.ContextVar[str | None] = contextvars.ContextVar("puck_device", default=None)   # whose turn it is
# The address of whoever is being answered, until they show that they are a paired device (app._strangers sets it).
# Anybody at home can have Puck write lines, of any length and as often as they like -- a config check, an odd message
# in a voice channel -- and filled its disk in minutes (2026-12-22). So each address has so many a minute (a question
# and its answer are about ten), and nobody's take the place of those of a device that is really there.
STRANGER: contextvars.ContextVar[str | None] = contextvars.ContextVar("puck_stranger", default=None)
MOST_LINES = 200
MOST_CHARS = 4000   # of one of them


def carried(fn: Callable) -> Callable:
    """`fn`, to be called once on another thread, with the turn it is called for: a thread knows of none, so what the
    recognizers write in the log, words and all, didn't say whose it was, and when that exchange was deleted it could
    only be looked for by its words (2026-12-22)."""
    return functools.partial(contextvars.copy_context().run, fn)


# Held (shared) by each nightly job while it runs: a reset waits for none. None: beside the log folder, so whatever
# moves the log moves it too (a test's temporary folder: the suite had made it in the real data folder).
NIGHTLY_LOCK: Path | None = None


def nightly_lock() -> Path:
    return NIGHTLY_LOCK or LOG_DIR.parent / ".nightly-running"
LOCK_NAME = ".lock"   # held while a line is written, and by forget.py while it rewrites a day's file


def keep_days() -> int:
    try:
        return max(1, int(os.environ.get("PUCK_LOG_DAYS") or 30))
    except ValueError:
        return 30


def journal_detail() -> str:
    """"words-free" (the default) or "full"."""
    return "full" if os.environ.get("PUCK_JOURNAL_DETAIL", "").strip().lower() == "full" else "words-free"


def path(day: date, folder: Path | None = None, stream: str = "server") -> Path:
    """The server's lines are the day's file; the nightly jobs' have their own beside it, so that the review, which
    makes the day's exchanges out of the server's lines, never takes a job's for the server's."""
    return (folder or LOG_DIR) / (f"{day:%Y-%m-%d}.jsonl" if stream == "server" else f"{stream}-{day:%Y-%m-%d}.jsonl")


def setup(console: logging.Formatter, stream: str = "server", level: int = logging.INFO) -> None:
    """Logging for one of Puck's programs: everything in Puck's own log, and to the console (the system journal,
    under systemd) the lines without their words, unless PUCK_JOURNAL_DETAIL=full."""
    to_console = logging.StreamHandler()
    to_console.setFormatter(console if journal_detail() == "full" else WordsFree())
    to_console.addFilter(not_too_many)
    mine = PrivateLog(stream=stream)
    mine.setFormatter(_Whole("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))
    logging.basicConfig(level=level, handlers=[to_console, mine], force=True)
    uncaught_through_here()
    if stream == "nightly":
        nightly_running()


def uncaught_through_here() -> None:
    """An exception nothing caught, in a thread, in the main thread, or one Python couldn't raise (in a __del__):
    into this log like any other line -- whole in Puck's own, words-free in the journal. Python's own hooks print the
    traceback to stderr, which is the system journal, and its last line is the exception's message, which can quote
    anything said: a plain thread's ValueError put "...the Rivera isolate on the gel tonight" there (2026-12-21).
    (asyncio's own were already logged: "Task exception was never retrieved" comes through WordsFree.)"""
    import sys
    log = logging.getLogger("puck_server.uncaught")

    def in_a_thread(args) -> None:
        if args.exc_type is SystemExit:
            return
        log.error("an exception nothing caught, in the thread %s", getattr(args.thread, "name", "?"),
                  exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    def in_the_main_thread(kind, value, tb) -> None:
        log.critical("an exception nothing caught", exc_info=(kind, value, tb))

    def unraisable(u) -> None:
        log.error("%s %r", u.err_msg or "an exception that couldn't be raised", u.object,
                  exc_info=(u.exc_type, u.exc_value, u.exc_traceback) if u.exc_type is not None else None)
    threading.excepthook, sys.excepthook, sys.unraisablehook = in_a_thread, in_the_main_thread, unraisable


_lines: dict[str, int] = {}   # a stranger's address -> how many this minute, which began at:
_minute = 0.0


def not_too_many(record: logging.LogRecord) -> bool:
    """A handler's filter: not a stranger's line beyond MOST_LINES a minute. (Each line is counted once, for both.)"""
    global _minute
    if (who := STRANGER.get()) is None:
        return True
    if not hasattr(record, "kept"):
        if (now := time.monotonic()) - _minute >= 60:
            _minute = now
            _lines.clear()
        n = _lines[who] = _lines.get(who, 0) + 1
        record.kept = n <= MOST_LINES
        if n == MOST_LINES + 1:
            logging.getLogger(__name__).warning(
                "over %d lines in a minute from %s, which hasn't shown that it is a paired device: no more of them "
                "are written until the next", MOST_LINES, who, extra={"kept": True})
    return record.kept


_nightly: int | None = None


def nightly_running() -> None:
    """This process is a nightly job, for as long as it runs: a reset (forget.py) doesn't start while one is -- it
    would write back what it read before the reset. A shared lock, held until the process ends."""
    global _nightly
    if _nightly is not None:
        return
    try:
        lock = nightly_lock()
        lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _nightly = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(_nightly, fcntl.LOCK_SH)
    except OSError:
        _nightly = None


class _Whole(logging.Formatter):
    """As the journal had it (app.OneLine): one line, whatever is in it, a traceback after it."""

    def formatMessage(self, record: logging.LogRecord) -> str:
        record.message = re.sub(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]",
                                lambda m: repr(m[0])[1:-1], record.message)
        return super().formatMessage(record)


class Locked:
    """The folder's lock, for a writer here and for forget.py rewriting a file: a line appended to a file that is
    being rewritten would be lost, or worse, kept in the copy being deleted."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.fd: int | None = None

    def __enter__(self) -> "Locked":
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.fd = os.open(self.folder / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc) -> None:
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


class PrivateLog(logging.Handler):
    """Every record, whole, in the day's file. The file is opened again when it isn't the one on disk any more:
    forget.py rewrites a day without some lines, and a handle kept on the old file would go on writing into the
    copy that was deleted -- and keep what was deleted on the disk for as long as the server runs."""

    def __init__(self, folder: Path | None = None, stream: str = "server") -> None:
        super().__init__()
        self.addFilter(not_too_many)
        self.folder = folder or LOG_DIR
        self.stream = stream
        self._out: tuple[date, int, int] | None = None   # (day, fd, inode)
        self._io = threading.Lock()
        self._pruned: date | None = None

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = self.format(record)
            entry = {"__REALTIME_TIMESTAMP": str(int(record.created * 1_000_000)), "_PID": str(record.process),
                     "MESSAGE": text if STRANGER.get() is None else text[:MOST_CHARS]}
            turn = getattr(record, "turn", None) or TURN.get()
            if turn:
                entry["turn"] = turn
                if device := DEVICE.get():
                    entry["device"] = device   # (which device the turn was on: forget.py deletes only the asker's)
            line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
            day = date.fromtimestamp(record.created)
            with self._io, Locked(self.folder):
                fd = self._fd(day)
                append_line(fd, line)
            if self._pruned != day:
                self._pruned = day
                prune(self.folder)
        except Exception:  # noqa: BLE001 -- logging must never take the server down
            self.handleError(record)

    def handleError(self, record: logging.LogRecord) -> None:
        """logging's own prints the record's message and its arguments -- the words -- to stderr, which is the system
        journal: when this file can't be written (a full disk), every line said would have gone there instead.
        Only what went wrong is said."""
        if logging.raiseExceptions:
            import sys
            kind = sys.exc_info()[0]
            try:
                sys.stderr.write(f"Puck's own log couldn't be written ({kind.__name__ if kind else 'unknown'}): "
                                 f"a line of {record.name} was lost\n")
            except Exception:  # noqa: BLE001
                pass

    def _fd(self, day: date) -> int:
        p = path(day, self.folder, self.stream)
        if self._out is not None:
            d, fd, ino = self._out
            try:
                same = d == day and os.stat(p).st_ino == ino
            except OSError:
                same = False
            if same:
                return fd
            os.close(fd)
            self._out = None
        fd = os.open(p, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)   # (read: how its last line ended)
        self._out = (day, fd, os.fstat(fd).st_ino)
        return fd

    def close(self) -> None:
        """The file let go of: a handle kept open would keep a copy forget.py has replaced readable through it."""
        with self._io:
            if self._out is not None:
                os.close(self._out[1])
                self._out = None
        super().close()


def append_line(fd: int, line: bytes) -> None:
    """One whole line at the end of a file, however many writes it takes. A line left cut short before it (a crash, a
    disk that filled up) gets its line break first: else this one is glued onto it, and neither can be read -- nor
    found, by forget.py, to be deleted."""
    try:
        end = os.fstat(fd).st_size
        if end and os.pread(fd, 1, end - 1) != b"\n":
            line = b"\n" + line
    except OSError:   # (opened write-only: then nothing can be told, and the line goes as it is)
        pass
    view = memoryview(line)
    while view:
        view = view[os.write(fd, view):]


def older(days: int, folder: Path | None = None, today: date | None = None) -> list[Path]:
    """The files that go when the log is kept for so many days."""
    oldest = (today or date.today()) - timedelta(days=days)
    out = []
    for p in sorted((folder or LOG_DIR).glob("*.jsonl")):
        try:
            if date.fromisoformat(p.stem[-10:]) < oldest:
                out.append(p)
        except ValueError:
            continue
    return out


def prune(folder: Path | None = None, today: date | None = None) -> list[Path]:
    """Days older than PUCK_LOG_DAYS are deleted (the record and the review have read them long before)."""
    gone = []
    for p in older(keep_days(), folder, today):
        try:
            p.unlink()
        except OSError:
            continue
        gone.append(p)
    return gone


class WordsFree(logging.Formatter):
    """For the system journal: the line as it was written in the code, with what was filled into it left out.
    What was heard, said or searched for is always filled in ("heard %.1fs ...: %r"), never part of the line itself
    (test_privlog checks every log call in the server for that). A traceback becomes the name of the exception: its
    message can quote anything."""

    def format(self, record: logging.LogRecord) -> str:
        msg = str(record.msg)
        if record.args:
            msg = _FIELDS.sub("…", msg)
        else:
            # Made into one string before it came here -- asyncio's "Task exception was never retrieved ...
            # exception=ValueError("invalid literal for int() with base 10: '<what was said>'")", or any library's:
            # what is quoted in it, and the search in an address, is left out as well.
            msg = _URL_QUERY.sub(r"\1?…", _QUOTED.sub("…", msg))
        msg = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", msg)
        line = f"{time.strftime('%H:%M:%S', time.localtime(record.created))} {record.levelname:<7} {record.name}: {msg}"
        if record.exc_info and record.exc_info[0] is not None:
            line += f" [{record.exc_info[0].__name__}: see Puck's own log]"
        return line


# A %-style field: %s, %r, %.1f, %5.2f, %-7s, %(name)s, %d ... ("%%" is a percent sign, kept as one).
_FIELDS = re.compile(r"%(?:\([^)]*\))?[-#0 +]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[diouxXeEfFgGcrsa]")
# Quoted, as repr() and exception messages quote what they were given (with its escapes); and the part of an address
# after "?", where a search's words go.
_QUOTED = re.compile(r"""(?<!\w)[bBrRuUfF]{0,2}(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""", re.S)   # (b'', r'' too; not "can't")
_URL_QUERY = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s?'\"<>]*)\?[^\s'\"<>]*", re.I)


def reset_at() -> "datetime | None":
    """When Puck's memory was last reset (forget.py --reset): what the logs and the journal hold from before it is
    nobody's to read again -- the nightly review and memory leave it out, or a reset would be undone the next night
    from a journal that still has the words. None: never."""
    from datetime import datetime, timedelta
    try:
        at = datetime.fromisoformat(json.loads(RESET_FILE.read_text(encoding="utf-8"))["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if at > datetime.now() + timedelta(days=1):   # (made under a clock that was wrong: obeyed, it would hide every day)
        logging.getLogger(__name__).warning("the reset mark %s is dated after now: not obeyed, until the clock is past it",
                                            RESET_FILE.name)
        return None
    return at


def read_lines(day: date, folder: Path | None = None, stream: str = "server") -> list[dict]:
    """The day's entries; [] when there are none. A damaged line is left out."""
    try:
        raw = path(day, folder, stream).read_bytes()
    except OSError:
        return []
    out = []
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("MESSAGE"), str):
            out.append(e)
    return out


def main(argv: list[str] | None = None) -> int:
    """python -m puck_server.privlog [--since SECONDS] [--day YYYY-MM-DD] [--follow] [--nightly]: the log, as lines."""
    import argparse
    import sys
    p = argparse.ArgumentParser(prog="python -m puck_server.privlog", description="Puck's own log, as lines.")
    p.add_argument("--day", help="YYYY-MM-DD (default: today)")
    p.add_argument("--since", type=float, help="only the last so many seconds")
    p.add_argument("--follow", "-f", action="store_true", help="and keep printing new lines")
    p.add_argument("--nightly", action="store_true", help="the nightly jobs' log instead of the server's")
    p.add_argument("--turn", help="only the lines of this exchange (its id, from the rich log)")
    args = p.parse_args(argv)
    day = date.fromisoformat(args.day) if args.day else date.today()
    stream = "nightly" if args.nightly else "server"
    since = (time.time() - args.since) * 1e6 if args.since else 0

    def show(e: dict) -> None:
        if int(e.get("__REALTIME_TIMESTAMP") or 0) >= since and (not args.turn or e.get("turn") == args.turn):
            print(e["MESSAGE"], flush=True)

    for e in read_lines(day, stream=stream):
        show(e)
    if args.follow:
        p = path(day, stream=stream)
        seen = p.stat().st_size if p.exists() else 0
        while True:
            time.sleep(0.5)
            if p.exists() and p.stat().st_size < seen:   # rewritten (forget.py): go on from its end
                seen = p.stat().st_size
            elif p.exists():
                with open(p, "rb") as f:
                    f.seek(seen)
                    for line in f.read().splitlines():
                        try:
                            show(json.loads(line))
                        except (ValueError, KeyError):
                            pass
                    seen = f.tell()
            # Past midnight there is a new file. Yesterday's stays as it is, and was watched for ever (2026-12-22).
            if not args.day and (today := path(date.today(), stream=stream)) != p and today.exists():
                p, seen = today, 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
