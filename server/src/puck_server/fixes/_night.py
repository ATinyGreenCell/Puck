"""Puck's nightly fixes, on the Tiiny box: first the bugs you reported (_reported.py), then the review's drafted test
cases, and on a night with neither, practice (_practice.py). Each is drafted into a fix by the box's own model and checked
by the whole test suite in a copy of Puck -- then waiting for your approval on the watch.

    python -m puck_server.fixes._night           what the nightly timer runs (puck-fixes.timer, 04:42)
    python -m puck_server.fixes._night --now     without waiting for quiet or the clock (to try it)
    python -m puck_server.fixes._night --again   only those Puck's code has changed under, as they were (app.py, after a start)

A case is a sentence Puck didn't understand and the command the review guessed it meant ("Drafted fixes" in a day's
report, notebook/puck-review). For each one Puck still doesn't understand, never drafted before, and that some wording
could teach it (the least tried first):
1. a copy of Puck (its src and its tests) is made, and the sentence is added to tests/test_learned.py there;
2. the model sees the case, what Puck makes of it now, and the code that decides it, and answers with one of the
   patterns shown and a new wording for it, a regular expression -- no code: Puck writes the one line that adds it
   (fixes.learned_line), with the wording as a string, after checking it compiles and can't run away;
3. in the copy, test_learned and test_commands must pass (else the model is shown why, and tries once more);
4. and the whole suite must fail nothing that an untouched copy doesn't fail too (that one is run once a night, when
   a fix gets this far).
Where it is known which sentence Puck understands it should mean (Case.like), the wording goes into a list of its own
(commands._SAME_AS), which is looked through last: that works for any command, and takes nothing from another one. It may
take nothing either that went to the language model in the last weeks. If the model's wordings don't get through, the very
words that were said do; and a sentence that was taken for the wrong command is only ever taught word for word.
A fix that gets through is kept with its files (fixes.keep_files), waiting for you. One that Puck's code has changed
under since -- a deploy, or another fix you approved first -- isn't offered until it has passed again: Puck sees to that
itself soon after it has started with the new code (again), with the wording the fix had. If that no longer passes it is a
case again the next night, with the same wording as the first answer.

When: after the wishes are drafted (their questions stop at 04:40), only once nobody has talked to Puck for ten
minutes, at most MOST_A_NIGHT cases, and no question to the model after 04:58 (the memory job asks at 05:00): the box
answers one question at a time. The suites may run on after that: they don't need the model. "Stand down" stops it.
"""

from __future__ import annotations

import argparse
import ast
import collections
import functools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path

from .. import commands, forget, privlog, talking
from ..config import SERVER_ROOT
from . import (LEARNED_TEST, LONGEST_HEARD, MAY_EDIT, NO_NEED, SAME_AS, Fix, NotTonight, _key, _practice, _reported, _write,
               clear_work, code_hash, combined_problem, does, does_as, done_with, folder, for_heard, get, keep_files, new_id,
               note, pattern_names, save, set_aside, to_check_again, with_case, with_learned, wording_problem, work_folder)

log = logging.getLogger(__name__)

MOST_A_NIGHT = 2            # cases drafted in one night
REPAIRS = 1                 # times the model is shown what went wrong and tries again
DAYS = 3                    # the reviews read back
STOP_ASKING_BY = (4, 58)    # no question to the model after this (the memory job asks at 05:00)
STOP_ALL_BY = (7, 30)       # nothing more is started after this: Puck's day
QUICK_TIMEOUT_S = 600       # test_learned and test_commands
SUITE_TIMEOUT_S = 45 * 60   # the whole suite (a minute on the box; a test that hangs is stopped by itself)
MOST_CONTEXT_LINES = 300

SYSTEM = """You are teaching Puck, a voice assistant at a lab bench, to understand a sentence it missed. When the
sentence below is said, commands.parse() should give the command shown, and it doesn't. Puck decides that command with
the regular expressions shown (Python re), each tried against the sentence as the function shown shapes it first.

Choose ONE of those patterns, and write a new wording for it: a regular expression that matches the whole sentence
as that function shapes it (fullmatch), and the other ways people would say the same thing -- and nothing else. Write
it with lowercase words, spaces, apostrophes, (?:...) groups, | and ? only: no *, + or {...}, no [...] classes.
Ordinary questions and lab talk must still go to the language model, so never write a wording that matches anything
at all. Puck adds it to the pattern as one more alternative.

Answer ONLY with these two lines, nothing else:

PATTERN: <the name of one of the patterns shown, such as _ABOUT>
ADD: <the regular expression, on one line, without quotes>"""

SYSTEM_SAME = """You are teaching Puck, a voice assistant at a lab bench, other ways to say a sentence that it understands.
Write a wording: a regular expression (Python re) that matches the sentence below, and the other ways people would ask
for exactly the same thing -- and nothing else. It is matched (fullmatch) against the words alone: lowercase, without
punctuation, without "hey Puck" or "can you" in front and without "please" behind. Write it with lowercase words, spaces,
apostrophes, (?:...) groups, | and ? only: no *, + or {...}, no [...] classes. Ordinary questions and lab talk must still
go to the language model: every way it matches must plainly ask for this one thing.

Answer ONLY with this line, nothing else:

ADD: <the regular expression, on one line, without quotes>"""

# Never taught by a wording: what is deleted, shared, printed or let into Puck's code by it, and what is said in their own words.
NOT_TAUGHT = frozenset({"forget", "forget_last", "fix_approve", "skill_approve", "machine_print", "machine_print_go", "machine_run", "machine_run_go", "stand_up", "voiceprint_only",
                        "machine_resume", "machine_resume_go", "machine_kill", "machine_kill_go",
                        "bug_none", "bug_should", "meant_offer", "not_done"}) | commands._IN_THEIR_WORDS

