"""Abilities as drop-in modules: each is one file, so Puck grows without its core being edited.

Adding an ability used to mean five places in thirty thousand lines -- the parser, the session, the list of what Puck
can do, the model's prompt, the matcher for reworded asks -- and a test for each. Slow for a person, and out of reach
for the box's own model. A skill is one small file instead:

    from puck_server.skills import Skill

    async def run(ask):
        hours = float(ask.slots["hours"])
        return f"That's {hours * 60:g} minutes."     # or a list of lines, or yield them one at a time

    SKILL = Skill(
        name="hours_to_minutes",                     # letters, digits and _; the file is called NAME.py
        said="turn hours into minutes",              # Puck says "I can ..." with it
        examples=("how many minutes is 2 hours",),   # each must be matched by `patterns`: checked at load
        patterns=(r"how many minutes (?:is|are|in) (?P<hours>\\d+(?:\\.\\d+)?) hours?",),
        needs=(),                                    # what must hold here: situation.NEEDS
        does=False,                                  # True if it changes anything (then ask.do may be used)
        run=run,
    )

**Where they come from.** Puck's own, in this folder, shipped and tested with Puck; and yours, in <data>/skills/ on the
machine Puck runs on (PUCK_SKILLS_DIR to put them elsewhere). The server loads yours (`start`, at startup); anything
else that asks for the skills -- a test, the nightly review -- gets Puck's own only, unless it names your folder.
One of yours is loaded only after you have approved that exact file -- `tools/puck skills approve NAME` shows it to
you first --, whose hash is then kept in <data>/skills-approved.json. A file that changes afterwards is not loaded
until you approve it again, and one that isn't approved is never read, let alone run. The folder is looked at again
every few seconds, from a thread of its own, so an approved skill is there without a restart.

**How a sentence reaches one** (session.command_for): Puck's own commands first, always -- a skill never takes "stop",
a timer, a note, or anything else Puck's own parser knows, even when Puck then declines it --, then each skill's
patterns, matched against the whole sentence as said (lower case, without "hey Puck", "can you", "please" or "tell me":
`plain`), then the model.

**What a skill is handed** (Ask): the words, its pattern's match and named groups (`ask.slots`), and where Puck is
(`ask.situation`: the machine, the body asking, home or away). And two doors, used only when declared:

- `await ask.do("set a timer for 45 minutes called gel")` runs one of Puck's own commands through the same parser
  and the same code as if it had been said, so every guard on timers and notes holds. Only the kinds in DOABLE, and
  only in a skill that says `does=True`: a skill that says it changes nothing can't.
- `await ask.think("...")` asks the box's model, once, for a short answer. Only with `needs=("brain",)`.

The doors are what a skill is given, not a cell it is locked in: a skill is Python, and could reach past them if it
were written to. **Your approval is the boundary**, which is why nothing runs without it, and it counts for what you
have read: a draft you turned on with a spoken yes, unread, is locked in as well (_confine.py). It can open no file,
reach no network and start no program, until you read it and approve it with the tool.

**A skill runs beside the conversation, never inside it.** Yours each run in a process of their own (_worker.py),
started when the skill loads and kept for its next question: Puck hands it the turn and reads back its lines, and
what it asks for through its doors is carried out on Puck's side, checked there as if nothing on the far side had.
After RUN_S, or the moment Puck stops waiting for any other reason, the process is stopped outright -- a regular
expression or a sum that never lets go included, which no thread can stop -- and started again, from the text you
approved, when the skill is next asked. It runs below Puck in priority and under a ceiling on memory, and nothing of
Puck is in it to reach past the doors for. Puck's own skills, and your routines (routines.py), are Puck's own code
and run in a thread with an event loop of their own: one that waits, raises or exits holds up only itself.

Patterns are the one part of yours that runs in Puck's own process, on every sentence, so they are held to what can't
run away: no repeat over a body that can match two ways without a separator, sentences of at most MATCH_AT_MOST
characters, a trial in a process of their own before any is matched here -- and, whatever got through all that, a match
that takes longer than MATCH_S is stopped, and the sentence goes on without the skill (_within_limit).

**What a skill may not do yet:** keep anything said to it. Deleting for good (forget.py) reads every file Puck keeps,
so a skill's own store of words would be found and not deleted. What you have Puck keep goes where you can see it:
a note, the to-do list, a routine (routines.py), a wish (wishes.py).
"""

from __future__ import annotations

import asyncio
import contextvars
import dataclasses
import fcntl
import hashlib
import importlib
import inspect
import io
import itertools
import json
import logging
import os
import queue
import re
import signal
import stat as stat_mod
import subprocess
import sys
import tempfile
import threading
import time
import tokenize
import traceback
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..config import DATA_DIR
from ..situation import Situation, need_ok

if TYPE_CHECKING:   # (loaded where they are used: a skill's own process, which loads this file, never needs Puck's
    from .. import commands   # commands, and they took three quarters of the time it needs to be ready)

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
_SRC = HERE.parents[1]   # where puck_server is: a skill's own process imports it from here
NAME = re.compile(r"[a-z][a-z0-9_]{1,39}")
RUN_S = 30.0          # a skill that takes longer is stopped: someone is waiting for the answer
MOST_LINES = 6        # lines one skill may say
LONGEST_LINE = 400    # characters a line: a longer one is said in pieces (_break)
LONGEST_SAID = 120    # characters in what it says it can do
REFRESH_S = 5.0       # how often your folder is looked at again, at most
PROBE_S = 3.0         # your patterns must finish every trial sentence, all of them together, in this long
TRIAL_AGAIN_S = 60.0  # a pattern that failed its trial is tried again this long after
TRIED_AGAIN = " (it is tried again in a minute)"
NOT_APPROVED = "not approved yet"
MATCH_AT_MOST = 200   # characters of a sentence, said plainly: no skill is asked for in more (and none is matched)
MATCH_S = 0.02        # of the thread's own time that a skill of yours may take over a sentence (some millionths do)
LONGEST_FILE = 256 * 1024
LOAD_S = 15.0         # one of yours whose file takes longer than this to load, in its own process, isn't loaded
LONGEST_PATTERN = 2000
LONGEST_ASKED = 600   # characters of what a skill may ask Puck to do (ask.do), checked on Puck's side
LONGEST_QUESTION = 4000   # characters of a question or a system prompt for the model (ask.think)
# What a skill may have Puck do (Ask.do): Puck's own commands that act once and are done -- no "For how long?", no
# dictation, no protocol to step through, nothing that forgets or deletes.
DOABLE = frozenset({"timer_set", "timer_cancel", "note", "todo_add", "flashlight", "screen_mode",
                    "screen_brightness", "volume", "whisper_on", "whisper_off"})
# Everyday talk at a bench, for the model with the conversation before it: a pattern that matches any of these is made
# for anything, not for one kind of request. No drafted skill may have one, nor a fix (fixes.wording_problem): a skill
# drafted to define words took every "What is ...?", "the annealing temperature we settled on" too (an audit,
# 2026-12-22). Only what no narrow skill is for: "what is an epitope" isn't here, since one for definitions may take it.
ORDINARY = (
    "what is the annealing temperature we settled on for those primers", "what is wrong with my gel",
    "what's the difference between those two", "what are the next two steps after this one",
    "what do you think of the second one", "what did you say about the buffer a minute ago",
    "what should i do with the rest of it", "what if i leave it overnight", "what about the other two tubes",
    "how do i stop rnase degradation", "how do you know that", "how long should i leave it in there",
    "how much of it is left", "how many of those did i use up", "how did the last one turn out",
    "why did my ligation fail again", "when should i take them out", "where did i leave the tube rack",
    "who else was using the centrifuge", "which of the two was better", "is it normal that the pellet is brown",
    "is that right", "are those two buffers compatible", "was that the right tube", "do i need to keep it on ice",
    "does it matter if it warms up a bit", "did you get that", "should i use the old aliquot or a new one",
    "can i leave it on the bench", "tell me what you know about phage lysis", "tell me more about that",
    "explain why the yield was so low", "give me a moment with this", "show me what you mean by that",
    "let me think about it for a moment", "i think the second sample is contaminated", "i need a hand with this",
    "we should do that again tomorrow", "the gel looks a bit smeared", "it still doesn't work",
    "that's not what i meant", "yes", "yes that one", "no", "no the other one", "okay", "thank you", "never mind", "")
THINK_SYSTEM = ("You are helping Puck, a voice assistant at a biology lab bench, with one step of a task. Answer in "
                "plain words, briefly, with no markdown. Never do arithmetic in your head: say what you would need.")


def yours_dir() -> Path:
    return Path(os.environ.get("PUCK_SKILLS_DIR") or DATA_DIR / "skills").expanduser()


def drafted_file(approvals: Path | None = None) -> Path:
    """What the night's drafts were when it wrote them (_draft.note_drafted): kept as the approvals are, beside them."""
    return (approvals or approved_file()).with_name("skills-drafted.json")


def approved_file() -> Path:
    return Path(os.environ.get("PUCK_SKILLS_APPROVED") or DATA_DIR / "skills-approved.json").expanduser()


# ---- what a sentence is, as skills see it ----

_LEAD = re.compile(r"^(?:(?:can|could|would) you |please )?(?:(?:tell|show) me |do you know |i want to know |"
                   r"i'?d like to know |let me know )")
_TAIL = re.compile(r"(?:[\s,]+(?:right now|(?<!\ball )right|at the moment|currently|these days|today))+$")   # (not "all right")


