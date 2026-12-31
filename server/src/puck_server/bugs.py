"""What goes wrong with Puck, as you tell it: a list of its own, beside your notes and not among them.

    ~/puck/notebook/bugs.md

    # Bug list

    - [ ] the timer read out the wrong name (reported 2026-12-24 20:31; about 20261224-203012-1f2a3b)
        - Should 2026-12-24: set a timer for the gel
        - Fix 2026-12-25: 20261225-0442-1, to understand it as a timer; it waits for your yes on the watch
    - [ ] what you did at 21:05 (reported 2026-12-24 21:05; about 20261224-210455-4d5e6f)
        - Needs 2026-12-25: the answer took 9 s, 6 of them writing. That is no wording I could learn.

Said to Puck: "report a bug: the timer read out the wrong name" puts it on the list; "that was a bug", right after it
happened, puts what just happened there, and Puck asks what it should have done; "what's on the bug list?" reads it, with
what became of each; "take the first bug off the list" and "the timer bug is fixed" end one.

A report never holds a copy of what was said when it happened, only which exchange that was (its id in the rich log): so
deleting that exchange (forget.py) deletes it here too. What you say to report one is yours, like a note or a wish: it
stays, and the receipt says so.

**What becomes of one** (fixes/_reported.py): the night looks at each before anything else. A sentence that Puck took for
the wrong thing is drafted into a fix, which waits for your yes on the watch like any other. For the rest it writes down
what it found, for whoever works on Puck's code: tools/puck bugs prints each with its evidence.

The file is yours: change a line, tick one off, delete it.
"""

from __future__ import annotations

import asyncio
import difflib
import fcntl
import hashlib
import itertools
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import commands, notebook

log = logging.getLogger(__name__)

HEADER = "# Bug list"
ABOUT = ("What went wrong with Puck, as you told it. At night Puck looks at each: what it can put right itself becomes a fix "
         "that waits for your yes on the watch, and for the rest it writes down what it found. The lines under a bug say "
         "what came of it.")
LONGEST = 300
MOST = 100
WAITS_S = 30.0           # for the answer to "What went wrong?" and "What should I have done?"
JUST_NOW = timedelta(minutes=15)   # "that was a bug" is about the exchange before it, if that is no older
MOST_ALOUD = 5
TOLD_FOR = timedelta(days=4)       # what the night found is news for this long
BY_NOW = "I understand that by now"
BY_THEM, BY_A_FIX = "you said so", "with the fix "   # ("Fixed" for a reason they know of already)

_ITEM = re.compile(r"^\s*[-*] \[(?P<done>[ xX])\] (?P<text>\S.*?)"
                   r"(?:\s+\(reported (?P<said>\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)(?:; about (?P<about>[\w-]{1,40}))?\))?\s*$")
_NOTE = re.compile(r"^\s{2,}[-*] (?P<what>Should|Looked|Fix|Needs|Fixed|Declined) (?P<day>\d{4}-\d\d-\d\d): (?P<rest>.*?)\s*$")
_WHAT_YOU_DID = "what you did at "
_WHAT_YOU_SAID = "what you said by yourself at "   # (an alert, a question of Puck's own: in no exchange)


@dataclass
class Note:
    what: str     # Should (what they say it should have done), and by the night or a decision: Looked, Fix, Needs, Fixed, Declined
    day: str
    rest: str


@dataclass
class Bug:
    text: str
    said: str = ""       # when it was reported: "2026-12-24 20:31"
    about: str = ""      # the exchange it is about: its id in the rich log
    done: bool = False
    notes: list[Note] = field(default_factory=list)

    @property
    def key(self) -> str:
        """Its name for a command or the dashboard: without a word of it, as commands are logged."""
        return f"{self.said}/{hashlib.sha256(f'{self.text}|{self.about}'.encode()).hexdigest()[:8]}"

    @property
    def pointed(self) -> bool:
        """Is it only "that was a bug", with nothing said of what it was?"""
        return self.text.startswith((_WHAT_YOU_DID, _WHAT_YOU_SAID))

    @property
    def when(self) -> datetime | None:
        """When it happened (or was reported, where it isn't about one exchange)."""
        for stamp, form in ((self.about[:15], "%Y%m%d-%H%M%S"), (self.said, "%Y-%m-%d %H:%M"), (self.said, "%Y-%m-%d")):
            try:
                return datetime.strptime(stamp, form)
            except ValueError:
                continue
        return None

    def last(self, *what: str) -> Note | None:
        return next((n for n in reversed(self.notes) if not what or n.what in what), None)

    @property
    def should(self) -> str:
        return n.rest if (n := self.last("Should")) else ""

    @property
    def fix(self) -> str:
        """The fix drafted for it last, by its id, unless it was declined since."""
        n = self.last("Fix", "Declined")
        return n.rest.split(",")[0].strip() if n is not None and n.what == "Fix" else ""

    def to_look_at(self) -> bool:
        """Is it for the night? Not once it has a fix or was found to need more than Puck can do -- until something is
        added to it since."""
        n = self.last("Fix", "Needs", "Declined", "Should")
        return not self.done and (n is None or n.what == "Should")


def path() -> Path:
    return notebook.NOTEBOOK_DIR / "bugs.md"


# ---- the file ----

