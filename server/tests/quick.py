"""Time that skips ahead while nothing happens: a conversation with all its pauses, tested in a moment.

Most of what Puck does is waiting: for a sentence to end, for its own voice to be played, for six quiet seconds to be
over, for an instrument to be ready. The tests sat through all of that, and 4,000 of them took 40 minutes on GitHub
(2026-12-24). In a `quick.Case` (or `quick.run`) a wait is over as soon as nobody has anything left to do: the clock is
put forward to the moment the next one wakes, for everybody who reads it. Nothing else changes: what comes first still
comes first, and "after 1.15 seconds" is still after 1.15 seconds, only now also on a computer that is busy.

The clock is `time.monotonic` (and `perf_counter`, and with them the loop's own time), and `time.sleep` goes by it.
`time.time()` and `datetime.now()` stay what they are: a file's date is compared with those. (`real_sleep` is for a test
that needs such a date to be another one.)

What is being done outside the loop takes real time, and no time is skipped while it is: work handed to a thread, a
thread of its own, and a child process, however it was started. A thread that only sleeps does nothing: it is woken when
its time has come. So are sockets, where this very loop is at the other end too: between two of one computer's own, what
was sent is there when `send` comes back. Where a thread answers them (a test's server) it does so in its own time, and
time only runs faster (FASTER) instead of jumping. A test that needs the real clock all the same (a browser) stays a
plain unittest.IsolatedAsyncioTestCase, and says why."""

import asyncio
import concurrent.futures.thread
import contextlib
import os
import re
import selectors
import socketserver
import subprocess
import threading
import time
import unittest
import weakref

FASTER = 40.0        # with a socket open that a thread may answer: how many seconds go by in one
_LEAST_S = 0.0005    # ...and what an answer gets at least to arrive in
_LOOK_S = 0.004      # so often to see whether whoever was at work still is: a thread may end without a word to the loop

_real, _real_perf, real_sleep = time.monotonic, time.perf_counter, time.sleep
_ahead = 0.0         # what has been skipped so far. It only grows: a clock never goes back, between two tests either
_asleep: dict[threading.Thread, tuple[float, threading.Event]] = {}   # the threads that only sleep: until when
_loops: "weakref.WeakSet[Loop]" = weakref.WeakSet()
_started: "weakref.WeakSet[subprocess.Popen]" = weakref.WeakSet()     # every child process, asyncio's too: it uses Popen


def _monotonic() -> float:
    return _real() + _ahead


def _perf_counter() -> float:
    return _real_perf() + _ahead


def _skip(seconds: float) -> None:
    global _ahead
    _ahead += max(0.0, seconds)


def _sleep(seconds: float) -> None:
    """time.sleep. In a thread: until the clock has got there, by itself or by a skip. In the main one: so far that it
    has, past whoever sleeps less long."""
    if seconds <= 0:
        return real_sleep(seconds)
    me, until = threading.current_thread(), _monotonic() + seconds
    if me is threading.main_thread():
        while (left := until - _monotonic()) > 0:
            if _at_work():
                real_sleep(min(left, _LOOK_S))
            elif _next_awake(until) is None:
                _skip(left)
        return
    woken = threading.Event()
    _asleep[me] = until, woken
    for loop in list(_loops):   # (it may be waiting for this very thread)
        if loop.is_running():
            loop.look_again()
    woken.wait(seconds)
    _asleep.pop(me, None)


def _next_awake(until: float | None) -> threading.Thread | None:
    """The clock is put forward to where the first of the sleeping threads wakes, if that is before `until`; and it does."""
    first = min(list(_asleep.items()), key=lambda x: x[1][0], default=None)
    if first is None or (until is not None and first[1][0] > until):
        return None
    thread, (at, woken) = first
    _skip(at - _monotonic())
    _asleep.pop(thread, None)   # (at work again, from now)
    woken.set()
    return thread


time.monotonic, time.perf_counter, time.sleep = _monotonic, _perf_counter, _sleep
_popen = subprocess.Popen.__init__


def _noting(self, *args, **kwargs) -> None:
    _popen(self, *args, **kwargs)
    _started.add(self)


subprocess.Popen.__init__ = _noting


def _running(child: subprocess.Popen) -> bool:
    """Is it still at work? (Without fetching how it ended: that is for whoever started it.)"""
    if child.returncode is not None:
        return False
    try:
        return os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None
    except ChildProcessError:   # (fetched already, by asyncio)
        return False


def _serves(thread: threading.Thread) -> bool:
    return getattr(getattr(thread, "_target", None), "__name__", "") == "serve_forever"


def _on_its_own(thread: threading.Thread) -> bool:
    """A thread that is doing something by itself: not one of a pool's (what those are given is counted: _jobs), nor one
    that sleeps, nor a test's server, which only answers who asks it (and is then in `_answering`). The one that ends the
    pool when a loop is closed waits for those in it: for one that sleeps, too."""
    if thread is threading.main_thread() or thread in _asleep or thread in concurrent.futures.thread._threads_queues:
        return False
    does = getattr(getattr(thread, "_target", None), "__name__", "")
    return does != "serve_forever" and not (does == "_do_shutdown" and _asleep)