_CASE = re.compile(r'^    \((".*")\s*,\s*"([a-z_]+)"\),\s+# (\d\d:\d\d)(?:, as (".*"))?\s*$')


@dataclass
class Case:
    heard: str
    meant: str
    day: str
    at: str
    like: str = ""   # a sentence Puck understands that it means the same as: the very command it must be
    bug: str = ""    # the bug it was reported as (bugs.Bug.key)
    more: tuple[str, ...] = ()   # practice: other ways to say it that Puck doesn't understand either


# ---- what to fix ----


def cases(notebook: Path, today: date, days: int = DAYS) -> list[Case]:
    """The drafted test cases of the last `days` days' reviews, newest first, each sentence once."""
    from .. import review
    out, seen = [], set()
    for back in range(1, days + 1):
        day = today - timedelta(days=back)
        try:
            text = (notebook / review.FOLDER / f"{day:%Y-%m-%d}.md").read_text(encoding="utf-8")
        except OSError:
            continue
        _, found, rest = text.partition("## Drafted fixes")
        if not found:
            continue
        for line in rest.splitlines():
            if line.startswith("---"):
                break
            if (m := _CASE.match(line)) is None:
                continue
            try:
                heard, like = json.loads(m[1]), json.loads(m[4] or '""')
            except ValueError:
                continue
            heard = heard.strip() if isinstance(heard, str) else ""
            if getattr(commands.parse(like), "kind", None) != m[2]:   # (said for another command since)
                like = ""
            if heard and len(heard) <= LONGEST_HEARD and (heard, m[2]) not in seen:   # (shown whole on the watch)
                seen.add((heard, m[2]))
                out.append(Case(heard, m[2], day.isoformat(), m[3], like))
    return out


def parsed(heard: str) -> str:
    """What Puck makes of a sentence now, in words for the model."""
    cmd = commands.parse(heard)
    return "nothing: it goes to the language model" if cmd is None else f"the command {cmd.kind!r} ({cmd})"


def still_open(case: Case) -> bool:
    if case.like:
        return commands.parse(case.heard) != commands.parse(case.like)
    # (any of several asked for in one breath: "Add milk to my list and set a timer" sets the timer)
    return case.meant not in {cmd.kind for cmd in commands.parts(commands.parse(case.heard))}


@functools.lru_cache(maxsize=2)
def _read(source: str) -> tuple[ast.Module, dict[int, ast.AST], dict[str, list[ast.Call]]]:
    """commands.py, read once for all of a night's cases: its tree, what each part of it is in, and where it makes each
    kind of command."""
    tree = ast.parse(source)
    parents: dict[int, ast.AST] = {}
    made: dict[str, list[ast.Call]] = {}
    to_do = collections.deque([tree])
    while to_do:   # (as ast.walk goes: what is nearest the top first)
        node = to_do.popleft()
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Command" \
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            made.setdefault(node.args[0].value, []).append(node)
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
            to_do.append(child)
    return tree, parents, made


def context(source: str, kind: str, most: int = MOST_CONTEXT_LINES) -> tuple[list[tuple[int, int]], list[str]]:
    """(the lines of commands.py that decide `kind`, merged 1-based inclusive ranges: each `if` that returns it, the
    patterns it reads, and the first lines of its function, where the sentence is shaped; the patterns a fix may
    widen there). Both empty when commands.py never returns `kind` from a pattern: then the fix isn't one of these."""
    tree, parents, made = _read(source)
    compiled = pattern_names(source)
    assigned = {t.id: node for node in tree.body if isinstance(node, ast.Assign)
                for t in node.targets if isinstance(t, ast.Name)}
    ranges: list[tuple[int, int]] = []
    names: list[str] = []
    for node in made.get(kind, ()):
        branch = parents.get(id(node))
        while branch is not None and not isinstance(branch, (ast.If, ast.FunctionDef)):
            branch = parents.get(id(branch))
        if not isinstance(branch, ast.If):
            continue
        ranges.append((branch.lineno, node.end_lineno or node.lineno))
        for name in sorted({n.id for n in ast.walk(branch.test) if isinstance(n, ast.Name)}):
            if name in compiled and name not in names:
                names.append(name)
                a = assigned[name]
                ranges.append((a.lineno, a.end_lineno or a.lineno))
        func = branch
        while func is not None and not isinstance(func, ast.FunctionDef):
            func = parents.get(id(func))
        if isinstance(func, ast.FunctionDef):
            first = next((st for st in func.body if not (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant))),
                         None)
            stop = min((first.end_lineno or first.lineno) if first is not None else func.lineno, func.lineno + 8)
            ranges.append((func.lineno, stop))
    if not names:
        return [], []
    merged: list[tuple[int, int]] = []
    for a, b in sorted(ranges):
        if merged and a <= merged[-1][1] + 2:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    out, total = [], 0
    for a, b in merged:
        if total + (b - a + 1) > most:
            break
        out.append((a, b))
        total += b - a + 1
    return out, names


def prompt(case: Case, source: str, ranges: list[tuple[int, int]], names: list[str], said_wrong: str = "") -> str:
    lines = source.splitlines()
    parts = [f"## The sentence\n\n{json.dumps(case.heard, ensure_ascii=False)}\n\nLowercased, with fillers taken out "
             f"(commands._clean), before the function shapes it further: {json.dumps(commands._clean(case.heard))}",
             f"## The command it should give\n\n{case.meant!r}: Puck uses it to {does(case.meant)}" +
             (f"\n\nHere it should {does_as(commands.parse(case.like))}: just what {json.dumps(case.like)} gives, "
              f"{commands.parse(case.like)}" if case.like else ""),
             f"## What commands.parse() gives now\n\n{parsed(case.heard)}",
             "## The test\n\n```python\nfrom puck_server import commands\n"
             f"assert commands.parse({json.dumps(case.heard, ensure_ascii=False)})" +
             (f" == commands.parse({json.dumps(case.like)})" if case.like else f".kind == {case.meant!r}") + "\n```",
             "## The code that decides it: server/src/puck_server/commands.py"]
    for a, b in ranges:
        numbered = "\n".join(f"{n:5d}  {lines[n - 1]}" for n in range(a, b + 1))
        parts.append(f"### lines {a}-{b}\n\n```python\n{numbered}\n```")
    parts.append(f"## The patterns you may add a wording to\n\n{', '.join(names)}")
    if said_wrong:
        parts.append(f"## Your last answer didn't do\n\n{said_wrong}\n\nAnswer again, in the two lines asked for "
                     "(your last answer was not kept).")
    return "\n\n".join(parts)