def plain(text: str) -> str:
    """The sentence as patterns see it: lower case, without the wake word, the politeness or "tell me", and without
    punctuation at the end. "Hey Puck, can you tell me where you're running right now?" -> "where you're running"."""
    from .. import commands
    s = commands.strip_wake(commands.sane(text)) or ""
    s = commands._POLITE_END.sub("", commands._strip_lead(commands._clean(s)))
    s = _TAIL.sub("", _LEAD.sub("", s.strip(" ,.!?;:")))
    return s.strip(" ,.!?;:")


# ---- patterns that can't run away ----

_ALPHABET = frozenset([chr(i) for i in range(32, 127)] + ["\t", "\n", "\u00a0", "é", "ü", "ö", "°", "µ", "ß", "ø", "–"])


def runaway(pattern: str) -> str:
    """'' when a pattern can't take Python exponentially long, otherwise the pattern.

    "(?:\\d+ ?)+" tried on a row of digits takes four times as long for every two digits more (the review, 2026-12-20),
    and holds up all of Puck until it is stopped (_within_limit). What does that is a repeat -- three times or more,
    or without end -- whose body can match a stretch in more than one way: a repeat or a choice inside it. Unless the body
    has a part it can't do without that none of those inner parts can match -- the comma in "\\d+(?:, \\d+)*", the
    space in "(?:\\w+ )+" -- in which case there is only one way through, and it runs in a line. That one is left to the
    trial (patterns_finish), as is any slowness of another kind."""
    from re import _constants as c, _parser as parser
    repeats = {c.MAX_REPEAT, c.MIN_REPEAT, getattr(c, "POSSESSIVE_REPEAT", c.MAX_REPEAT)}
    atomic = getattr(c, "ATOMIC_GROUP", None)
    every = set(_ALPHABET)
    category = {c.CATEGORY_DIGIT: str.isdigit, c.CATEGORY_NOT_DIGIT: lambda ch: not ch.isdigit(),
                c.CATEGORY_SPACE: str.isspace, c.CATEGORY_NOT_SPACE: lambda ch: not ch.isspace(),
                c.CATEGORY_WORD: lambda ch: ch.isalnum() or ch == "_",
                c.CATEGORY_NOT_WORD: lambda ch: not (ch.isalnum() or ch == "_")}

    def case(ch: str) -> set[str]:
        return {ch, ch.lower(), ch.upper()}

    def in_class(items) -> set[str]:
        out, negate = set(), False
        for op, av in items:
            if op is c.NEGATE:
                negate = True
            elif op is c.LITERAL:
                out |= case(chr(av))
            elif op is c.RANGE:
                out |= {v for ch in every if av[0] <= ord(ch) <= av[1] for v in case(ch)}
            elif op is c.CATEGORY and av in category:
                out |= {ch for ch in every if category[av](ch)}
            else:
                return set(every)   # (something this doesn't follow: taken as anything)
        return every - out if negate else out

    def chars(items) -> set[str]:   # every character any part of these could match
        out: set[str] = set()
        for op, av in items:
            if op is c.LITERAL:
                out |= case(chr(av))
            elif op is c.NOT_LITERAL:
                out |= every - case(chr(av))
            elif op is c.ANY or op is c.GROUPREF:
                out |= every
            elif op is c.IN:
                out |= in_class(av)
            elif op in repeats:
                out |= chars(av[2])
            elif op is c.SUBPATTERN:
                out |= chars(av[-1])
            elif op is c.BRANCH:
                for alt in av[1]:
                    out |= chars(alt)
            elif op is atomic:
                out |= chars(av)
            elif op is c.GROUPREF_EXISTS:
                out |= chars(av[1]) | (chars(av[2]) if av[2] is not None else set())
        return out

    def varying(items) -> set[str] | None:   # what the parts that can match more than one way match; None: no such part
        out = None
        for op, av in items:
            part = None
            if op in repeats:
                part = chars(av[2]) if av[1] > 1 else varying(av[2])
            elif op is c.BRANCH:
                part = chars([(op, av)])
            elif op is c.SUBPATTERN:
                part = varying(av[-1])
            elif op is atomic:
                part = varying(av)
            elif op is c.GROUPREF_EXISTS:
                part = chars([(op, av)])
            if part is not None:
                out = (out or set()) | part
        return out

    def needed(items) -> list[set[str]]:   # the single characters these can't do without, each as what it may be
        out = []
        for op, av in items:
            if op in (c.LITERAL, c.NOT_LITERAL, c.ANY, c.IN):
                out.append(chars([(op, av)]))
            elif op is c.SUBPATTERN:
                out += needed(av[-1])
            elif op is atomic:
                out += needed(av)
            elif op in repeats and av[0] >= 1:
                out += needed(av[2])
        return out

    def walk(items) -> bool:
        for op, av in items:
            if op in repeats:
                low, high, sub = av
                if high >= 3:
                    vary = varying(sub)
                    if vary is not None and not any(one and not one & vary for one in needed(sub)):
                        return True
                if walk(sub):
                    return True
            elif op is c.SUBPATTERN:
                if walk(av[-1]):
                    return True
            elif op is c.BRANCH:
                if any(walk(alt) for alt in av[1]):
                    return True
            elif op in (c.ASSERT, c.ASSERT_NOT):
                if walk(av[1]):
                    return True
            elif op is atomic:
                if walk(av):
                    return True
            elif op is c.GROUPREF_EXISTS:
                if walk(av[1]) or (av[2] is not None and walk(av[2])):
                    return True
        return False

    try:
        return pattern if walk(parser.parse(pattern, re.I)) else ""
    except Exception:  # noqa: BLE001 -- not a pattern at all: pattern_problems says so
        return ""


class _TooSlow(Exception):
    """A skill of yours took more than MATCH_S over a sentence."""


_matching: float | None = None   # since when Puck's main thread is matching a skill of yours, in that thread's own time


def _late(signum, frame) -> None:
    # (its own time, not the clock's: on a busy box the clock runs on while the match waits for its turn)
    global _matching
    if _matching is not None and time.thread_time() - _matching >= MATCH_S:
        _matching = None
        signal.setitimer(signal.ITIMER_REAL, 0)
        raise _TooSlow


def _within_limit(match: Callable, *args):
    """match(*args), stopped with _TooSlow once it has taken MATCH_S. No check of a pattern can promise that it never
    runs away, and one that did held up every conversation for seconds, with nothing to stop it (2026-12-22). But a
    regular expression looks for signals while it works, and an alarm's handler may raise. That holds in the main
    thread only, which is the one Puck's loop runs in; for any other there is `finishing`."""
    global _matching
    if threading.current_thread() is not threading.main_thread():
        return match(*args)
    if signal.getsignal(signal.SIGALRM) is not _late:   # (never taken off again: an alarm with no handler ends Puck)
        signal.signal(signal.SIGALRM, _late)
    _matching = time.thread_time()
    signal.setitimer(signal.ITIMER_REAL, MATCH_S, MATCH_S)
    try:
        return match(*args)
    finally:
        _matching = None
        signal.setitimer(signal.ITIMER_REAL, 0)


_PROBE = r"""
import json, re, sys
patterns, examples, cap, around = json.load(sys.stdin)
probes = []
def add(s):   # (cut in the middle: the end is what doesn't fit the pattern, and has it try every other way)
    probes.append(s if len(s) <= cap else s[:cap - 3] + s[-3:])
for e in examples:
    words = e.split() or ["x"]
    add(e)
    if not around:
        continue
    add(e * 20 + "!")
    add(" ".join([e] * 20) + " ?")
    add(" ".join(words * 40) + " zzz")
    for i in range(1, min(len(words), 12) + 1):
        add(" ".join(words[:i] * 60) + " !")
        lead = " ".join(words[:i]) + " "
        for tail in ("1" * 190 + " x", "1 " * 95 + "x", "1, " * 64 + "x", "1." * 95 + "x", "a " * 95 + "!",
                     "- " * 95 + "x"):
            add(lead + tail)
for s in ("1 " * 200, "1" * 200 + " x", "12 " * 80 + "!", ". " * 200, "a" * 200 + "!", "x " * 100 + "?",
          "what can you " * 30, "the " * 60 + "!", "1, " * 70 + "x", "1." * 100 + "x") if around else ():
    add(s)
for p in patterns:
    c = re.compile(p, re.I)
    for s in probes:
        c.fullmatch(s)
print("finished")
"""


def patterns_finish(skill: "Skill", others: list[str] = ()) -> bool:
    """Do its patterns finish, quickly, on long repeats of its own examples, rows of digits and punctuation, and the
    other skills' examples? Tried in a process of its own, which can be stopped where this one couldn't."""
    return _trial(skill.patterns, (*skill.examples, *others), around=True)


def _trial(patterns: tuple[str, ...], sentences: tuple[str, ...], around: bool) -> bool:
    """Do these patterns finish on these sentences -- and `around` them, on long ones made of them?"""
    try:
        done = subprocess.run([sys.executable, "-I", "-c", _PROBE],
                              input=json.dumps([list(patterns), [plain(e) for e in sentences], MATCH_AT_MOST, around]),
                              capture_output=True, text=True, timeout=PROBE_S)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return done.returncode == 0 and done.stdout.strip() == "finished"


def finishing(skills: list["Skill"], sentences: list[str]) -> list["Skill"]:
    """`skills`, less those of yours that may not be matched with these sentences here. In the main thread any may: a
    match that takes too long is stopped. In another, nothing stops it, and it holds up all of Puck from there as well:
    so yours go through the sentences in a process of their own first, and one that doesn't finish is left out."""
    yours = [s for s in skills if s.origin == "yours"]
    if not yours or threading.current_thread() is threading.main_thread() \
            or _trial(tuple(p for s in yours for p in s.patterns), tuple(sentences), around=False):
        return skills
    late = [s for s in yours if not _trial(s.patterns, tuple(sentences), around=False)]
    for skill in late:
        log.warning("your skill %s takes too long over a sentence: passed over for it", skill.name)
    return [s for s in skills if not any(s is x for x in late)]


