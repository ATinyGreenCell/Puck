"""`build`: runs a command as ever, and writes down for Puck how it went.

    build make test          in this terminal, as ever. Puck knows that it runs, and then how it ended
    build "make && ./try"    in quotes, what the shell would take apart
    build                    what runs now, and how the last ones ended
    build --log [PROJECT]    the end of what the last one wrote
    build --stop [PROJECT]   ends the one that runs ("." is the project of this folder)

    build --stay CMD         it goes on when your connection is gone (a question gets no answer then)
    build --tell CMD         Puck tells you when it has ended, however short it was
    build --quiet CMD        ...or doesn't, however long

What it writes down is in builds.py. The command has all that it would have without this: your terminal, and what you type there,
Ctrl-C and Ctrl-Z too; the shell's process group; what else is open. This one stands in for it with whoever runs it: it rests when
the command rests, ends as that ends, and hands on what is sent to it (_Run). Only what the command writes comes by here, on its way
to your screen (scribe.py). It has a lower priority than Puck, which hears and answers meanwhile, and where the memory runs out it is
what goes.

Unasked, Puck tells you of one that you ran yourself, that took minutes (LONG_S) or was cut off with your connection, and whose end
you may not have seen (_after_it). What a coding tool runs you are only told of if you ask.

Nothing here stands in the way of the command: when Puck can't be told, for a full disk say, it runs all the same.

(At first the command had a terminal of its own, into which all that was typed was copied. Three reviews found some forty things that
were different then, 2026-12-31, and most of them can't be with this. What still is: whatever takes its keys from where it writes gets
none: `more`, and `less` up to 590, which a Tiiny box has, not the newer ones; a shell started with it, `build bash`, has no jobs of its
own; `build timeout 60 make` gets no keys either, and `timeout 60 build make` does; what writes straight to the terminal isn't heard
here, and sudo has what it runs do that; and such a line, a password asked for right after a print(), can come before the one that was
written just before it.)
"""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import re
import select
import shlex
import shutil
import signal
import socket
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

from . import builds, scribe
from .builds import LONG_S, RUNS, Build, _alive, _born, _family, _stat, project_of, read
from .environment import theirs

log = logging.getLogger(__name__)

NICE, GOES_FIRST = 10, 500   # its priority; and how much sooner than Puck it is ended when the memory runs out
LETS_GO_S = 10.0         # from being asked to end (`build --stop`) to being made to
AWAY_S = 45.0            # nothing typed for this long: they may have gone away
INSIDE = "PUCK_BUILD"    # in the environment of what is run: a `build` in a Makefile is part of the one that runs it


# ---- running one ----

def _here() -> Path:
    try:
        return Path.cwd()
    except OSError:   # (deleted meanwhile: what is run may not mind)
        return Path(os.environ.get("PWD") or "/")


# What is sent to `build` is for the command, and is handed on. Not what the system says to whoever has made the mistake itself, nor
# what it says to one that isn't in front of the terminal.
_NOT_HEARD = {signal.SIGKILL, signal.SIGSTOP, signal.SIGSEGV, signal.SIGBUS, signal.SIGFPE, signal.SIGILL, signal.SIGTRAP, signal.SIGSYS,
              signal.SIGABRT, signal.SIGPIPE, signal.SIGXFSZ, signal.SIGXCPU, signal.SIGURG, signal.SIGTTIN, signal.SIGTTOU}
_HEARD = signal.valid_signals() - _NOT_HEARD
_STOP = signal.SIGRTMAX - 1   # (`build --stop`. One that nobody else sends)


class _Signals:
    """What was sent to `build`, one after the other. (Read from a file, and not heard at any time in the middle of something. And only
    so is it known who sent it: a Ctrl-C goes to all in front of the terminal, so the command has had it; a `kill -INT` hasn't.)"""

    _ONE = struct.Struct("=IiiI112x")   # (signalfd(2): which, -, how, by whom)
    _BY_THE_SYSTEM = 0x80

    def __init__(self) -> None:
        import ctypes

        self.scribe = 0   # (what it says to all in front, that the terminal has another size, is said to `build` as well)
        self.was = signal.pthread_sigmask(signal.SIG_BLOCK, _HEARD)
        libc = ctypes.CDLL(None, use_errno=True)
        self.fd = libc.signalfd(-1, sum(1 << sig - 1 for sig in _HEARD).to_bytes(128, sys.byteorder), os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0:
            self.let_go()
            raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))

    def read(self) -> list[tuple[int, bool]]:
        """Which, and whether all in front of the terminal have it."""
        with contextlib.suppress(BlockingIOError):
            got = os.read(self.fd, 64 * self._ONE.size)
            return [(sig, how == self._BY_THE_SYSTEM or by == self.scribe) for sig, _, how, by in self._ONE.iter_unpack(got)]
        return []

    def let_go(self) -> None:
        """From here on they do what they do."""
        signal.pthread_sigmask(signal.SIG_SETMASK, self.was)


