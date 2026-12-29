"""A fix goes into the running Puck, and comes out of it again, without a restart.

All a fix changes is what one name in commands.py stands for: a pattern, one wording wider, or the list of what means the
same as something else. For that, each yes on the watch cost 37 seconds on 2026-12-28: ten of talk, and then Puck was gone
until its speech models had loaded again.

Now a yes is proven first, in a copy of Puck and in processes of their own (two seconds on the box): Puck starts there with
the fix's files, and says what that name stands for then and what it makes of the fix's sentence. If another fix has gone in
since this one was checked (fixes.fits), its line is put beside that one's, and the tests of what Puck understands run in the
copy as well. The rest of the suite has passed with each of them by itself, and of two wordings a sentence is taken by the
one, the other, or neither: all of that was tried.

Then the files go in as they always have (fixes.ship: the way back kept, and guard.py for a start in the middle of it), and
the running Puck makes that one name anew out of them, as a start would. It has to stand for the same as in the copy, to the
letter, and the sentence has to do the same here. Where it doesn't, and for the few names that others are made of while Puck
starts (MADE_OF), it is as it always was: Puck restarts to take the fix in.
"""

from __future__ import annotations

import ast
import json
import logging
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .. import commands, fixes

log = logging.getLogger(__name__)

# Others are made of these while commands.py is read (_IN_FRONT), and would stay as they were. (A test finds them all, and
# that nothing else in Puck keeps a pattern of its own: test_fixes_live.OneName.)
MADE_OF = frozenset({"_INTENT", "_LEAD"})
QUICK_TESTS = ["test_learned", "test_commands"]
QUICK_TIMEOUT_S = 60
NOT_BESIDE = ("That one doesn't go together with a fix that is in already, so I've set it aside. I'll look at it again tonight.")
DOESNT_START = "I don't start with that fix in, so I've left it out and set it aside."
CANT_TELL = (OSError, ValueError, subprocess.SubprocessError)   # what trying a copy raises when that says nothing of the fix
_TURN = threading.Lock()   # one after the other: a second yes waits for the first, a few seconds


@dataclass(frozen=True)
class Came:
    """What came of it. why: what stopped it, in words Puck can say. restart: the files are as they should be, and Puck has to
    start with them (fixes.restart_soon): the caller says so, and sees to it."""
    why: str = ""
    restart: bool = False


def stands_for(name: str) -> list:
    """What a pattern, or the list of what means the same, is made of now: as it can be compared, and sent."""
    value = getattr(commands, name)
    return [list(pair) for pair in value] if isinstance(value, list) else [value.pattern, int(value.flags)]


def does_with(sentences: list[str]) -> list[str]:
    return [repr(commands.parse(s)) for s in sentences]


_START = """import json, sys
from puck_server import app
from puck_server.fixes import live
name, said = json.load(sys.stdin)
print(json.dumps([live.stands_for(name), live.does_with(said)]))"""


def _started(tree: Path, name: str, said: list[str]) -> list | None:
    """Puck started in this copy, as far as it goes without its voice: [what the name stands for there, what it makes of each
    sentence], or None when it doesn't start. It knows of this Puck's machines, whose names are part of some sentences. When it
    can't be found out (CANT_TELL: a full disk, a box with too much to do), that is raised: it says nothing of the fix."""
    from ..machines import machines_file
    from . import _night
    r = subprocess.run([sys.executable, "-c", _START], cwd=tree / "tests", env={**_night._env(tree), "PUCK_MACHINES": str(machines_file())},
                       input=json.dumps([name, said]), capture_output=True, text=True, timeout=QUICK_TIMEOUT_S)
    if r.returncode > 0:   # (no more of it than what kind of error it was: the fix's words can stand in it)
        log.error("a copy of Puck with a fix's files doesn't start: %s", (r.stderr.strip().splitlines() or [""])[-1].partition(":")[0][:80])
        return None
    got = json.loads((r.stdout.splitlines() or [""])[-1])   # (ended by somebody: nothing there, which is a ValueError)
    if not isinstance(got, list) or len(got) != 2:
        raise ValueError("a copy of Puck said something else than what it was asked")
    return got


def _tried(root: Path, files: dict[str, bytes | None], fix: fixes.Fix, tests: bool) -> tuple[list | None, bool]:
    """(what a copy of Puck with these files says of itself: _started; whether it passes the quick tests, if they are run)"""
    from . import _night
    work = fixes.work_folder()
    try:
        tree = _night.copy_of(root, work)
        for path, data in files.items():
            (tree / path).write_bytes(data or b"")
        with ThreadPoolExecutor(2) as both:
            ran = both.submit(_night.run_tests, tree, QUICK_TESTS, QUICK_TIMEOUT_S) if tests else None
            there = _started(tree, fix.pattern, _said_of(fix))
            passed = ran is None or ran.result().ok
        return there, passed
    finally:
        fixes.done_with(work)


