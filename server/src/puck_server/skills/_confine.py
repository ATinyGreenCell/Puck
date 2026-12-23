"""The door shut on a skill nobody has read: one of yours turned on by a spoken yes (skills.approve, _worker.py).

From here on its process opens no file, makes no connection, starts no program, process or thread, and signals nobody:
the kernel answers "not permitted", whoever in the process asks and however they came to ask -- a library, a string run
as code, a call made straight to the kernel. What is left is to compute, keep time, wait, and talk to Puck over the
pipe it has. That is what makes a drafted skill plain computation. Until 2026-12-22 only the checks of its text said
so (_draft.py), and a review that afternoon found three ways past them, each of which ran any program on a "yes".

How: a seccomp filter, set through ctypes, which takes no other program and no rights. It is a list of the calls to
the kernel a running Python needs, and "not permitted" for every other -- a list of what is allowed, so a call nobody
thought of, or one a later kernel brings, is refused. It knows the two kinds of machine Puck runs on. Where it can't be
set (another system, another kind of machine, a kernel that won't), shut() raises CantConfine with why, and the skill
isn't loaded: closed, never open.
"""

from __future__ import annotations

import errno
import importlib
import linecache
import os
import sys
import time

# What a draft may import (_draft.py holds it to these). Every one is brought in before the door shuts: an import
# inside run() is as good as one at the top, and afterwards there is no file to import from.
ALLOWED = frozenset({"__future__", "re", "math", "cmath", "statistics", "random", "datetime", "time", "json", "string",
                     "itertools", "functools", "fractions", "decimal", "collections", "calendar", "zoneinfo",
                     "textwrap", "dataclasses", "enum", "bisect", "heapq", "operator", "unicodedata"})
# ...and what Python itself imports only when it comes to it: for strptime, for very large numbers, for a warning
_LATER = ("_strptime", "_pylong", "tracemalloc")

# The calls a running Python needs, by number: its memory, waiting and the clock, reading and writing what is open
# already (the pipes to Puck, and the event loop's own pair of sockets, which sendto and recvfrom are for). Nothing that
# opens, connects, starts or signals. (asm/unistd_64.h, and asm-generic/unistd.h: a test holds them to those.)
_CALLS = {
    "x86_64": (0xC000003E, 317, {
        "read": 0, "write": 1, "close": 3, "poll": 7, "mmap": 9, "mprotect": 10, "munmap": 11, "brk": 12,
        "rt_sigaction": 13, "rt_sigprocmask": 14, "rt_sigreturn": 15, "select": 23, "sched_yield": 24, "mremap": 25,
        "madvise": 28, "nanosleep": 35, "getpid": 39, "sendto": 44, "recvfrom": 45, "exit": 60, "gettimeofday": 96,
        "sigaltstack": 131, "gettid": 186, "time": 201, "futex": 202, "sched_getaffinity": 204, "restart_syscall": 219,
        "clock_gettime": 228, "clock_getres": 229, "clock_nanosleep": 230, "exit_group": 231, "epoll_wait": 232,
        "epoll_ctl": 233, "pselect6": 270, "ppoll": 271, "epoll_pwait": 281, "getrandom": 318, "epoll_pwait2": 441}),
    "aarch64": (0xC00000B7, 277, {
        "epoll_ctl": 21, "epoll_pwait": 22, "close": 57, "read": 63, "write": 64, "pselect6": 72, "ppoll": 73,
        "exit": 93, "exit_group": 94, "futex": 98, "nanosleep": 101, "clock_gettime": 113, "clock_getres": 114,
        "clock_nanosleep": 115, "sched_getaffinity": 123, "sched_yield": 124, "restart_syscall": 128,
        "sigaltstack": 132, "rt_sigaction": 134, "rt_sigprocmask": 135, "rt_sigreturn": 139, "gettimeofday": 169,
        "getpid": 172, "gettid": 178, "sendto": 206, "recvfrom": 207, "brk": 214, "munmap": 215, "mremap": 216,
        "mmap": 222, "mprotect": 226, "madvise": 233, "getrandom": 278, "epoll_pwait2": 441}),
}   # kind of machine -> (its AUDIT_ARCH, its number for seccomp(2), the calls allowed)