@contextmanager
def _locked():
    """One writer at a time, across processes: the night writes here while the server may."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.parent / ".bugs.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _lines() -> list[str]:
    try:
        return path().read_text(encoding="utf-8-sig", errors=notebook.AS_SAVED).splitlines()
    except FileNotFoundError:
        return []


def _parsed(lines: list[str]) -> list[tuple[int, int, Bug]]:
    """(first line, line after its notes, the bug) for each one in the file."""
    out: list[tuple[int, int, Bug]] = []
    for i, line in enumerate(lines):
        line = line.rstrip()
        if len(line) > 2000:
            continue   # (no bug: and a pattern takes long over a line of spaces)
        if (m := _ITEM.match(line)) is not None:
            out.append((i, i + 1, Bug(m["text"].strip(), m["said"] or "", m["about"] or "", m["done"] in "xX")))
        elif (n := _NOTE.match(line)) is not None and out and out[-1][1] == i:
            first, _, bug = out[-1]
            bug.notes.append(Note(n["what"], n["day"], n["rest"]))
            out[-1] = (first, i + 1, bug)
    return out


def read() -> list[Bug]:
    return [b for _, _, b in _parsed(_lines())]


def waiting() -> list[Bug]:
    """Those not fixed yet, in the order they are read out and counted in."""
    return [b for b in read() if not b.done]


def _one_line(text: str, most: int) -> str:
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + "\u2026"


def _key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def add(text: str, about: str = "", now: datetime | None = None) -> tuple[Bug, bool]:
    """Put one on the list, and whether it is new: an open one in the same words isn't written twice."""
    now = now or datetime.now()
    text = _one_line(text, LONGEST).strip(" .!?,;:-") or f"{_WHAT_YOU_DID}{now:%H:%M}"
    text = re.sub(r"\((reported \d)", r"(\1", text.replace("(reported ", "( reported "))   # (never taken for its own date)
    with _locked():
        lines = _lines() or [HEADER, "", ABOUT, ""]
        for _, _, bug in _parsed(lines):
            if not bug.done and _key(bug.text) == _key(text) and (not bug.pointed or bug.about == about and (
                    about or bug.said[:10] == f"{now:%Y-%m-%d}")):
                return bug, False
        bug = Bug(text, f"{now:%Y-%m-%d %H:%M}", about)
        lines.append(f"- [ ] {text} (reported {bug.said}{f'; about {about}' if about else ''})")
        notebook.write_list(path(), lines)
    return bug, True


def flagged(turn: str, at: datetime, why: str = "") -> None:
    """An exchange marked on the dashboard: a report like any other."""
    if turn and all(b.about != turn for b in read()):
        add(why or f"{_WHAT_YOU_DID}{at:%H:%M}", turn)


def unflagged(turn: str) -> None:
    """The mark taken off again: and the report, unless something came of it already."""
    for bug in [b for b in waiting() if b.about == turn and not b.notes]:
        remove(bug)


def by_key(key: str) -> Bug | None:
    return next((b for b in read() if b.key == key), None)


def _change(bug: Bug, change) -> bool:
    """change(lines, first, end) on that very bug, as it stands in the file now; False when it is gone from there."""
    with _locked():
        lines = _lines()
        for first, end, b in _parsed(lines):
            if b.key == bug.key:
                change(lines, first, end)
                notebook.write_list(path(), lines)
                return True
    return False


def note(bug: Bug, what: str, rest: str, today: date | None = None) -> bool:
    """Write under it what came of it. "Fixed" ticks it off as well."""
    def write(lines: list[str], first: int, end: int) -> None:
        if what == "Fixed":
            lines[first] = lines[first].replace("[ ]", "[x]", 1)
        lines[end:end] = [f"    - {what} {today or date.today():%Y-%m-%d}: {_one_line(rest, 400)}"]
    return _change(bug, write)


def remove(bug: Bug) -> bool:
    def cut(lines: list[str], first: int, end: int) -> None:
        del lines[first:end]
    return _change(bug, cut)


def forgotten(turns: set[str]) -> int:
    """Exchanges deleted for good (forget.py): a report that only pointed at one of them has nothing left to point at, and
    goes; one in your own words stays, without the id. How many it was."""
    if not turns or not path().exists():
        return 0
    n = 0
    with _locked():
        lines = _lines()
        for first, end, bug in reversed(_parsed(lines)):
            if bug.about not in turns:
                continue
            n += 1
            if bug.pointed and not bug.should:
                del lines[first:end]
            else:
                lines[first] = lines[first].replace(f"; about {bug.about}", "")
        if n:
            notebook.write_list(path(), lines)
    return n


_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "one": 1, "two": 2, "three": 3,
             "four": 4, "five": 5, "six": 6, "last": -1, "latest": -1, "newest": -1}
_NTH = re.compile(rf"(?:the |bug |number |no\.? )*(?P<n>\d+|{'|'.join(_ORDINALS)})(?: one| 1| bug)?")
_LITTLE = {"the", "a", "an", "my", "your", "to", "of", "for", "on", "in", "and", "that", "this", "with", "bug", "bugs", "about", "it",
           "is", "was", "you", "i", "when", "one", "thing", "where"}


def find(which: str, among: list[Bug]) -> Bug | None:
    """The one meant by "the first one", "number 2" (as they are read out) or "the timer", or None."""
    which = " ".join(which.lower().split()).strip(" .!?,")
    if (m := _NTH.fullmatch(which)) is not None:
        n = int(m["n"]) if m["n"].isdigit() else _ORDINALS[m["n"]]
        return among[-1] if n == -1 and among else among[n - 1] if 1 <= n <= len(among) else None
    if not (want := {w.rstrip("s") for w in _key(which).split()} - _LITTLE):
        return None
    best, most = None, 0.0
    for bug in among:
        have = {w.rstrip("s") for w in _key(f"{bug.text} {bug.should}").split()}
        if (share := len(want & have) / len(want)) > most:
            best, most = bug, share
    return best if most >= 0.6 else None