class _Run:
    """One command, from its start to its end, as far as whoever runs it can see."""

    def __init__(self, command: list[str], env: dict[str, str], book: scribe.Book, stays: bool = False) -> None:
        self.command, self.env, self.book = command, env, book
        self.stays = stays or signal.getsignal(signal.SIGHUP) == signal.SIG_IGN   # (`nohup build ...`)
        self.pid = 0                       # the command's
        self.status: int | None = None     # how it ended, as the kernel has it
        self.by_hand = _by_hand()
        self.signals: _Signals | None = None
        self.scribe: socket.socket | None = None
        self.stopped = False               # by `build --stop`
        self.ctrl_c_at = self.shown_at = self.hung_up_at = float("-inf")   # shown: a ^C, on the screen. Hung up: that is gone, or the connection
        self._early: set[int] = set()      # what was sent to all in the terminal before the command was there
        self._to_go: set[tuple[int, str]] = set()   # after `build --stop`: what it had running then
        self._kill_at = float("inf")
        self._enough = False               # what is left after its end isn't waited for any more
        self._slept = 0.0                  # how long this was at rest
        self._ctrl_z_at = float("-inf")    # the last one that this hasn't rested for

    # -- its start --

    def start(self) -> None:
        """An OSError: it couldn't be started like this, and nothing of it has run."""
        given, ends, helper = {}, [], 0   # given: what the command gets for its outputs
        shut = [fd for fd in (0, 1, 2) if not _came_with_it(fd)]   # (`<&-`. They are for the command, too)
        for fd in shut:
            if _came_with_it(fd) is None:
                os.open(os.devnull, os.O_RDWR)   # (else what is opened here takes its place. It is shut again where the command begins)
        self.signals = _Signals()
        deaf = signal.signal(signal.SIGCHLD, signal.SIG_DFL) == signal.SIG_IGN   # (then nobody learns how what they started has ended)
        try:
            for to in {1, 2}.difference(shut):
                if to == 2 and 1 in given and _the_same(1, 2):   # (one for both, so that they stay in their order)
                    given[2] = given[1]
                    continue
                of, given[to] = scribe.outlet(to)
                ends.append((of, to))
            self.scribe, its = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            if max([its.fileno(), *given.values()]) >= 1024:   # (more than select() can watch)
                raise OSError(errno.EMFILE, os.strerror(errno.EMFILE))
            self.book.write()
            if (helper := os.fork()) == 0:
                try:
                    self.scribe.close()
                    for end in set(given.values()):
                        os.close(end)
                    scribe.Scribe(ends, its, self.book, self.by_hand)()
                finally:
                    os._exit(1)
            self.signals.scribe = helper
            its.close()
            for of, _ in ends:
                os.close(of)
            us, self._early = os.getpid(), {int(sig) for sig in signal.sigpending()}
            self.pid = os.fork()
            if self.pid == 0:
                self._become(given, us, deaf)
        except OSError:
            if helper:   # (it would write down that this goes on)
                os.kill(helper, signal.SIGKILL)
                os.waitpid(helper, 0)
            if deaf:
                signal.signal(signal.SIGCHLD, signal.SIG_IGN)
            self.signals.let_go()
            raise
        finally:
            for end in set(given.values()):
                with contextlib.suppress(OSError):
                    os.close(end)
        scribe.only_the_outputs()

    def _become(self, given: dict[int, int], parent: int, deaf: bool) -> None:
        """In a process of its own: the command itself."""
        code = 127
        try:
            for to, end in given.items():
                os.dup2(end, to)
            if signal.getsignal(signal.SIGINT) != signal.SIG_IGN:   # (Python listens to it)
                signal.signal(signal.SIGINT, signal.SIG_DFL)
            if deaf:
                signal.signal(signal.SIGCHLD, signal.SIG_IGN)
            if self.stays:
                signal.signal(signal.SIGHUP, signal.SIG_IGN)
            _tie_to(parent)
            with contextlib.suppress(OSError):
                os.nice(NICE)
                Path("/proc/self/oom_score_adj").write_text(str(GOES_FIRST))
            self.signals.let_go()
            code = _exec(self.command, self.env)
        finally:
            os._exit(code)

    # -- while it runs --

    def wait(self) -> int:
        """Its exit code; minus the signal, when one ended it."""
        self._look()
        while self.status is None or self._some_left():
            self._turn(within=5.0)   # (it is told when there is something to see. But whoever waits here is not to do so for good)
            self._look()
        return os.waitstatus_to_exitcode(self.status)

    def _turn(self, *also, within: float | None = None) -> bool:
        """Waits until something is sent to `build`, and sees to that; or until there is something to read from `also`: is there?"""
        if self._to_go:
            within = min(0.1, within if within is not None else 0.1)
        ready, _, _ = select.select([self.signals.fd, *also], [], [], within)
        # (How the command does comes last, and the Ctrl-Z that may have stopped it just before: the other way round, one was taken for two.)
        for sig, to_all in sorted(self.signals.read(), key=lambda one: (one[0] == signal.SIGCHLD, one[0] == signal.SIGTSTP)) if self.signals.fd in ready else ():
            self._comes(sig, to_all)
        if time.monotonic() >= self._kill_at:
            self._kill_at = float("inf")
            for p in {p for p, born in self._to_go if _alive(p, born)}.union(_family(self.pid) if self.status is None else ()):
                with contextlib.suppress(OSError):
                    os.kill(p, signal.SIGKILL)
        return any(one in ready for one in also)

    def _comes(self, sig: int, to_all: bool) -> None:
        slept = self._slept
        if self.status is None:
            self._note(sig, to_all)
        if sig in (signal.SIGCHLD, signal.SIGTSTP):
            self._look()
        if sig in (signal.SIGCHLD, signal.SIGCONT) or self._slept > slept:   # (it has stopped, too, and this has been at rest with it)
            return
        if sig == signal.SIGWINCH and to_all:
            self._say(scribe.FITS)
            if self._is_apart():
                self._tell(sig, True)
        elif sig == _STOP:
            self._stop()
        elif self.status is not None:
            self._enough = self._enough or sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP)
            if sig == signal.SIGTSTP:   # (it has stopped what the command has left running, or who reads what that wrote: `fg` is for them, too)
                self._sleep(sig)
        # (Who hangs up says so to the first in the terminal alone, and that may be this one.)
        elif not to_all or sig == signal.SIGHUP or sig in self._early or self._is_apart():
            self._tell(sig, to_all)
        self._early.discard(sig)

    def _note(self, sig: int, to_all: bool) -> None:
        """...of what comes while the command runs, for when that has ended."""
        if sig == signal.SIGINT:
            self.ctrl_c_at = time.monotonic()
        if to_all and sig in (signal.SIGINT, signal.SIGQUIT):
            self.shown_at = time.monotonic()
        if to_all and sig == signal.SIGTSTP:
            self._ctrl_z_at = time.monotonic()
        if sig == signal.SIGHUP and self.hung_up():
            self._say(scribe.GONE)

    def _tell(self, sig: int, to_all: bool) -> None:
        with contextlib.suppress(OSError):
            os.killpg(os.getpgid(self.pid), sig) if to_all and self._is_apart() else os.kill(self.pid, sig)

    def _is_apart(self) -> bool:
        """Has it a process group of its own, only because this is the first in the shell's? (`timeout` takes one, unless it is the
        first.) Then it doesn't get what the terminal sends: a Ctrl-C."""
        with contextlib.suppress(OSError):
            return os.getpid() == os.getpgrp() != os.getpgid(self.pid)
        return False

    def hung_up(self) -> bool:
        if self.hung_up_at < 0 and self.by_hand and not _by_hand():
            self.hung_up_at = time.monotonic()
        return self.hung_up_at > 0

    def was_cut_off(self) -> bool:
        """Did it end because the connection was gone? (Hung up on, or by what it does about that. Not one that was to go on, and
        that failed in the night.)"""
        return self.hung_up() and self.status != 0 and not self.stays and time.monotonic() - self.hung_up_at < LETS_GO_S

    def _look(self) -> None:
        """How does it do?"""
        while self.status is None:
            pid, how = os.waitpid(self.pid, os.WNOHANG | os.WUNTRACED)
            if not pid:
                return
            if os.WIFSTOPPED(how):
                self._rest(os.WSTOPSIG(how))
                continue
            # (What had come by now was for the command, and may have ended it. A Ctrl-C was taken for a second one here, for what is
            # left running, and nothing was waited for any more: then the book had nothing of what the command wrote.)
            came = self.signals.read()
            for sig, to_all in came:
                self._note(sig, to_all)
            self.status = how
            if any(sig == _STOP for sig, _ in came):
                self._stop()
            if time.monotonic() - self._ctrl_z_at < 0.1:   # (it was ending as that came)
                self._sleep(signal.SIGTSTP)

    def _rest(self, by: int) -> None:
        """It was stopped, by a Ctrl-Z or by itself, and so is this: once what it had to say is on the screen."""
        def still() -> bool:   # (else this was stopped with it, and both go on already)
            return _stat(self.pid)[:1] in (["T"], ["t"])
        self._say(scribe.RESTS)
        self._answer(scribe.RESTS, 1.0)
        if still() and self._sleep(by, still) and still() and signal.SIGTSTP not in signal.sigpending():
            self._tell(signal.SIGCONT, True)   # (`fg` has done so already, but for one apart. And by now it may rest for the next Ctrl-Z)

    def _sleep(self, by: int, still=lambda: True) -> bool:
        """...until `fg`, or `bg`. If that comes just now, it is at once: looked at once more with the signal under way, which one to go
        on takes back. (After `bg` a command stops when it wants the keyboard. With `fg` just then, this stopped a moment later, and the
        shell got what was typed next.)"""
        since, waits = time.monotonic(), signal.pthread_sigmask(signal.SIG_BLOCK, {by})
        try:
            os.kill(os.getpid(), by)   # (SIGSTOP doesn't wait: then this is where it rests)
            if by != signal.SIGSTOP and not still():
                signal.sigtimedwait({by}, 0)
                return False
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {by})   # (here)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, waits)
        self._slept += time.monotonic() - since
        self._ctrl_z_at = float("-inf")
        self._say(scribe.FITS)
        return True

    def _stop(self) -> None:
        """`build --stop`: the command, and all that it has started, are asked to end, and are made to when they don't."""
        self.stopped, self._enough = True, self.status is not None
        its = _family(self.pid) if self.status is None else []
        self._to_go |= {(p, _born(p)) for p in its}
        self._kill_at = min(self._kill_at, time.monotonic() + LETS_GO_S)
        for p in its:
            with contextlib.suppress(OSError):
                os.kill(p, signal.SIGTERM)
                os.kill(p, signal.SIGCONT)   # (one that rests doesn't hear it else)

    def _some_left(self) -> bool:
        """...after `build --stop`, when the command itself has ended: of what it had started. (It said "stopped", and a test
        server that doesn't end when it is asked to ran on.)"""
        self._to_go = {(p, born) for p, born in self._to_go if _alive(p, born)}
        return bool(self._to_go)

    # -- the Scribe --

    def _say(self, what: bytes) -> None:
        with contextlib.suppress(OSError):   # (it may be gone, if somebody ended it)
            self.scribe.send(what)

    def _answer(self, to: bytes, within: float | None = None) -> bytes | None:
        """What it says to that. None: it doesn't, or they don't want to wait for it any more. (For what the command wrote they do: that
        is there in a moment.)"""
        until = time.monotonic() - self._slept + within if within is not None else float("inf")
        while (not self._enough or to == scribe.ENDED) and time.monotonic() - self._slept < until:
            if to == scribe.RESTS:   # (whatever else is sent now waits until this has rested)
                ready = select.select([self.scribe], [], [], within)[0]
            else:
                ready = self._turn(self.scribe, within=within)
            if ready:
                try:
                    said = self.scribe.recv(1 << 20)
                except OSError:
                    said = b""
                if not said:   # (somebody has ended it)
                    return None
                if said[:1] == to:   # (and not one that came too late for the question before)
                    return said[1:]
        return None

    def what_it_wrote(self) -> dict:
        """...once all of it is heard."""
        self._say(scribe.ENDED)
        said = self._answer(scribe.ENDED, 5.0)
        return {"lines": (), "wrong": (), "in_a_line": False, "last_at": 0.0, "unseen": False, **(json.loads(said) if said else {})}

    def when_it_is_passed_on(self) -> str:
        """Waits for that. What stood in its way: a full disk."""
        return (self._answer(scribe.GIVEN) or b"").decode()

    def say_later(self, text: str) -> None:
        """...on the screen, which takes nothing just now: a laptop asleep."""
        self._say(scribe.SAYS + text.encode())