# ---- the contract ----

@dataclass(frozen=True)
class Skill:
    name: str
    said: str                          # what Puck can do with it, said after "I can"
    examples: tuple[str, ...]          # ways to ask for it: each must be matched by `patterns`
    run: Callable                      # run(ask) -> str | list[str] | an awaitable of either | an (async) iterator
    patterns: tuple[str, ...] = ()     # regular expressions over plain(sentence), matched whole
    needs: tuple[str, ...] = ()        # situation.NEEDS: what must hold here for it to run
    does: bool = False                 # changes something: ask.do is allowed, and a guess only ever offers it
    listed: bool = True                # said in "what can you do?"
    origin: str = field(default="puck", compare=False)   # set when loaded: "puck" (its own) or "yours"
    file: str = field(default="", compare=False)

    def __post_init__(self) -> None:
        for name in ("examples", "patterns", "needs"):   # (a list where a tuple was meant is fine)
            value = getattr(self, name)
            object.__setattr__(self, name, tuple(value) if isinstance(value, (list, tuple)) else (value,))
        compiled = []
        for pattern in self.patterns:
            if isinstance(pattern, str) and len(pattern) <= LONGEST_PATTERN:
                try:
                    compiled.append(re.compile(pattern, re.I))
                except (re.error, OverflowError, RecursionError, ValueError, MemoryError):
                    pass   # (problems() says which: "a{4294967296}" is an OverflowError, not a re.error)
        object.__setattr__(self, "_compiled", tuple(compiled))

    @property
    def spoken_name(self) -> str:
        return self.name.replace("_", " ")

    @property
    def called(self) -> str:
        """As Puck names it in a sentence: "spinner skill", or "gel time routine" ("the gel" is the gel routine: "the
        the gel routine" was said)."""
        if self.origin == "routine":
            words = self.examples[0] if self.examples else ""
            return f"{words.removeprefix('the ')} routine".strip()
        return f"{self.spoken_name} skill"

    def matches(self, text: str, said_plainly: str | None = None) -> re.Match | None:
        s = plain(text) if said_plainly is None else said_plainly
        if not s or len(s) > MATCH_AT_MOST:
            return None
        if self.origin != "yours":
            return self._matched(s)
        try:
            return _within_limit(self._matched, s)
        except _TooSlow:
            log.warning("your skill %s takes too long over a sentence: passed over for it", self.name)
            return None

    def _matched(self, s: str) -> re.Match | None:
        return next((m for pattern in self._compiled if (m := pattern.fullmatch(s)) is not None), None)

    def pattern_problems(self) -> list[str]:
        """What is wrong with its patterns as patterns, found without matching anything."""
        out = [] if self.patterns else ["it needs at least one pattern"]
        for pattern in self.patterns:
            if not isinstance(pattern, str):
                out.append(f"the pattern {pattern!r:.80} must be a string")
                continue
            if len(pattern) > LONGEST_PATTERN:
                out.append(f"a pattern is longer than {LONGEST_PATTERN} characters")
                continue
            try:
                re.compile(pattern)
            except (re.error, OverflowError, RecursionError, ValueError, MemoryError) as e:
                out.append(f"the pattern {pattern!r:.200} isn't a regular expression: {type(e).__name__}: {e}"[:300])
        return out

    def problems(self) -> list[str]:
        """Why this skill can't be loaded, or [] when it can. The same checks for Puck's own and for yours (yours are
        also tried for patterns that run away, in a process of their own, before any of this is asked)."""
        out = []
        if not isinstance(self.name, str) or not NAME.fullmatch(self.name):
            out.append(f"its name {self.name!r} must be 2 to 40 lower-case letters, digits or _, starting with a letter")
        if not isinstance(self.said, str) or not self.said.strip() or len(self.said) > LONGEST_SAID:
            out.append(f"`said` must say in up to {LONGEST_SAID} characters what it does")
        elif re.match(r"\s*i can\b", self.said, re.I):
            out.append("`said` is said after \"I can\": leave those words out")
        if not callable(self.run):
            out.append("`run` must be a function")
        if not isinstance(self.does, bool) or not isinstance(self.listed, bool):
            out.append("`does` and `listed` are True or False")
        out += self.pattern_problems()
        for need in self.needs:
            if not isinstance(need, str) or not need_ok(need):
                out.append(f"{need!r} isn't a need Puck can check (tools/puck skills needs)")
        if not self.examples:
            out.append("it needs at least one example of how to ask for it")
        if out:
            return out   # (nothing below is safe to try on a skill with the wrong kinds of things in it)
        from .. import commands
        for example in self.examples:
            if not isinstance(example, str) or not example.strip():
                out.append("an example is empty, or not words")
                continue
            if self.matches(example) is None:
                out.append(f"its own patterns don't match its example {example!r}")
            cmd = commands.parse(example)
            if cmd is not None:
                out.append(f"{example!r} is one of Puck's own commands ({cmd.kind}), which always come first")
        return out


class Refused(Exception):
    """A skill asked for something it said it wouldn't do, or that no skill may."""


class Ask:
    """What a skill is handed: the words, where Puck is, and the two doors it may have declared."""

    def __init__(self, skill: Skill, text: str, situation: Situation, *,
                 do: Callable[[commands.Command], Awaitable[list[str]]] | None = None,
                 think: Callable[[str, str, int], Awaitable[str]] | None = None) -> None:
        self.skill = skill
        self.text = text
        self.situation = situation
        self.match = skill.matches(text)
        self._do = do
        self._think = think
        self._puck_loop: asyncio.AbstractEventLoop | None = None   # where the doors open: Puck's own loop
        self._closed = threading.Event()   # the answer is over: no door opens after Puck stopped waiting
        self._done: list = []              # what Puck said doing what the skill had it do
        self._quiet_said: set[str] = set()  # lines Puck did without a word for it: only these may come back quiet
        self._remote: int | None = None      # one of yours: the id of its run in its process, once it has one

    @property
    def slots(self) -> dict[str, str]:
        """The named groups of the pattern that matched, those that matched anything."""
        if self.match is None:
            return {}
        return {k: v for k, v in self.match.groupdict().items() if v is not None}

    async def _through(self, door, *args):
        """A door opens on Puck's own loop, whichever loop the skill is running on -- and only while Puck is still
        waiting for the skill: a timer set after "I stopped it" was set in silence (the second review, 2026-12-20)."""
        if self._closed.is_set():
            raise Refused(f"{self.skill.name} tried a door after its answer was over")

        async def opened():
            if self._closed.is_set():   # (asked again on Puck's loop, which is where the answer is ended)
                raise Refused(f"{self.skill.name} tried a door after its answer was over")
            return await door(*args)
        loop = self._puck_loop
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        if loop is None or loop is here:
            return await opened()
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(opened(), loop))

    async def do(self, words: str) -> list[str]:
        """Have Puck do one of its own commands, as if it had been said; returns what Puck said doing it."""
        if not self.skill.does:
            raise Refused(f"{self.skill.name} says it changes nothing (does=False), so it can't have Puck do things")
        if isinstance(words, str) and len(words) > LONGEST_ASKED:
            raise Refused(_TOO_LONG)
        from .. import commands
        cmd = commands.parse_one(words) if isinstance(words, str) else None
        if cmd is None:
            raise Refused(f"Puck has no command in {words!r}")
        if cmd.kind not in DOABLE or cmd.then is not None:
            raise Refused(f"{words!r} is {cmd.kind}{' and more' if cmd.then else ''}; a skill may only have Puck do "
                          f"one of {', '.join(sorted(DOABLE))}")
        if self._do is None:
            raise Refused("nothing here can carry out Puck's commands")
        said = await self._through(self._do, cmd)
        self._done.extend(said if isinstance(said, list) else [])
        return said

    async def think(self, question: str, *, system: str = "", most: int = 200) -> str:
        """Ask the box's model, once. A short answer, in words: never a sum (Puck's own calculators do those)."""
        if "brain" not in self.skill.needs:
            raise Refused(f"{self.skill.name} doesn't say it needs the brain (needs=('brain',))")
        if self._think is None:
            raise Refused("there's no model to ask here")
        return await self._through(self._think, str(system or THINK_SYSTEM)[:LONGEST_QUESTION],
                                   str(question)[:LONGEST_QUESTION], max(16, min(int(most), 600)))


def _quiet(line) -> bool:
    """One of Puck's own lines that is done and not said (session.Quietly): kept as it is, so it stays unsaid."""
    return type(line).__name__ == "Quietly" and type(line).__module__ == "puck_server.session"


_SPACES = re.compile(r"\s+")
_READ_OF_A_LINE = 20_000   # characters
_MORE = " There's more."
_TOO_LONG = f"what it asked Puck to do is longer than {LONGEST_ASKED} characters"


