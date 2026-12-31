"""Puck's fixes to its own code (design doc: "Improving itself, with you in the loop").

At night the box's own model drafts a fix for something Puck got wrong -- so far only words it didn't understand, the
nightly review's drafted test cases -- and the whole test suite checks it in a copy of Puck (_night.py). The model
writes no code: it names one of commands.py's patterns and a new wording for it, as a regular expression, and Puck
writes the one line that adds it (learned_line), so what the model says is only ever a string. Nothing of
Puck changes until you approve a fix on your watch's screen (never by voice: a misheard yes must not ship code). Then
Puck keeps the files it replaces, puts the checked ones in their place, and the running Puck takes the new line from them
(live.py); where it can't, it restarts. If it doesn't start with them, guard.py, which systemd runs before every start,
puts the old ones back; "undo the last fix" does that in one step.
A shipped fix is taken into the repository where Puck is developed by tools/puck fixes pull, and until it is, a deploy
from there refuses: it would undo the fix without anyone noticing.

Kept in <data>/fixes/<id>/: fix.json, before/ and after/ (the files as they were and as the fix leaves them, by their
path under the server folder), patch.diff (for git and for reading), notes.txt (the model's answer, the test runs).
<data>/fixes/active.json says which fix is being shipped or undone, until Puck has started with it. Beside it, with none
of your words: tried.json (the cases that came to nothing, by when they were said) and told-stopped.json (the routines
and skills that can't run and were said to, hashed). .work-*/ are a run's copies of Puck, gone when it is.
"""

from __future__ import annotations

import ast
import base64
import difflib
import fcntl
import functools
import hashlib
import json
import logging
import math
import os
import re
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

from .. import privlog
from ..config import DATA_DIR, SERVER_ROOT

log = logging.getLogger(__name__)

# What the box's model may change, so far: the words Puck understands. Scopes widen one at a time (design doc).
MAY_EDIT = ("src/puck_server/commands.py",)
LEARNED_TEST = "tests/test_learned.py"   # the loop's own test: one line for each sentence a fix taught Puck
CONFIRM_AFTER_S = 30.0                   # up this long with a fix in, and the fix is kept (else guard.py undoes it)
RESTART_AFTER_S = 6.0                    # time to say that it restarts, and for how long, before Puck does
BEFORE_START_S = 5.0                     # ...and from then until its code runs again: its goodbyes, systemd's three seconds, Python
MOST_STARTS = 2                          # starts with a fix in that may fail before guard.py puts the old files back
ID = re.compile(r"\d{8}-\d{4}-[a-z0-9]{1,8}")
PATTERN = re.compile(r"_[A-Z][A-Z0-9_]{0,60}")
KIND = re.compile(r"[a-z][a-z0-9_]{0,40}")
NO_NEED = "Puck understands it without it by now"   # why a fix is over: nothing is left to check (to_check_again)
SAME_AS = "_SAME_AS"                 # no pattern: the list of what means the same as a sentence Puck understands (Fix.like)
LEARNED_MARK = "# learned: fix "     # ends each line a fix adds to commands.py
CASE_MARK = "# fix "                 # ends each line a fix adds to tests/test_learned.py
CASES_GO_UNDER = "    # (said, kind) -- one line a fix: written by Puck, approved by you\n"
LONGEST_HEARD = 120                  # characters: what the watch shows of it whole (four short lines)
MOST_OPTIONAL = 8                    # "?" in a wording: each doubles the ways a sentence can be tried (2**8 at most)

# drafted -> shipping -> shipped -> undoing -> undone; drafted -> declined | stale; shipping -> failed (guard.py)
STATES = ("drafted", "declined", "stale", "shipping", "shipped", "failed", "undoing", "undone")
STILL_AT_ONE = "I'm still putting a fix in, or taking one out. Try again in a minute."


class NotTonight(Exception):
    """No more questions to the model tonight: the clock, someone talking all the time, or "stand down". (Here, and not in
    _night.py: that is run as the main program, and its classes aren't the ones the others import from it.)"""


def folder() -> Path:
    return Path(os.environ.get("PUCK_FIXES") or DATA_DIR / "fixes").expanduser()


def active_file() -> Path:
    return folder() / "active.json"


@dataclass
class Fix:
    id: str
    made: str                    # when it was drafted (ISO, local)
    heard: str                   # what was said that Puck didn't understand
    meant: str                   # the command kind it should have been (the review's guess: you check it)
    does: str                    # what Puck does for that kind, in words, for the watch and the voice
    day: str = ""                # the day it was said (YYYY-MM-DD) and when
    at: str = ""
    kind: str = "phrasing"
    files: list[dict] = field(default_factory=list)   # {"path", "before" (sha256, "" = no such file), "after", "added", "removed"}
    pattern: str = ""            # the pattern of commands.py it widens, or SAME_AS
    alternative: str = ""        # the wording it adds to it, a regular expression (only ever a string in the code)
    like: str = ""               # a sentence Puck understands ("flashlight off"): it does just that
    code: str = ""               # all of Puck's code and tests when it was checked (code_hash): shipped only onto that
    model: str = ""
    seconds: float = 0.0         # the model's time
    checks: dict = field(default_factory=dict)        # what the tests said: see _night.py
    state: str = "drafted"
    decided: str = ""            # approved or declined at
    shipped: str = ""
    undone: str = ""
    why: str = ""                # why it is stale, failed or declined
    told: bool = False           # said once, by voice, that it is waiting
    told_done: bool = False      # said once that it shipped, failed or was undone
    pulled: bool = False         # its change is in the repository (tools/puck fixes pull)
    undo_pulled: bool = False    # and, undone after that, so is the undoing

    @property
    def title(self) -> str:
        return f"Understand \u201c{_short(self.heard)}\u201d as: {self.does}"

    def for_watch(self) -> dict:
        lines = sum(max(f.get("added", 0), f.get("removed", 0)) for f in self.files if not f["path"].startswith("tests/"))
        return {"id": self.id, "heard": self.heard[:200], "does": self.does[:160], "kind": self.meant,
                "changed": f"{lines} line{'s' if lines != 1 else ''} of {_code_files(self)}",
                "checked": self.checks.get("said", "")[:160]}


def _short(text: str, n: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1].rsplit(" ", 1)[0] + "\u2026"


def _code_files(fix: Fix) -> str:
    names = [Path(f["path"]).name for f in fix.files if not f["path"].startswith("tests/")]
    return ", ".join(names) or "nothing"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_id(now: datetime | None = None) -> str:
    """An id no other fix has or gets: its folder is made with it. Chosen when a draft began, and its folder made only
    when it was done, two begun in the same minute had one id between them -- and a yes on the watch to the one put the
    other into Puck's code (2026-12-22)."""
    now = now or datetime.now()
    folder().mkdir(parents=True, exist_ok=True, mode=0o700)
    for n in range(1, 1000):
        candidate = f"{now:%Y%m%d-%H%M}-{n}"
        try:
            (folder() / candidate).mkdir(mode=0o700)
        except FileExistsError:
            continue
        return candidate
    raise RuntimeError("no free id for a fix this minute")


# ---- a run's own copies of Puck ----

_HELD: dict[Path, int] = {}


