"""What a command writes that runs with `build` in front (build.py): it is passed on to where it was to go, and Puck gets the end of
it, and the lines that say what went wrong.

That is done by a process of its own, the Scribe. The command keeps the terminal itself: only its outputs come by here. Where one of
them is a terminal, the command gets a screen instead, which is a terminal too, as big as theirs and set like it. So it writes in
colour, and draws its progress. Anything else is a pipe.
"""

from __future__ import annotations

import codecs
import contextlib
import errno
import fcntl
import functools
import json
import logging
import os
import pty
import re
import select
import signal
import socket
import stat
import termios
import time
from collections import deque
from dataclasses import asdict, replace

from . import builds
from .builds import WRONG, Build, _family, _stat
from .record import write_private

log = logging.getLogger(__name__)

LINES, LONGEST = 60, 300   # of what one wrote its last lines are kept, and this much of each (and of what says what went wrong: WRONG)
WRITE_EVERY_S = 5.0      # while it runs, when there is something new
BEAT_S = 60.0            # ...and when there isn't: how late it can be known when one was cut off
HANGS_S = 20.0           # a terminal that takes nothing for this long (a laptop asleep, Ctrl-S) isn't waited for: the command goes on...
KEEPS = 4 << 20          # ...and so much of what it writes is kept for when that takes something again
MISSING = b"\r\nbuild: something is missing here. The end of it: build --log\r\n"
A_WAIT_S = 0.05          # for room on the screen
A_MOMENT_S = 0.01        # half a line waits so long for the rest of it: beside others that write there (`make -j`) it stays in one piece


# ---- what it writes ----

_ESCAPES = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|"
                      r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)?|[PX^_][^\x1b]*(?:\x1b\\)?|[()#%][0-9A-Za-z]|[ -~])")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def plain(raw: str) -> str:
    """A line as it stood on the screen in the end: no colours, and of a progress that was drawn over itself the last."""
    line = _ESCAPES.sub("", raw)
    if "\r" in line:
        line = next((s for s in reversed(line.split("\r")) if s.strip()), "")
    while "\b" in line:
        shorter = re.sub(r"[^\b]\x08", "", line).lstrip("\b")
        line = shorter if shorter != line else line.replace("\b", "")
    return _CONTROL.sub("", line.replace("\t", "    ")).rstrip()


# A line that says what went wrong: a compiler's, a linker's, make's, a test runner's, a traceback's last.
_SAYS_WRONG = re.compile(
    r"(?:^|[\s:\])(-])(?:fatal )?error(?:\[\w+\]| [A-Z]{1,4}\d+)?\s*[:!]|\bCMake Error\b|"
    r"^\s*[\w.]*(?:Error|Exception|Exit|Interrupt)(?:: |$)|^E {2,}\S|^\S+: \*\*\* (?!\[)|"
    r"undefined reference|multiple definition of|cannot find -l|No such file or directory|(?:command|: ?\d*:? ?\S{1,80}:) not found|"
    r"couldn't run |Permission denied|No space left|panicked at|Segmentation fault|\(core dumped\)|Assertion\b.*\bfailed|"
    r"^(?:.*: )?Killed\b|^(?:FAILED|FAIL|ERROR)\b[: ]|^--- FAIL|^not ok\b|^\s*[\u2717\u2718\u00d7\u25cf] |"
    r"^\.{0,2}/?[\w./+-]+\.\w{1,5}:\d+:(?:\d+:)? (?!warning|note|info|remark)", re.I)
# ...and one that only says that something did.
_IN_CONSEQUENCE = re.compile(r"^(?:g?make(?:\[\d+\])?: \*\*\* \[|collect2: |npm (?:ERR!|error) |ninja: build stopped|FAILED: |FAILED \(|"
                             r"error: (?:could not compile|aborting due to|test failed|process didn't exit)|\*\*\* \[)", re.I)
_ITS_PLACE = re.compile(r"^\s*--> (?P<path>\S+?):(?P<line>\d+)(?::\d+)?\s*$")               # (Rust's, in the line below)
_IN_FILE = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+)')                     # (Python's, above it)
_SAYS_WHERE = re.compile(r"\.\w{1,5}[:(]\d+")
# Each of the first, the third and the fourth has one of these in it, or a place. To look for these is quick, and for a thousand
# lines at once: with the patterns alone, a million lines took 12 s longer (a review, 2026-12-31).
_WORDS = ("error", "exception", "exit", "interrupt", "e  ", "***", "undefined reference", "multiple definition of", "cannot find -l",
          "no such file", "not found", "couldn't run ", "permission denied", "no space left", "panicked at", "segmentation fault",
          "core dumped", "assertion", "killed", "fail", "not ok", "\u2717", "\u2718", "\u00d7", "\u25cf", "--> ", 'file "')