def as_another(case: Case) -> bool:
    """Can it be taught as meaning the same as a sentence that Puck's patterns understand (commands._SAME_AS)?"""
    cmd = commands.understood(case.like) if 0 < len(case.like) <= 200 else None   # (learned_line takes no longer one)
    return cmd is not None and cmd.then is None and cmd.kind not in NOT_TAUGHT and cmd == commands.parse(case.like) and \
        not commands.is_backchannel(case.heard) and not wording_problem(commands.words_of(case.heard))


_A_NUMBER = re.compile(r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty|sixty|"
                       r"seventy|eighty|ninety|hundred|half|quarter|double|twice|percent)\b", re.I)


def only_its_words(case: Case) -> bool:
    """Is it to be taught word for word, with no wording of the model's? What was taken for the wrong command, before any
    pattern looks at it (commands.same_as). What has a number in it: "set it for like (?:ten|twenty)" would mean ten minutes
    both times. And a machine's: another one's name in the wording would act on this one."""
    return (commands.parse(case.heard) is not None or case.meant.startswith("machine_")
            or any(_A_NUMBER.search(s) for s in (case.heard, case.like)))


def prompt_same(case: Case, said_wrong: str = "") -> str:
    parts = [f"## The sentence Puck missed\n\n{json.dumps(case.heard, ensure_ascii=False)}\n\nIts words alone, which your wording must "
             f"match: {json.dumps(commands.words_of(case.heard), ensure_ascii=False)}",
             f"## What it means\n\nExactly the same as {json.dumps(case.like, ensure_ascii=False)}, which Puck understands."]
    if case.more:
        parts.append("## Other ways to say it that it doesn't understand either\n\nTake as many of these as you can, by their words alone:\n\n" +
                     "\n".join(f"- {commands.words_of(s)}" for s in case.more))
    if said_wrong:
        parts.append(f"## Your last answer didn't do\n\n{said_wrong}\n\nAnswer again, in the one line asked for (your last answer was not kept).")
    return "\n\n".join(parts)


def teachable(case: Case, root: Path) -> bool:
    """Could any wording at all teach Puck this? The narrowest, the sentence itself, and the widest, anything, are tried
    in each pattern that decides the command. No pattern decides a timer, a note or the weather, and a volume needs its
    number, which no wording carries: two such cases took the night's two places three nights running, the model asked
    nothing, and the one behind them that could be fixed was never tried (an audit, 2026-12-22)."""
    if as_another(case):
        return True
    try:
        names = context((root / MAY_EDIT[0]).read_text(encoding="utf-8"), case.meant)[1]
    except (OSError, SyntaxError, ValueError):
        return True   # (trying it says what is wrong there)
    for name in names:
        was = getattr(commands, name, None)
        if not isinstance(was, re.Pattern):
            return True   # (not in the Puck this runs from: tried, to see)
        for wording in (re.escape(commands._strip_lead(commands._clean(case.heard)).strip()), ".+"):
            try:
                setattr(commands, name, re.compile(f"(?:{was.pattern})|{commands._all_said(wording)}", was.flags))
                if not still_open(case):
                    return True
            except Exception:  # noqa: BLE001 -- the command is made from what the pattern caught: a wording has none
                pass
            finally:
                setattr(commands, name, was)
    return False


def _tried_file() -> Path:
    return folder() / "tried.json"


def _tried() -> dict[str, int]:
    """How many nights each case was tried and came to nothing: by when it was said (_when), never by its words."""
    try:
        d = json.loads(_tried_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: n for k, n in d.items() if isinstance(n, int)} if isinstance(d, dict) else {}


def _when(case: Case) -> str:
    return f"{case.day} {case.at} {case.meant}"


def changed_under(root: Path) -> list[tuple[Case, Fix]]:
    """The fixes to check again, as cases (fixes.to_check_again). One that Puck understands without it by now is over."""
    out = []
    for fix in to_check_again(root):
        case = Case(fix.heard, fix.meant, fix.day, fix.at, fix.like)
        if still_open(case):
            out.append((case, fix))
        else:   # (said of one you approved too late as well: the dashboard has it, and no start looks at it again)
            set_aside(fix.id, "stale", NO_NEED)
    return out


def to_do(root: Path, notebook: Path, today: date, reported: tuple[Case, ...] = ()) -> list[tuple[str, Case, Fix | None]]:
    """(its name in tried.json, the case, the fix it had already) for all that a wording could teach Puck now. First what
    was reported as a bug, then the least tried, and otherwise: the fixes you approved after Puck's code had changed, the
    cases of the last reviews, and the fixes still waiting that the code has changed under."""
    approved, waiting = [], []
    for case, fix in changed_under(root):
        (approved if fix.state == "stale" else waiting).append((fix.id, case, fix))
    had = {(_key(case.heard), case.meant) for _, case, _ in approved}
    had |= {(_key(c.heard), c.meant) for c in reported}
    new = [(_when(c), c, None) for c in reported if still_open(c)]
    new += [(_when(c), c, None) for c in cases(notebook, today)
            if still_open(c) and for_heard(c.heard, c.meant) is None and (_key(c.heard), c.meant) not in had]
    every = [*approved, *new, *waiting]
    out = [entry for entry in every if teachable(entry[1], root)]
    if len(out) < len(every):
        log.info("%d of %d cases are nothing a wording could teach", len(every) - len(out), len(every))
    tried = _tried()
    return sorted(out, key=lambda entry: (not entry[1].bug, tried.get(entry[0], 0)))