# ---- what is said ----

_LEAD = r"\W*(?:(?:hey|hi|ok(?:ay)?|so|well|puck|and|oh|um+|uh+|actually|also)[\s,]+)*"
_ASKS = (r"(?:(?:(?:can|could|would|will) you|please|i(?:'?d| would) like (?:you )?to|i (?:want|need|have)(?: you)? to|let(?:'?s| me)|"
         r"go ahead and|just)\s+)*")
_WRITES = (r"(?:report|file|log|save|make|take(?: down)?|write(?: down| up)?|add|note(?: down)?|record|submit|create|open|"
           r"put (?:down|in)|leave|send(?: in)?|register|track|raise|start)(?: me)?")
_A = r"(?:(?:a|an|another|one more|the|this|my|new|quick|following|next)\s+)*"
_BUG = r"(?:bug(?:[\s-]?report)?s?|glitch(?: report)?)"
_IN_PUCK = (r"(?:\s+(?:in|with|about|for|on)\s+(?:yourself|you|puck|the (?:app|watch app|watch|software|system|code|server)|"
            r"your(?:self| (?:code|software|app|system|programming))))?")
# What stands between "a bug" and what it was. A colon, or a word that leads in; the recognizer drops colons, so also nothing,
# where what follows begins as a report does.
_THEN = (r"(?:\s*[:,;.\u2013\u2014-]+\s*(?:(?:it(?:'?s| is)|that|which is)\s+(?=that|when|you|i\b|the|it|there))?|"
         r"\s+(?:saying|says?|which says|that says|stating|telling \w+|describing|to say|called)\s+(?:that\s+)?|"
         r"\s+(?:that|where|because|about(?: how)?|regarding|concerning|for(?: when)?|with)\s+|"
         r"\s+(?=(?:when|whenever|if|you|you're|your|i|i'm|the|it|it's|there|there's|my|puck|no|nothing|on|after|every|sometimes)\b))")
_WHAT = r"(?P<what>\S.*?)[\s.!]*"
_REPORT = re.compile(rf"{_LEAD}{_ASKS}{_WRITES}\s+{_A}{_BUG}{_IN_PUCK}{_THEN}{_WHAT}", re.I | re.S)
_HEADED = re.compile(rf"{_LEAD}{_A}(?:bug[\s-]?report|(?:new |another )bug){_IN_PUCK}{_THEN}{_WHAT}|{_LEAD}bug\s*[:\u2013\u2014-]+\s*(?P<what2>\S.*?)[\s.!]*",
                     re.I | re.S)
# "There's a bug in ..." may be about a plant, or a tube: only of Puck itself, or behind a colon
_THERE_IS = (r"(?:there(?:'?s| is| was)|(?:i|we)(?:'?ve| have)?(?: just)? (?:found|noticed|hit|spotted|seen|saw|got|have)|"
             r"you(?:'?ve| have)(?: got)?|here(?:'?s| is))")
_THERE = re.compile(rf"{_LEAD}{_THERE_IS}\s+{_A}{_BUG}(?:(?:\s+(?:in|with)\s+(?:yourself|you|puck|the (?:app|watch app|software|code|server))\b|"
                    rf"\s*:|\s+to report\s*[:,.])\s*(?:[:,;.\u2013\u2014-]+\s*|(?:where|when|that|because)\s+)?{_WHAT})", re.I | re.S)
_OF_YOURS = re.compile(rf"{_LEAD}{_THERE_IS}\s+{_A}{_BUG}\s+(?:in|with)\s+(?P<your>your\s+(?!self\b)\S.*?)[\s.!]*", re.I | re.S)
_ONTO = re.compile(rf"{_LEAD}{_ASKS}(?:add|put|write|note)\s+{_WHAT}\s+(?:to|on(?:to)?|in(?:to)?|down on)\s+(?:the|your|my)\s+"
                   r"(?:list of bugs|bug[\s-]?(?:list|reports?|tracker)|bugs(?: list)?)[\s.!?]*", re.I | re.S)
_THAT = r"(?:that|this|it|that one|what (?:just )?happened|what you (?:just )?(?:did|said|answered)|the last (?:one|thing|answer|reply))"
_POINTS = re.compile(
    rf"{_LEAD}(?:(?:i think|i guess|pretty sure|sorry|no|nope|hm+|wow)[\s,]+)*(?:"
    rf"(?:that|this|it)(?:'?s| is| was| must be| must have been| looks like| seems like| has to be)\s+"
    rf"(?:(?:definitely|clearly|just|probably|obviously|for sure|also)\s+)*{_A}{_BUG}{_IN_PUCK}|"
    rf"{_ASKS}{_WRITES}\s+{_THAT}\s+(?:as|for|like|under|down as)\s+{_A}{_BUG}|"
    rf"{_ASKS}(?:flag|report)\s+(?:that|this|the last (?:one|answer|reply)|that one)(?:\s+(?:as|for)\s+{_A}{_BUG})?|"
    rf"{_ASKS}(?:add|put|write|note)\s+{_THAT}\s+(?:to|on(?:to)?|in(?:to)?|down on)\s+(?:the|your|my)\s+(?:list of bugs|bug[\s-]?(?:list|reports?)|bugs(?: list)?)|"
    rf"that(?:'?s| is) one for (?:the|your) bug[\s-]?list)"
    rf"(?:[\s.!?]*|\s*[,.;:\u2013\u2014-]+\s*(?:please|thanks|thank you|puck)[\s.!?]*|\s*(?:[,.;:\u2013\u2014-]+|\bbecause\b|\band\b)\s*(?P<rest>\S.*?)[\s.!]*)", re.I | re.S)