def _came_with_it(fd: int) -> bool | None:
    """Was this open when `build` was started? (None: it isn't open at all. Python opens files of its own, its script for one, and
    the first gets the number that is free: those don't go on to what is run.)"""
    try:
        return os.get_inheritable(fd)
    except OSError:
        return None


def _the_same(one: int, other: int) -> bool:
    with contextlib.suppress(OSError):
        return os.path.sameopenfile(one, other)
    return False


def _tie_to(parent: int) -> None:
    """Called by the command, before it is one. When `build` is killed, by a coding tool that has waited long enough, so is the
    command, as without `build`: it ran on behind the tool's back (a review, 2026-12-31)."""
    _prctl(1, signal.SIGKILL)   # (PR_SET_PDEATHSIG)
    if os.getppid() != parent:
        os._exit(1)


def _prctl(what: int, value: int) -> None:
    with contextlib.suppress(Exception):   # (it isn't there: then without)
        import ctypes

        ctypes.CDLL(None).prctl(what, value, 0, 0, 0)


def _exec(command: list[str], env: dict[str, str]) -> int:
    """This process becomes the command. It returns only where that can't be: with what a shell says then."""
    for sig in (signal.SIGPIPE, signal.SIGXFSZ):   # (Python ignores these two, and what is run would inherit that)
        signal.signal(sig, signal.SIG_DFL)
    try:
        try:
            os.execvpe(command[0], command, env)
        except OSError as e:
            if e.errno != errno.ENOEXEC or (file := shutil.which(command[0], path=env.get("PATH"))) is None:
                raise
            os.execve("/bin/sh", ["/bin/sh", file, *command[1:]], env)   # (a script that doesn't say whose: a shell takes it for sh's)
    except (OSError, ValueError) as e:
        with contextlib.suppress(OSError):
            os.write(2, f"build: couldn't run {command[0]}: {getattr(e, 'strerror', None) or e}\n".encode("utf-8", "replace"))
        return 127 if isinstance(e, FileNotFoundError) else 126