def _came_to_nothing(name: str, fix: Fix | None, todo: list) -> int:
    """Tried to the end, and no fix: tomorrow night the others go first. A fix that had got through once is given up
    after as many nights as a new case has, and said to have failed."""
    tried = {k: n for k, n in _tried().items() if k in {entry[0] for entry in todo}}
    tried[name] = tried.get(name, 0) + 1
    _write(_tried_file(), json.dumps(tried, indent=1).encode())
    if fix is not None and tried[name] >= DAYS:
        set_aside(fix.id, "failed", "my code changed after I checked it, and I couldn't get it through my tests again")
    return tried[name]


def deleted(case: Case) -> bool:
    """Was what they said then deleted for good? By its minute alone: a case has no id, and "Hey Puck" is left out of
    its words. (A sentence tried by hand has no minute, and nobody said it.)"""
    try:
        at = datetime.fromisoformat(f"{case.day}T{case.at}")
    except ValueError:
        return False
    return forget.forgotten(at.date(), None, at)


def _as_it_was(fix: Fix, ask):
    """The wording a fix had is tried first, on the code as it is now: the model is asked only if that fails."""
    had = [f"PATTERN: {fix.pattern}\nADD: {fix.alternative}"]   # (of SAME_AS only the second line is read)
    return lambda *args: had.pop() if had else ask(*args)


# ---- a copy of Puck ----


def copy_of(root: Path, under: Path) -> Path:
    """Its code and its tests, with what Python has compiled of them: that goes by a file's size and date, so it holds
    for a copy, and without it every process started there would read all of Puck anew. And what tests look at besides: the
    notes, and the voice tuner beside the server."""
    tree = Path(tempfile.mkdtemp(prefix="copy-", dir=under))
    ignore = shutil.ignore_patterns(".pytest_cache")
    shutil.copytree(root / "src", tree / "src", ignore=ignore)
    shutil.copytree(root / "tests", tree / "tests", ignore=ignore)
    for name in ("README.md", "CHANGELOG.md"):
        if (root / name).exists():
            shutil.copy2(root / name, tree / name)
    tuner = root.parent / "voice-tuner"
    if tuner.is_dir() and not (under / tuner.name).exists():   # (one for all the copies there)
        shutil.copytree(tuner, under / tuner.name)
    return tree


_PATTERN_LINE = re.compile(r"^\s*PATTERN:\s*(\S+)\s*$", re.M)
_ADD_LINE = re.compile(r"^\s*ADD:[ \t]*(.+?)[ \t]*$", re.M)


def read_answer(answer: str, names: list[str]) -> tuple[str, str, str]:
    """(pattern, wording, '') from the model's two lines, or ("", "", what was wrong with them)."""
    p, a = _PATTERN_LINE.findall(answer), _ADD_LINE.findall(answer)
    if len(p) != 1 or len(a) != 1:
        return "", "", "Answer with exactly two lines: PATTERN: <name> and ADD: <regular expression>."
    pattern, wording = p[0].strip("`*"), a[0].strip()
    if len(wording) >= 2 and wording[0] == wording[-1] and wording[0] in "`'\"":
        wording = wording[1:-1]
    elif wording[:2] in ('r"', "r'") and wording[-1:] == wording[1]:
        wording = wording[2:-1]
    if pattern not in names:
        return "", "", f"{pattern!r} isn't one of the patterns shown: {', '.join(names)}."
    return pattern, wording, ""


def read_same(answer: str) -> tuple[str, str, str]:
    """The same from the one line of an answer to SYSTEM_SAME."""
    a = _ADD_LINE.findall(answer)
    if len(a) != 1:
        return "", "", "Answer with exactly one line: ADD: <regular expression>."
    return read_answer(f"PATTERN: {SAME_AS}\nADD: {a[0]}", [SAME_AS])


def check_wording(wording: str, pattern: str = "") -> str:
    """fixes.wording_problem, and that it compiles with the pattern as commands.py has it now."""
    if (why := wording_problem(wording)):
        return why
    if pattern and (why := combined_problem(getattr(commands, pattern, None), wording)):
        return f"{why[0].upper()}{why[1:]}."
    return ""


def takes_more_than_theirs(case: Case, wording: str) -> str:
    """'' when a wording for something of theirs takes it as theirs alone. The one for "how fast is my heart beating" had the
    "my" as optional, or an "a" in its place: "What is a pulse?" was answered with their own heart rate. Every test had passed,
    and the watch, where it was approved, shows only the sentence (2026-12-26). ("Put it on a to-do list" is no such question.)"""
    for said in map(commands.words_of, (case.heard, *case.more, case.like)):
        general = next((g for g in _about_the_world(said) if re.fullmatch(wording, g, re.I)), "")
        if general:
            return (f"It takes {json.dumps(general, ensure_ascii=False)} as well, a question about the world, and would answer "
                    "it with what is theirs. Keep the \"my\" in every alternative.")
    return ""


def _about_the_world(said: str) -> Iterator[str]:
    """The questions about the world nearest to a sentence about something of theirs. For "how fast is my heart beating": how fast
    is a heart beating, what is a heart. Also when theirs was no question: the wording for "check my step count" had "check" and
    "what is" side by side, so it took "what is a step count" (a review, the same day)."""
    for instead in (r"\1 a", r"\1 an", r"\1"):
        if (general := re.sub(r"\b(is|are|was|were|s|me|do|does|did) my\b", instead, said, flags=re.I)) != said:
            yield general
    for my in re.finditer(r"\bmy\b", said, re.I):
        words = said[my.end():].split()[:5]
        for n in range(1, len(words) + 1):
            for asked in ("what is", "what's", "what s", "what are", "tell me about", "explain"):
                for a in ("a ", "an ", ""):
                    yield f"{asked} {a}{' '.join(words[:n])}"