def work_folder() -> Path:
    """A folder for one run's copies of Puck, held by it for as long as it lives (a lock on it: _HELD), whichever way it
    ends: a try from the command line and the night's run may overlap, and each takes its own away (done_with)."""
    folder().mkdir(parents=True, exist_ok=True, mode=0o700)
    with privlog.Locked(folder()):   # (or it could be cleared away before it is held)
        work = Path(tempfile.mkdtemp(prefix=".work-", dir=folder()))
        _HELD[work] = os.open(work, os.O_RDONLY)
        fcntl.flock(_HELD[work], fcntl.LOCK_EX)
    return work


def done_with(work: Path) -> None:
    with privlog.Locked(folder()):   # (never from under a deletion that is looking through it: clear_work)
        shutil.rmtree(work, ignore_errors=True)
        os.close(_HELD.pop(work))


def new_cases(text: str) -> str:
    """What a copy's tests/test_learned.py has that Puck's own hasn't: the case of a fix being tried in it."""
    own = set((_live(SERVER_ROOT, LEARNED_TEST) or b"").decode("utf-8", "replace").splitlines())
    return "\n".join(line for line in text.splitlines() if line not in own)


def clear_work(where: Path | None = None, holds=lambda text: False) -> int:
    """Take away what runs cut short left behind -- the power, a reboot: copies of Puck with the sentence they were
    about in its tests, which no night looked at again, and no deletion could take away (2026-12-22). Of a run that is
    alive, only a copy whose new sentence `holds` says yes to: it is being deleted, and nothing may come of it. How many
    went."""
    where, n = where or folder(), 0
    if not where.is_dir():
        return 0
    with privlog.Locked(where):
        for work in where.glob(".work-*"):
            fd = os.open(work, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                gone = [work]
            except BlockingIOError:
                gone = [p.parents[1] for p in work.glob(f"*/{LEARNED_TEST}")
                        if holds(new_cases(p.read_text(encoding="utf-8", errors="replace")))]
            finally:
                os.close(fd)
            for p in gone:
                shutil.rmtree(p, ignore_errors=True)
                n += 1
    return n


# ---- kept ----


def _write(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Whole, and on the disk before it is used: a power cut leaves the old file or the new one (guard.py reads these
    to put Puck's code back)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(fix: Fix) -> None:
    if not ID.fullmatch(fix.id):
        raise ValueError(f"not a fix's id: {fix.id!r}")
    _write(folder() / fix.id / "fix.json", json.dumps(asdict(fix), indent=1, ensure_ascii=False).encode())


def one_at_a_time(change):
    """A change to a fix -- read, changed, written back -- with the fixes' folder lock held (privlog.Locked), which
    forget.py holds too while it takes deleted words out of a fix: a yes on the watch read a fix before a deletion
    declined it, and wrote it back after, the words and all (the second review, 2026-12-21). Across processes: the
    night's drafting and tools/puck fixes take it too. No folder, no fix: nothing to hold, nor a folder made for it."""
    @functools.wraps(change)
    def held(*args, **kwargs):
        if not folder().is_dir():
            return change(*args, **kwargs)
        with privlog.Locked(folder()):
            return change(*args, **kwargs)
    return held


def get(fix_id: str) -> Fix | None:
    if not ID.fullmatch(str(fix_id)):
        return None
    try:
        d = json.loads((folder() / fix_id / "fix.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    known = {f.name for f in fields(Fix)}
    try:
        fix = Fix(**{k: v for k, v in d.items() if k in known})
    except TypeError:
        log.error("fix %s can't be read: its fix.json lacks what every fix has", fix_id)
        return None
    if fix.id != fix_id or fix.state not in STATES or not _paths_ok(fix) or not _types_ok(fix):
        if fix_id not in _SAID_BAD:   # (once a fix: it is read at every connection)
            _SAID_BAD.add(fix_id)
            log.error("fix %s can't be read: its fix.json doesn't hold together", fix_id)
        return None
    if fix.state in _ON_ITS_WAY and (act := active()) is not None and act["id"] == fix.id:
        # active.json is written first, the fix's own record after it: stopped between the two (the power), guard.py
        # finished the files and the record said "drafted" of a fix in Puck's code for good -- on the watch to approve
        # or decline, and never taken into the repository -- or "shipped" of one taken out (2026-12-22)
        fix.state = _ON_ITS_WAY[fix.state].get(act["action"], fix.state)
    return fix


_SAID_BAD: set[str] = set()
_ON_ITS_WAY = {"drafted": {"ship": "shipping"}, "shipped": {"undo": "undoing"}}


def _types_ok(fix: Fix) -> bool:
    texts = (fix.made, fix.heard, fix.meant, fix.does, fix.day, fix.at, fix.kind, fix.pattern, fix.alternative,
             fix.like, fix.code, fix.model, fix.state, fix.decided, fix.shipped, fix.undone, fix.why)
    return (all(isinstance(t, str) for t in texts) and isinstance(fix.checks, dict) and len(fix.heard) <= 400
            and KIND.fullmatch(fix.meant) is not None and (not fix.pattern or PATTERN.fullmatch(fix.pattern) is not None)
            and all(isinstance(f.get("added", 0), int) and isinstance(f.get("removed", 0), int) for f in fix.files)
            and all(isinstance(v, bool) for v in (fix.told, fix.told_done, fix.pulled, fix.undo_pulled))
            and isinstance(fix.seconds, (int, float)))


def _paths_ok(fix: Fix) -> bool:
    """Only files the loop may write: what the model may edit and the loop's own test (fix.json is written by Puck,
    but read as if it weren't: a file that names any other path is never shipped)."""
    return bool(fix.files) and all(isinstance(f, dict) and f.get("path") in (*MAY_EDIT, LEARNED_TEST)
                                   and isinstance(f.get("before"), str) and isinstance(f.get("after"), str)
                                   for f in fix.files)


def all_fixes() -> list[Fix]:
    if not folder().exists():
        return []
    out = [f for p in sorted(folder().iterdir()) if p.is_dir() and (f := get(p.name)) is not None]
    return sorted(out, key=lambda f: f.id)


def waiting() -> list[Fix]:
    """Drafted, checked, and waiting for your yes or no."""
    return [f for f in all_fixes() if f.state == "drafted"]


def ready(root: Path | None = None) -> list[Fix]:
    """Those of them that a yes puts in: what is offered. The others Puck's code has changed under since they were checked,
    by a deploy, and they go through its tests again before they are (_night.again). Two were said to be waiting and to pass
    every test, and a yes to each was turned down (2026-12-25)."""
    root, out = root or SERVER_ROOT, waiting()
    code = code_hash(root) if out else ""
    return [f for f in out if fits(f, root, code)]


def not_ready(root: Path | None = None) -> list[Fix]:
    """...and those others."""
    fit = {f.id for f in ready(root)}
    return [f for f in waiting() if f.id not in fit]


def for_heard(heard: str, meant: str) -> Fix | None:
    """The fix already made for these words and this command: a declined one isn't drafted again, nor one that failed.
    A stale one is (Puck's code changed under it), so it isn't counted."""
    key = _key(heard)
    return next((f for f in all_fixes() if _key(f.heard) == key and f.meant == meant and f.state != "stale"), None)


def _without_fixes(path: str, data: bytes) -> bytes:
    """One of the two files a fix writes, without the lines that fixes have added to it."""
    mark = (CASE_MARK if path == LEARNED_TEST else LEARNED_MARK).encode()
    return b"".join(line for line in data.splitlines(keepends=True)
                    if mark not in line or ID.fullmatch(line.rpartition(mark)[2].rstrip(b"\n").decode("ascii", "replace")) is None)


def fits(fix: Fix, root: Path | None = None, code: str = "") -> bool:
    """Does a yes put it in? Puck's code must be as it was when the fix was checked -- but for the lines of other fixes, gone
    in or come out since: this one's goes in beside them (beside). Each yes had sent the others off, to pass all the tests
    again with that one line in: they were gone from the watch for four minutes (2026-12-28). code: code_hash(root), if known."""
    root = root or SERVER_ROOT
    if fix.code != (code or code_hash(root)):
        return False
    if not _changed_since(fix, root, "before"):
        return True
    try:
        return bool(fix.pattern and fix.alternative) and {f["path"] for f in fix.files} == {*MAY_EDIT, LEARNED_TEST} and all(
            _without_fixes(f["path"], _live(root, f["path"]) or b"") == _without_fixes(f["path"], _kept(fix, "before", f["path"]) or b"")
            for f in fix.files)
    except (OSError, ValueError):   # (its own copies are damaged: ship says so)
        return False


def beside(fix: Fix, root: Path | None = None) -> dict[str, bytes]:
    """The two files as they are now, with this fix's line in each: the very lines it was checked with, written again."""
    code, cases = ((_live(root or SERVER_ROOT, p) or b"").decode("utf-8") for p in (*MAY_EDIT, LEARNED_TEST))
    return {MAY_EDIT[0]: with_learned(code, fix.pattern, fix.alternative, fix.id, fix.like).encode("utf-8"),
            LEARNED_TEST: with_case(cases, fix.heard, fix.meant, fix.id, fix.like).encode("utf-8")}


def its_files(fix: Fix) -> dict[str, bytes | None]:
    """...and the very ones it was checked with."""
    return {f["path"]: _kept(fix, "after", f["path"]) for f in fix.files}


def outdated(fix: Fix, root: Path | None = None) -> str:
    """What of Puck's code changed since this fix's files were made, or '': they go in whole, only over what they were made from."""
    root = root or SERVER_ROOT
    return _changed_since(fix, root, "before") or ("the rest of Puck's code" if fix.code != code_hash(root) else "")


def to_check_again(root: Path | None = None) -> list[Fix]:
    """The fixes Puck's code changed under: first those you approved when it was too late ("I'll draft it again
    tonight"), then those still waiting, which can't go in as they are and aren't offered meanwhile (ready). One of them for
    the same words, the last; none whose words you deleted (they are nowhere any more)."""
    if active() is not None:
        return []   # (one is on its way in, or out: the code isn't yet what it will be)
    out = {(_key(f.heard), f.meant): f for f in all_fixes() if f.alternative and (
        for_heard(f.heard, f.meant) is None and f.why != NO_NEED if f.state == "stale" else f.state == "drafted" and not fits(f, root))}
    return sorted(out.values(), key=lambda f: f.state != "stale")


@one_at_a_time
def set_aside(fix_id: str, state: str, why: str) -> None:
    """A fix nobody decided, or approved too late, is over: no longer needed ("stale"), or "failed", which is told."""
    if (fix := get(fix_id)) is not None and fix.state in ("drafted", "stale"):
        fix.state, fix.why = state, why
        save(fix)


def _key(text: str) -> str:
    return " ".join(re.sub(r"[^\w' ]", " ", text.lower()).split())


_WORDING_CHARS = re.compile(r"[a-z0-9 '\-.,!?()|:\\]*")
_NEVER_MATCH = ("what's the melting point of agarose", "incubate for 30 minutes at 37 degrees right",
                "set a timer for five minutes")   # (and everyday talk: skills.ORDINARY)


def wording_problem(wording: str) -> str:
    """'' when a wording may go into a pattern, else what is wrong with it, for the model. A wording is words, groups
    "(?:...)", choices "|" and optional parts "?" -- no repeats ("*", "+", "{...}"), which is what lets a pattern take
    seconds, or minutes, on a long sentence (one with six of them took 100 s on 200 letters: the review), and at most
    MOST_OPTIONAL optional parts. Then it must compile, can't run away (skills.runaway), and match no ordinary talk."""
    from ..skills import ORDINARY, runaway
    if not isinstance(wording, str) or not wording or len(wording) > 300 or "\n" in wording:
        return "The wording must be one line of at most 300 characters."
    if _WORDING_CHARS.fullmatch(wording) is None or re.search(r"[*+{}]", wording):
        return ("Write the wording with lowercase words, spaces, apostrophes, (?:...) groups, | and ? only: no *, + or "
                "{...}, no character classes, no flags.")
    if re.search(r"\((?!\?:)", wording):
        return "Groups are written (?:...) only."
    if len(re.findall(r"(?<!\()\?", wording)) > MOST_OPTIONAL:
        return f"At most {MOST_OPTIONAL} optional parts (?) in a wording."
    try:
        compiled = re.compile(wording)
    except re.error as e:
        return f"That isn't a regular expression Python compiles: {e}."
    if runaway(wording):
        return "That wording can take Python exponentially long on some sentences: write it more plainly."
    if any(compiled.fullmatch(t) for t in (*ORDINARY, *_NEVER_MATCH)):
        return "That wording matches ordinary talk too: make it match only this request and its rewordings."
    return ""


def combined_problem(compiled_pattern, wording: str) -> str:
    """'' when the pattern and the wording compile together as learned_line puts them, else why not."""
    from ..commands import _all_said
    if isinstance(compiled_pattern, list):   # (SAME_AS: each wording for itself)
        compiled_pattern = re.compile("")
    try:
        re.compile("(?:" + compiled_pattern.pattern + ")|" + _all_said(wording), compiled_pattern.flags)
    except (re.error, AttributeError, TypeError) as e:
        return f"the pattern and the wording don't compile together: {e}"
    return ""


@functools.lru_cache(maxsize=2)   # (commands.py takes a third of a second to read, and a night reads it for every case)
def pattern_names(source: str) -> frozenset[str]:
    """The patterns commands.py compiles at its top level (NAME = re.compile(...)): what a fix may widen."""
    out = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == "re.compile" \
                and PATTERN.fullmatch(node.targets[0].id):
            out.add(node.targets[0].id)
    return frozenset(out)


def learned_line(pattern: str, alternative: str, fix_id: str, like: str = "") -> str:
    """The one line a fix adds to commands.py, written here and never by the model: the pattern as it was, or the new
    wording and nothing else said (commands._all_said); or, for SAME_AS, the wording and the sentence it means. The wording
    goes in as a string literal (repr): whatever the model said, it stays a string."""
    if PATTERN.fullmatch(pattern) is None or ID.fullmatch(fix_id) is None or not isinstance(alternative, str) \
            or "\n" in alternative or len(alternative) > 300:
        raise ValueError("not a pattern, a wording and a fix's id")
    if pattern == SAME_AS:
        if not isinstance(like, str) or not like or "\n" in like or len(like) > 200:
            raise ValueError("not a sentence it means the same as")
        return f"{SAME_AS}.append(({alternative!r}, {like!r}))   {LEARNED_MARK}{fix_id}\n"
    return (f'{pattern} = re.compile("(?:" + {pattern}.pattern + ")|" + _all_said({alternative!r}), {pattern}.flags)'
            f"   {LEARNED_MARK}{fix_id}\n")


def made_by(source: str, name: str) -> list[ast.stmt]:
    """The statements of commands.py that make a pattern what it is, or the list of what means the same (SAME_AS): the first,
    and then a line for each fix."""
    body = ast.parse(source).body
    if name == SAME_AS:
        out = [node for node in body if isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == SAME_AS
               or isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == f"{SAME_AS}.append"]
    else:
        out = [node for node in body if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)]
    if not out:
        raise ValueError("commands.py has no list of what means the same" if name == SAME_AS else f"{name} isn't a pattern commands.py compiles")
    return out


def with_learned(source: str, pattern: str, alternative: str, fix_id: str, like: str = "") -> str:
    """commands.py with the fix's line, after the pattern's last assignment (an earlier fix's line, if any)."""
    if pattern != SAME_AS and pattern not in pattern_names(source):
        raise ValueError(f"{pattern} isn't a pattern commands.py compiles")
    last = max(node.end_lineno or node.lineno for node in made_by(source, pattern))
    lines = source.splitlines(keepends=True)
    return "".join(lines[:last]) + learned_line(pattern, alternative, fix_id, like) + "".join(lines[last:])


def without_learned(source: str, fix_id: str) -> str:
    mark = f"{LEARNED_MARK}{fix_id}\n"
    return "".join(line for line in source.splitlines(keepends=True) if not line.endswith(mark))


def case_line(heard: str, meant: str, fix_id: str, like: str = "") -> str:
    if KIND.fullmatch(meant) is None or ID.fullmatch(fix_id) is None:
        raise ValueError("not a command and a fix's id")
    return f"    ({heard!r}, {meant!r}{f', {like!r}' if like else ''}),   {CASE_MARK}{fix_id}\n"


def with_case(test_source: str, heard: str, meant: str, fix_id: str, like: str = "") -> str:
    if CASES_GO_UNDER not in test_source:
        raise ValueError(f"{LEARNED_TEST} hasn't the line new cases go under")
    return test_source.replace(CASES_GO_UNDER, CASES_GO_UNDER + case_line(heard, meant, fix_id, like), 1)


def without_case(test_source: str, fix_id: str) -> str:
    mark = f"{CASE_MARK}{fix_id}\n"
    return "".join(line for line in test_source.splitlines(keepends=True) if not line.endswith(mark))


def code_hash(root: Path) -> str:
    """All of Puck's code and tests but the files a fix writes: a fix is shipped only onto the code it was checked
    with (a deploy since makes it stale, and it is checked again)."""
    h = hashlib.sha256()
    for base in ("src", "tests"):
        for path in sorted((root / base).rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if rel in (*MAY_EDIT, LEARNED_TEST) or "__pycache__" in rel:
                continue
            h.update(rel.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def keep_files(fix: Fix, before: dict[str, bytes | None], after: dict[str, bytes]) -> None:
    """The files a fix replaces and its own, kept beside it, and its patch (paths as in the repository: server/...)."""
    base = folder() / fix.id
    fix.files = []
    patch: list[str] = []
    for path, new in sorted(after.items()):
        old = before.get(path)
        if old is not None:
            _write(base / "before" / path, old)
        _write(base / "after" / path, new)
        diff = list(difflib.unified_diff((old or b"").decode().splitlines(keepends=True),
                                         new.decode().splitlines(keepends=True),
                                         fromfile=f"a/server/{path}" if old is not None else "/dev/null",
                                         tofile=f"b/server/{path}"))
        patch += diff
        fix.files.append({"path": path, "before": sha(old) if old is not None else "", "after": sha(new),
                          "added": sum(1 for l in diff if l.startswith("+") and not l.startswith("+++")),
                          "removed": sum(1 for l in diff if l.startswith("-") and not l.startswith("---"))})
    _write(base / "patch.diff", "".join(l if l.endswith("\n") else l + "\n\\ No newline at end of file\n"
                                        for l in patch).encode())


def note(fix: Fix, text: str) -> None:
    path = folder() / fix.id / "notes.txt"
    old = path.read_bytes() if path.exists() else b""
    _write(path, old + f"--- {_now()}\n{text.rstrip()}\n".encode())


# ---- shipping, and undoing ----


def active() -> dict | None:
    try:
        d = json.loads(active_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("action") in ("ship", "undo") and ID.fullmatch(str(d.get("id"))) else None


def _live(root: Path, path: str) -> bytes | None:
    try:
        return (root / path).read_bytes()
    except FileNotFoundError:
        return None


def _put(root: Path, path: str, data: bytes | None) -> None:
    """One file put in place whole (a reader sees the old one or the new one), or taken away for None."""
    target = root / path
    if data is None:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    _write(target, data, target.stat().st_mode & 0o777 if target.exists() else 0o644)


def _kept(fix: Fix, which: str, path: str) -> bytes | None:
    """A file kept beside the fix ("before" or "after"), checked against its hash; None for "no such file"."""
    want = next(f[which] for f in fix.files if f["path"] == path)
    if not want:
        return None
    data = (folder() / fix.id / which / path).read_bytes()
    if sha(data) != want:
        raise ValueError(f"the {which} copy of {path} kept with fix {fix.id} isn't what was checked")
    return data


def _changed_since(fix: Fix, root: Path, which: str) -> str:
    """'' when every file the fix touches is as `which` ("before", "after") says; else the first that isn't."""
    for f in fix.files:
        live = _live(root, f["path"])
        if (sha(live) if live is not None else "") != f[which]:
            return f["path"]
    return ""


@one_at_a_time
def ship(fix_id: str, root: Path | None = None) -> str:
    """Put an approved fix's files in: '' when they are, and Puck has to take them in (live.put_in; else restart_soon), or why
    not, in words Puck can say."""
    from .. import machines
    root = root or SERVER_ROOT   # (looked up now: a default bound at import would escape a test's stand-in)
    fix = get(fix_id)
    if fix is None:
        return "I can't find that fix any more."
    if fix.state != "drafted":
        return f"That fix is {fix.state} already."
    if machines.standing_down():
        return "I'm standing down, so I won't change my own code. Say stand up first."
    if active() is not None:
        return "I'm still putting another fix in, or taking one out. Try again in a minute."
    if (changed := outdated(fix, root)):
        fix.state, fix.why, fix.told = "stale", f"{changed} changed after it was checked", False   # (then it is news)
        save(fix)
        return ("My code changed since I checked that fix, so I've set it aside. I'll draft it again tonight if it's "
                "still needed.")
    try:
        new = {f["path"]: _kept(fix, "after", f["path"]) for f in fix.files}
        for f in fix.files:   # (and the way back, checked while nothing has changed yet)
            _kept(fix, "before", f["path"])
    except (OSError, ValueError) as e:
        log.error("fix %s can't be shipped: %s", fix.id, e)
        fix.state, fix.why = "failed", f"its files can't be read back: {e}"
        save(fix)
        return "That fix's files are damaged, so I've set it aside."
    # (said first: if Puck stops in the middle, guard.py puts the rest in before the next start, and the old files
    # back if Puck can't start with them)
    _write(active_file(), _active(fix, "ship", new))
    done: list[str] = []
    try:
        fix.state, fix.decided = "shipping", _now()
        save(fix)
        for path, data in new.items():
            _put(root, path, data)
            done.append(path)
    except Exception as e:  # noqa: BLE001 -- half in: what went in goes back out, and Puck goes on as it was
        log.error("fix %s: couldn't be put in (%s: %s): putting back what went in", fix.id, type(e).__name__, e)
        for back in done:
            try:
                _put(root, back, _kept(fix, "before", back))
            except Exception:  # noqa: BLE001
                log.exception("fix %s: couldn't put %s back: guard.py will, at the next start", fix.id, back)
                try:   # (counted as if Puck had failed to start with it already: the next start puts it all back)
                    act = json.loads(active_file().read_text(encoding="utf-8"))
                    _write(active_file(), json.dumps({**act, "starts": MOST_STARTS}).encode())
                except Exception:  # noqa: BLE001
                    log.exception("fix %s: couldn't mark it for guard.py", fix.id)
                return "That fix half went in and I couldn't take it out: I'll put my old code back when I restart."
        active_file().unlink(missing_ok=True)
        try:
            fix.state, fix.why = "failed", f"its files couldn't be written: {e}"
            save(fix)
        except Exception:  # noqa: BLE001
            log.exception("fix %s: couldn't record that it failed", fix.id)
        return "I couldn't write that fix's files, so I've left my code as it was."
    log.info("fix %s: its files are in (%s)", fix.id, ", ".join(new))
    return ""


@one_at_a_time
def put_beside(fix_id: str, files: dict[str, bytes], root: Path | None = None) -> None:
    """These (beside) are the files that a yes to it puts in now, tested as they are, and what is there now is the way back."""
    root = root or SERVER_ROOT
    if (fix := get(fix_id)) is not None and fix.state == "drafted" and fits(fix, root):   # (else ship says what became of it)
        keep_files(fix, {p: _live(root, p) for p in files}, files)
        save(fix)


def _boot() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def _active(fix: Fix, action: str, after: dict[str, bytes | None]) -> bytes:
    """active.json: which fix, what is being done, by which run of Puck -- and the files themselves, both ways (each
    with its hash), so guard.py can put them back even if the fix's own folder is damaged."""
    files = []
    for f in fix.files:
        before = _kept(fix, "before", f["path"])
        files.append({"path": f["path"], "before": f["before"], "after": f["after"],
                      "before_b64": base64.b64encode(before).decode() if before is not None else None,
                      "after_b64": base64.b64encode(after[f["path"]]).decode() if after.get(f["path"]) is not None
                      else None})
    return json.dumps({"id": fix.id, "action": action, "starts": 0, "at": _now(), "pid": os.getpid(),
                       "boot": _boot(), "files": files}).encode()


def last_shipped() -> Fix | None:
    shipped = [f for f in all_fixes() if f.state == "shipped"]
    return max(shipped, key=lambda f: f.shipped) if shipped else None


def _kept_anew(fix: Fix, root: Path) -> bool:
    """The way back from the last fix, made for the files as they are now: with its one line in each, and without, all
    else as it is. For after a deploy, which takes in the fix and more (tools/puck-fixes-pull, tools/box-install):
    compared whole with what the fix had left, the files had changed, and the last fix could never be undone -- "undo
    the later fixes first", and there were none (2026-12-22). False, and nothing kept, when a file hasn't exactly one
    line with the fix's mark, or isn't Python without it."""
    now, without = {}, {}
    for path in (f["path"] for f in fix.files):
        try:
            text = (_live(root, path) or b"").decode("utf-8")
            out = without_case(text, fix.id) if path == LEARNED_TEST else without_learned(text, fix.id)
            compile(out, path, "exec")
        except (ValueError, SyntaxError):
            return False
        if text.count("\n") - out.count("\n") != 1:
            return False
        now[path], without[path] = text.encode("utf-8"), out.encode("utf-8")
    keep_files(fix, without, now)
    save(fix)
    log.info("fix %s: Puck's code has changed since it went in: only its own lines are taken out", fix.id)
    return True


def _way_back(fix: Fix | None, root: Path) -> tuple[str, dict[str, bytes | None]]:
    """(why a shipped fix can't come out again, or ''; and its files as they are without it)"""
    if fix is None:
        return "There's no fix of mine to undo.", {}
    if fix.state != "shipped":
        return f"That fix is {fix.state}, so there's nothing to undo.", {}
    if active() is not None:
        return STILL_AT_ONE, {}
    if (changed := _changed_since(fix, root, "after")):
        if last_shipped().id != fix.id:
            return (f"{Path(changed).name} has changed since that fix went in, so undoing it would undo more. "
                    "Undo the later fixes first."), {}
        if not _kept_anew(fix, root):
            return (f"{Path(changed).name} has changed since that fix went in, and what it added isn't there any more "
                    "as I wrote it, so I can't take it out myself."), {}
    try:
        return "", {f["path"]: _kept(fix, "before", f["path"]) for f in fix.files}
    except (OSError, ValueError) as e:
        log.error("fix %s can't be undone: %s", fix.id, e)
        return "The copy I kept of the old files is damaged, so I can't undo that fix myself.", {}


@one_at_a_time
def way_back(fix_id: str | None = None, root: Path | None = None) -> tuple[str, dict[str, bytes | None]]:
    """The same of the last one, or of the one that is named: what undo would say, and leave."""
    return _way_back(get(fix_id) if fix_id else last_shipped(), root or SERVER_ROOT)


@one_at_a_time
def undo(fix_id: str | None = None, root: Path | None = None) -> str:
    """Take a shipped fix's files out again (the last one's, unless one is named): '' when the old ones are back and Puck has
    to let go of it (live.take_out; else restart_soon), or why not."""
    root, fix = root or SERVER_ROOT, get(fix_id) if fix_id else last_shipped()
    why, old = _way_back(fix, root)
    if why:
        return why
    _write(active_file(), _active(fix, "undo", {f["path"]: _kept(fix, "after", f["path"]) for f in fix.files}))
    fix.state = "undoing"
    save(fix)
    for path, data in old.items():
        _put(root, path, data)
    log.info("fix %s: its files are out again", fix.id)
    return ""


@one_at_a_time
def decline(fix_id: str, why: str = "declined") -> str:
    fix = get(fix_id)
    if fix is None:
        return "I can't find that fix any more."
    if fix.state != "drafted":
        return f"That fix is {fix.state} already."
    fix.state, fix.decided, fix.why = "declined", _now(), why[:200]
    save(fix)
    log.info("fix %s: declined", fix.id)
    return ""


def _done_here(fix: Fix, action: str, root: Path | None = None) -> bool:
    """Are the fix's files all as `action` ("ship", "undo") leaves them?"""
    return not _changed_since(fix, root or SERVER_ROOT, "after" if action == "ship" else "before")


def _not_its(fix: Fix, root: Path) -> str:
    """The first of the fix's files that is neither as the fix found it nor as it leaves it ('' when there is none):
    one something else wrote meanwhile (a deploy, a checkout, a hand), which guard.py leaves alone."""
    for f in fix.files:
        live = _live(root, f["path"])
        if (sha(live) if live is not None else "") not in (f["before"], f["after"]):
            return f["path"]
    return ""


@one_at_a_time
def confirm_started(root: Path | None = None) -> Fix | None:
    """Puck is up and has been for CONFIRM_AFTER_S: the fix it was shipping (or undoing) stays as it is. The fix, when
    there was one. Only one put in by an earlier run of Puck (another process, or another boot): one approved in this
    run's own first half minute is confirmed by the next run, which is the one that has it in (else guard.py would
    never see a fix Puck can't start with). Never by the clock, which may step. And only with all its files as it
    leaves them: a run stopped half way through left some as they were, and guard.py finishes that at the next start."""
    act = active()
    if act is None:
        return None
    if act.get("pid") == os.getpid() and act.get("boot", "") == _boot():
        return None   # (this run put it in: the next one, which has it in, confirms it)
    fix = get(act["id"])
    if fix is not None and fix.state in ("shipping", "undoing") and not _done_here(fix, act["action"], root):
        way = "in" if act["action"] == "ship" else "out"
        if theirs := _not_its(fix, root or SERVER_ROOT):
            # A file something else wrote meanwhile is nobody's here to finish: guard.py leaves it alone, so waiting for
            # it kept active.json for good -- the fix never confirmed, and every later one told "try again in a minute"
            # (the second review, 2026-12-21: a deploy in the half minute after a fix went in). Said, and let go of.
            fix.state, fix.why = "failed", f"{Path(theirs).name} was changed by something else while it went {way}"
            save(fix)
            active_file().unlink(missing_ok=True)
            log.error("fix %s: %s, so it is left as it is", fix.id, fix.why)
            return fix
        log.error("fix %s: Puck started without all of its files %s, so it isn't confirmed: guard.py finishes it at "
                  "the next start", fix.id, way)
        return None
    return _stays(fix, act["action"], "Puck started")


def _stays(fix: Fix | None, action: str, how: str) -> Fix | None:
    """What was begun with it is done: nothing is left for guard.py to look after."""
    if fix is not None and action == "ship" and fix.state == "shipping":
        fix.state, fix.shipped = "shipped", _now()
        save(fix)
        log.info("fix %s: %s with it, so it stays", fix.id, how)
    elif fix is not None and action == "undo" and fix.state == "undoing":
        fix.state, fix.undone = "undone", _now()
        save(fix)
        log.info("fix %s: undone, and %s without it", fix.id, how)
    active_file().unlink(missing_ok=True)
    return fix


@one_at_a_time
def taken_in(fix_id: str, root: Path | None = None) -> bool:
    """The running Puck has it in, or has let go of it, just as if it had started with the files as they are now (live.py):
    it stays so, unless they are no longer what it left there."""
    act, fix = active(), get(fix_id)
    if act is None or fix is None or act["id"] != fix.id or not _done_here(fix, act["action"], root):
        return False
    _stays(fix, act["action"], "Puck goes on")
    return True


_ending = False


def restart_soon(after_s: float = RESTART_AFTER_S) -> None:
    """Puck ends itself, so systemd starts it again with the files as they are now (Restart=always): after a moment,
    so what it is saying is heard."""
    import asyncio
    import signal
    global _ending
    _ending = True
    asyncio.get_running_loop().call_later(after_s, os.kill, os.getpid(), signal.SIGTERM)


def ending() -> bool:
    """Is Puck about to restart? No time to begin with anything then."""
    return _ending


START_S: float | None = None   # what this run took from its beginning until it could be talked to (app.py)


def back_s() -> int:
    """How long Puck is gone when it restarts: what this start of it took, and what goes before that, in fives."""
    return 5 * math.ceil((START_S + BEFORE_START_S) / 5) if START_S is not None and 0 < START_S < 55 else 30


def back_in() -> str:
    """...as it is said. It was "a few seconds", and took twenty-seven (2026-12-28)."""
    return f"in about {back_s()} seconds"


# ---- said ----


def does(kind: str) -> str:
    """What Puck does for a command, in words (abilities.py), for "understand X as: ..."."""
    from .. import abilities
    for a in abilities.ABILITIES:
        if kind in a.kinds:
            return a.said
    return kind.replace("_", " ")


def does_as(cmd) -> str:
    """What Puck does for this very command, for "I'll ..." and "understand X as: ...". Its kind doesn't say which way:
    "Shut off the flashlight", taught as the flashlight on, stood on the watch as "I'll change my screen: brightness,
    blackout mode, a flashlight" -- and approved, it switched the light on (an audit, 2026-12-22)."""
    from .. import commands, meant, routines
    if (words := routines.described(cmd, "")):
        return words
    for _, offer in meant.WAYS.get(cmd.kind, ()):
        if commands.parse(offer) == cmd:
            return f"do as for \u201c{offer}\u201d"
    return does(cmd.kind)


def untold() -> list[Fix]:
    return [f for f in ready() if not f.told]


@one_at_a_time
def mark_told(fixes: list[Fix]) -> None:
    for f in fixes:
        if (now := get(f.id)) is not None and not now.told:
            now.told = True
            save(now)


def said_waiting(fixes: list[Fix]) -> str:
    if not fixes:
        return ""
    checked = [str(f.checks.get("said", "")) for f in fixes]   # (as the watch shows it: some tests may fail anyway)
    if len(fixes) == 1:
        how = f"{checked[0][0].upper()}{checked[0][1:].rstrip('.')}. " if checked[0] else ""
        why = {"reported": "I looked at the bug you reported, and drafted", "practice": "There was nothing to fix last night, so I practised, and drafted"}
        return (f"{why.get(fixes[0].checks.get('from', ''), 'I drafted')} a fix to my own code: to understand \u201c{_short(fixes[0].heard)}\u201d as: "
                f"{fixes[0].does}. {how}It's waiting for you on your watch's screen.")
    how = ", and all my tests pass with each" if all(c.startswith("all ") for c in checked) else ""
    return f"I drafted {len(fixes)} fixes to my own code{how}. They're waiting for you on your watch's screen."


def said_list(fixes: list[Fix], where: str) -> list[str]:
    """To whoever asks what is waiting: what Puck would understand with them, all in one breath; what else there is to know of
    each stands on the watch. Three took 39 s to read out, each with the same words around it, and were stopped half way
    (2026-12-28). where: how to decide them, from here."""
    if not fixes:
        return []
    it, n = ("it", 1) if len(fixes) == 1 else ("them", len(fixes))
    each = [f"\u201c{_short(f.heard, 40)}\u201d as " + (f"\u201c{_short(f.like, 40)}\u201d" if f.like else f"asking me to {re.split(r'[,:;]', f.does)[0]}")
            for f in fixes[:3]]
    if n > 3:
        each.append(f"{n - 3} more")
    return [f"{'A fix' if n == 1 else f'{n} fixes'} to my own code {'is' if n == 1 else 'are'} waiting for you, tested.",
            f"With {it}, I'd understand {', '.join(each[:-1])}{' and ' if n > 1 else ''}{each[-1]}.", where.format(it=it)]


def said_not_ready(fixes: list[Fix], beside: bool = False) -> str:
    """Of those Puck's code has changed under, to whoever asks what is waiting. beside: said after those that are ready."""
    if not fixes:
        return ""
    more = "another " if beside else ""
    what, they, are, them = (f"{more or 'a '}fix", "it has", "it's", "it") if len(fixes) == 1 else \
        (f"{len(fixes)} {'more ' if beside else ''}fixes", "they have", "they're", "them")
    return (f"I drafted {what}, but my code has changed since, so {they} to pass my tests again before {are} yours to decide. "
            f"You'll find {them} on your watch's screen then.")


# ---- into the repository ----


def out_of_git() -> list[Fix]:
    """The fixes whose state on this machine isn't in the repository yet: shipped and not pulled, or undone after
    being pulled. A deploy from the repository would quietly undo them (tools/box-install refuses)."""
    return [f for f in all_fixes() if (f.state in ("shipped", "shipping") and not f.pulled)
            or (f.state in ("undone", "undoing") and f.pulled and not f.undo_pulled)]


def export() -> list[dict]:
    """What tools/puck-fixes-pull takes into the repository: {"id", "undo", "pattern", "alternative", "heard",
    "meant", "message"} -- the change itself, which it writes again with learned_line and case_line, never a patch it
    would have to trust. Fixes in the order they shipped, then undos newest first (each line is found by its fix's
    mark, so the order is only for the history)."""
    ships, undos = [], []
    for fix in out_of_git():
        if fix.state in ("shipping", "undoing") or not fix.pattern:
            continue   # (until Puck has started with it, it may yet be put back)
        undoing = fix.state == "undone"
        verb = "Undo Puck's own fix" if undoing else "Puck's own fix"
        message = (f"{verb} {fix.id}: a new way to ask for {fix.meant}\n\n"
                   f"Drafted on the box by {fix.model or 'its model'} on {fix.made[:10]} from the nightly review, "
                   f"checked by the whole test suite ({fix.checks.get('said', '')}), approved on the watch "
                   f"{fix.decided[:16].replace('T', ' ')}" + (f", undone {fix.undone[:16].replace('T', ' ')}" if undoing
                                                              else "") + ".")
        (undos if undoing else ships).append((fix.undone if undoing else fix.shipped, {
            "id": fix.id, "undo": undoing, "pattern": fix.pattern, "alternative": fix.alternative,
            "heard": fix.heard, "meant": fix.meant, "like": fix.like, "message": message}))
    return [d for _, d in sorted(ships, key=lambda x: x[0])] + [d for _, d in sorted(undos, key=lambda x: x[0],
                                                                                    reverse=True)]


@one_at_a_time
def mark_pulled(fix_id: str, undo: bool = False) -> bool:
    fix = get(fix_id)
    if fix is None:
        return False
    if undo:
        fix.undo_pulled = True
    else:
        fix.pulled = True
    save(fix)
    return True


# ---- what is waiting: fixes, and skills drafted from your wishes ----


def waiting_skills() -> list:
    """Skills the box drafted from your wish list and you haven't approved or declined (skills/_draft.py)."""
    from ..skills import yours_dir
    from ..skills._draft import waiting_drafts
    try:
        return waiting_drafts(yours_dir())
    except Exception:  # noqa: BLE001 -- a drafts folder in trouble hides only the drafts
        log.exception("couldn't read the drafted skills")
        return []


def _told_skills_file() -> Path:
    return folder() / "told-skills.json"


def untold_skills() -> list:
    from ..skills import read_file, yours_dir
    from ..skills._draft import as_drafted

    def mine(name: str) -> bool:   # (what somebody else wrote under my heading is no news of mine: 2026-12-22)
        try:
            return as_drafted(name, read_file(yours_dir() / f"{name}.py"))
        except (OSError, ValueError):
            return False
    try:
        told = set(json.loads(_told_skills_file().read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        told = set()
    return [s for s in waiting_skills() if s.name not in told and mine(s.name)]


def mark_skills_told(skills: list) -> None:
    try:
        told = set(json.loads(_told_skills_file().read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        told = set()
    _write(_told_skills_file(), json.dumps(sorted(told | {s.name for s in skills})).encode())


def _told_stopped_file() -> Path:
    return folder() / "told-stopped.json"


def _told_stopped() -> set[str]:
    try:
        return set(json.loads(_told_stopped_file().read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return set()


def _stopped_key(stopped: tuple[str, str]) -> str:   # (a routine's words are theirs: not written down here)
    return sha("\n".join(stopped).encode())[:16]


def untold_stopped() -> list[tuple[str, str]]:
    """(which, why) for each routine and skill of yours that can't run any more, and that Puck hasn't said so of yet. A
    new version with a command of the same words ended a routine, and only the log said it (2026-12-22)."""
    from ..skills import registry
    if (stopped := registry().stopped()) is None:
        return []
    told, now = _told_stopped(), {_stopped_key(s) for s in stopped}
    if told - now:   # (it runs again: should it stop another time, that is news again)
        _write(_told_stopped_file(), json.dumps(sorted(told & now)).encode())
    return [s for s in stopped if _stopped_key(s) not in told][:2]


def mark_stopped_told(stopped: list[tuple[str, str]]) -> None:
    if stopped:
        _write(_told_stopped_file(), json.dumps(sorted(_told_stopped() | {_stopped_key(s) for s in stopped})).encode())


def said_stopped(stopped: list[tuple[str, str]]) -> str:
    return " ".join(f"Your {which} can't run: {_short(why.split('; ')[0].replace('_', ' '), 200).rstrip('.')}."
                    for which, why in stopped)


_LITTLE_WORDS = frozenset("the a an my your new one that which it me for to of and in on with".split())


def _fits(word: str, words: list[str]) -> bool:
    """Is it one of these, or another form of one ("flipping" for flip, "calculator" for calculate)?"""
    return any(word.rstrip("s") == w.rstrip("s") or
               len(os.path.commonprefix([word, w])) >= max(4, min(len(word), len(w)) - 1) for w in words)


def skill_called(words: str, drafts: list, on: list = (), on_first: bool = False) -> object | None:
    """The skill of yours these words name, waiting (`drafts`) or turned on (`on`): by its name ("coin flip" for
    coin_flip), or by words that all fit its name or what it says it does; the only draft there is, for "the new skill".
    All of them: for one word in common, "delete the dilution calculator skill" -- a skill that is on -- had deleted
    the draft of a serial dilution (2026-12-22). `on_first`: which of the two is meant when the words fit both."""
    said = " ".join(re.sub(r"[^a-z0-9 ]", " ", words.lower()).split())
    if said in ("", "new", "drafted", "new drafted", "that", "this", "last", "latest", "wished", "wished for"):
        return drafts[0] if len(drafts) == 1 else None
    for s in (*on, *drafts):
        if said == s.name.replace("_", " ") or said == s.name:
            return s
    want = [w for w in said.split() if w not in _LITTLE_WORDS]
    for some in ((on, drafts) if on_first else (drafts, on)):
        fit = [s for s in some if want and
               all(_fits(w, re.findall(r"[a-z0-9]+", f"{s.name.replace('_', ' ')} {s.said}".lower())) for w in want)]
        if fit:
            return fit[0] if len(fit) == 1 else None
    return None


def said_skills(drafts: list) -> str:
    if not drafts:
        return ""
    if len(drafts) == 1:
        d = drafts[0]
        return (f"From your wish list, I drafted a skill to {d.said}. Say turn on the {d.name.replace('_', ' ')} "
                "skill to use it.")
    names = ", ".join(d.name.replace("_", " ") for d in drafts[:-1]) + " and " + drafts[-1].name.replace("_", " ")
    return f"From your wish list, I drafted {len(drafts)} skills: {names}. Say turn on, then a skill's name, to use one."


def done_untold() -> list[Fix]:
    """Fixes shipped, failed or undone that Puck hasn't said so of yet."""
    return [f for f in all_fixes() if f.state in ("shipped", "failed", "undone") and not f.told_done]


def in_now(root: Path | None = None) -> list[Fix]:
    """Fixes in the code this run of Puck is running, not yet said to be: shipped, or still being shipped when this run
    is the one that started with it in (confirm_started keeps it CONFIRM_AFTER_S later) -- all of it in."""
    out = [f for f in done_untold() if f.state == "shipped"]
    act = active()
    if act is not None and act.get("action") == "ship" and not (act.get("pid") == os.getpid()
                                                               and act.get("boot", "") == _boot()):
        f = get(str(act.get("id", "")))
        if f is not None and f.state == "shipping" and all(f.id != o.id for o in out) and _done_here(f, "ship", root):
            out.append(f)
    return out


def said_in(fix: Fix, now: bool = False) -> str:
    """now: to whoever has just said yes to it, a few seconds ago."""
    return f"{'Done' if now else 'The fix is in'}: I understand \u201c{_short(fix.heard)}\u201d now."


@one_at_a_time
def mark_done_told(fixes: list[Fix]) -> None:
    for f in fixes:
        if (now := get(f.id)) is not None and not now.told_done:
            now.told_done = True
            save(now)


def said_done(fixes: list[Fix]) -> str:
    out = []
    for f in fixes[-2:]:
        if f.state == "shipped":
            out.append(said_in(f))
        elif f.state == "failed":
            out.append(f"The fix for \u201c{_short(f.heard)}\u201d didn't work: {f.why or 'it failed'}.")
        else:
            out.append(f"I took the fix for \u201c{_short(f.heard)}\u201d out again.")
    return " ".join(out)


# ---- said to Puck ----

# "What else is waiting for me?", after the first of three was in: the model said "That's everything" (2026-12-28).
_ELSE = r"(?: (?:else|more|other|new|still|left))*"
_WAITING = re.compile(   # (never "what did you fix?", which is what's new; nor "what did you write?", the model's)
    rf"what{_ELSE}(?:'?s| is| are)(?: there)?{_ELSE} (?:waiting|pending|to approve|to decide)(?: for (?:me|you|my (?:yes|ok|okay|approval)))?"
    r"|(?:what|anything) (?:did|have) you (?:draft|drafted)(?: anything)?"
    r"(?: (?:overnight|last night|tonight|while i was away))?"
    r"|did you draft anything(?: (?:overnight|last night|tonight))?"
    rf"|(?:is there )?any(?:thing)?{_ELSE} (?:waiting|to approve)(?: for me)?(?: from (?:overnight|last night))?"
    rf"|(?:(?:are|is) there )?(?:any|what|which|how many){_ELSE} (?:fixes|drafts|drafted skills)(?: do (?:you|i) have)?(?: (?:are |is )?(?:waiting|pending|there|left))?"
    # "Tell me if there are anything waiting my approval" went to the model, which said "Nothing is waiting for your
    # approval" while a fix was (2026-12-21 10:00): whatever the grammar, waiting, and theirs to approve.
    r"|(?:tell me |let me know )?(?:if |whether )?(?:is |are )?(?:there )?(?:is |are )?(?:(?:anything|something)(?: else)?|any(?: new)? "
    r"(?:fixes|drafts))(?: that)?(?: is| are)?(?: still)? (?:waiting|pending)(?: on| for)?(?: me| you| my (?:yes|ok|okay|approval|"
    r"go ahead|sign off))?"
    r"|(?:does |do )?(?:anything|something|what)(?: else)? (?:needs?|waits? for|is waiting for) my (?:yes|ok|okay|approval|go ahead)"
    r"|(?:do i have|have i got|do you have|have you got|is there|are there) (?:anything|something|things|any fixes)(?: else)?(?: still)? "
    r"(?:for me )?(?:left )?to (?:approve|look at|decide|ok|okay|sign off(?: on)?)"
    r"|(?:is there |are there )?(?:anything|something|what)(?: else)?(?: still)? (?:(?:that )?i (?:still )?(?:need|have|ought) to|"
    r"(?:that )?(?:you|puck) (?:still )?needs? me to|needs me to) (?:approve|decide|ok|okay|sign off(?: on)?)")
# "Show me the updates.", right after Puck had said that three were waiting on the watch's screen: the model said to ask
# "what's waiting for me?" (2026-12-28). Said of updates, it may be the watch app's, when no fix is waiting (Session._fixes).
_THOSE = r"(?:all )?(?:(?:the|my|your|these|those|any) )?(?:(?:new|next|other|latest|waiting|pending|drafted|\d+|two|three) )*"
_SHOW = (rf"(?:(?:show|list|read|open|pull up|bring up|go through) (?:me )?(?:out )?|let me (?:see|hear|have|look at) |what are |"
         rf"i(?: want|'d like| would like) to see ){_THOSE}")
_SHOWN = re.compile(r"\b(?:show|tell|let|read) me\b", re.I)   # (politeness by the time the patterns see it: skills.plain)
_ARE_WAITING = r"(?: (?:that are |which are )?(?:waiting|pending))?"
_FIXES = rf"(?:fix(?:es)?|drafts)(?: (?:to|of|in) your(?: own)? code)?{_ARE_WAITING}"
_THE_FIXES = re.compile(rf"{_SHOW}{_FIXES}")
_JUST_FIXES = re.compile(rf"{_THOSE}{_FIXES}")   # (not "about the fixes": those can be a paper's)
_THE_UPDATES = re.compile(rf"{_SHOW}updates?{_ARE_WAITING}|what updates (?:are there|are waiting|do you have)")
_JUST_UPDATES = re.compile(rf"{_THOSE}updates?{_ARE_WAITING}")
_UNDO = re.compile(r"(?:undo|revert|roll back|take out|back out) (?:the |your |that |this |my )?"
                   r"(?:last |latest |new |newest )?fix(?: (?:you (?:made|shipped|put in)|again))?")
_APPROVE = re.compile(r"(?:approve|accept|ship|merge|apply|okay|ok) (?:the |your |that |this )(?:new |last )?fix(?:es)?")
_DECLINE = re.compile(r"(?:decline|reject|discard|drop|throw away|bin) (?:the |your |that |this )(?:new |last )?fix")
_SKILL_ON = re.compile(r"(?:turn on|switch on|approve|enable|accept) (?:the |your |my |that )?(?P<name>[a-z0-9' -]{1,40}?) skill")
_SKILL_OFF = re.compile(r"(?:decline|reject|discard|delete|throw away|bin) (?:the |your |my |that )?(?P<name>[a-z0-9' -]{1,40}?) skill")


def parse(text: str):
    """What is waiting, an undo, or a yes or no to a fix or a drafted skill (commands.parse_fix), or None. Approving a
    fix by voice is understood only to say it isn't done that way."""
    from .. import commands
    from ..skills import plain
    said = plain(commands.strip_wake(text) or "")
    if not said or len(said) > 120:
        return None
    shown = _SHOWN.search(text) is not None
    if _WAITING.fullmatch(said) or _THE_FIXES.fullmatch(said) or shown and _JUST_FIXES.fullmatch(said):
        return commands.Command("fix_list")
    if _THE_UPDATES.fullmatch(said) or shown and _JUST_UPDATES.fullmatch(said):
        return commands.Command("fix_list", text="updates")
    if _UNDO.fullmatch(said):
        return commands.Command("fix_undo")
    if _APPROVE.fullmatch(said):
        return commands.Command("fix_approve")
    if _DECLINE.fullmatch(said):
        return commands.Command("fix_decline")
    if (m := _SKILL_ON.fullmatch(said)) is not None:
        return commands.Command("skill_approve", label=m["name"].strip())
    if (m := _SKILL_OFF.fullmatch(said)) is not None:
        return commands.Command("skill_decline", label=m["name"].strip())
    return None