def _break(line: str, room: int) -> tuple[str, str]:
    """As much of a line as fits in `room` characters, and the rest of it: up to the end of a sentence, else between two
    words, but never after a number without its unit. It was cut wherever it was full: "...and plate 10", of 100
    microliters (an audit, 2026-12-22). Letters without a space in all that are no words: only their beginning."""
    if len(line) <= room:
        return line, ""
    from ..brain import _ENDS_IN_A_NUMBER, _SENTENCE_END, _is_false_end   # (what the voice goes by, "E. coli" too)
    ends = [m.end() for m in _SENTENCE_END.finditer(line[:room + 1]) if not _is_false_end(line, m)]
    if ends and ends[-1] > room // 4:
        return line[:ends[-1]].rstrip(), line[ends[-1]:].lstrip()
    at = last = line.rfind(" ", 0, room + 1)
    if last <= 0:
        return line[:room], line[room:].partition(" ")[2]
    while at > room // 2 and _ENDS_IN_A_NUMBER.search(line[max(0, at - 40):at]):
        at = line.rfind(" ", 0, at)
    if at <= room // 2:   # (numbers all the way: between two of them)
        at = last
    return line[:at].rstrip(), line[at:].lstrip()


def _and_more(line: str) -> str:
    """The last line Puck says of an answer that goes on, saying so."""
    if _quiet(line):
        return line
    head, _ = _break(line, LONGEST_LINE - len(_MORE) - 3)
    return f"{head}{'' if head[-1:] in '.!?' else '...'}{_MORE}"


def _clean(value, most: int) -> list[str]:
    """At most `most` lines of words out of what a skill answered, a long one in pieces: each cut before it is cleaned,
    and no more of a list read than that, so a skill answering with megabytes costs nothing to turn away. Line breaks
    and tabs become spaces ("4000 rpm" and "for 10 minutes" stay two words)."""
    if value is None or most <= 0:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        log.warning("a skill answered with %s, not words: left unsaid", type(value).__name__)
        return []
    out: list[str] = []
    for line in value[:most * 4]:
        if not isinstance(line, str):
            log.warning("a skill answered with %s, not words: left unsaid", type(line).__name__)
            continue
        rest = "".join(ch if ch.isprintable() else " " for ch in line[:_READ_OF_A_LINE])
        rest = _SPACES.sub(" ", rest).strip()
        if _quiet(line):   # (cut as well, and it stays quiet: it is kept in the conversation all the same)
            rest, cut = "", rest[:LONGEST_LINE]
            out += [type(line)(cut)] if cut else []
        while rest and len(out) < most:
            cut, rest = _break(rest, LONGEST_LINE)
            out.append(cut)
        if len(out) >= most:
            break
    return out


class _Failed:
    """How a skill's run ended badly, already in words: worked out in the skill's own thread, because an exception's
    text is the skill's own code (its __str__ may do anything, exit included), and Puck's loop never touches it."""

    def __init__(self, kind: str, said: str) -> None:
        self.kind, self.said = kind, said


def _described(e: BaseException) -> _Failed:
    if isinstance(e, _RemoteFailed):   # (said already, in its own process: its words are only words here)
        return _Failed(e.kind, e.said)
    kind = "refused" if isinstance(e, Refused) else "cancelled" if isinstance(e, asyncio.CancelledError) else "broke"
    try:
        said = "".join(traceback.format_exception(e))[-4000:]
    except BaseException:  # noqa: BLE001 -- an exception that can't even be printed
        try:
            said = type(e).__name__
        except BaseException:  # noqa: BLE001
            said = "an exception"
    return _Failed(kind, said)


_END = object()
STUCK_AT_MOST = 3     # runs Puck stopped waiting for that are still going: past this, no skill starts
_stuck: list[tuple[str, threading.Thread]] = []   # (skill, its thread), on Puck's loop only


def _still_stuck() -> list[tuple[str, threading.Thread]]:
    _stuck[:] = [(name, t) for name, t in _stuck if t.is_alive()]
    return _stuck


async def _go(skill: Skill, ask: Ask, put: Callable[[object], None]) -> None:
    """Run the skill and hand over what it says: one line more than Puck says, if there is one, so that perform knows
    there was more."""
    said = 0
    result = skill.run(ask)
    if inspect.isawaitable(result):
        result = await result
    if inspect.isasyncgen(result):
        remote = getattr(skill.run, "stop_now", None) is not None
        async for piece in result:
            for line in _clean(piece, MOST_LINES + 1 - said):
                put(line)
                said += 1
            if said >= MOST_LINES and not remote:
                break
        # (one of yours is read to its end: its process stops sending at MOST_LINES and says it is done. Closed after
        # six lines, an answer of seven cost a new process every time: the review)
        await result.aclose()
    elif inspect.isgenerator(result):
        for piece in result:
            for line in _clean(piece, MOST_LINES + 1 - said):
                put(line)
                said += 1
            if said >= MOST_LINES:
                break
    else:
        for line in _clean(result, MOST_LINES + 1):
            put(line)


def _run_beside(skill: Skill, ask: Ask, put: Callable[[object], None], holder: dict, context) -> None:
    """The skill, start to finish, in this thread and on a loop of its own, in a copy of the turn's context (so what
    its doors log and trace belongs to the turn). Whatever it does -- raise, exit, block -- ends here, as a _Failed or
    as _END handed to Puck's loop."""
    loop = asyncio.new_event_loop()
    try:
        task = loop.create_task(_go(skill, ask, put), context=context)
        holder["loop"], holder["task"] = loop, task
        if holder["stop"].is_set():   # (stopped before there was a task to cancel: a cancel in the first moments)
            task.cancel()
        loop.run_until_complete(task)
        put(_END)
    except BaseException as e:  # noqa: BLE001 -- SystemExit and KeyboardInterrupt too: a skill's exit is its own
        put(_described(e))
    finally:
        try:   # what it left running: cancelled, given a moment, then left (an endless `finally` keeps only this thread)
            left = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in left:
                t.cancel()
            if left:
                loop.run_until_complete(asyncio.wait(left, timeout=1.0))
            loop.run_until_complete(asyncio.wait_for(loop.shutdown_asyncgens(), 1.0))
        except BaseException:  # noqa: BLE001
            pass
        loop.close()


def _stop(holder: dict) -> None:
    holder["stop"].set()
    loop, task = holder.get("loop"), holder.get("task")
    if loop is not None and task is not None:
        try:
            loop.call_soon_threadsafe(task.cancel)
        except RuntimeError:   # its loop is closed already: it ended by itself
            pass


async def perform(skill: Skill, ask: Ask) -> AsyncIterator[str]:
    """Run a skill beside the conversation and yield what Puck says, at most MOST_LINES lines and RUN_S seconds of the
    skill's own time (lines it has already handed over are said whenever Puck gets to them). Never raises but for its
    own cancellation: whatever goes wrong is said in a sentence, and the rest is in the log.

    One of yours runs in its own process, which is stopped the moment Puck stops waiting for it. Puck's own and your
    routines run in a thread, which can't stop Python code that never lets go: they are Puck's own code, tested."""
    stuck = _still_stuck()
    if any(name == skill.name for name, _ in stuck):
        yield f"My {skill.called} is still stuck from last time, so I haven't started it again."
        return
    if len(stuck) >= STUCK_AT_MOST:
        yield "Too many of my skills are stuck right now. I won't start another until I've been restarted."
        return
    puck = asyncio.get_running_loop()
    ask._puck_loop = puck
    lines: asyncio.Queue = asyncio.Queue()
    holder: dict = {"stop": threading.Event()}
    stop_now = getattr(skill.run, "stop_now", None)   # one of yours: its process, stopped from here
    ended = False

    def put(item) -> None:
        try:
            puck.call_soon_threadsafe(lines.put_nowait, item)
        except RuntimeError:   # Puck's loop has closed: the server is stopping, and nobody is listening
            pass

    def close() -> None:   # the answer is over: no door opens from here on, and the skill is told to stop
        ask._closed.set()
        _stop(holder)
        if not ended and stop_now is not None:
            stop_now(ask)

    thread = threading.Thread(target=_run_beside, args=(skill, ask, put, holder, contextvars.copy_context()),
                              name=f"skill-{skill.name}", daemon=True)
    try:
        thread.start()
    except RuntimeError:   # (no more threads to be had)
        log.exception("couldn't start the %s skill", skill.name)
        yield f"I can't start my {skill.called} right now."
        return
    deadline = time.monotonic() + RUN_S
    said = 0
    last = None   # the last line Puck says of it, held until it is known whether there is more
    try:
        while True:
            try:
                item = lines.get_nowait()   # what it has handed over already counts, whatever the time
            except asyncio.QueueEmpty:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError from None
                item = await asyncio.wait_for(lines.get(), left)
            if item is _END:
                ended = True
                if last is not None:
                    yield last
                break
            if isinstance(item, _Failed):
                ended = True
                close()
                for line in ([last] if last is not None else []) + _failure(skill, item):
                    yield line
                return
            said += 1
            if said < MOST_LINES:
                yield item
            elif said == MOST_LINES:
                last = item
            elif last is not None:
                last, line = None, _and_more(last)
                yield line
    except (TimeoutError, asyncio.TimeoutError):
        close()
        if stop_now is None:   # (one of yours is stopped already: its process is gone)
            _stuck.append((skill.name, thread))   # (it goes from the list when its thread ends)
        log.warning("the %s skill took more than %.0f s: %s", skill.name, RUN_S,
                    "stopped" if stop_now is not None else "left to itself")
        if last is not None:
            yield last
        yield f"My {skill.called} took too long, so I stopped it."
        return
    finally:
        close()
    if not said:   # it said nothing itself: what Puck said doing what it asked for, a light switched on silently included
        done = _clean(ask._done, MOST_LINES + 1)
        if len(done) > MOST_LINES:
            done = [*done[:MOST_LINES - 1], _and_more(done[MOST_LINES - 1])]
        for line in done or ["Done." if skill.does else "I've nothing to say to that."]:
            yield line