def _as_typed(command: list[str], env: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    """`build CC=clang make`; and `build "make && ./try"`: one word that is none is for the shell."""
    env = dict(env)
    while len(command) > 1 and re.match(r"[A-Za-z_]\w*=", command[0]):
        name, _, env[name] = command[0].partition("=")
        command = command[1:]
    if len(command) == 1 and re.search(r"[\s;&|<>$*?()]", command[0]) and not os.path.exists(command[0]):
        command = [env.get("SHELL") or "/bin/sh", "-c", command[0]]
    return command, env


def _by_hand() -> bool:
    """Did somebody at a terminal run this? (A coding tool starts what it runs without one; so does the clock.)"""
    try:
        os.close(os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY))
        return True
    except OSError:
        return False


def _after_it(tell: str, took: float, unseen: bool) -> str:
    """Is Puck to tell them of it, now that it has ended?"""
    if tell or not unseen and took < LONG_S:
        return tell
    if not unseen:
        with contextlib.suppress(OSError):   # (the terminal knows when something typed there was last read: at a compiler, that was its own name)
            unseen = time.time() - os.stat(os.ttyname(0)).st_atime > AWAY_S
    return "long" if unseen or not os.isatty(0) else ""


def run(command: list[str], env: dict[str, str], tell: str = "", stays: bool = False) -> int:
    """The command, in this terminal and in Puck's book. Its exit code, as a shell has it."""
    now, here = datetime.now(), _here()
    project, folder = project_of(here)
    book = scribe.Book(Build(f"{now:%Y%m%d-%H%M%S}-{os.getpid()}", project, str(folder), str(here),
                             command[0] if len(command) == 1 else shlex.join(command), now.timestamp(),
                             tell=tell or ("" if _by_hand() else "no"), pid=os.getpid(), born=_born(os.getpid())))
    command, env = _as_typed(command, {**env, INSIDE: book.b.id})
    it = _Run(command, env, book, stays)
    try:
        it.start()
    except OSError as e:   # (no terminal to be had, no room for one more process: it runs all the same)
        print(f"build: Puck can't follow it: {e.strerror}", file=sys.stderr)
        with contextlib.suppress(OSError):
            (builds.FOLDER / f"{book.b.id}.json").unlink()
        return _exec(command, env)
    try:
        code = it.wait()
    except Exception as e:   # (a fault in here is no reason for it to end, let alone to be run once more)
        log.warning("build: %s: %s", type(e).__name__, e)
        code = os.waitstatus_to_exitcode(os.waitpid(it.pid, 0)[1]) if it.status is None else os.waitstatus_to_exitcode(it.status)
    wrote = it.what_it_wrote()
    # (By Ctrl-C: some say so with their exit code, others end with one like any other.)
    stopped = it.stopped or code in (-signal.SIGINT, 128 + signal.SIGINT) or time.monotonic() - it.ctrl_c_at < LETS_GO_S
    gone, cut = it.hung_up(), it.was_cut_off()
    unseen = gone or wrote["unseen"]
    book.write(lines=wrote["lines"], wrong=wrote["wrong"], ended=time.time(), code=code, stopped=stopped and not cut, gone=cut,
               tell=_after_it(book.b.tell, time.time() - book.b.began, unseen))
    with contextlib.suppress(OSError):
        builds.prune(book.b.id)
    note = ""
    if (why := it.when_it_is_passed_on()):
        note = f"build: what it wrote couldn't be written: {why}\n"
        code = 1 if code in (0, -signal.SIGPIPE) else code
    if os.isatty(2):
        ended = "stopped" if stopped else "done" if code == 0 else f"failed (exit code {code})" if code > 0 else f"ended by {_name(-code)}"
        knows = "Puck knows" if not book.trouble else f"Puck couldn't be told: {book.trouble}"
        note += f"build: {ended} after {length(book.b.took)}. {knows}.\n"
        if wrote["in_a_line"] or it.shown_at > wrote["last_at"]:
            note = "\n" + note
    if note and unseen and not gone:
        it.say_later(note)
    elif note and not gone:
        with contextlib.suppress(OSError):
            os.write(2, note.encode())
    if code < 0:
        _end_by(-code)
    return code if code >= 0 else 128 - code