_ASK = re.compile(rf"{_LEAD}(?:{_ASKS}{_WRITES}\s+{_A}{_BUG}{_IN_PUCK}|{_THERE_IS}\s+{_A}{_BUG}(?:\s+to report|\s+for you|\s+to (?:tell|log)\b.*)?|"
                  rf"(?:new |another )?bug[\s-]?report|i(?:'?m| am)\s+(?:reporting|filing|logging)\s+{_A}{_BUG}{_IN_PUCK})[\s.!?]*", re.I | re.S)
# "Can you fix the bug where you read the wrong step?": one to report. "Fix that bug.": it is looked at at night, as the list says
_FIX_IT = re.compile(rf"{_LEAD}{_ASKS}(?:fix|solve|sort out|look (?:at|into)|work on|take care of|deal with)\s+(?:the|that|this|my|your|those|these|all the)\s+"
                     rf"(?:[\w'-]+\s+){{0,3}}?bugs?(?:\s+(?:where|that|in which|with|when)\s+{_WHAT}|[\s.!?]*)", re.I | re.S)
_LIST = re.compile(
    r"(?:what(?:'?s| is| else is)? (?:on|in) (?:the|your|my) (?:bug ?(?:list|reports?)|list of bugs|bugs list)|"
    r"(?:read|say|show|list|give|go through|go over)(?: me)?(?: out)? (?:all )?(?:the|your|my|any)? ?(?:open |known |reported )?(?:bug ?(?:list|reports)|list of bugs|bugs)(?: out)?(?: (?:i|we)(?:'?ve| have)? reported| on (?:the|your|my) list)?|"
    r"(?:what|which|how many|are there any|any|do you have any|have you got any|do we have any) (?:open |known |new )?bugs(?: (?:are|do)?(?: there| you have| i have| we have| open| left| still open| on (?:the|your|my) (?:bug )?list| waiting| known))?(?: (?:right )?now)?|"
    r"(?:what|which|how many) (?:open |known )?bugs (?:have i|did i|have we|did we) report(?:ed)?|"
    r"(?:the |your |my )?(?:bug list|list of bugs)|"
    r"(?:what|anything)(?: has)? (?:happened|came|come|became|become) (?:to|of|with) (?:the|my|that|those) (?:last )?bugs?(?: reports?)?(?: (?:i|we)(?:'?ve| have)? reported)?|"
    r"(?:any|is there any) (?:news|progress|update) (?:on|about|with) (?:the|my|that|those) bugs?(?: reports?)?(?: (?:i|we)(?:'?ve| have)? reported)?|"
    r"(?:did you|have you|were you able to|could you|are you done|did we) (?:fix(?:ed|ing)?|look(?:ed)?(?: at| into)|get to|work(?:ed)? on|solved?) (?:the|my|that|those|any|all the) (?:last )?bugs?(?: reports?)?(?: (?:i|we)(?:'?ve| have)? (?:reported|told you about))?(?: yet| already| last night| overnight)?|"
    r"what did you (?:do about|find out about|find about|find on) (?:the|my|that|those) bugs?(?: reports?)?)")
_GONE = re.compile(
    r"(?:take|remove|delete|cross|strike|scratch|drop|clear) (?P<a>.+?) (?:off|from|out of) (?:the|your|my) (?:bug ?list|list of bugs|bugs|bug reports)|"
    r"(?:forget|remove|delete|drop|never mind|scrap|cancel|scratch|undo|withdraw|ignore)(?: about)?(?: the| my| that| this)? ?(?P<b>[a-z0-9' -]{0,60}?) ?bug(?: report)?(?: (?:about|with|for|where|regarding|that) (?P<d>[a-z0-9' -]{1,80}))?|"
    r"(?:take|cross|strike|scratch|remove|delete) (?:the |my |that )?(?P<c>[a-z0-9' -]{0,60}?) ?bug(?: report)? (?:off|from) (?:the|your) list")
_IS_FIXED = re.compile(
    r"(?:the |that |this |your )?(?P<a>[a-z0-9' -]{0,60}?) ?bug(?: (?P<c>about [a-z0-9' -]{1,60}?))?(?:'?s| is| has been| seems| looks)(?: all| now)? (?:fixed|gone|solved|sorted|done|okay|ok|resolved)(?: out)?(?: now| already| again)?|"
    r"(?:mark|tick|check|cross)(?: off)? (?:the |that |this )?(?P<b>[a-z0-9' -]{0,60}?) ?bug(?: off)?(?: (?:as )?(?:fixed|done|solved|resolved|off))?|"
    r"close (?:the |that |this )?(?P<d>[a-z0-9' -]{0,60}?) ?bug(?: report)?")