_PLACE = re.compile(r"\.\w{1,5}:\d")


def _may_say(text: str) -> bool:
    low = text.lower()
    return any(word in low for word in _WORDS) or _PLACE.search(text) is not None


class Ear:
    """What is worth keeping of what a command writes: its last lines, and the first ones that say what went wrong."""

    def __init__(self) -> None:
        self._decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        self._open = ""   # the line that isn't at its end yet
        self.lines: deque[str] = deque(maxlen=LINES)
        self.wrong: list[str] = []
        self.fresh = False
        self._in_file = ""

    def hear(self, data: bytes) -> None:
        text = self._open + self._decode(data)
        *whole, self._open = text.split("\n")
        self._open = self._open[-8000:]   # (a progress drawn over itself for an hour is all one line)
        self.fresh = True
        if len(whole) > LINES and (len(self.wrong) > WRONG or not _may_say(text)):   # (only the last of them stay)
            last: list[str] = []
            while whole and len(last) < LINES:
                if (line := self._as_seen(whole.pop())) not in ("", "^C"):
                    last.append(line)
            self.lines.extend(reversed(last))
            return
        for line in whole:
            self._keep(self._as_seen(line))

    @staticmethod
    def _as_seen(raw: str) -> str:
        """(A program's whole output may be one line: nothing is looked at beyond what can be kept of it.)"""
        return plain(raw[-8000:] if "\r" in raw or "\b" in raw else raw[:4000])[:LONGEST]

    def _keep(self, line: str) -> None:
        if line in ("", "^C"):
            return
        self.lines.append(line)
        if len(self.wrong) > WRONG or not _may_say(line):
            return
        if (at := _IN_FILE.match(line)) is not None:
            self._in_file = f"{at['path']}:{at['line']}: "
        elif (at := _ITS_PLACE.match(line)) is not None:
            if self.wrong and not _SAYS_WHERE.search(self.wrong[-1]):
                self.wrong[-1] = f"{at['path']}:{at['line']}: {self.wrong[-1]}"[:LONGEST]
        elif _SAYS_WRONG.search(line) and not _IN_CONSEQUENCE.search(line):
            self.wrong.append(((self._in_file if not _SAYS_WHERE.search(line) else "") + line.strip())[:LONGEST])
            self._in_file = ""

    @property
    def in_a_line(self) -> bool:
        """Does the last of it end in the middle of a line?"""
        return bool(self._as_seen(self._open))

    def so_far(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        last = self._as_seen(self._open)
        return (*self.lines, *([last] if last not in ("", "^C") else [])), tuple(self.wrong[:WRONG])


# ---- writing it down ----

class Book:
    """The file of the build that runs. It never fails: what went wrong is said at the end."""

    def __init__(self, b: Build) -> None:
        self.b, self.trouble, self._wrote = b, "", 0.0

    def write(self, **changes) -> None:
        self.b = replace(self.b, **changes)
        self._wrote = time.monotonic()
        path = builds.FOLDER / f"{self.b.id}.json"
        try:
            builds.FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
            d = asdict(self.b)
            del d["id"], d["seen"]
            # (Nobody waits for the disk: meanwhile the command's output stood still, for 3 s at a time on a slow one.)
            write_private(path, json.dumps(d), on_disk=False)
            if os.geteuid() == 0:   # (`sudo build`: Puck couldn't read what is root's, nor could their next one be written)
                its = os.stat(builds.FOLDER.parent)
                for one in (builds.FOLDER, path):
                    os.chown(one, its.st_uid, its.st_gid)
            self.trouble = ""
        except (OSError, ValueError) as e:
            self.trouble = getattr(e, "strerror", None) or type(e).__name__

    def tend(self, ear: Ear) -> None:
        """Every second or so, while it runs."""
        since = time.monotonic() - self._wrote
        if since >= BEAT_S or ear.fresh and since >= WRITE_EVERY_S:
            ear.fresh = False
            lines, wrong = ear.so_far()
            self.write(lines=lines, wrong=wrong)


# ---- passing it on ----

_ENDS_LINES = termios.OPOST | termios.ONLCR


def outlet(to: int) -> tuple[int, int]:
    """For an output of the command that is to go there: our end of it, and the one that the command gets."""
    if not os.isatty(to):
        return os.pipe()
    of, end = pty.openpty()
    with contextlib.suppress(OSError, termios.error):
        if not _behind(to):   # (behind the shell's prompt, it is set for that)
            termios.tcsetattr(end, termios.TCSANOW, termios.tcgetattr(to))
        fcntl.ioctl(of, termios.TIOCSWINSZ, fcntl.ioctl(to, termios.TIOCGWINSZ, bytes(8)))
        # (Nobody types there. So it is only to be written to: `less` looks for its keys where its errors go, and takes them from
        # /dev/tty when it can't have them there. And what knows no better, as `more`, learns it at once: else it waited for good.)
        only_out = os.open(os.ttyname(end), os.O_WRONLY | os.O_NOCTTY)
        os.close(end)
        end = only_out
        os.fchmod(end, stat.S_IWUSR)
    return of, end


def _behind(screen: int) -> bool:
    """Was this started with `&`?"""
    with contextlib.suppress(OSError):
        return os.tcgetpgrp(screen) != os.getpgrp()
    return False


def only_the_outputs() -> None:
    """Whatever else was open when `build` was started is the command's, and nobody's here: a lock (`flock 9`), a pipe that is read
    to its end. And who feeds the command is to learn when that reads no more."""
    for fd in map(int, os.listdir("/proc/self/fd")):
        with contextlib.suppress(OSError):
            if fd > 2 and os.get_inheritable(fd):   # (what was opened here isn't)
                os.close(fd)
    if not os.isatty(0):
        nothing = os.open(os.devnull, os.O_RDONLY)
        os.dup2(nothing, 0)
        os.close(nothing)


@functools.cache
def _write_once() -> tuple:
    """write(2), which gives up when a signal comes: os.write() would go on waiting."""
    import ctypes

    write = ctypes.CDLL(None, use_errno=True).write
    write.argtypes, write.restype = (ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t), ctypes.c_ssize_t
    signal.signal(signal.SIGALRM, lambda *_: None)
    return write, ctypes.get_errno


def _to_the_screen(screen: int, data: bytes) -> int:
    """All of it in one go, as the command would write it: then what others write there comes before it or after it, and not in the
    middle of a line. (Four builds side by side tore a few of each other's.) It waits for room, but not for long."""
    write, errno_of = _write_once()
    signal.setitimer(signal.ITIMER_REAL, A_WAIT_S, A_WAIT_S)
    try:
        n = write(screen, data, len(data))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    if n < 0:
        why = errno_of()
        raise OSError(errno.EAGAIN if why == errno.EINTR else why, os.strerror(why))
    return n


class Out:
    """One of the command's outputs: heard here (`of`), and passed on to where it was to go (`to`): this terminal, a pipe, a file."""

    def __init__(self, of: int, to: int) -> None:
        self.of, self.to = of, to
        self.screen = os.isatty(to)
        self.half = b""           # the start of a line, which waits a moment for the rest of it...
        self.half_since = 0.0
        self.left = bytearray()   # heard, and not passed on yet. Meanwhile no more of it is heard: so the command waits, as ever
        self.since = 0.0          # when some of it was taken last
        self.full = False         # ...and none was just now, though there was said to be room
        self.hangs = False        # a terminal that has taken nothing for so long that the command doesn't wait for it
        self.lost = False         # ...and for which there was more than is kept
        self.gone = False         # nothing can be written there any more
        self.why = ""             # ...which is neither its reader's doing nor the connection's: a full disk
        self.set_as = self.was = self._settings()   # how the command has its screen set
        self._most = 4096 if self.screen or stat.S_ISFIFO(os.fstat(to).st_mode) else 65536   # (so much goes there in one piece)
        self._again, self._write = self._ways()

    def _ways(self) -> tuple:
        """How to write there without waiting. A write waits until all of it is taken, and there is said to be room when there is
        some for one character: with the laptop asleep, the build stood still until it woke (2026-12-31). Not to wait is a setting
        of what was opened, and what we were given is the shell's as well: so it is opened once more."""
        kind = os.fstat(self.to).st_mode
        if self.screen:
            return None, lambda data: _to_the_screen(self.to, data)
        if stat.S_ISSOCK(kind):   # (node, say, has these for the outputs of what it starts)
            again = socket.socket(fileno=os.dup(self.to))
            return again, lambda data: again.send(data, socket.MSG_DONTWAIT)
        if not stat.S_ISFIFO(kind):   # (a file: opened again, it would be written from its start)
            return None, lambda data: os.write(self.to, data)
        try:
            again = os.fdopen(os.open(f"/proc/self/fd/{self.to}", os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK), "wb", 0)
            return again, lambda data: os.write(again.fileno(), data)
        except OSError:   # (somebody else's: `sudo -u`)
            return None, self._this_once

    def _this_once(self, data: bytes) -> int:
        waits = os.get_blocking(self.to)
        os.set_blocking(self.to, False)
        try:
            return os.write(self.to, data)
        finally:
            os.set_blocking(self.to, waits)

    def hear(self, data: bytes) -> None:
        lines = not self.screen or (now := self._settings()) is None or now[1] & _ENDS_LINES == _ENDS_LINES
        had, data = self.half, self.half + data
        if self.screen and lines:   # (its screen has made a line's end of it, and ours does so again. But not if it was set not to since: by
            # what prints a question, and then reads each key itself. Its words came in stairs.)
            data = data.replace(b"\r\n", b"\n") if self._ends_lines() else data.replace(b"\r\r\n", b"\r\n")
        end = data.rfind(b"\n") + 1
        if not had or end:
            self.half_since = time.monotonic()
        if not lines or len(data) - end >= 4096:   # (what draws on the whole screen writes no lines)
            end = len(data)
        self.half = data[end:]
        self.take(data[:end])

    def half_waits(self) -> float:
        """For so long yet."""
        return max(0.0, self.half_since + A_MOMENT_S - time.monotonic())

    def give_half(self) -> None:
        half, self.half = self.half, b""
        self.take(half)

    def take(self, data: bytes) -> None:
        if self.gone or not data:
            return
        if not self.left:
            self.since = time.monotonic()
        if self.hangs and not self.lost and len(self.left) + len(data) > KEEPS:
            self.left += MISSING
            self.lost = True
        if not self.lost:
            self.left += data
        if not self.hangs:   # (it is seen when that takes something again, and asking costs the command a moment each time)
            self.give()

    def give(self) -> None:
        """As much of it as is taken now, but not so much that nothing else is seen to."""
        try:
            with contextlib.suppress(BlockingIOError):
                for _ in range(16):
                    if not self.left:
                        break
                    end = self.left.rfind(b"\n", 0, self._most) + 1 or self._most
                    if not (n := self._write(bytes(self.left[:end]))):
                        break
                    del self.left[:n]
                    self.since, self.hangs, self.lost = time.monotonic(), False, False
        except OSError as e:   # (closed, or gone with the connection; or the disk is full)
            self.left, self.gone = bytearray(), True
            if not self.screen and e.errno not in (errno.EPIPE, errno.ECONNRESET, errno.EBADF, errno.EIO):
                self.why = e.strerror
        self.tend()

    def tend(self) -> None:
        if self.screen and self.left and time.monotonic() - self.since > HANGS_S:
            self.hangs = True

    # -- the command's screen --

    def _settings(self) -> list | None:
        with contextlib.suppress(OSError, termios.error):
            return termios.tcgetattr(self.of) if self.screen and self.of >= 0 else None
        return None

    def _ends_lines(self) -> bool:
        """...this terminal, just now."""
        with contextlib.suppress(OSError, termios.error):
            return termios.tcgetattr(self.to)[1] & _ENDS_LINES == _ENDS_LINES
        return True

    def fit(self) -> bool:
        """It is as big as this terminal. Was it another size?"""
        with contextlib.suppress(OSError):
            if self.screen and self.of >= 0:
                its, ours = (fcntl.ioctl(fd, termios.TIOCGWINSZ, bytes(8)) for fd in (self.of, self.to))
                fcntl.ioctl(self.of, termios.TIOCSWINSZ, ours)
                return its != ours
        return False

    def set_alike(self, may) -> None:
        """What fills the screen (a menu, `htop`) sets the terminal where it writes: every key at once, and none is shown. So what has
        changed there is changed here. may(): is the terminal there for the command just now?"""
        now = self._settings()
        if now is None or now == self.set_as or not may():
            return
        with contextlib.suppress(OSError, termios.error):
            here = termios.tcgetattr(self.to)
            for i in range(4):
                here[i] ^= (here[i] ^ now[i]) & (self.set_as[i] ^ now[i])
            here[6] = [key if key != before else ours for ours, before, key in zip(here[6], self.set_as[6], now[6])]
            termios.tcsetattr(self.to, termios.TCSANOW, here)
        self.set_as = now

    def close(self) -> None:
        if self._again is not None:
            self._again.close()


# What `build` says to the Scribe, and what it says to that when it has done it: this terminal has another size; the command is at
# rest; the connection is gone; the command has ended, and all of what it wrote was passed on; and a last line of `build` itself.
FITS, RESTS, GONE, ENDED, GIVEN, SAYS = b"f", b"r", b"g", b"e", b"d", b"s"


class Scribe:
    """Passes on what the command writes, and writes it down. It is in no terminal, so nothing that is typed there ends or stops it:
    what the command still says when it is stopped or ended gets to the screen. And it stays for as long as something that the
    command has left running may write there (`./start.sh`, which starts a server)."""

    def __init__(self, ends: list[tuple[int, int]], run: socket.socket, book: Book, by_hand: bool) -> None:
        self.ends, self.run, self.book, self.by_hand, self.ear = ends, run, book, by_hand, Ear()
        self.build = book.b.pid
        self.outs: list[Out] = []
        self.gone = False   # the connection, or whatever else had their terminal
        self.heard_at = 0.0

    def __call__(self) -> None:
        """...and that is the end of this process."""
        try:
            os.setsid()
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})   # (for _to_the_screen; no other signal is anything to it)
            only_the_outputs()
            self.outs = [Out(of, to) for of, to in self.ends]
            faults = 0
            while self.run is not None or any(o.of >= 0 or o.left for o in self.outs):
                try:
                    self._turn(1.0 if self.run is not None else 60.0)
                except Exception as e:   # (whatever it is: the command isn't to end for it)
                    if (faults := faults + 1) > 20:
                        raise
                    log.warning("build: %s: %s", type(e).__name__, e)
                    time.sleep(0.01 * faults)
        finally:
            os._exit(0)

    def _turn(self, wait: float = 1.0, ahead: int = 1) -> bool:
        """Looks at everything once: as soon as there is something to do, or after `wait`. Was there? ahead: so much may be heard that
        isn't passed on yet."""
        reads = [o.of for o in self.outs if o.of >= 0 and ahead and (len(o.left) < ahead or o.hangs)]
        writes = [o.to for o in self.outs if o.left and not o.full]
        if self.run is not None:
            reads.append(self.run.fileno())
        for o in self.outs:
            if o.half:
                wait = min(wait, o.half_waits())
            if o.full:
                wait = min(wait, 0.25 if o.hangs else 0.01)
            if o.set_as != o.was:   # (a menu may set the terminal without a word)
                wait = min(wait, 0.1)
        ready, takes, _ = select.select(reads, writes, [], wait)
        did = bool(ready or takes)
        for o in self.outs:
            did = did or o.full or bool(o.half)
            o.full = False
            if o.to in takes and o.left:
                had = len(o.left)
                o.give()
                o.full = len(o.left) == had
            if o.of in ready:
                self._hear(o)
            if o.half and not o.half_waits():
                o.give_half()
            if not o.left:
                o.set_alike(self._front)
            o.tend()
            if o.gone and o.of >= 0 and not self._goes_on(o):
                self._no_more_of(o)
        if self.run is not None and self.run.fileno() in ready:
            self._is_told()
        if self.book is not None:
            self.book.tend(self.ear)
        return did

    def _hear(self, o: Out) -> None:
        try:
            data = os.read(o.of, 65536)
        except OSError:   # (a terminal's way of saying that nobody is at the other end)
            data = b""
        if not data:
            self._no_more_of(o)
            return
        self.heard_at = time.monotonic()
        if not o.left:
            o.set_alike(self._front)
        # (At once: what the command writes straight to the terminal, as whatever asks for a password does, doesn't come by here.)
        o.hear(data)
        if self.book is not None:
            try:
                self.ear.hear(data)
            except Exception as e:   # (whatever it is: the command doesn't end for it)
                log.warning("couldn't make anything of what it wrote: %s", type(e).__name__)

    @staticmethod
    def _no_more_of(o: Out) -> None:
        o.give_half()
        os.close(o.of)
        o.of = -1

    def _goes_on(self, o: Out) -> bool:
        """What it writes can't be passed on any more. Does it go on all the same? With the connection gone it does, if that didn't
        end it. Else it is to learn of it, as ever: `yes | head -1` ends, and so does a build whose log fills the disk."""
        self.gone = self.gone or o.screen or self.by_hand and _stat(self.build)[4:5] == ["0"]
        return self.gone and not o.why and self.book is not None

    # -- what `build` says --

    def _is_told(self) -> None:
        try:
            said = self.run.recv(65536)
        except OSError:   # (it has ended, and hasn't read the last that was said to it)
            said = b""
        if said == FITS:
            if any([o.fit() for o in self.outs]) and (front := self._front()):
                with contextlib.suppress(OSError):
                    os.killpg(front, signal.SIGWINCH)   # (it has looked already: too early)
        elif said == RESTS:
            until = time.monotonic() + 0.5
            while (self._turn(0.005) or any(o.left and o.screen for o in self.outs)) and time.monotonic() < until:
                pass   # (who reads a pipe has stopped as well)
            self._say(RESTS)
        elif said == GONE:
            self.gone = True
        elif said == ENDED:
            self._sum_up()
        elif said:
            [o for o in self.outs if o.screen][-1].take(said[len(SAYS):])
        else:   # (`build` is gone, and somebody ended it if it hadn't said so: what is known by then is all that will be)
            self.run.close()
            self.run = None
            self._last_of_it()

    def _say(self, what: bytes) -> bool:
        with contextlib.suppress(OSError):
            return self.run is not None and self.run.send(what) > 0
        return False

    def _last_of_it(self) -> None:
        if self.book is not None:
            lines, wrong = self.ear.so_far()
            self.book.write(lines=lines, wrong=wrong)
            self.book = None

    def _sum_up(self) -> None:
        """The command has ended. What it still had to say is heard: a moment's worth, for something that it has left running may go
        on writing for good."""
        until = time.monotonic() + 1.0
        while any(o.of >= 0 for o in self.outs) and time.monotonic() < until and self._turn(0.2, 1 << 20):
            pass
        for o in self.outs:
            o.give_half()
        lines, wrong = self.ear.so_far()
        self.book = None
        its = {"in_a_line": self.ear.in_a_line and any(o.screen for o in self.outs), "last_at": self.heard_at,
               "unseen": any(o.screen and (o.gone or o.hangs) for o in self.outs)}
        if not self._say(ENDED + json.dumps({**its, "lines": lines, "wrong": wrong}).encode()):   # (too long to be said at once?)
            self._say(ENDED + json.dumps({**its, "lines": lines[-5:], "wrong": wrong[:5]}).encode())
        while self.run is not None and any(o.left and not o.hangs for o in self.outs):   # (a reader who takes their time: `build make | less`)
            self._turn(ahead=0)
        self._say(GIVEN + next((o.why for o in self.outs if o.why), "").encode())

    def _front(self) -> int:
        """The process group that the terminal has in front, if that is the command's. (0: it was started with `&`.)"""
        its = _stat(self.build)
        front = int(its[5]) if its else 0
        return front if front > 0 and (front == int(its[2]) or front in _family(self.build)) else 0