def _name(sig: int) -> str:
    try:
        return signal.Signals(sig).name
    except ValueError:
        return f"signal {sig}"


def _end_by(sig: int) -> None:
    """...the signal that has ended the command. A shell goes by that whether it goes on with its list, its loop, its script: after
    a Ctrl-C at `build make test; ./flash`, ./flash was run (a review, 2026-12-31)."""
    _prctl(4, 0)   # (PR_SET_DUMPABLE: no core file of this one, nor a crash report. What there is to see is in the command's)
    with contextlib.suppress(OSError, ValueError):
        signal.signal(sig, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {sig})
    os.kill(os.getpid(), sig)


def length(seconds: float) -> str:
    """"2 min 13 s", for the screen."""
    s = round(seconds)
    if s < 60:
        return f"{s} s"
    return f"{s // 60} min {s % 60} s" if s < 3600 else f"{s // 3600} h {s % 3600 // 60} min"


# ---- the command ----

def _meant(name: str, among: list[Build]) -> list[Build]:
    """The ones that a name on the command line is for. "": all. ".": those of the project that this folder is part of. Else the one
    of that number; or those of the project of just that name; or of those that have it in theirs."""
    if not name:
        return among
    if name == ".":
        name = project_of(_here())[0]
        return [b for b in among if name and b.project == name]

    def bare(text: str) -> str:
        return re.sub(r"[\W_]+", "", text.casefold())
    return ([b for b in among if name in (b.id, str(b.pid))] or [b for b in among if name == b.project] or
            bool(bare(name)) and ([b for b in among if bare(b.project) == bare(name)] or [b for b in among if bare(name) in bare(b.project)]) or [])