_THAT_ONE = {"", "that", "this", "it", "the", "one"}
_CAN_YOU = re.compile(rf"{_LEAD}(?:can|could|would|will) you\b", re.I)
# Not said of Puck: "bugs" at a bench may be bacteria, or on the leaves. (All of these patterns want the whole sentence.)
_NOT_PUCKS = re.compile(r"\b(?:lea(?:f|ves)|plants?|petri|plates? of|insects?|aphids?|thrips|bacteri\w*|coli|cultures?|colon(?:y|ies)|incubator|"
                        r"in the (?:tube|flask|soil|pot|tray|greenhouse|sample)s?)\b", re.I)


def _its_words(what: str) -> str:
    what = commands.without_please(what.strip(" ,.;:!?\u2013\u2014-\"\u201c\u201d"))
    return what if re.search(r"[A-Za-z]{2}", what) and len(what.split()) >= 2 else ""


def parse(text: str) -> commands.Command | None:
    """Reporting a bug of Puck's, reading the list, or ending one:
    Command("bug_add", text=what), or called "that" for what just happened (text: what was wrong with it, if they say so; with
    label "should", what it should have done);
    Command("bug_ask") where nothing is said of what it is; Command("bug_list"); Command("bug_gone", text=which), and called
    "fixed" where it is fixed."""
    said = commands.strip_wake(text) or ""
    if not re.search(r"\b(?:bugs?|bug-?reports?|glitch|flag|report)\b", said, re.I) or len(said) > 600:
        return None
    if (m := _POINTS.fullmatch(said)) is not None and (not said.endswith("?") or _CAN_YOU.match(said)):   # ("That's a bug?")
        rest = (m["rest"] or "").strip(" .!?,;:")
        if rest and commands.changes_mind(rest):
            return None
        # ("That was a bug. Turn off the light.": that is what it should have done, and is to be done now)
        order = commands.parse_one(rest) if rest and not _HAD_TO.match(rest) else None
        order = order if order is not None and order.kind in commands._CAN_FOLLOW else None
        should = order is not None or bool(_HAD_TO.match(rest) or _WANTED.match(rest))
        return commands.Command("bug_add", called="that", label="should" if should else "", text=_one_line(_should(rest), LONGEST), then=order)
    from . import skills
    flat = skills.plain(said)
    if flat and len(flat) <= 200:
        if _LIST.fullmatch(flat) or _LIST.fullmatch(commands._strip_lead(commands._clean(said)).strip(" .,!?")):
            return commands.Command("bug_list")
        if (m := _IS_FIXED.fullmatch(flat)) is not None:
            which = (m["a"] or m["b"] or m["d"] or m["c"] or "").strip()
            return commands.Command("bug_gone", text="" if which in _THAT_ONE else which, called="fixed")
        if (m := _GONE.fullmatch(flat)) is not None:
            which = (m["a"] or m["d"] or m["b"] or m["c"] or "").strip()
            which = re.sub(r"^(?:the|my|that) |\b ?bug(?: report)?$", "", which).strip()
            return commands.Command("bug_gone", text="" if which in _THAT_ONE else which)
    if _ASK.fullmatch(said):
        return commands.Command("bug_ask")
    if (m := _FIX_IT.fullmatch(said)) is not None:
        what = _its_words(m["what"] or "")
        return commands.Command("bug_add", text=_one_line(what, LONGEST)) if what else commands.Command("bug_list")
    if (m := _OF_YOURS.fullmatch(said)) is not None:
        return commands.Command("bug_add", text=_one_line(f"a bug in {m['your']}", LONGEST))
    for pattern in (_ONTO, _REPORT, _HEADED, _THERE):
        if (m := pattern.fullmatch(said)) is not None:
            groups = m.groupdict()
            what = _its_words(groups.get("what") or groups.get("what2") or "")
            if not what:
                return commands.Command("bug_ask") if pattern is not _ONTO else None
            if pattern is not _REPORT and _NOT_PUCKS.search(what):
                return None
            return commands.Command("bug_add", text=_one_line(what, LONGEST))
    return None


_HAD_TO = re.compile(r"(?:you|it|puck) (?:should(?:'?ve| have)?|were supposed to|was supposed to|ought to(?: have)?|had to|could have)(?: have)?\s+", re.I)
_WANTED = re.compile(r"i (?:asked|said|wanted|meant|told you|was asking|was trying)\b", re.I)


def _should(rest: str) -> str:
    """"you should have turned the light off" -> "turned the light off"."""
    return _HAD_TO.sub("", rest, count=1) if _HAD_TO.match(rest) else rest


_IS_IT = r"(?:is|are|was|were|do|does|did|can|could|would|will|should|has|have)"
# ("When I say next, it goes back two steps." is an answer. So is what only sounds like a question at its end.)
_QUESTION = re.compile(rf"\W*(?:(?:what|when|where|who|which|why|how)(?:'?s|'re|'d|\s+(?:\w+\s+)?{_IS_IT})\b|"
                       rf"{_IS_IT}(?:n't)?\s+(?:you|it|the|i|we|that|this|there|my|your|they)\b)", re.I)
_NOTHING = re.compile(r"\W*(?:(?:no|nope|nah|nothing|none|never ?mind|skip(?: it| that)?|forget it|that'?s (?:all|it)|i (?:don'?t|do not) know|not sure|no idea|"
                      r"doesn'?t matter|don'?t worry|ask me (?:again )?(?:later|tomorrow|(?:an|some ?)other time)|(?:an|some ?)other time|(?:just )?(?:leave|fix|look at) (?:it|that)|okay|ok|all good|later|not now|good|thanks|thank you)\b[\s,.!]*)+", re.I)