def _failure(skill: Skill, failed: _Failed) -> list[str]:
    if failed.kind == "refused":
        why = (failed.said.strip().splitlines() or [""])[-1]
        log.warning("the %s skill was refused: %s", skill.name, why[:300])
        if why.endswith(_TOO_LONG):
            return [f"My {skill.called} wanted me to do something with more words than I take at once. I didn't do it."]
        return [f"My {skill.called} tried something it isn't allowed to, so I stopped it."]
    if failed.kind == "cancelled":
        log.warning("the %s skill was cancelled", skill.name)
        return [f"My {skill.called} stopped before it finished."]
    if failed.kind == "busy":
        log.info("the %s skill is busy with another question", skill.name)
        return [f"My {skill.called} is busy with another question. Ask me again in a moment."]
    log.error("the %s skill broke:\n%s", skill.name, failed.said)
    return [f"My {skill.called} broke. What went wrong is in my log."]


# ---- yours, each in a process of its own ----

_LONGEST_MESSAGE = 64 * 1024   # bytes in one line from a skill's process: one longer ends it
_PRINTED_A_MINUTE = 20         # lines of what a skill prints that reach Puck's log, at most, a minute
_MOST_PRINTED = 2000           # lines a minute a skill may print at all: past that its process is stopped
_MOST_UNASKED = 50             # messages a process may send that no run asked for: past that it is stopped
_START = "import sys; sys.path.insert(0, sys.argv[1]); from puck_server.skills._worker import main; main()"
_ids = itertools.count(1)


class _WontLoad(Exception):
    """Why one of yours didn't load in its process, in words."""


class _RemoteFailed(Exception):
    """How one of yours ended badly in its process, as it said there (only words here)."""

    def __init__(self, kind: str, said: str) -> None:
        super().__init__(said)
        self.kind, self.said = kind, said


def _worker_env() -> dict[str, str]:
    """What a skill's process is given of Puck's environment: where Puck's folders are and how to speak, never a key."""
    keep = {"PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR", "USER", "LOGNAME"}
    env = {k: v for k, v in os.environ.items()
           if k in keep or (k.startswith("PUCK_") and not re.search(r"KEY|TOKEN|SECRET|PASS|AUTH|CRED", k))}
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
    return env