def _list() -> int:
    got = read()
    if not got:
        print("Nothing was built yet. build CMD runs a command, and Puck knows how it went.")
        return 0
    runs = [b for b in got if b.how == RUNS]
    got = runs + [b for b in got if b not in runs][:12]
    wide = max(len(b.project) for b in got)
    for b in got:
        when = f"for {length(b.took)} now ({b.pid})" if b in runs else f"{length(time.time() - b.over)} ago, after {length(b.took)}"
        print(f"{b.how:8}  {b.project:{wide}}  {b.command[:40]:40}  {when}")
    print("\nbuild --log [PROJECT]: the end of what the last one wrote. build --stop [PROJECT]: ends the one that runs.")
    return 0


def _log(name: str) -> int:
    got = _meant(name, read())
    if not got:
        print(f"build: nothing was built{' in ' + name if name else ''} yet", file=sys.stderr)
        return 1
    b = got[0]
    earlier = [w for w in b.wrong if w not in b.lines]
    if earlier:
        print("\n".join([*earlier, "..."]))
    print("\n".join(b.lines))
    print(f"\n{b.project or 'build'}: {b.command}: {b.how}, " + (f"for {length(b.took)} now" if b.how == RUNS else f"after {length(b.took)}"))
    return 0


def _stop(name: str) -> int:
    runs = [b for b in _meant(name, read()) if b.how == RUNS]
    if len(runs) != 1:
        print("build: " + (f"nothing runs{' in ' + name if name else ''}" if not runs else
                           "which one? " + ", ".join(f"--stop {b.pid} ({b.project + ': ' if b.project else ''}{b.command[:40]})" for b in runs)), file=sys.stderr)
        return 1
    b = runs[0]
    try:
        os.kill(b.pid, _STOP)
        os.kill(b.pid, signal.SIGCONT)   # (it may be at rest: Ctrl-Z)
    except OSError as e:
        print(f"build: couldn't stop it: {e.strerror}", file=sys.stderr)
        return 1
    until = time.monotonic() + LETS_GO_S + 5
    while time.monotonic() < until:
        if (now := next((x for x in read() if x.id == b.id), None)) is None or now.how != RUNS:
            print(f"stopped: {b.project or b.command}")
            return 0
        time.sleep(0.1)
    roots = [p for p in _family(b.pid)[1:] if not _ours(p)]
    print("build: it hasn't ended yet" + (f". It is root's: sudo kill {roots[0]}" if roots else ""), file=sys.stderr)
    return 1