def is_answer(text: str) -> str | None:
    """What they say to "What should I have done?" or "What went wrong?": the words of it, "" for nothing, None for a
    question of theirs."""
    if _NOTHING.fullmatch(text) or commands.changes_mind(text):
        return ""
    if _QUESTION.match(text):
        return None
    return _one_line(_should(commands.without_please(text).strip(" .!?,;:")), LONGEST)


# ---- what became of them ----


def refresh() -> None:
    """Those whose fix is in Puck's code are ticked off, and those whose fix you declined, or that failed, say so. A fix that
    Puck's code has changed under is checked anew, as another one: that is the bug's then."""
    from . import fixes
    for bug in waiting():
        if not bug.fix or (fix := fixes.get(bug.fix)) is None:
            continue
        if fix.state == "shipped":
            note(bug, "Fixed", f"{BY_A_FIX}{fix.id}, which you approved")
        elif fix.state in ("declined", "failed", "undone"):
            note(bug, "Declined", f"{fix.id}: " + {"declined": "you said no to it", "failed": "it didn't work",
                                                  "undone": "you had it taken out again"}[fix.state])
        elif fix.state == "stale":
            if (other := fixes.for_heard(fix.heard, fix.meant)) is not None:
                note(bug, "Fix", f"{other.id}, checked anew after my code changed")
            elif fix.like and commands.parse(fix.heard) == commands.parse(fix.like):
                note(bug, "Fixed", BY_NOW)


def aloud(bug: Bug, heard: str = "") -> str:
    """The bug in Puck's mouth. heard: what was said when it happened, looked up now (it isn't written down here)."""
    if not bug.pointed:
        return f"\u201c{_one_line(bug.text, 120)}\u201d"
    when = commands.say_when(f"{bug.when:%Y-%m-%d} {bug.text[-5:]}") if bug.when is not None else ""
    if bug.text.startswith(_WHAT_YOU_SAID):
        return f"what I said by myself {when}".rstrip()
    return f"what I did {when}".rstrip() + (f", when you said \u201c{_one_line(heard, 80)}\u201d" if heard else "")


def state(bug: Bug) -> str:
    n = bug.last("Fix", "Needs", "Declined", "Fixed")
    if bug.done:
        return "It's fixed."
    if n is None or bug.to_look_at():
        return "I'll look at it tonight."
    if n.what == "Fix":
        from . import fixes
        if bug.fix in {f.id for f in fixes.not_ready()}:
            return "I drafted a fix for it, but my code has changed since, so it has to pass my tests again first."
        return "I drafted a fix for it, which is waiting on your watch's screen."
    if n.what == "Needs":
        return f"I can't fix that one myself. {n.rest[:1].upper()}{n.rest[1:].rstrip('.')}."
    return "My fix for it didn't stay, so it's still open."


def say_list(heard=lambda bug: "") -> list[str]:
    bugs = waiting()
    if not bugs:
        return ["There's nothing on my bug list. When something goes wrong, say: that was a bug."]
    out = [f"{len(bugs)} bug{'s' if len(bugs) != 1 else ''} on my list."]
    many = len(bugs) > 1
    out += [f"{f'{i}: ' if many else ''}{aloud(b, heard(b))}. {state(b)}" for i, b in enumerate(bugs[:MOST_ALOUD], 1)]
    if len(bugs) > MOST_ALOUD:
        out.append(f"And {len(bugs) - MOST_ALOUD} more, in bugs.md in your notebook.")
    return [f"{x[0].upper()}{x[1:]}" for x in out]


# ---- what the night found, told once ----

def _told_file() -> Path:
    from . import fixes
    return fixes.folder() / "bugs-told.json"