def _env(tree: Path) -> dict[str, str]:
    data = tree / "data"
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"),
            "PYTHONPATH": f"{tree / 'src'}:{tree / 'tests'}", "PUCK_DATA_DIR": str(data),
            "PUCK_NOTEBOOK_DIR": str(tree / "notebook"), "PUCK_MACHINES": str(data / "machines.json"),
            "PUCK_FIXES": str(data / "fixes"), "PUCK_UNIT": "puck-fixes-none", "PUCK_RICH_LOG": "off",
            # (or numpy starts a thread for every processor, which wait for work by spinning: four times the processor
            # time, for a process that is asked for one sentence)
            "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "LANG": "C.UTF-8"}


@dataclass
class Ran:
    ok: bool
    ran: int
    failed: set[str]
    seconds: float
    text: str


def run_tests(tree: Path, files: list[str], timeout: int) -> Ran:
    """These test files, one after another; or without any all there are, several at once (tests/run.py), which leaves half
    of the processors to whoever talks to Puck meanwhile."""
    how = ["-m", "unittest", *files] if files else ["run.py", "-j", str(max(1, (os.cpu_count() or 2) // 2))]
    started = time.monotonic()
    try:
        r = subprocess.run(["nice", "-n", "15", sys.executable, *how], cwd=tree / "tests",
                           env=_env(tree), capture_output=True, text=True, timeout=timeout)
        text, ok = r.stdout + r.stderr, r.returncode == 0
    except subprocess.TimeoutExpired:
        return Ran(False, 0, {"(timed out)"}, time.monotonic() - started, "TIMED OUT")
    ran = re.search(r"^Ran (\d+) tests?", text, re.M)
    failed = set(re.findall(r"^(?:FAIL|ERROR): \S+ \(([\w.]+)\)", text, re.M))
    return Ran(ok, int(ran[1]) if ran else 0, failed, time.monotonic() - started, text)


_THERE = '''import json, sys
from puck_server import commands, fixes
print(json.dumps([cmd and [cmd.kind, fixes.does_as(cmd), repr(cmd)] for cmd in map(commands.parse, json.load(sys.stdin))]))'''


def parsed_there(tree: Path, sentences: list[str]) -> list[tuple[str, str, str] | None]:
    """What a copy of Puck makes of each of these: (the command, what it does in words, all of the command), or None for no
    command. With this Puck's own machines, whose names are part of some sentences: only the tests are to know of none."""
    from ..machines import machines_file
    r = subprocess.run([sys.executable, "-c", _THERE], cwd=tree / "tests", env={**_env(tree), "PUCK_MACHINES": str(machines_file())},
                       input=json.dumps(sentences), capture_output=True, text=True, timeout=QUICK_TIMEOUT_S, check=True)
    return json.loads(r.stdout)


def understood_lately(days: int, today: date | None = None) -> list[dict]:
    """What Puck made of each thing said to it in the last days, from the rich log: {"asked", "command" (None: the model)}."""
    from .. import trace
    out = []
    for back in range(days + 1):
        try:
            text = (trace.RICH_DIR / f"{(today or date.today()) - timedelta(days=back):%Y-%m-%d}.jsonl").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            try:
                out += [e for e in json.loads(line)["events"] if e.get("kind") == "understood" and isinstance(e.get("asked"), str)][:1]
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return out


def for_the_model(days: int = 14, today: date | None = None) -> list[str]:
    """What went to the language model in the last weeks, as it was heard: a new wording mustn't take any of it."""
    return list(dict.fromkeys(got["asked"] for got in understood_lately(days, today)
                              if not got.get("command") and commands.parse(got["asked"]) is None))


def theirs() -> list[tuple[str, str]]:
    """(a sentence, whose it is) for what they taught this machine's Puck: the words and the steps of their routines,
    and how each skill of theirs is asked for. Puck's commands come first, so a fix that takes any of these ends it:
    after one for "give me a battery check", "power check" read out the battery, and never wrote its note again
    (2026-12-22). What can't be read stops nothing here: it doesn't run either."""
    from .. import routines, skills
    out: list[tuple[str, str]] = []
    try:
        out += [(s, "a routine") for r in routines.read() for s in (r.trigger, *r.steps)]
        yours = skills.Registry(yours=skills.yours_dir(), approved=skills.approved_file())
        try:
            out += [(example, "a skill") for s in yours.yours_on() for example in s.examples]
        finally:
            yours.stop()
    except Exception as e:  # noqa: BLE001 -- whatever is wrong with theirs, the night goes on
        log.warning("couldn't look through their routines and skills (%s)", type(e).__name__)
    return out


# ---- one night ----


def _past(when: tuple[int, int], now: datetime | None = None) -> bool:
    now = now or datetime.now()
    return (now.hour, now.minute) >= when and now.hour < 12


def draft(case: Case, root: Path, work: Path, settings, ask, think: bool = True, may_ask=lambda: True,
          baseline=None, had: Fix | None = None, most: int | None = None) -> Fix | None:
    """A fix for one case, checked, kept and waiting; None when none got through (why is in the log). `had`: the fix it
    had before Puck's code changed, whose place this one takes. `most`: so many wordings are tried, no more."""
    fix_id = new_id()
    try:
        return _drafted(fix_id, case, root, work, settings, ask, think, may_ask, baseline, had, most)
    except OSError:
        if not deleted(case):
            raise
        log.info("a case: what was said was deleted while it was drafted, and the copy it was tried in with it")
        return None
    finally:
        try:
            (folder() / fix_id).rmdir()   # (nothing in it: no fix came of this)
        except OSError:
            pass


def _drafted(fix_id: str, case: Case, root: Path, work: Path, settings, ask, think: bool, may_ask, baseline,
             had: Fix | None, most: int | None = None) -> Fix | None:
    tree = copy_of(root, work)   # (one copy: the files a fix replaces are these, as they were when it was made)
    before = {p: (tree / p).read_bytes() if (tree / p).exists() else None for p in (*MAY_EDIT, LEARNED_TEST)}
    if before[LEARNED_TEST] is None:
        log.error("%s isn't installed beside Puck's code: no fix can be checked", LEARNED_TEST)
        return None
    code = code_hash(tree)
    source = before[MAY_EDIT[0]].decode("utf-8")
    same = as_another(case)
    word_for_word = same and only_its_words(case)
    ranges, names = ([], [SAME_AS]) if same else context(source, case.meant)
    if not names:
        log.info("a case for %r: no pattern of commands.py decides it, so it isn't a fix for here", case.meant)
        return None
    said_wrong, answers, seconds = "", [], 0.0
    tries = 1 if word_for_word else 1 + REPAIRS + (same and not case.more)   # (the last of them: the very words)
    tries = min(tries, most or tries)
    for attempt in range(tries):
        exact = word_for_word or same and not case.more and attempt == 1 + REPAIRS
        if not exact and not may_ask():
            if same and not case.more:
                continue   # (its very words need no model)
            log.info("too close to the morning's jobs: this case waits for tomorrow night")
            return None
        if deleted(case):
            log.info("a case: what was said has been deleted, so it isn't drafted")
            return None
        started = time.monotonic()
        if exact:
            answer, pattern, wording, said_wrong = "(its very words)", SAME_AS, commands.words_of(case.heard), ""
        else:
            question = [{"role": "system", "content": SYSTEM_SAME if same else SYSTEM},
                        {"role": "user", "content": prompt_same(case, said_wrong) if same else
                            prompt(case, source, ranges, names, said_wrong)}]
            try:
                answer = ask(settings, question, think)
            except (urllib.error.URLError, HTTPException, OSError, RuntimeError, ValueError, TimeoutError) as e:
                log.error("couldn't ask the model about a case: %s: %s", type(e).__name__, e)
                if same and not case.more:
                    continue
                return None
            pattern, wording, said_wrong = read_same(answer) if same else read_answer(answer, names)
        seconds = time.monotonic() - started
        answers.append(answer)
        said_wrong = said_wrong or check_wording(wording, pattern) or takes_more_than_theirs(case, wording)
        if said_wrong:
            log.info("a case: the model's answer can't be used (%s)", said_wrong[:80])
            continue
        written = {MAY_EDIT[0]: with_learned(source, pattern, wording, fix_id, case.like).encode("utf-8"),
                   LEARNED_TEST: with_case(before[LEARNED_TEST].decode("utf-8"), case.heard, case.meant, fix_id,
                                           case.like).encode("utf-8")}
        with privlog.Locked(folder()):   # (a deletion is seen here, or finds this copy with the words in: clear_work)
            if deleted(case):
                log.info("a case: what was said was deleted while the model thought, so it isn't tried")
                return None
            for p, data in written.items():
                (tree / p).write_bytes(data)
        quick = run_tests(tree, ["test_learned", "test_commands"], QUICK_TIMEOUT_S)
        if not quick.ok:
            said_wrong = ("With your wording, these tests failed (the sentence must give the command, and no other "
                          "sentence may change):\n\n```\n" + quick.text[-2000:] + "\n```")
            log.info("a case: the model's wording failed test_learned or test_commands (%s)", sorted(quick.failed)[:5])
            continue
        mine = theirs()
        talk = [] if exact else [s for s in for_the_model() if commands.words_of(s) != commands.words_of(case.heard)]
        try:
            becomes, *after = parsed_there(tree, [case.heard, *(s for s, _ in mine), *talk, *case.more, *([case.like] if same else [])])
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            log.warning("a case: its copy of Puck couldn't say what the sentence does now (%s)", type(e).__name__)
            return None
        taken = next(((s, whose) for (s, whose), then in zip(mine, after)
                      if (then[0] if then else None) != getattr(commands.parse(s), "kind", None)), None)
        if taken is not None:
            said_wrong = (f"It takes {json.dumps(taken[0], ensure_ascii=False)} as well, which is for {taken[1]} of "
                          "their own. Give a narrower one: the sentence and close variants of it, and nothing else.")
            log.info("a case: the model's wording takes what is for %s of theirs", taken[1])
            continue
        too = [s for s, then in zip(talk, after[len(mine):]) if then is not None]
        if too and same and may_ask():   # (or the same asked for in other words, and not understood then either?)
            try:
                meant_it = _practice.plainly(case.like, too[:12], lambda messages: ask(settings, messages, think))
            except _reported.TROUBLE:
                meant_it = []
            too = [s for s in too if s not in meant_it]
        if (n := len(too)):
            said_wrong = (f"It takes {n} thing{'s' if n != 1 else ''} as well that were really said to Puck and went to the language model. "
                          "Give a narrower one, in which every way plainly asks for this one thing.")
            log.info("a case: the model's wording takes %d things that went to the model", n)
            continue
        takes = [w for w, then in zip(case.more, after[len(mine) + len(talk):]) if same and then == after[-1]]
        if case.more and len(takes) < max(2, len(case.more) // 2):
            left = "\n".join(f"- {commands.words_of(w)}" for w in case.more if w not in takes)
            said_wrong = f"It takes only {len(takes)} of those {len(case.more)} other ways. It doesn't take, by their words alone:\n\n{left}"
            log.info("practice: the model's wording takes %d of %d ways to say it", len(takes), len(case.more))
            continue
        if baseline is not None:
            suite = run_tests(tree, [], SUITE_TIMEOUT_S)
            anyway: set[str] = set()   # (what an untouched copy fails too: a question only when something failed)
            if suite.failed or suite.ran == 0:
                if (base := baseline()) is None:
                    log.error("the untouched copy's suite didn't finish: no fix can be judged now")
                    return None
                anyway = base.failed
            new = suite.failed - anyway
            if new or suite.ran == 0:
                log.info("a case: its wording broke %d other test(s): %s", len(new), sorted(new)[:5])
                said_wrong = ("With your wording, these other tests failed:\n\n" + "\n".join(sorted(new)[:10]) +
                              "\n\n```\n" + suite.text[-1500:] + "\n```")
                continue
            checks = {"failed_before": True, "learned": "pass", "suite_ran": suite.ran,
                      "failing_anyway": sorted(anyway)[:20], "suite_s": round(suite.seconds),
                      "said": f"all {suite.ran:,} of my tests pass with it" if not suite.failed else
                              f"{suite.ran:,} tests run, none failing that didn't before"}
        else:
            checks = {"failed_before": True, "learned": "pass", "said": "my command tests pass with it"}
        if case.bug:
            checks["from"] = "reported"
        elif case.more:
            checks |= {"from": "practice", "ways": 1 + len(takes)}
        # (what the copy does with it; or, where that is said of all that belongs to it, the sentence it means)
        what = becomes[1] if becomes and (becomes[1] != does(case.meant) or not same) else f"do as for \u201c{case.like}\u201d" if same else does(case.meant)
        ways = f", also said in {len(takes)} other ways" if case.more else ""
        fix = Fix(id=fix_id, made=datetime.now().isoformat(timespec="seconds"), heard=case.heard, meant=case.meant,
                  does=f"{what}{ways}", day=case.day, at=case.at,
                  pattern=pattern, alternative=wording, like=case.like, code=code,
                  model=str(getattr(settings, "tiiny_model", "")),
                  seconds=round(seconds, 1), checks=checks)
        if had is not None and (pattern, wording) == (had.pattern, had.alternative) and had.does.startswith(what):
            # (The same wording: the other ways to say it are in it still, which the case knows nothing of, and what it
            # was drafted for is still why.)
            fix.does = had.does
            checks |= {k: had.checks[k] for k in ("from", "ways") if k in had.checks}
        after = {p: (tree / p).read_bytes() for p in (*MAY_EDIT, LEARNED_TEST)}
        if after != written:
            # The tests ran in this copy, and a test that writes into the code it runs from -- one wrote over
            # commands.py on 2026-12-21 -- would have its leftovers read back here as the fix, and shipped on a yes as
            # checked. What is kept is only ever what Puck wrote, and only when the tests left it as it was.
            log.error("a case: the tests changed the files a fix writes, in the copy they ran in: no fix is kept")
            return None
        with privlog.Locked(folder()):   # (a deletion meanwhile sees all of it or none of it: fixes.one_at_a_time)
            if deleted(case):
                # Drafting takes minutes, and the tests up to hours. A sentence deleted for good meanwhile came back
                # with the fix: in its files, on the watch, and for good, as its exchange was gone (2026-12-22)
                log.info("a case: what was said was deleted while it was drafted, so nothing of it is kept")
                return None
            if had is not None:
                if (had := get(had.id)) is None or had.state not in ("drafted", "stale") or had.heard != case.heard:
                    log.info("a case: its fix was decided while it was checked again, so none takes its place")
                    return None
                if had.state == "stale" and for_heard(case.heard, case.meant) is not None:
                    log.info("a case: its fix was checked again by another run meanwhile, and that one is waiting")
                    return None
                fix.told = had.told   # (heard of already: it only stands on the watch again)
                had.state, had.why = "stale", f"{had.why or 'the code changed under it'}; checked again as {fix.id}"
                save(had)
            keep_files(fix, before, {p: b for p, b in after.items() if b != before.get(p)})
            save(fix)
            note(fix, "The model's answers:\n\n" + "\n\n----\n\n".join(answers) +
                 ("\n\nThe whole suite:\n" + suite.text[-3000:] if baseline is not None else ""))
        log.info("a fix drafted and checked: %s (%s)", fix.id, checks["said"])
        return fix
    log.info("a case: no fix got through in %d tries", tries)
    return None


def _baseline(root: Path, work: Path):
    """The whole suite on an untouched copy, run once (and only when a fix gets that far): what fails anyway."""
    ran_once: list = []

    def baseline() -> Ran | None:
        if not ran_once:
            log.info("running the whole suite on an untouched copy, to judge the fixes by")
            ran = run_tests(copy_of(root, work), [], SUITE_TIMEOUT_S)
            ran_once.append(ran if ran.ran else None)
            if ran.ran:
                log.info("the untouched copy: %d tests in %.0f s, %d failing", ran.ran, ran.seconds, len(ran.failed))
        return ran_once[0]
    return baseline


def run_one(case: Case, root: Path = SERVER_ROOT, whole_suite: bool = True, settings=None, ask=None,
            think: bool = True) -> Fix | None:
    """One case, now (tools/puck fixes try): drafted and checked like the night's, and waiting the same way."""
    from .. import machines
    from ..config import Settings
    from ..skills._draft import ask_model
    if machines.standing_down():
        log.info("standing down: no fix is drafted")
        return None
    if not (root / "tests").is_dir():
        log.error("Puck's tests aren't installed in %s (tools/box-install puts them there)", root)
        return None
    work = work_folder()
    try:
        baseline = _baseline(root, work) if whole_suite else None
        for turn in range(1 + talking.GIVE_WAY_TIMES):
            try:
                return draft(case, root, work, settings or Settings.load(), ask or ask_model, think=think,
                             baseline=baseline)
            except talking.GaveWay:
                # (asked for by hand, it still gives the box to whoever is talking: it waits for them, a while)
                log.info("someone is talking to Puck: waiting for them to finish")
                if turn == talking.GIVE_WAY_TIMES or not talking.wait_until_quiet():
                    log.info("stopped: someone is still talking to Puck. Try it again later.")
                    return None
        return None
    finally:
        done_with(work)


def again(root: Path | None = None, settings=None, whole_suite: bool = True, ask=None) -> list[Fix]:
    """The fixes Puck's code has changed under, checked now with the wording each had, and ready for your yes once they
    pass: what Puck starts soon after it is up (app._fixes_again). Left for the night, two were offered that four versions
    of its code had put out of date since (2026-12-25), and of two offered together only one could ever go in: it changes
    the file the other was checked against. The checks are the night's, the model's word on what was said lately and the
    wording takes too among them; but no other wording is asked for: one that no longer passes is the night's to mend, and
    nothing is counted against it here."""
    from .. import machines
    from ..config import Settings
    from ..skills._draft import ask_model
    root = root or SERVER_ROOT
    if machines.standing_down():
        log.info("standing down: no fix is checked again")
        return []
    if not (root / "tests").is_dir() or not (todo := changed_under(root)):
        return []
    log.info("%d fix%s to check again: Puck's code has changed since", len(todo), "" if len(todo) == 1 else "es")
    work, made = work_folder(), []
    baseline = _baseline(root, work) if whole_suite else None   # (one for all of them)
    try:
        for case, had in todo:
            for _ in range(1 + talking.GIVE_WAY_TIMES):
                if not talking.wait_until_quiet() or machines.standing_down():
                    log.info("what isn't checked yet waits for the night")
                    return made
                try:
                    fix = draft(case, root, work, settings or Settings.load(), _as_it_was(had, ask or ask_model), baseline=baseline,
                                had=had, most=1)
                except talking.GaveWay:
                    log.info("a fix to check again: stopped, for someone talking to Puck")
                    continue
                if fix is not None:
                    made.append(fix)
                else:
                    log.info("fix %s didn't pass as it was: it waits for the night", had.id)
                break
    finally:
        done_with(work)
    return made


def run(root: Path = SERVER_ROOT, notebook: Path | None = None, today: date | None = None, wait: bool = True,
        think: bool = True, ask=None, settings=None, whole_suite: bool = True) -> list[Fix]:
    from .. import machines, memory, review
    from ..config import Settings
    from ..skills._draft import ask_model
    if machines.standing_down():
        log.info("standing down: no fix is drafted")
        return []
    if not (root / "tests").is_dir():
        log.error("Puck's tests aren't installed in %s (tools/box-install puts them there): no fix can be checked",
                  root)
        return []
    clear_work()
    notebook = notebook or review.notebook_dir()
    today = today or date.today()
    settings = settings or Settings.load()
    ask = ask or ask_model
    may_ask = (lambda: not _past(STOP_ASKING_BY) and not machines.standing_down()) if wait else \
        (lambda: not machines.standing_down())

    def answer(messages: list[dict]) -> str:
        """The model's answer to a question that comes before a draft, asked again when it gave way to someone talking."""
        for _ in range(1 + talking.GIVE_WAY_TIMES):
            if wait:
                memory._wait_for_quiet(give_up=lambda: not may_ask())
            elif not talking.wait_until_quiet():
                break
            if not may_ask():
                break
            try:
                return ask(settings, messages, think)
            except talking.GaveWay:
                log.info("a question: stopped, for someone talking to Puck")
        raise NotTonight
    todo = to_do(root, notebook, today, tuple(_reported.cases(answer, today)))
    if not todo:
        todo = [(_when(c), c, None) for c in _practice.cases(answer, today)]
    if not todo:
        log.info("no case to fix")
        return []
    work = work_folder()
    baseline = _baseline(root, work)
    made: list[Fix] = []
    try:
        over = False   # the night's time is up, or "stand down": no more cases, and no more waiting for them
        for name, case, had in todo[:MOST_A_NIGHT]:
            fix, finished = None, False
            for turn in range(1 + talking.GIVE_WAY_TIMES):
                if wait:
                    memory._wait_for_quiet(give_up=lambda: not may_ask())
                if (wait and _past(STOP_ALL_BY)) or machines.standing_down() or not may_ask():
                    over = True
                    break
                try:
                    fix = draft(case, root, work, settings, _as_it_was(had, ask) if had else ask, think=think,
                                may_ask=may_ask, baseline=baseline if whole_suite else None, had=had)
                except talking.GaveWay:
                    # Someone started talking to Puck: the box is theirs, and this case waits for a quiet box.
                    log.info("a case: stopped, for someone talking to Puck")
                    if not wait and not talking.wait_until_quiet():
                        break
                    continue
                finished = True
                break
            if fix is not None:
                made.append(fix)
                _reported.came_of(case, fix, 0, today)
            if over:
                break
            if fix is None and finished and may_ask():
                _reported.came_of(case, None, _came_to_nothing(name, had, todo), today)
    finally:
        done_with(work)
    return made


def main(argv: list[str] | None = None) -> int:
    from .. import notebook, privlog, review
    p = argparse.ArgumentParser(prog="python -m puck_server.fixes._night",
                                description="Draft fixes for what the review found Puck didn't understand.")
    p.add_argument("--now", action="store_true", help="don't wait for the box to be quiet, nor for the clock")
    p.add_argument("--again", action="store_true", help="only check those again that Puck's code has changed under, now")
    args = p.parse_args(argv)
    privlog.setup(logging.Formatter("%(levelname)s %(message)s"), stream="nightly")
    notebook.NOTEBOOK_DIR = review.notebook_dir()
    if args.again:
        made = again()
        log.info("%d fix%s checked again and ready", len(made), "" if len(made) == 1 else "es")
        return 0
    made = run(wait=not args.now)
    log.info("%d fix%s drafted tonight", len(made), "" if len(made) == 1 else "es")
    return 0


if __name__ == "__main__":
    sys.exit(main())