def _ours(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except PermissionError:
        return False
    except OSError:   # (it has ended)
        pass
    return True


def main(argv: list[str] | None = None) -> int:
    for fd in (0, 1, 2):   # (one that was closed, `<&-`: what is opened next would take its place)
        try:
            os.fstat(fd)
        except OSError:
            os.open(os.devnull, os.O_RDWR)
    argv, env = list(sys.argv[1:] if argv is None else argv), theirs()
    tell, stays = "", False
    while argv and argv[0].startswith("-"):
        option = argv.pop(0)
        if option == "--":
            break
        if option in ("--log", "--stop") and len(argv) <= 1:
            return (_log if option == "--log" else _stop)(*argv or [""])
        if option in ("--tell", "--quiet"):
            tell = "yes" if option == "--tell" else "no"
            continue
        if option == "--stay":
            stays = True
            continue
        # (what stands at the top of this file, down to where it is no longer for whoever types it)
        print(__doc__.split("\n\nWhat it writes down")[0], file=sys.stdout if option in ("-h", "--help") else sys.stderr)
        return 0 if option in ("-h", "--help") else 2
    if not argv:
        return _list()
    # (Part of the build that runs it, and in that one's book. But what a build has started may outlive it, a tmux say.)
    if env.get(INSIDE) and any(b.id == env[INSIDE] and b.how == RUNS for b in read()):
        return _exec(*_as_typed(argv, env))
    return run(argv, env, tell, stays)


def typed() -> None:
    """`build`, as it was typed (box/bin/build)."""
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    try:
        sys.exit(main())
    except BrokenPipeError:   # (build | head)
        os._exit(0)


if __name__ == "__main__":
    typed()