def _told() -> set[str]:
    try:
        return {str(k) for k in json.loads(_told_file().read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        return set()


def untold(today: date | None = None) -> list[Bug]:
    """Those the night could do nothing about itself, or that are put right, and Puck hasn't said so of yet. (A fix that
    was drafted is told as one: fixes.said_waiting.)"""
    since, told, out = f"{(today or date.today()) - TOLD_FOR:%Y-%m-%d}", _told(), []
    for bug in read():
        n = bug.notes[-1] if bug.notes else None
        if n is not None and n.day >= since and f"{bug.key} {n.what}" not in told and (
                n.what == "Needs" and not bug.done or n.what == "Fixed" and n.rest != BY_THEM and not n.rest.startswith(BY_A_FIX)):
            out.append(bug)
    return out


def mark_told(bugs: list[Bug]) -> None:
    if bugs:
        kept = {b.key for b in read()}
        _write_told({t for t in _told() if t.rsplit(" ", 1)[0] in kept} | {f"{b.key} {b.notes[-1].what}" for b in bugs})


def _write_told(told: set[str]) -> None:
    from . import fixes
    fixes._write(_told_file(), json.dumps(sorted(told)).encode())


def said_untold(bugs: list[Bug], heard=lambda bug: "") -> str:
    """The morning's word on them. (heard: what was said when it happened, looked up now.)"""
    if not bugs:
        return ""
    if len(bugs) == 1:
        bug = bugs[0]
        if bug.done:
            return f"The bug you reported, {aloud(bug, heard(bug))}, is fixed: {bug.notes[-1].rest.rstrip('.')}."
        return f"I looked at the bug you reported, {aloud(bug, heard(bug))}. {state(bug)}"
    fixed = sum(b.done for b in bugs)
    found = [f"{fixed} {'is' if fixed == 1 else 'are'} fixed" if fixed else "",
             f"{len(bugs) - fixed} I can't fix myself" if len(bugs) > fixed else ""]
    return f"I looked at {len(bugs)} bugs you reported: {', and '.join(x for x in found if x)}. Ask me what's on the bug list to hear more."


# To "What should I have done?", these are no command to carry out but what it should have been.
_IN_WORDS = frozenset({"lookup", "lookup_own", "think", "repeat", "note", "remember"})


class AboutBugs:
    """The session's part of it (session.Session)."""

    _bug_ask: tuple | None = None        # (the bug it is about, when), "What should I have done?"; (None, when), "What went wrong?"
    _bug_added: tuple | None = None      # the one reported last in this conversation, and in which turn: "forget that bug"

    def _to_a_bug(self, text: str) -> commands.Command | None:
        """What they say to Puck's question about a bug, if it is an answer to that. An order is none: it is done, like any
        other, and written down as what Puck should have done (_note_should)."""
        if self._bug_ask is None or time.monotonic() - self._bug_ask[1] > WAITS_S or text in (commands.CALLED, commands.OKAYED):
            return None
        bug, answer = self._bug_ask[0], is_answer(text)
        if answer is None:
            return None
        if not answer:   # ("Never mind.", which is an order too, to stop)
            return commands.Command("bug_none", called="kept" if bug is not None else "")
        cmd = commands.parse(text)
        if cmd is not None and cmd.kind not in _IN_WORDS or self._skill_for(text) is not None:
            return None
        return commands.Command("bug_add", text=answer) if bug is None else commands.Command("bug_should", text=answer, label=bug.key)

    async def _note_should(self, ask: tuple | None, cmd: commands.Command | None, text: str) -> None:
        """They answered "What should I have done?" (ask: that question, as it stood) with the order itself, which has been
        carried out: it goes under the bug as well. And with a question only when it is the one that went wrong, said again."""
        if ask is None or ask[0] is None or time.monotonic() - ask[1] > WAITS_S + 60 or \
                cmd is not None and (cmd.kind.startswith("bug_") or cmd.kind in ("stop", "hold_on", "meant_offer", "forget_last", "forget", "repeat")):
            return
        try:
            if cmd is None:
                heard = await asyncio.to_thread(self._heard_then, ask[0])
                if difflib.SequenceMatcher(None, _key(heard), _key(text)).ratio() < 0.6:
                    return
            if await asyncio.to_thread(note, ask[0], "Should", text):
                log.info("noted under the bug what it should have been")
        except OSError:
            log.exception("couldn't write the bug list")

    async def _bug(self, cmd: commands.Command) -> AsyncIterator[str]:
        try:
            async for line in self._bug_ask_what() if cmd.kind == "bug_ask" else getattr(self, f"_{cmd.kind}")(cmd):
                yield line
        except OSError:
            log.exception("couldn't read or write the bug list")
            yield "I couldn't get at my bug list."

    async def _bug_ask_what(self) -> AsyncIterator[str]:
        self._bug_ask = (None, time.monotonic())
        yield "What went wrong?"

    async def _bug_none(self, cmd: commands.Command) -> AsyncIterator[str]:
        yield "Okay. I'll look at it tonight." if cmd.called == "kept" else "Okay, no bug report."

    async def _bug_add(self, cmd: commands.Command) -> AsyncIterator[str]:
        that, by_itself = cmd.called == "that", self.conversation.just_told()
        before = await asyncio.to_thread(self._exchange_before) if not (that and by_itself) else None
        if len(await asyncio.to_thread(waiting)) >= MOST:
            yield f"My bug list is full: {MOST} bugs. Take some off first."
            return
        # (what just happened is named by when it was, and by its id: never by a copy of what was said)
        what, should = (cmd.text, "") if cmd.label.lower() != "should" else ("", cmd.text)   # (_fix_case may have written it large)
        if that and not what and by_itself:
            what = f"{_WHAT_YOU_SAID}{datetime.now() - timedelta(seconds=time.monotonic() - self.conversation.spoke_at):%H:%M}"
        elif that and not what and before is not None:
            what = f"{_WHAT_YOU_DID}{before.at:%H:%M}"
        elif not what:
            self._bug_ask = (None, time.monotonic())
            yield "I can't tell what that was about. What went wrong?"
            return
        bug, new = await asyncio.to_thread(add, what, before.turn if before is not None else "")
        self._bug_added = (bug, self._turn_no)
        if should:
            await asyncio.to_thread(note, bug, "Should", should)
            yield "On my bug list, with what I should have done. I'll look at it tonight."
        elif bug.pointed and not by_itself:
            self._bug_ask = (bug, time.monotonic())
            yield f"{'On my bug list' if new else 'That one is on my bug list already'}. What should I have done?"
        elif bug.pointed:
            yield "On my bug list. I'll look at it tonight."
        else:
            yield f"On my bug list: {bug.text}. I'll look at it tonight." if new else f"That's on my bug list already: {bug.text}."

    async def _bug_should(self, cmd: commands.Command) -> AsyncIterator[str]:
        bug = await asyncio.to_thread(by_key, cmd.label)
        if bug is None or not await asyncio.to_thread(note, bug, "Should", cmd.text):
            yield "That one isn't on my bug list any more."
            return
        yield "Got it. I'll look at it tonight."

    async def _bug_list(self, cmd: commands.Command) -> AsyncIterator[str]:
        await asyncio.to_thread(refresh)
        for line in await asyncio.to_thread(say_list, self._heard_then):
            yield line

    async def _bug_gone(self, cmd: commands.Command) -> AsyncIterator[str]:
        bugs = await asyncio.to_thread(waiting)
        just = self._bug_added[0].key if self._bug_added is not None and self._next_turn(self._bug_added[1]) else ""
        bug = find(cmd.text, bugs) if cmd.text else next((b for b in bugs if b.key == just), bugs[0] if len(bugs) == 1 else None)
        if bug is None:
            yield ("There's nothing on my bug list." if not bugs else
                   "I couldn't tell which bug you meant. Ask me what's on the bug list, and say its number." if cmd.text else
                   "Which bug? Say: take the first bug off the list.")
            return
        name = aloud(bug, await asyncio.to_thread(self._heard_then, bug))
        if cmd.called == "fixed":
            await asyncio.to_thread(note, bug, "Fixed", BY_THEM)
            yield f"Good. Ticked off: {name}."
        else:
            await asyncio.to_thread(remove, bug)
            yield f"Taken off my bug list: {name}."

    def _exchange_before(self):
        """The exchange "that was a bug" is about (forget.Exchange): the last one here that says something, if it was just
        now. Not the report itself, nor the "Stop." that ended what went wrong."""
        from . import forget, privlog
        try:
            for e in itertools.islice(forget.newest_first(self.device_id, asking=privlog.TURN.get() or ""), 8):
                if datetime.now() - e.at > JUST_NOW:
                    return None
                if e.turn and forget.says_something(e) and not any((c := parse(t)) is not None and c.kind != "bug_gone" for t in e.asked()):
                    return e
        except (forget.Unsure, OSError):
            pass
        return None

    @staticmethod
    def _heard_then(bug: Bug) -> str:
        """What was said when it happened, from the logs: "" once that is deleted, or where none says."""
        e = exchange(bug)
        return e.heard if e is not None else ""


def exchange(bug: Bug):
    """The exchange a bug is about (forget.Exchange), as long as it is kept anywhere."""
    from . import forget
    if not re.match(r"\d{8}-", bug.about):
        return None
    try:
        day = datetime.strptime(bug.about[:8], "%Y%m%d").date()
        return next((e for e in forget.exchanges(day) if e.turn == bug.about), None)
    except (OSError, ValueError):
        return None


# ---- for whoever works on Puck's code: tools/puck bugs ----

def counted() -> dict[str, int]:
    """How the list stands, in numbers."""
    open_ = waiting()
    return {"open": len(open_), "tonight": sum(b.to_look_at() for b in open_), "fix": sum(bool(b.fix) for b in open_),
            "needs": sum((n := b.last("Fix", "Needs", "Declined", "Should")) is not None and n.what == "Needs" for b in open_)}


def evidence(bug: Bug) -> list[str]:
    """All there is to one bug: what was said then, what Puck made of it and did, how long that took, and what came before."""
    from .fixes import _reported
    s = _reported.story(bug)
    if s.turn is None:
        return ["(no exchange is kept that it is about)"]
    out = []
    for t in (*s.before, s.turn):
        out += [f"{t.at:%H:%M:%S}{f' on {t.device}' if t.device else ''}{'   <- this one' if t is s.turn else ''}",
                f"  heard: {t.heard}", f"  took it for: {t.command or 'nothing: the model answered'}"]
        out += [f"  searched: {q}" for q in t.searches] + [f"  said: {_one_line(' '.join(t.said), 600)}"]
        out += [f"  began to answer after {t.latency:.1f} s"] if t.latency is not None else []
        out += [f"  {_reported.measured(t)}"] if _reported.measured(t) else []
        out += [f"  log: {_one_line(x, 300)}" for x in (*t.errors, *t.warnings)] + ([f"  recording: {t.audio}"] if t.audio else [])
    if s.turn.again is not None:
        out.append(f"  said again: {s.turn.again.heard}")
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    from . import review
    p = argparse.ArgumentParser(prog="python -m puck_server.bugs", description="What went wrong with Puck, as it was reported.")
    p.add_argument("do", nargs="?", choices=("list", "fixed"), default="list")
    p.add_argument("n", nargs="?", type=int, help="fixed: its number in the list")
    p.add_argument("why", nargs="*", help="fixed: how, which Puck then tells you (\"in version 1.35\")")
    p.add_argument("--all", action="store_true", help="those that are fixed too")
    args = p.parse_args(argv)
    notebook.NOTEBOOK_DIR = review.notebook_dir()
    refresh()
    if args.do == "fixed":
        if args.n is None or not 1 <= args.n <= len(waiting()):
            print(f"Which one? There are {len(waiting())} open.")
            return 2
        bug = waiting()[args.n - 1]
        note(bug, "Fixed", " ".join(args.why) or "by hand, in my code")
        print(f"Ticked off: {bug.text}")
        return 0
    some = read() if args.all else waiting()
    if not some:
        print("Nothing on the bug list.")
    for i, bug in enumerate(some, 1):
        print(f"{i}. {'[fixed] ' if bug.done else ''}{bug.text}\n   reported {bug.said}")
        for n in bug.notes:
            print(f"   {n.what} {n.day}: {n.rest}")
        print("\n".join(f"   {line}" for line in evidence(bug)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