_zones: list = []   # every time zone, held: zoneinfo keeps one only as long as something does


class CantConfine(Exception):
    """Why the door can't be shut on this machine, in words."""


def shut(text: str, path: str) -> None:
    """Bring in all that a skill with this `text` could still want from a file, then shut the door on every thread of
    this process, for good. CantConfine, with why, when it can't be."""
    _bring_in(text, path)
    _set_filter()
    # Tried, not taken on trust: a kernel that took the filter and doesn't hold to it (an emulator's) must not pass
    for attempt in (lambda: os.close(os.open(os.devnull, os.O_RDONLY)), lambda: os.kill(os.getpid(), 0)):
        try:
            attempt()
        except PermissionError:
            continue
        raise CantConfine("the kernel took the filter, and doesn't hold to it")


def _bring_in(text: str, path: str) -> None:
    for name in (*sorted(ALLOWED), *_LATER):
        try:
            importlib.import_module(name)
        except ImportError:   # (one this Python hasn't got: nothing lost that was there before)
            pass
    # Its own lines, for what a traceback shows of it in Puck's log (no date: linecache then never looks at the file)
    linecache.cache[path] = (len(text), None, text.splitlines(keepends=True), path)
    # With no TZ set, the C library looks at /etc/localtime again at every mktime and strftime, and goes on in UTC,
    # without a word, when it can't open it. Named, it is read once, now.
    os.environ.setdefault("TZ", ":/etc/localtime")
    time.tzset()
    if "zoneinfo" in text:
        import zoneinfo
        names = zoneinfo.available_timezones()
        for name in names:
            try:
                _zones.append(zoneinfo.ZoneInfo(name))
            except (OSError, ValueError, zoneinfo.ZoneInfoNotFoundError):   # (one damaged file is that zone's trouble)
                pass
        zoneinfo.available_timezones = lambda: set(names)   # (it walks the folders each time it is asked)


def _set_filter() -> None:
    machine = os.uname().machine if hasattr(os, "uname") else ""
    if sys.platform != "linux" or machine not in _CALLS or sys.maxsize <= 2 ** 32:
        raise CantConfine(f"I only know how on Linux, on {' and '.join(sorted(_CALLS))}: this is "
                          f"{sys.platform} on {machine or 'something else'}")
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
    except (ImportError, OSError) as e:
        raise CantConfine(f"Python has no way to the kernel here: {e}") from None
    arch, seccomp, allowed = _CALLS[machine]
    load, equal, answer = 0x20, 0x15, 0x06      # BPF: load a word; is it k (skip jt or jf lines); return k
    yes, no = 0x7FFF0000, 0x00050000 | errno.EPERM   # SECCOMP_RET_ALLOW, SECCOMP_RET_ERRNO
    lines = [(load, 0, 0, 4), (equal, 1, 0, arch), (answer, 0, 0, no),   # (called as another kind of machine would)
             (load, 0, 0, 0)]
    for number in allowed.values():
        lines += [(equal, 0, 1, number), (answer, 0, 0, yes)]
    lines.append((answer, 0, 0, no))

    class Line(ctypes.Structure):
        _fields_ = [("code", ctypes.c_uint16), ("jt", ctypes.c_uint8), ("jf", ctypes.c_uint8), ("k", ctypes.c_uint32)]

    class Program(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ushort), ("lines", ctypes.POINTER(Line))]
    program = Program(len(lines), (Line * len(lines))(*lines))
    number = ctypes.c_ulong
    # No new rights from here on (PR_SET_NO_NEW_PRIVS), without which the kernel takes a filter from root only; then the
    # filter (SECCOMP_SET_MODE_FILTER), on every thread at once (TSYNC): the one that reads Puck's lines runs already.
    if libc.prctl(ctypes.c_int(38), number(1), number(0), number(0), number(0)) != 0 or \
            libc.syscall(ctypes.c_long(seccomp), number(1), number(1), ctypes.byref(program)) != 0:
        why = ctypes.get_errno()
        raise CantConfine(f"the kernel wouldn't take the filter ({os.strerror(why) if why else 'no reason given'})")