def _said_of(fix: fixes.Fix) -> list[str]:
    return [s for s in (fix.heard, fix.like) if s]


def _made_anew(fix: fixes.Fix, root: Path, there: list | None) -> bool:
    """The one name, made here out of the files as they are now, just as a start would make it: the first statement about it, and
    then every fix's line. Whoever looks it up from now on finds that. False, and it is as it was, unless this Puck then is what
    the copy was."""
    if there is None or fix.pattern in MADE_OF:
        return False
    was = getattr(commands, fix.pattern)
    try:
        made = fixes.made_by((root / fixes.MAY_EDIT[0]).read_text(encoding="utf-8"), fix.pattern)
        scope = dict(vars(commands))   # (made aside: nobody finds it half made)
        exec(compile(ast.Module(body=made, type_ignores=[]), "commands.py", "exec"), scope)   # noqa: S102 -- Puck's own file
        setattr(commands, fix.pattern, scope[fix.pattern])
        _forget_what_was_read()
        if [stands_for(fix.pattern), does_with(_said_of(fix))] == there:
            return True
        log.error("fix %s: this Puck doesn't make of it what a start would", fix.id)
    except Exception:  # noqa: BLE001 -- a start can do it all the same
        log.exception("fix %s: couldn't be taken in as Puck runs", fix.id)
    setattr(commands, fix.pattern, was)
    _forget_what_was_read()
    return False


def _forget_what_was_read() -> None:
    """The last sentences are kept as they were understood (functools.lru_cache)."""
    for value in list(vars(commands).values()):
        if callable(forget := getattr(value, "cache_clear", None)):
            forget()


def put_in(fix_id: str, root: Path | None = None) -> Came:
    """A yes to this one, carried out. In a thread: it takes a few seconds."""
    root = root or fixes.SERVER_ROOT
    with _TURN:
        from .. import machines
        fix = fixes.get(fix_id)
        if fix is None or fix.state != "drafted" or machines.standing_down() or fixes.active() is not None or not fixes.fits(fix, root):
            why = fixes.ship(fix_id, root)   # (which says why not)
            return Came(why, restart=not why)
        there = None
        if fix.pattern and fix.alternative:
            others = bool(fixes.outdated(fix, root))
            try:
                files = fixes.beside(fix, root) if others else fixes.its_files(fix)
                there, passed = _tried(root, files, fix, tests=others)
            except CANT_TELL as e:   # (or its copies are damaged, or its words were deleted in this very moment: ship knows)
                log.error("fix %s couldn't be tried in a copy (%s)", fix.id, type(e).__name__)
                why = fixes.ship(fix_id, root)
                return Came(why, restart=not why)
            if there is None or not passed:
                why = "it doesn't go together with another fix" if there is not None else "Puck doesn't start with it"
                fixes.set_aside(fix.id, "stale" if there is not None else "failed", why)
                return Came(NOT_BESIDE if there is not None else DOESNT_START)
            if others:
                fixes.put_beside(fix.id, files, root)
        if why := fixes.ship(fix_id, root):
            return Came(why)
        # (from here on it is in the files, whatever happens)
        if not _made_anew(fix, root, there) or not fixes.taken_in(fix.id, root):
            return Came(restart=True)
        _no_need_any_more()
        return Came()


def take_out(fix_id: str | None = None, root: Path | None = None) -> Came:
    """The last fix (or this one) out again."""
    root = root or fixes.SERVER_ROOT
    with _TURN:
        fix = fixes.get(fix_id) if fix_id else fixes.last_shipped()
        why, files = fixes.way_back(fix_id, root)
        if why or fix is None:
            return Came(why)
        there = None
        if fix.pattern:
            try:
                there, _ = _tried(root, files, fix, tests=False)
            except CANT_TELL as e:
                log.error("fix %s: couldn't try Puck without it in a copy (%s)", fix.id, type(e).__name__)
        if why := fixes.undo(fix.id, root):
            return Came(why)
        return Came(restart=not _made_anew(fix, root, there) or not fixes.taken_in(fix.id, root))


def _no_need_any_more() -> None:
    """Of the others that wait, those whose sentence Puck understands as it should by now, with the one that went in."""
    from . import _night
    for f in fixes.waiting():
        try:
            if not _night.still_open(_night.Case(f.heard, f.meant, f.day, f.at, f.like)):
                fixes.set_aside(f.id, "stale", fixes.NO_NEED)
        except Exception:  # noqa: BLE001 -- it waits on, then: a yes to it does no harm
            log.exception("couldn't see whether fix %s is still needed", f.id)