# A test's server looks for somebody who asks, and for the end, twice a second: 175 of them took a minute and a half to
# end. What it answers takes real time.
socketserver.BaseServer.serve_forever.__defaults__ = (0.01,)
_answering: list[socketserver.BaseServer] = []
_answer = socketserver.BaseServer._handle_request_noblock


def _answered(self) -> None:
    _answering.append(self)
    try:
        _answer(self)
    finally:
        _answering.remove(self)


socketserver.BaseServer._handle_request_noblock = _answered


# What a pool was given and isn't done with, and the thread that has it. (Done is after its result has gone to the loop.)
_jobs: dict[concurrent.futures.thread._WorkItem, threading.Thread | None] = {}
_given, _does = concurrent.futures.thread._WorkItem.__init__, concurrent.futures.thread._WorkItem.run


def _noting_a_job(self, *args, **kwargs) -> None:
    _given(self, *args, **kwargs)
    _jobs[self] = None


def _doing_a_job(self, *args, **kwargs) -> None:
    _jobs[self] = threading.current_thread()
    try:
        _does(self, *args, **kwargs)
    finally:
        _jobs.pop(self, None)


concurrent.futures.thread._WorkItem.__init__ = _noting_a_job
concurrent.futures.thread._WorkItem.run = _doing_a_job


def _at_work() -> bool:
    """Is anything being done outside the loop, or beside the main thread?"""
    return bool(_answering) or any(thread not in _asleep and not job.future.cancelled() for job, thread in list(_jobs.items())) \
        or any(map(_on_its_own, threading.enumerate())) or any(map(_running, list(_started)))


class _Skipping(selectors.DefaultSelector):
    """Where the loop waits, for its next timer or for something to come in."""

    loop: "Loop"

    def select(self, timeout=None):
        if timeout is not None and timeout <= 0:
            return super().select(timeout)
        until = None if timeout is None else _monotonic() + timeout
        while True:
            busy = _at_work()    # (asked first: what ends in between has left its result where select finds it)
            if events := super().select(0):
                return events
            left = _LOOK_S if until is None else until - _monotonic()
            if left <= 0:
                return []
            if not busy:
                break
            if events := super().select(min(left, _LOOK_S)):
                return events
        first = min((at for at, _ in list(_asleep.values())), default=None)
        if until is None and first is None:
            return super().select(None)
        until = min(x for x in (until, first) if x is not None)
        if len(self.get_map()) > self.loop.own_files:   # a socket
            if any(map(_serves, threading.enumerate())):
                left, began = max(0.0, until - _monotonic()), _real()
                events = super().select(max(left / FASTER, min(_LEAST_S, left)))
                if events:
                    took = _real() - began
                    _skip(min(left, took * FASTER) - took)
                    return events
            else:   # (on its way, if the computer is so busy that it hands over even that later)
                os.sched_yield()
                if events := super().select(0):
                    return events
        if _next_awake(until) is None:
            _skip(until - _monotonic())
        return []


class Loop(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        selector = _Skipping()
        selector.loop = self
        super().__init__(selector)
        self.own_files = len(selector.get_map())   # (the pipe it is woken through)
        _loops.add(self)

    def look_again(self) -> None:
        try:
            self.call_soon_threadsafe(lambda: None)
        except RuntimeError:   # it has closed
            pass


class Case(unittest.IsolatedAsyncioTestCase):
    """An IsolatedAsyncioTestCase on that clock (and without asyncio's debug mode, which notes where each callback came
    from: a third of the processor's time, in tests full of 60 ms packets)."""

    def _setupAsyncioRunner(self) -> None:
        self._asyncioRunner = asyncio.Runner(debug=False, loop_factory=Loop)


def run(coroutine):
    """asyncio.run on that clock."""
    return asyncio.run(coroutine, loop_factory=Loop)


_WORDS = re.compile(r"(?:the |a |my )?(\w+(?: \w+)*) (?:is|was) (\d+) (mg|ml|g)\b")
_SAID = "the plate number was 5 and my agar was 15 g then " * 6
_ON_THE_LAPTOP_S = 0.00056   # what `_a_little_work` takes on the one the limits were measured on, with nothing else going on


def _a_little_work() -> float:
    began = time.thread_time()
    for _ in range(60):
        _WORDS.findall(_SAID)
        sum(ord(c) for c in _SAID[:80])
    return time.thread_time() - began


@contextlib.contextmanager
def at_most(seconds: float, about: str = ""):
    """Around what computes and waits for nothing: it may keep the processor busy for this long, and longer on a slower
    computer, or while it is shared. (By the clock on the wall, whoever ran beside a busy test could fail it.)"""
    before = min(_a_little_work() for _ in range(5))
    began = time.thread_time()
    yield
    took = time.thread_time() - began
    slower = max(1.0, max(before, min(_a_little_work() for _ in range(5))) / _ON_THE_LAPTOP_S)
    if took > seconds * slower:
        raise AssertionError(f"{about + ': ' if about else ''}it kept the processor busy for {took:.3f} s, and "
                             f"{seconds:g} s is the most, times {slower:.1f} for how slow this computer is just now")


def real_clock() -> float:
    """What time.monotonic would say without us: for whoever measures how long a test really takes."""
    return _real()