class _Worker:
    """One of your skills' own process (_worker.py), and the lines to and from it. Started when the skill loads and
    kept for its next question; started again, from the same approved text, when it has ended; stopped outright the
    moment Puck stops waiting for it, or lets go of the skill."""

    def __init__(self, name: str, text: str, path: Path, digest: str, confined: bool = True) -> None:
        self.name, self.text, self.path, self.digest = name, text, path, digest
        self.confined = confined   # shut in before its code runs (_confine.py): nobody has read it
        self.meta: dict | None = None
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()        # the process, and who listens to it
        self._send_lock = threading.Lock()
        self._loading: queue.Queue | None = None
        self._listener: tuple[int, asyncio.AbstractEventLoop, asyncio.Queue] | None = None
        self._asked: subprocess.Popen | None = None     # the process that run's question went to
        self._printed: list[float] = []
        self._dropped = False
        self._stopped: subprocess.Popen | None = None   # the process last stopped (it may not be reaped yet)

    # -- its process --

    def start(self) -> dict:
        """Start its process and load the skill there: what the skill says it is, or _WontLoad with why."""
        if self._dropped:
            raise _WontLoad("Puck has let go of it")
        answer: queue.Queue = queue.Queue()
        try:
            proc = subprocess.Popen([sys.executable, "-I", "-c", _START, str(_SRC)], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_worker_env(),
                                    cwd=str(self.path.parent), start_new_session=True)
        except OSError as e:
            raise _WontLoad(f"its process couldn't start: {e}") from None
        proc.puck_send_lock = threading.Lock()   # (its own: a process that stopped reading holds up only itself)
        with self._lock:
            dropped = self._dropped   # (let go of while it was starting: it never takes over)
            if not dropped:
                old, self._proc, self._loading = self._proc, proc, answer
        if dropped:
            self._kill_now(proc)
            raise _WontLoad("Puck has let go of it")
        if old is not None:
            self.kill(old)
        try:
            threading.Thread(target=self._read, args=(proc,), name=f"skill-{self.name}-lines", daemon=True).start()
            threading.Thread(target=self._read_printed, args=(proc,), name=f"skill-{self.name}-prints",
                             daemon=True).start()
            # (from a thread of its own: a process that never reads would hold this one forever on a long file)
            threading.Thread(target=self._send, args=(proc, {"op": "load", "name": self.name, "path": str(self.path),
                                                             "text": self.text, "confined": self.confined}),
                             daemon=True).start()
        except RuntimeError as e:   # (no more threads to be had: the process goes, rather than run on unread)
            self.kill(proc)
            raise _WontLoad(f"its process couldn't be looked after: {e}") from None
        try:
            msg = answer.get(timeout=LOAD_S)
        except queue.Empty:
            with self._lock:
                if self._loading is answer:   # (or what it says next would go to this load, not to a run)
                    self._loading = None
            self.kill(proc)
            raise _WontLoad(f"it took more than {LOAD_S:g} s to load") from None
        if msg.get("op") == "loaded" and isinstance(msg.get("skill"), dict):
            if self.meta is None:
                self.meta = msg["skill"]
                return self.meta
            if msg["skill"] == self.meta:
                return self.meta
            # Started again, it says something else about itself -- patterns from a file it reads, or the time --
            # than when it was loaded and its patterns tried: refused, or untried patterns would be matched in Puck's
            # own process (the review froze Puck's loop for 1.8 s that way, and a longer sentence would for good)
            self.kill(proc)
            raise _WontLoad("started again, it said something different about itself than when it was loaded")
        self.kill(proc)
        if msg.get("op") == "failed":
            if msg.get("kind") == "open":
                raise _WontLoad("read it, then approve it with the tool, PUCK_TTY=1 tools/puck skills approve "
                                f"{self.name}: turned on by voice, unread, it may only run shut in, with no files, "
                                f"network or other programs, and that can't be done here: {msg.get('said', '')}")
            if isinstance(msg.get("trace"), str):
                log.warning("your skill %s failed to load:\n%s", self.name, msg["trace"][-4000:])
            raise _WontLoad(f"it failed to load: {str(msg.get('said', ''))[:300]}")
        raise _WontLoad(f"its process ended before it loaded{': ' + msg['why'] if msg.get('why') else ''}")

    def running(self) -> bool:
        with self._lock:
            return not self._dropped and self._proc is not None and self._proc is not self._stopped \
                and self._proc.poll() is None

    def kill(self, proc: "subprocess.Popen | None" = None) -> None:
        """Stopped outright, with anything it started in its own process group (a process it starts in a session of
        its own is its own). Reaped by the thread that reads it."""
        with self._lock:
            proc = proc or self._proc
            if proc is self._proc:
                self._stopped = proc   # (not running from now on, whether or not it is gone yet)
        self._kill_now(proc)

    @staticmethod
    def _kill_now(proc: "subprocess.Popen | None") -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass

    def stop_run(self, rid: int) -> None:
        """Stop the process this run's question went to -- only while this run is still the one it answers: a second
        question, turned away as busy and then given up, killed the first one's process (the review)."""
        with self._lock:
            mine = self._listener is not None and self._listener[0] == rid
            proc = self._asked if mine else None
            if mine:   # (let go of at once: a question asked again right away was told "busy": the second review)
                self._listener, self._asked = None, None
            if proc is not None and proc is self._proc:
                self._stopped = proc
        self._kill_now(proc)

    def drop(self) -> None:
        """Puck has let go of the skill: its process goes, and isn't started again."""
        self._dropped = True
        self.kill()

    # -- its lines --

    def _send(self, proc: subprocess.Popen, msg: dict) -> bool:
        data = json.dumps(msg, ensure_ascii=True).encode() + b"\n"
        with getattr(proc, "puck_send_lock", self._send_lock):
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False   # (it has ended)

    def ask(self, rid: int, msg: dict) -> None:
        """A run's question, to the process running now: only what that process says is that run's. One that has
        ended, or been let go of, says so at once (it had cost a run its whole RUN_S: the second review)."""
        with self._lock:
            if self._listener is None or self._listener[0] != rid:
                return
            listener, proc = self._listener, (None if self._dropped else self._proc)
            self._asked = proc
        if proc is None or not self._send(proc, msg):
            _, loop, inbox = listener
            try:
                loop.call_soon_threadsafe(inbox.put_nowait, {"op": "gone", "why": "it had ended"})
            except RuntimeError:
                pass

    def reply(self, msg: dict) -> None:
        """An answer through a door, to the process that asked."""
        with self._lock:
            proc = self._asked
        if proc is not None:
            self._send(proc, msg)

    def _read(self, proc: subprocess.Popen) -> None:
        why = ""
        unasked = 0
        try:
            while True:
                line = proc.stdout.readline(_LONGEST_MESSAGE + 1)
                if not line:
                    break
                if len(line) > _LONGEST_MESSAGE or not line.endswith(b"\n"):
                    why = "it sent more at once than Puck reads"
                    break
                try:
                    msg = json.loads(line)
                except (ValueError, RecursionError):   # ("[" thirty thousand times deep is a RecursionError)
                    msg = None
                if not isinstance(msg, dict):
                    why = "it sent something Puck can't read"
                    break
                if not self._deliver(proc, msg):
                    unasked += 1
                    if unasked > _MOST_UNASKED:   # (sent between answers, every one costs Puck the reading)
                        why = "it sent more than Puck asked for"
                        break
        except Exception as e:  # noqa: BLE001 -- whatever it sent, this thread ends by cleaning up after it
            why = f"reading it failed: {type(e).__name__}"
        if why:
            log.warning("your skill %s: %s, so its process is stopped", self.name, why)
        self.kill(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        for pipe in (proc.stdin, proc.stdout):
            try:
                pipe.close()
            except (OSError, ValueError):
                pass
        self._deliver(proc, {"op": "gone", "why": why})

    def _read_printed(self, proc: subprocess.Popen) -> None:
        """What the skill printed, and Python's last words if it died: into Puck's log, a few lines a minute."""
        lines, since = 0, time.monotonic()
        try:
            for raw in iter(lambda: proc.stderr.readline(4096), b""):
                now = time.monotonic()
                self._printed = [t for t in self._printed if now - t < 60]
                if len(self._printed) < _PRINTED_A_MINUTE:
                    self._printed.append(now)
                    log.info("your skill %s printed: %s", self.name, raw.decode("utf-8", "replace").rstrip()[:300])
                if now - since > 60:
                    lines, since = 0, now
                lines += 1
                if lines > _MOST_PRINTED:   # (reading it costs Puck's own time: its lower priority meant nothing)
                    log.warning("your skill %s printed more than %d lines a minute, so its process is stopped",
                                self.name, _MOST_PRINTED)
                    self.kill(proc)
                    break
        except (OSError, ValueError):
            pass
        finally:
            try:
                proc.stderr.close()
            except (OSError, ValueError):
                pass

    def _deliver(self, proc: subprocess.Popen, msg: dict) -> bool:
        """Hand a message to the load or the run waiting for it: False when nobody asked for it."""
        op = msg.get("op")
        with self._lock:
            if proc is not self._proc:
                return op == "gone"   # (an earlier process's last words)
            loading = self._loading
            if loading is not None and (op in ("loaded", "gone") or (op == "failed" and "id" not in msg)):
                self._loading, listener = None, None
            else:   # (only the process a run's question went to speaks for that run)
                loading, listener = None, self._listener if self._asked is proc else None
        if loading is not None:
            loading.put(msg)
            return True
        if listener is None:
            return op == "gone"
        rid, loop, inbox = listener
        if op != "gone" and msg.get("id") != rid:
            return False   # (to a run that is over)
        try:
            loop.call_soon_threadsafe(inbox.put_nowait, msg)
        except RuntimeError:   # its loop has closed: that run is over
            pass
        return True

    def attach(self, rid: int, loop: asyncio.AbstractEventLoop, inbox: asyncio.Queue) -> None:
        with self._lock:
            if self._listener is not None:
                raise _RemoteFailed("busy", "it is answering something else")
            self._listener = (rid, loop, inbox)

    def detach(self, rid: int) -> None:
        with self._lock:
            if self._listener is not None and self._listener[0] == rid:
                self._listener, self._asked = None, None


class _RemoteRun:
    """`run` for one of yours: the turn handed to its process, and its answer handed back (perform stops it at once
    with stop_now, which a thread never could)."""

    def __init__(self, worker: _Worker) -> None:
        self.worker = worker

    def stop_now(self, ask: "Ask") -> None:
        if ask._remote is not None:   # (a run that never got the process -- busy -- stops nothing)
            self.worker.stop_run(ask._remote)

    def __call__(self, ask: Ask):
        return _remote_run(self.worker, ask)


def _quietly(line: str) -> str:
    from ..session import Quietly   # (it imports this module)
    return Quietly(line)


async def _answer(ask: Ask, msg: dict, rid: int) -> dict:
    """What one of yours asked through a door, done on Puck's side by Puck's own Ask (checked there in full)."""
    reply: dict = {"op": "reply", "id": rid, "ask": msg.get("ask")}
    try:
        if msg.get("op") == "do":
            said = await ask.do(msg.get("words") if isinstance(msg.get("words"), str) else None)
            ask._quiet_said.update(str(x) for x in said if isinstance(x, str) and _quiet(x))
            reply["said"] = [{"line": str(x), "quiet": _quiet(x)} for x in said if isinstance(x, str)]
        else:
            most = msg.get("most")
            reply["answer"] = await ask.think(
                msg["question"] if isinstance(msg.get("question"), str) else "",
                system=msg["system"] if isinstance(msg.get("system"), str) else "",
                most=most if isinstance(most, int) and not isinstance(most, bool) else 200)
    except Refused as e:
        reply["refused"] = str(e)[:300]
    except Exception as e:  # noqa: BLE001 -- Puck's trouble doing it: said to the skill, which may carry on
        log.exception("couldn't do what the %s skill asked", ask.skill.name)
        reply["refused"] = f"Puck couldn't do that ({type(e).__name__})"
    return reply


_MOST_MESSAGES = 200   # from one run: a process that sends more is stopped (each costs Puck's log a line at most)


async def _remote_run(worker: _Worker, ask: Ask):
    rid = next(_ids)
    inbox: asyncio.Queue = asyncio.Queue()
    worker.attach(rid, asyncio.get_running_loop(), inbox)
    ask._remote = rid
    ended = False
    odd = 0
    try:
        if not worker.running():   # (stopped after a turn that took too long, or it ended: from your approved text)
            try:
                await asyncio.get_running_loop().run_in_executor(None, worker.start)
            except _WontLoad as e:
                raise _RemoteFailed("broke", f"it didn't start again: {e}") from None
        worker.ask(rid, {"op": "run", "id": rid, "text": ask.text, "plain": plain(ask.text),
                         "situation": dataclasses.asdict(ask.situation)})
        for _ in range(_MOST_MESSAGES):
            msg = await inbox.get()
            op = msg.get("op")
            if op == "say":
                line = msg.get("line")
                if not isinstance(line, str):
                    odd += 1
                    if odd == 1:
                        log.warning("the %s skill answered with %s, not words: left unsaid", worker.name,
                                    str(msg.get("what"))[:40])
                    continue
                # (quiet only as Puck itself made it, in this run: anything else a process calls quiet is said, and
                # cleaned, like any line -- a quiet line is kept in the conversation all the same: the review)
                yield _quietly(line) if msg.get("quiet") is True and line in ask._quiet_said else line
            elif op in ("do", "think"):
                worker.reply(await _answer(ask, msg, rid))
            elif op == "end":
                ended = True
                return
            elif op == "failed":
                ended = True
                kind = msg.get("kind") if msg.get("kind") in ("refused", "cancelled", "broke") else "broke"
                raise _RemoteFailed(kind, str(msg.get("said", ""))[-4000:])
            elif op == "gone":
                raise _RemoteFailed("broke", "its process ended" + (f": {msg['why']}" if msg.get("why") else ""))
        raise _RemoteFailed("broke", f"it sent more than {_MOST_MESSAGES} messages for one answer")
    finally:
        if not ended:
            worker.stop_run(rid)   # (stopped while it ran: Puck stopped waiting, or it sent too much)
        worker.detach(rid)


def _skill_from(meta: dict, worker: _Worker, path: Path) -> "Skill | str":
    """The Skill Puck keeps for one of yours, from what its process said it is: every field the kind it must be."""
    def strings(key: str, most: int, longest: int) -> tuple[str, ...] | None:
        value = meta.get(key)
        if not isinstance(value, list) or len(value) > most or \
                not all(isinstance(v, str) and len(v) <= longest for v in value):
            return None
        return tuple(value)
    name, said = meta.get("name"), meta.get("said")
    if not isinstance(name, str) or not isinstance(said, str):
        return "its name and `said` must be words"
    examples, patterns, needs = strings("examples", 50, 300), strings("patterns", 50, 2000), strings("needs", 10, 60)
    if patterns is None:
        return "each of its patterns must be a string (at most 50 of them)"
    if examples is None or needs is None:
        return "its examples and needs must be words (at most 50 examples, 10 needs)"
    if not isinstance(meta.get("does"), bool) or not isinstance(meta.get("listed"), bool):
        return "`does` and `listed` are True or False"
    if meta.get("runs") is not True:
        return "`run` must be a function"
    return Skill(name=name, said=said, examples=examples, patterns=patterns, needs=needs, does=meta["does"],
                 listed=meta["listed"], run=_RemoteRun(worker), origin="yours", file=str(path))


# ---- where skills come from ----

def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_file(path: Path) -> bytes:
    """A skill file's bytes: only a regular file, at most LONGEST_FILE. A named pipe, a device or a link to one is
    refused without being read (a pipe called draft.py held the whole folder's loading forever: the review)."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    try:
        st = os.fstat(fd)
        if not stat_mod.S_ISREG(st.st_mode):
            raise ValueError("it isn't an ordinary file")
        if st.st_size > LONGEST_FILE:
            raise ValueError(f"it is longer than {LONGEST_FILE // 1024} kB")
        chunks, left = [], LONGEST_FILE + 1
        while left > 0 and (chunk := os.read(fd, min(65536, left))):
            chunks.append(chunk)
            left -= len(chunk)
        data = b"".join(chunks)
        if len(data) > LONGEST_FILE:
            raise ValueError(f"it is longer than {LONGEST_FILE // 1024} kB")
        return data
    finally:
        os.close(fd)


_CODING = re.compile(rb"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


_REORDERS = {"R", "AL", "RLE", "RLO", "LRE", "LRO", "PDF", "RLI", "LRI", "FSI", "PDI"}   # right-to-left, and its controls
_IN_WORDS = {"\u200d", "\u00ad"}   # a zero-width joiner (the scientist emoji has one) and a soft hyphen: words only
_WORDS = {tokenize.STRING, tokenize.COMMENT} | ({tokenize.FSTRING_MIDDLE} if hasattr(tokenize, "FSTRING_MIDDLE") else set())


def readable(source: bytes) -> tuple[str | None, str]:
    """(the text that will run, '') when a file says exactly what it does, or (None, why not). What `show` prints and
    what runs are the same only if: the file is plain UTF-8 (a "coding: utf-7" line made `show` print a comment where
    Python ran code: the review, 2026-12-20); nothing in it hides or reorders text (control codes, right-to-left
    marks, invisible format characters); and every name in the code is plain ASCII ("rսn", with an Armenian letter,
    ran in place of "run": the second review). Words in strings and comments may be anything you'd type: "37 °C",
    "µl", a no-break space, an emoji."""
    for line in source.splitlines()[:2]:
        m = _CODING.match(line)
        if m and m.group(1).decode("ascii", "replace").lower().replace("_", "-") not in ("utf-8", "utf8"):
            return None, f"it says it is written in {m.group(1).decode('ascii', 'replace')}: only UTF-8 is read"
    try:
        text = source.decode("utf-8")
    except UnicodeDecodeError as e:
        return None, f"it isn't UTF-8 ({e.reason} at byte {e.start})"
    text = text.removeprefix("\ufeff")
    for i, ch in enumerate(text):
        if ch == "\r" and text[i + 1:i + 2] != "\n":   # (Python starts a new line there: code, after a "comment")
            line = text.count("\n", 0, i) + 1
            return None, f"line {line} holds a carriage return on its own, which can hide code behind a comment"
        if ch in "\n\t\r\f" or ch == " " or ch.isascii() and ch.isprintable():
            continue
        cat = unicodedata.category(ch)
        if unicodedata.bidirectional(ch) in _REORDERS or cat in ("Cc", "Co", "Cs", "Cn", "Zl", "Zp") \
                or (cat == "Cf" and ch not in _IN_WORDS):
            line = text.count("\n", 0, i) + 1
            return None, f"line {line} holds a character that can hide or reorder text (U+{ord(ch):04X})"
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError):
        return text, ""   # (Python can't read it either: it fails to load, in Python's own words)
    for tok in tokens:
        if tok.type not in _WORDS and not tok.string.isascii():
            what = tok.string.strip()[:40] or repr(tok.string)
            return None, (f"line {tok.start[0]}: {what!r} isn't plain ASCII, and outside a string or a comment a "
                          "letter that isn't can pass for another")
    return text, ""


def read_approved(path: Path | None = None) -> dict[str, dict]:
    path = path or approved_file()
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("sha256"), str)}


def write_approved(approved: dict[str, dict], path: Path | None = None) -> None:
    path = path or approved_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # (a temporary file of its own: one name for every writer let two of them write into one file at once)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(approved, f, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@contextmanager
def approvals_locked(path: Path | None = None):
    """One change to the approvals at a time, across processes: the server's voice yes and tools/puck skills approve
    each read them, changed their own entry and wrote them back -- at the same moment, one approval was lost
    (2026-12-21)."""
    path = path or approved_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path.with_name(f".{path.name}.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)   # (and with it the lock)


class Registry:
    """Every skill Puck has: its own, then -- with `routines` -- the routines you taught it (routines.py), then --
    with `yours` given -- yours that you approved."""

    def __init__(self, own: Path | None = HERE, yours: Path | None = None, approved: Path | None = None,
                 routines: bool = False) -> None:
        self._own_dir = own
        self.yours = yours                    # None: Puck's own skills only
        self.routines = routines              # False: no routines (a test, a tool that only asks about skills)
        self._routines: list[Skill] = []
        self._routines_seen: tuple | None = None
        self._routines_lock = threading.Lock()
        self.routine_trouble: dict[str, str] = {}   # routines that can't run: their words -> why
        self.approved = approved or approved_file()
        self._lock = threading.Lock()         # the lists, swapped whole: held for moments only
        self._loading = threading.Lock()      # one look at a time (it may run your code)
        self._own: list[Skill] = []
        self._loaded_own = False
        self._mine: list[Skill] = []          # yours, loaded
        self.waiting: dict[str, str] = {}     # yours, not loaded: name -> why
        self._seen: tuple | None = None
        self._looked = float("-inf")
        self._watching: threading.Thread | None = None
        self._stop = threading.Event()
        self._finished: set[tuple] = set()   # (name, hash, patterns, examples) whose patterns finished their trial
        self._trial_failed_at: float | None = None     # when a trial last failed: it is tried again later
        self._workers: dict[str, _Worker] = {}         # yours that are loaded: each one's own process

    # -- loading --

    def _load_own(self) -> None:
        if self._loaded_own:
            return
        self._loaded_own = True
        own: list[Skill] = []
        for path in sorted(self._own_dir.glob("*.py")) if self._own_dir is not None else []:
            if path.name.startswith(("_", ".")):
                continue
            try:
                module = importlib.import_module(f"{__name__}.{path.stem}")
                skill = getattr(module, "SKILL", None)
                if not isinstance(skill, Skill):
                    raise ValueError("it defines no SKILL")
                skill = replace(skill, origin="puck", file=str(path))
                problems = skill.problems() + self._clashes(skill, own)
                if problems:
                    raise ValueError("; ".join(problems))
                own.append(skill)
            except Exception as e:  # noqa: BLE001 -- one broken skill of Puck's own leaves the rest working
                log.error("Puck's own skill %s didn't load: %s", path.stem, e)
        with self._lock:
            self._own = own

    def _signature(self) -> tuple:
        """What the folder and the approvals look like now: when it changes, your skills are loaded again."""
        files = sorted(self.yours.glob("*.py")) if self.yours is not None and self.yours.is_dir() else []
        out = []
        for path in (self.approved, *files):
            try:
                st = path.stat()
                out.append((str(path), st.st_mtime_ns, st.st_size, st.st_ino))
            except OSError:
                out.append((str(path), None, None, None))
        return tuple(out)

    def watch(self) -> None:
        """Look at your folder from a thread of its own from now on: loading a skill (its code runs, its patterns are
        tried in a process of their own) never holds up a sentence being answered."""
        if self._watching is not None:
            return

        def loop() -> None:
            first = True
            while not self._stop.is_set():
                try:
                    self.refresh(force=first)
                except Exception:  # noqa: BLE001 -- the watcher never dies of one bad look
                    log.exception("couldn't look at the skills folder")
                first = False
                self._stop.wait(REFRESH_S)
        with self._loading:
            self._load_own()   # (Puck's own at once: they are imported, not run from a file, and tested)
        self._watching = threading.Thread(target=loop, name="skills-watch", daemon=True)
        self._watching.start()

    def stop(self) -> None:
        """No more looking at your folder, and every one of your skills' processes stopped."""
        self._stop.set()
        with self._loading:
            for worker in self._workers.values():
                worker.drop()
            self._workers = {}

    def refresh(self, force: bool = False) -> None:
        with self._loading:
            self._load_own()
            if self.routines:
                self._load_routines(force)
            if self.yours is None:
                return
            now = time.monotonic()
            if not force and now - self._looked < REFRESH_S:
                return
            self._looked = now
            seen = self._signature()
            # (the same folder is looked at again only when a trial failed, a minute on: a busy box at boot isn't the
            # skill's fault, and a good skill shouldn't wait for the folder to change: the second review)
            again = self._trial_failed_at is not None and now - self._trial_failed_at >= TRIAL_AGAIN_S
            if not force and seen == self._seen and not again:
                return
            self._trial_failed_at = None
            mine, waiting = self._load_yours()
            self._seen = seen   # (only after a look that finished: one that failed is tried again)
            with self._lock:
                before = {s.name for s in self._mine}
                self._mine, self.waiting = mine, waiting
        for skill in mine:
            if skill.name not in before:
                log.info("your skill %s is loaded (%s)", skill.name, skill.said)
        for name in before - {s.name for s in mine}:
            log.info("your skill %s is no longer loaded: %s", name, waiting.get(name, "its file is gone"))

    def _load_yours(self) -> tuple[list[Skill], dict[str, str]]:
        """(loaded, waiting with why) for your folder as it is now. A file is read only if it is approved, and its code
        runs -- in a process of its own -- only if its bytes are the ones you approved; its patterns are tried in a
        process of their own before any is matched in this one. One file's trouble is that file's alone."""
        approved = read_approved(self.approved)
        mine: list[Skill] = []
        waiting: dict[str, str] = {}
        folder = self.yours
        files = sorted(folder.glob("*.py")) if folder is not None and folder.is_dir() else []
        # In the order you approved them: of two that would take one sentence the later isn't loaded, and the one you
        # have been using goes on. (By their names, a new one had put an older one out without a word: 2026-12-22)
        for path in sorted(files, key=lambda p: str(approved.get(p.stem, {}).get("at", ""))):
            name = path.stem
            if path.name.startswith(("_", ".")):
                continue
            try:
                why = self._load_one(name, path, approved.get(name), mine)
            except Exception as e:  # noqa: BLE001 -- whatever this file does, the others still load
                why = f"it failed to load: {type(e).__name__}: {e}"[:300]
            if isinstance(why, Skill):
                mine.append(why)
            else:
                waiting[name] = why
                log.warning("your skill %s isn't loaded: %s", name, why)
        kept = {s.name: s.run.worker for s in mine if isinstance(s.run, _RemoteRun)}
        for name, worker in self._workers.items():
            if kept.get(name) is not worker:
                worker.drop()   # (revoked, changed, deleted, or refused this time: its process goes)
        self._workers = kept
        return mine, waiting

    def _load_one(self, name: str, path: Path, entry: dict | None, mine: list[Skill]) -> "Skill | str":
        if not NAME.fullmatch(name):
            return "its file name isn't a skill name (lower-case letters, digits and _)"
        if entry is None:
            return NOT_APPROVED   # (and never read: an unapproved file is nobody's business yet)
        try:
            source = read_file(path)
        except (OSError, ValueError) as e:
            return f"it can't be read: {e}"
        if entry["sha256"] != file_hash(source):
            return "changed since you approved it"
        text, why = readable(source)
        if text is None:
            return why
        worker, confined = self._workers.get(name), not was_read(entry, text)
        if worker is None or worker.digest != entry["sha256"] or worker.confined != confined or worker.meta is None:
            # (in a process of its own: its code -- this text, decoded once from the bytes checked against your
            # approval -- never runs in Puck's)
            worker = _Worker(name, text, path, entry["sha256"], confined)
            try:
                worker.start()
            except _WontLoad as e:
                return str(e)[:300]
        try:
            made = _skill_from(worker.meta, worker, path)
            why = self._checked(made, name, entry, mine) if isinstance(made, Skill) else made
        except BaseException:
            why = None
            raise
        finally:   # (refused, or anything raised on the way: its process goes, or one more was left every look)
            if why != "" and self._workers.get(name) is not worker:
                worker.drop()
        return why or made

    def _checked(self, skill: Skill, name: str, entry: dict, mine: list[Skill]) -> str:
        """Why one of yours, loaded, can't be used; '' when it can."""
        problems = skill.pattern_problems()
        if problems:   # (a pattern that isn't one can't be tried: said as what it is, before anything is matched)
            return "; ".join(problems)[:500]
        bad = [p for p in skill.patterns if runaway(p)]
        if bad:
            return (f"the pattern {bad[0]!r} has a repeat inside a repeat (or a choice inside one), which can take "
                    "Puck minutes on a long sentence: say it without")
        key = (name, entry["sha256"], skill.patterns, skill.examples)   # (what was tried, not only which file)
        with self._lock:
            taught = list(self._routines)
        if key not in self._finished:
            others = [e for s in (*self._own, *taught, *mine) for e in s.examples]
            if not patterns_finish(skill, others):
                self._trial_failed_at = time.monotonic()
                return (f"a pattern of it didn't finish its trial within {PROBE_S:g} s, so it would freeze Puck "
                        f"mid-conversation{TRIED_AGAIN}")
            self._finished.add(key)
        # (and those loaded before it on its examples: nothing below is matched for the first time in this process)
        before = (tuple(p for s in mine for p in s.patterns), skill.examples)
        if mine and before not in self._finished:
            if not _trial(*before, around=False):
                self._trial_failed_at = time.monotonic()
                return f"a pattern of a skill loaded before it takes too long over its examples{TRIED_AGAIN}"
            self._finished.add(before)
        problems = skill.problems()
        if skill.name != name:
            problems.append(f"it is called {skill.name!r} inside, and {name!r} outside: make them the same")
        problems += self._clashes(skill, [*self._own, *taught, *mine])
        return "; ".join(problems)[:500] if problems else ""

    def _load_routines(self, force: bool = False) -> None:
        """The routines file, read again when it has changed (or now, with force): each routine as a skill, or the
        reason it can't be one -- its words taken by one of Puck's commands or by a skill, a step that isn't doable."""
        from .. import routines as routines_mod
        with self._routines_lock:
            seen = routines_mod.signature()
            if not force and seen == self._routines_seen:
                return
            made: list[Skill] = []
            trouble: dict[str, str] = {}
            taught = routines_mod.read()
            with self._lock:
                mine = list(self._mine)
            mine = finishing(mine, [r.trigger for r in taught])
            for routine in taught:
                try:
                    skill = routines_mod.as_skill(routine)
                    why = routines_mod.trigger_trouble(routine.trigger) or "; ".join(
                        skill.problems() + self._clashes(skill, [*self._own, *made, *mine]))
                    bad = [s for s in routine.steps if (c := routines_mod._one(s)) is None or c.kind not in DOABLE]
                    if bad and not why:
                        why = f"\"{bad[0]}\" isn't something a routine can do"
                    if len(routine.steps) > routines_mod.MOST_STEPS and not why:
                        why = (f"it has {len(routine.steps)} steps, and a routine can have at most "
                               f"{routines_mod.MOST_STEPS}")
                except Exception as e:  # noqa: BLE001 -- one routine's trouble is that routine's alone
                    why = f"{type(e).__name__}: {e}"
                if why:
                    trouble[routine.trigger] = why[:300]
                    log.warning("the routine %r can't run: %s", routine.trigger, why[:300])
                    continue
                made.append(skill)
            with self._lock:
                self._routines, self.routine_trouble = made, trouble
            self._routines_seen = seen

    def routines_changed(self) -> dict[str, str]:
        """A routine was taught or forgotten: read them again now. Returns why any can't run."""
        if self.routines:
            self._load_routines(force=True)
        return dict(self.routine_trouble)

    @staticmethod
    def _clashes(skill: Skill, others: list[Skill]) -> list[str]:
        """Two skills that both take one sentence would make which one answers a matter of load order."""
        out = []
        for other in others:
            if other.name == skill.name:
                out.append("one of Puck's own skills has that name" if other.origin == "puck" else
                           f"a skill called {skill.name} is already loaded")
                continue
            who = f"the {other.called}" if other.origin == "routine" else other.name
            for example in skill.examples:
                if other.matches(example) is not None:
                    out.append(f"{who} already answers {example!r}")
            for example in other.examples:
                if skill.matches(example) is not None:
                    out.append(f"it would take {example!r} from {who}")
        return out

    # -- using them --

    def all(self) -> list[Skill]:
        if self._watching is None:   # (watched, the thread keeps them current, and nobody waits for a load here)
            self.refresh()
        with self._lock:
            return [*self._own, *self._routines, *self._mine]

    def get(self, name: str) -> Skill | None:
        return next((s for s in self.all() if s.name == name), None)

    def yours_on(self) -> list[Skill]:
        return [s for s in self.all() if s.origin == "yours"]

    def stopped(self) -> list[tuple[str, str]] | None:
        """(which, why) for each routine and each approved skill of yours that can't run as things are: a command of
        Puck's has taken its words since, say. None before the first look at them."""
        approved = read_approved(self.approved)
        with self._lock:
            if self._seen is None or self._routines_seen is None:
                return None
            return ([(f"routine {words}", why) for words, why in self.routine_trouble.items()] +
                    [(f"skill {name.replace('_', ' ')}", why) for name, why in self.waiting.items()
                     if name in approved and why != NOT_APPROVED and not why.endswith(TRIED_AGAIN)])

    def match(self, text: str) -> Skill | None:
        """The skill that answers this sentence, or None. (Puck's own commands have been tried before this.)"""
        if not isinstance(text, str) or not text.strip() or len(text) > MATCH_AT_MOST * 5:
            return None
        s = plain(text)
        if not s or len(s) > MATCH_AT_MOST:
            return None
        return next((skill for skill in finishing(self.all(), [text]) if skill.matches(text, s) is not None), None)

    def said_here(self, situation: Situation | None) -> list[tuple[str, str]]:
        """(what it does, how to ask) for each listed skill that can run here: for "what can you do?"."""
        return [(s.said, s.examples[0]) for s in self.all()
                if s.listed and (situation is None or not situation.lacks(s.needs))]

    def not_here(self, situation: Situation) -> list[tuple[Skill, str]]:
        """(skill, why not) for each listed skill whose needs fail here: for "what can't you do from here?"."""
        return [(s, why) for s in self.all() if s.listed and (why := situation.lacks(s.needs))]


_registry: Registry | None = None
_registry_lock = threading.Lock()


def start() -> Registry:
    """The server's skills: Puck's own and your approved ones, watched from now on. Called once, at startup."""
    global _registry
    with _registry_lock:
        if _registry is None or _registry.yours is None:
            _registry = Registry(yours=yours_dir(), approved=approved_file(), routines=True)
            _registry.watch()
        return _registry


def registry() -> Registry:
    """The skills in use: the server's once start() has run; Puck's own alone anywhere else (a test, a tool), so that
    nothing but the server ever runs a file of yours."""
    global _registry
    with _registry_lock:
        if _registry is None:
            _registry = Registry()
        return _registry


def was_read(entry: dict, text: str) -> bool:
    """Was this approval given for a file you had read (tools/puck skills approve shows all of it first), not with a
    yes said aloud to what Puck said it does? Only then does the skill run with all you may do yourself (_confine.py).
    Approvals from before this was written down (2026-12-22) don't say: a draft of Puck's is taken to have been turned
    on by voice, and any other file to have been read, as there was no other way."""
    if entry.get("how") is None:
        from ._draft import is_draft   # (it imports this module)
        return not is_draft(text)
    return entry["how"] == "read"


def approve(name: str, source: bytes | None = None, now: datetime | None = None, how: str = "read") -> str:
    """Approve your skill NAME: these bytes of it (what was shown to you), or its file as it is now. Returns the hash
    approved. A file that differs from what was approved is not loaded. `how`: "read", or "voice" for a yes said aloud
    to a file nobody has read (was_read)."""
    if not NAME.fullmatch(name):
        raise ValueError(f"{name!r} isn't a skill name")
    digest = file_hash(source if source is not None else read_file(yours_dir() / f"{name}.py"))
    with approvals_locked():
        approved = read_approved()
        approved[name] = {"sha256": digest, "at": (now or datetime.now()).isoformat(timespec="microseconds"),
                          "how": how}
        write_approved(approved)
    return digest


def revoke(name: str) -> bool:
    with approvals_locked():
        approved = read_approved()
        if approved.pop(name, None) is None:
            return False
        write_approved(approved)
    return True
