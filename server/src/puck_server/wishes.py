"""Your wish list: what you'd like Puck to be able to do, kept in your notebook beside the to-do list.

    ~/puck/notebook/wishes.md

    # Wish list

    - [ ] read the plate reader (wished 2026-12-20)
        - Asked 2026-12-21: How does the plate reader connect: USB, or the network?
        - Answered 2026-12-21: over USB
    - [ ] flip a coin for me (wished 2026-12-20)
        - Drafted 2026-12-21: the skill flip_a_coin, waiting for you (tools/puck skills show flip_a_coin)

Said to Puck: "I wish you could read the plate reader" puts it on the list; "what's on my wish list?" reads it, with
what became of each; "take the plate reader off my wish list" takes one off. A wish Puck can already grant -- "I wish
you could set two timers at once" -- isn't kept: Puck says how to ask for it instead.

**What becomes of a wish** (skills/_draft.py): at night the box's own model drafts a skill for each wish not yet
tried. A draft is checked without being run, and put in your skills folder, where it does nothing at all until you
have read it and approved it (tools/puck skills show NAME, then approve NAME). A wish that needs something only you
know -- how the plate reader connects -- gets a question instead, and one that can't be a skill gets the reason.
Each is a line under the wish, written by Puck; the next night tries again only what failed.

The question is put to you: once, after an answer of Puck's the day after (untold), and whenever you ask what is waiting
or what is on the list. What you say to it goes under the wish, and that night's draft goes by it (AboutWishes). It had only
stood in the file: Puck said that nothing was waiting for you, and the wish made again with the answer in it, which was the
way to give one, went on the list as a second wish (2026-12-25).

The file is yours: edit it, tick a wish off, delete it. Like your notes and your to-do list it is your notebook's,
so deleting what was said (forget.py) leaves it, and says it was kept.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from . import bugs, commands, notebook

log = logging.getLogger(__name__)

HEADER = "# Wish list\n"
ABOUT = ("What you'd like Puck to be able to do. At night Puck's own model drafts a skill for each wish, which "
         "does nothing until you approve it; the lines under a wish say what came of it.")
LONGEST_WISH = 300
MOST_WISHES = 100
TRIES = 3                # nights a wish whose draft failed is tried again
WAITS_S = bugs.WAITS_S   # for the answer to what Puck needs to know about one
LONGEST_ANSWER = 200     # characters of a question or a reason the model gives, written under a wish
LONGEST_ALOUD = 130      # ...of a reason, when they ask
LONGEST_UNASKED = 90     # ...and said without being asked
TOLD_FOR = bugs.TOLD_FOR   # what a night found out about one is news for this long
_ITEM = re.compile(r"^(?P<lead>\s*[-*] \[)(?P<done>[ xX])\] (?P<text>.*?)(?:\s+\((?P<meta>wished [^)]*)\))?\s*$")
_NOTE = re.compile(r"^\s{2,}[-*] (?P<what>Drafted|Asked|Answered|Cannot|Tried|Declined|Granted) (?P<day>\d{4}-\d\d-\d\d): "
                   r"(?P<rest>.*?)\s*$")
_STOP = {"the", "a", "an", "my", "to", "of", "for", "on", "in", "and", "some", "it", "that", "this", "with", "from",
         "you", "could", "would", "me", "be", "able", "wish", "one", "thing"}
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
             "ninth": 9, "tenth": 10, "last": -1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def path() -> Path:
    return notebook.NOTEBOOK_DIR / "wishes.md"


@dataclass
class Note:
    what: str     # Drafted, Asked, Answered, Cannot, Tried, Declined, Granted
    day: str
    rest: str


@dataclass
class Wish:
    text: str
    wished: str = ""
    done: bool = False
    notes: list[Note] = field(default_factory=list)

    @property
    def key(self) -> str:
        return _key(self.text)

    def last(self, *what: str) -> Note | None:
        return next((n for n in reversed(self.notes) if not what or n.what in what), None)

    @property
    def draft(self) -> str:
        """The skill drafted from it and not said no to since, if there is one: its name."""
        n = self.last("Drafted", "Granted", "Declined")
        if n is None or n.what == "Declined":
            return ""
        return _named(n)

    def drafts_named(self) -> set[str]:
        """Every name a draft for it ever had, declined ones too."""
        return {name for n in self.notes if n.what in ("Drafted", "Granted", "Declined") and (name := _named(n))}

    @property
    def question(self) -> str:
        """What Puck needs to know before it can draft a skill for it, until you have said; or ''."""
        n = self.last()
        return f"{n.rest.rstrip(' .?')}?" if n is not None and n.what == "Asked" and not self.done else ""

    def in_full(self) -> str:
        """The wish, with what Puck asked about it and was told: what a draft goes by."""
        out, asked = self.text, ""
        for n in self.notes:
            if n.what == "Asked":
                asked = n.rest
            elif n.what == "Answered":
                out += f' (Asked "{asked}", they said: "{n.rest}".)' if asked else f' (They said: "{n.rest}".)'
        return out

    def open_for_drafting(self) -> bool:
        """Not done, not drafted, not waiting for an answer from you, and not tried too often already, or since you gave one."""
        n = self.last("Drafted", "Asked", "Answered", "Cannot", "Declined", "Granted")
        if self.done or n is not None and n.what != "Answered":
            return False
        since = max((i for i, x in enumerate(self.notes) if x.what == "Answered"), default=-1)
        return sum(1 for x in self.notes[since + 1:] if x.what == "Tried") < TRIES


def _named(n: "Note") -> str:
    m = re.search(r"\bthe skill (\w+)|\bno to (\w+)|^(\w+)$", n.rest)
    return next((g for g in m.groups() if g), "") if m else ""


def _key(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return " ".join(w for w in words if w not in _STOP) or " ".join(words)


def _stem(word: str) -> str:
    """The same for "sort", "sorts", "sorted" and "sorting", for "note" and "notes", for "flip" and "flipping"."""
    if len(word) > 3 and word[-1] == "s" != word[-2]:
        word = word[:-1]
    if (m := re.fullmatch(r"(.*[aeiouy].*?)(?:ing|(?<!e)ed|e)", word)) is not None and len(m[1]) >= 3:
        word = m[1]
    return word[:-1] if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiou" else word


def _stems(text: str) -> set[str]:
    return {_stem(w) for w in _key(text).split()}


# ---- the file ----

@contextmanager
def _locked():
    """One writer at a time, across processes: the nightly drafting writes here while the server may."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.parent / ".wishes.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _lines() -> list[str]:
    try:
        return path().read_text(encoding="utf-8-sig", errors=notebook.AS_SAVED).splitlines()
    except OSError:
        return []


def _write(lines: list[str]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".wishes-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines).rstrip("\n") + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _parsed(lines: list[str]) -> list[tuple[int, int, Wish]]:
    """(first line, line after its notes, the wish) for each wish in the file."""
    out: list[tuple[int, int, Wish]] = []
    for i, line in enumerate(lines):
        line = line.rstrip()
        if len(line) > 2000:   # (no wish: and the patterns took seconds over a line of spaces: the review)
            continue
        m = _ITEM.match(line)
        if m is not None and m["text"].strip():
            wished = (m["meta"] or "").removeprefix("wished ").split(";")[0].strip()
            out.append((i, i + 1, Wish(m["text"].strip(), wished, m["done"] in "xX")))
            continue
        n = _NOTE.match(line)
        if n is not None and out and out[-1][1] == i:
            first, _, wish = out[-1]
            wish.notes.append(Note(n["what"], n["day"], n["rest"]))
            out[-1] = (first, i + 1, wish)
    return out


def read() -> list[Wish]:
    return [w for _, _, w in _parsed(_lines())]


def add(text: str, today: date | None = None) -> tuple[Wish, bool | str]:
    """Put a wish on the list: (the wish, True); (the one already there that says the same, False); or, when it
    answers the question Puck asked about a wish much like it, (that wish, with these words and asked about anew,
    "updated") -- "make the wish again with the answer in it" had left the first one asking for ever (the review)."""
    text = " ".join(text.split()).strip(" .!?,;:")[:LONGEST_WISH]
    with _locked():
        lines = _lines() or [HEADER.rstrip("\n"), "", ABOUT, ""]
        parsed = _parsed(lines)
        for _, _, wish in parsed:
            if not wish.done and wish.key == _key(text):
                return wish, False
        day = f"{today or date.today():%Y-%m-%d}"
        new = _stems(text)
        for first, end, wish in parsed:
            old, n = _stems(wish.text), wish.last()
            # (all of its words, and more: "read the barcode reader" had replaced "read the plate reader". In whatever form:
            # "I wish you could sort my photos by date" stood beside "sorting my photos", which went on asking. And after an
            # answer too, which may have been misheard.)
            if not wish.done and n is not None and n.what in ("Asked", "Answered") and old and old <= new:
                if old == new:
                    return wish, False
                _write(lines[:first] + [f"- [ ] {text} (wished {day})"] + lines[end:])
                return Wish(text, day), "updated"
        wish = Wish(text, day)
        lines.append(f"- [ ] {text} (wished {wish.wished})")
        _write(lines)
    return wish, True


def find(which: str, wishes: list[Wish]) -> Wish | None:
    """The wish meant by "the plate reader", "the second one" or "number 2" -- numbered as the list is read out, open
    wishes only -- or None."""
    which = which.lower().strip()
    m = re.fullmatch(r"(?:the |wish |number |no\.? )*(?P<n>\d+|" + "|".join(_ORDINALS) + r")(?: one| 1| wish)?", which)
    if m is not None:
        n = int(m["n"]) if m["n"].isdigit() else _ORDINALS[m["n"]]
        if n == -1 and wishes:
            return wishes[-1]
        return wishes[n - 1] if 1 <= n <= len(wishes) else None
    want = set(_key(which).split())
    if not want:
        return None
    best, score = None, 0.0
    for wish in wishes:
        have = set(wish.key.split())
        if not have:
            continue
        overlap = len(want & have) / len(want)
        if overlap > score:
            best, score = wish, overlap
    return best if score >= 0.6 else None


def remove(which: str, exact: bool = False) -> Wish | None:
    """Take a wish off the list: the one these words mean (find), or with exact, the one with these very words."""
    with _locked():
        lines = _lines()
        parsed = _parsed(lines)
        open_ = [w for _, _, w in parsed if not w.done]
        wish = next((w for w in open_ if w.text == which), None) if exact else find(which, open_)
        if wish is None:
            return None
        first, end, _ = next(p for p in parsed if p[2] is wish)
        _write(lines[:first] + lines[end:])
    return wish


def note(wish_key: str, what: str, rest: str, today: date | None = None, draft: str = "") -> bool:
    """Write what came of a wish under it ("Drafted", "Asked", "Answered", "Cannot", ...: _NOTE): False if the wish has
    gone from the list meanwhile (then nothing is written). Granted ticks it off; Declined -- a draft said no to, granted
    before or not -- takes the tick back. `draft`: the skill this is about. The same wish can be on the list twice, one
    granted long ago: then it is the one that skill was drafted from."""
    rest = " ".join("".join(ch if ch.isprintable() else " " for ch in str(rest)).split())[:400]
    with _locked():
        lines = _lines()
        for first, end, wish in sorted(_parsed(lines), key=lambda x: not draft or x[2].draft != draft):
            if wish.key == wish_key and (not wish.done or what == "Declined"):
                line = f"    - {what} {today or date.today():%Y-%m-%d}: {rest}"
                if what == "Granted":
                    lines[first] = re.sub(r"\[ \]", "[x]", lines[first], count=1)
                elif what == "Declined":
                    lines[first] = re.sub(r"\[[xX]\]", "[ ]", lines[first], count=1)
                _write(lines[:end] + [line] + lines[end:])
                return True
    return False


def draft_of(name: str) -> Wish | None:
    """The wish whose draft -- drafted or granted, and not said no to since -- is the skill of that name; None if none
    is. (A name is never given to two drafts: skills/_draft._taken.)"""
    return next((w for w in read() if w.draft == name), None)


# ---- what is said ----

_LEAD = r"^\W*(?:(?:hey|hi|ok(?:ay)?|so|well|puck|and|honestly|you know what|man|gosh|oh)[\s,]+)*"
# ("could", not "would": "I wish you'd listen to me" is a complaint, not a wish -- the review found them drafted)
_CAN = r"(?:could|were able to|knew how to|had a way to|could also)"
_WISH = re.compile(
    _LEAD + r"i\s+(?:really\s+|kind\s+of\s+|sort\s+of\s+|just\s+|so\s+)?wish(?:\s+that)?\s+you\s+" + _CAN +
    r"\s+(?P<what>.+?)[\s.!?]*$", re.I | re.S)
_POLITE = re.compile(   # a request, put kindly: done if it is something Puck does, a wish if it isn't
    _LEAD + r"(?:(?:it\s+would|it'?d|that\s+would|that'?d)\s+be\s+(?:really\s+|so\s+|very\s+)?(?:nice|great|cool|"
    r"handy|useful|good|awesome|amazing|helpful)\s+if\s+you\s+|i'?d\s+love\s+(?:it\s+)?if\s+you\s+)" + _CAN +
    r"\s+(?P<what>.+?)[\s.!?]*$", re.I | re.S)
_ON_THE_LIST = re.compile(_LEAD + r"(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?(?:add|put)\s+(?P<what>.+?)\s+"
                          r"(?:to|on(?:to)?)\s+(?:my|your|the)\s+wish\s*list[\s.!?]*$", re.I | re.S)
_SAID_WISH = re.compile(_LEAD + r"(?:make\s+a|new|add\s+a)\s+wish\s*(?:[,:]|\bthat\s+you\s+" + _CAN + r")\s*"
                        r"(?P<what>.+?)[\s.!?]*$", re.I | re.S)
_FILLER = re.compile(r"^(?:(?:just|actually|also|maybe|really|somehow|please|perhaps|even)\s+)+", re.I)
# Something that happens by itself, or again and again: Puck can't, whatever the words parse as ("set a timer
# whenever I open the incubator" was told "I can already do that": the review)
_TIMES = r"(?:day|morning|night|evening|afternoon|week|weekend|month|year|hour|minute|monday|tuesday|wednesday|" \
         r"thursday|friday|saturday|sunday|time|run|experiment|plate|sample)s?"
# (not "when", "if" or "until" alone: "search my notes for when I last made agarose" is a search -- the third review)
_BY_ITSELF = re.compile(r"\b(?:whenever|every\s+" + _TIMES + r"|each\s+" + _TIMES + r"|automatically|always|"
                        r"by itself|on (?:its|your) own|daily|weekly|monthly|hourly|nightly|regularly|"
                        r"repeat(?:s|ing|edly)|again and again|on a schedule|as soon as)\b", re.I)
# A question put as a wish is still a question, for now: "I wish you could tell me the melting point of agarose"
# was answered before, and the review found it filed instead. "...tell me when the autoclave is done" is a wish.
_ASKS_NOW = re.compile(r"^(?:(?:tell|give|show|find)\s+(?:me|us)\b(?!\s+(?:when|whenever|once|as soon as)\b)|"
                       r"explain\b|look\s+up\b|search\b|"
                       r"(?:work out|figure out|calculate|compute|convert|tell me how (?:much|many))\b"
                       r"(?=.*(?<![A-Za-z0-9])\d))", re.I)   # (a number of its own: a sum to do now, not "OD600")
# Talk about Puck itself, or what might have been: not something to draft (the second review found these drafted)
_NOT_A_WISH = re.compile(r"^(?:have\s|hear\b|listen\b|stop\b|shut\b|quit\b|keep it down\b|be (?:quiet|less|more)\b|"
                         r"talk\b|speak\b|understand\b|get (?:it|this|that) right\b|answer\b|pay attention\b|"
                         r"remember to\b|not\b|never\b)", re.I)
_VAGUE = {"too", "that", "this", "it", "so", "see", "do", "be", "there", "that's", "this's", "more", "better",
          "faster", "slower", "something", "anything", "everything"}
_META = re.compile(r"^(?:a\s+wish|(?:to\s+)?(?:my|your|the)\s+wish\s*list|wishes?)$", re.I)
# Kinds a wish isn't taken over by, and Puck can't claim to grant: what reads, searches or keeps words (the
# sentence is read again as it was before wishes existed), and what asks back
FALL_THROUGH = frozenset({"lookup", "lookup_own", "think", "repeat", "meant_offer", "forget_last", "forget"})
# (not a note or a fact: "write down the weight from the balance" and "remember my samples by their barcode" wish for
# what Puck can't do yet, and are kept as wishes)
_HOW = {"reminder_ask": "remind me on Friday, and what of", "reminder_set": "remind me on Friday, and what of",
        "todo_add": "add, then the task, to my to-do list", "todo_ask": "add, then the task, to my to-do list",
        "note_start": "start a lab entry", "dictate": "start a lab entry",
        "timer_ask": "set a timer for, and the time; for two, say and another for, and the time",
        "timer_multi": "set a timer for, and the time; for two, say and another for, and the time"}
CONTENT_KINDS = frozenset({"note", "note_start", "remember", "unremember", "todo_add", "todo_ask", "dictate",
                           "timer_ask", "reminder_set", "reminder_ask", "routine_teach"})
_SAY_LIST = re.compile(
    r"(?:what(?:'?s| is| else is)? (?:on|in) (?:my|your|the) wish ?list|(?:read|say|go through|tell me)(?: me)? "
    r"(?:my|your|the) wish ?list|what (?:are|were) (?:my|your) wishes|what (?:have|did) i wish(?:ed)? for|"
    r"(?:my|your) wish ?list|what did you draft (?:last night|overnight|tonight)|"
    r"did you draft anything(?: last night| overnight)?|what skills are waiting(?: for me)?|"
    r"are any skills waiting(?: for me)?)")
_FORGET = re.compile(
    r"(?:take|remove|delete|cross|strike|scratch|drop) (?P<a>.+?) (?:off|from|out of) (?:my|your|the) wish ?list|"
    r"(?:forget|remove|delete|drop|never mind|scrap)(?: about)?(?: the| my| that)? (?P<b>.+?) wish|"
    r"(?:forget|remove|delete|drop|never mind|scrap)(?: about)? (?P<c>that|the last) wish")


def _worth_wishing(what: str) -> bool:
    words = what.split()
    return len(words) >= 2 and words[0].lower() not in _VAGUE and not _META.match(what) and \
        not _NOT_A_WISH.match(what) and re.search(r"[A-Za-z]", what) is not None


def parse(text: str) -> commands.Command | None:
    """Making, reading or taking back a wish, or None. "Forget that wish" is Command("wish_forget") with no words:
    the one just made, as the session knows."""
    from . import routines, skills   # (they import this module's neighbours)
    if routines._INSIDE.get():   # (a routine's step is never a wish)
        return None
    said = commands.strip_wake(text) or ""
    polite = _POLITE.match(said)
    m = polite or _WISH.match(said) or _SAID_WISH.match(said) or _ON_THE_LIST.match(said)
    if m is not None:
        what = _FILLER.sub("", re.sub(r"^(?:to\s+|please\s+)", "", m["what"].strip(" ,.!?;:"), flags=re.I))
        if not what or (_ASKS_NOW.match(what) and not _BY_ITSELF.search(what)):
            return None   # (a question for now -- unless it is something to do by itself, again and again)
        token = routines._INSIDE.set(True)   # (what is wished is read as a command, never as another wish)
        try:
            cmd = commands.parse_one(what)
        finally:
            routines._INSIDE.reset(token)
        if cmd is not None and cmd.kind in FALL_THROUGH and not _BY_ITSELF.search(what):
            return None   # ("I'd love it if you could look through my notes" was a search of them, and stays one)
        if polite is not None and cmd is not None and not _BY_ITSELF.search(what):
            return cmd    # "I'd love it if you could add milk to my to-do list": done, not filed (the review)
        if not _worth_wishing(what):
            return None
        return commands.Command("wish_add", text=what[:LONGEST_WISH])
    flat = skills.plain(said)
    if not flat or len(flat) > 200:
        return None
    if _SAY_LIST.fullmatch(flat):
        return commands.Command("wish_list")
    m = _FORGET.fullmatch(flat)
    if m is not None:
        which = (m["a"] or m["b"] or "").strip()
        if m["c"] or which in ("that", "this", "it", "last", "the last", "my last"):
            return commands.Command("wish_forget")   # (the one just made: the session knows which, or asks)
        if which and len(which) <= 120 and (m["a"] or find(which, [w for w in read() if not w.done]) is not None):
            # ("forget what I said about my birthday wish" is a fact to forget: only a wish there is, by "...wish")
            return commands.Command("wish_forget", text=which)
    return None


def already(what: str, registry=None) -> str:
    """How to ask for it, when Puck can already do what is wished for; '' when it can't -- also when the words parse
    as a command that wouldn't do it: something that happens by itself or again and again, or a command that would
    only keep the words ("I wish you could remember my samples by their barcode" would have been kept as a fact)."""
    from . import skills
    if _BY_ITSELF.search(what):
        return ""
    cmd = commands.parse_one(what)
    if cmd is not None and cmd.kind in _HOW:
        # (what keeps words or asks back: how to ask, by kind -- never the words said back, which would have kept "my
        # samples by their barcode" as a fact, or answered "set two timers at once" with "For how long?")
        return f"I can already do that: say {_HOW[cmd.kind]}."
    if cmd is not None and cmd.kind not in CONTENT_KINDS and cmd.kind not in FALL_THROUGH:
        return f"I can already do that. Just say: {what.rstrip(' .')}."
    try:
        skill = (registry if registry is not None else skills.registry()).match(what)
    except Exception:  # noqa: BLE001 -- a skills folder in trouble is no reason to lose a wish
        skill = None
    if skill is not None:
        return f"My {skill.called} already does that. Say: {skill.examples[0]}."
    return ""


def wish(what: str, registry=None, today: date | None = None) -> str:
    """Make a wish, and say so -- or say how to ask for it, when Puck can do it already."""
    return wish_one(what, registry, today)[0]


def wish_one(what: str, registry=None, today: date | None = None) -> tuple[str, Wish | None]:
    """(what Puck says, the wish made or updated, or None)."""
    if how := already(what, registry):
        return how, None
    if sum(1 for w in read() if not w.done) >= MOST_WISHES:
        return f"Your wish list is full: {MOST_WISHES} wishes. Take one off first.", None
    try:
        made, new = add(what, today)
    except OSError:
        log.exception("couldn't write the wish list")
        return "I couldn't write that down, so it isn't on the wish list.", None
    if new == "updated":
        return f"Updated your wish: {made.text}. Tonight I'll try again to draft a skill for it.", made
    if not new:
        return f"That's on your wish list already: {made.text}. {made.question}".rstrip(), None
    return f"On your wish list: {made.text}. Tonight I'll try to draft a skill for it, for you to approve.", made


def forget(which: str, exact: bool = False) -> str:
    """Take a wish off the list ('' -- "forget that wish" -- with nothing just wished: ask which; `exact`: the wish
    with these very words, as the session knows the one just made). Its draft, if one is waiting, stays where it is
    until approved or declined: a file in your skills folder is yours to delete (one you'd been editing went with a
    wish, in a review)."""
    if not which:
        return "Which wish? Say take, then the wish, off my wish list."
    try:
        gone = remove(which, exact)
    except OSError:
        log.exception("couldn't write the wish list")
        return "I couldn't change the wish list."
    if gone is None:
        return "I couldn't tell which wish you meant. Say: what's on my wish list?"
    if gone.draft and draft_of(gone.draft) is None and _waiting(gone.draft):
        return (f"Taken off your wish list: {gone.text}. The skill I drafted for it, {gone.draft.replace('_', ' ')}, "
                "is still in your skills folder, doing nothing until you approve or decline it.")
    return f"Taken off your wish list: {gone.text}."


def _waiting(name: str) -> bool:
    """Is there a draft of that name in your skills folder, not approved?"""
    from .skills import read_approved, yours_dir
    try:
        return name not in read_approved() and (yours_dir() / f"{name}.py").is_file()
    except OSError:
        return False


_ENDS = re.compile(r"[.!?][\"'\u201d\u2019)]*(?=\s+[\"'\u201c(]?[A-Z0-9]|\s*$)")   # (not "e.g. a stain")
_CLAUSE = re.compile(r"\s[\u2013\u2014-]+\s|[;:,]\s")


def whole(text: str, most: int) -> str:
    """No more than `most` characters of it, up to where a sentence ends, or at least a part of one. (Cut at 200 whatever stood
    there, a reason was read out to its "With nothing to read," on 2026-12-28.)"""
    text = " ".join(text.split())
    if len(text) <= most:
        return text
    if ends := [m.end() for m in _ENDS.finditer(text) if m.end() <= most]:
        return text[:ends[-1]]
    marks = [m.start() for m in _CLAUSE.finditer(text) if most // 3 < m.start() < most] or [text.rfind(" ", 0, most)]
    return text[:marks[-1] if marks[-1] > 0 else most - 1].rstrip(" ,;:\u2013\u2014-") + "."


def _why_not(n: Note) -> str:
    """Why it can't be a skill, as it is said. One written down before `whole` was there ends anywhere."""
    cut_off = LONGEST_ANSWER - 5 <= len(n.rest) <= LONGEST_ANSWER and not _ENDS.search(n.rest[-3:])
    return whole(whole(n.rest + " and", len(n.rest)) if cut_off else n.rest, LONGEST_ALOUD).rstrip(".")


def _state(w: Wish) -> str:
    n = w.last()
    if w.done:
        return f"granted{f': {w.draft}' if w.draft else ''}".replace("_", " ")
    if n is None:
        return "not tried yet"
    if n.what == "Drafted":
        return f"I drafted a skill for it, {w.draft.replace('_', ' ')}, which is waiting for you to read and approve"
    if n.what == "Asked":
        return "I need to know something first"
    if n.what == "Answered":
        return "You've answered my question, so I'll try again tonight"
    if n.what == "Cannot":
        return f"I can't make that a skill: {_why_not(n)}"
    if n.what == "Declined":
        return "you declined my draft"
    if n.what == "Tried":
        return "I couldn't draft it yet" + ("; I'll try again tonight" if w.open_for_drafting() else "")
    return n.rest


def say_list() -> list[str]:
    wishes = [w for w in read() if not w.done]
    if not wishes:
        return ["Your wish list is empty. Say something like: I wish you could read the plate reader."]
    out = [f"{len(wishes)} wish{'es' if len(wishes) != 1 else ''} on your list."]
    for i, w in enumerate(wishes[:6], 1):
        out.append(f"{i}: {w.text}. {_state(w)[0].upper()}{_state(w)[1:]}.")
    if len(wishes) > 6:
        out.append(f"And {len(wishes) - 6} more, in wishes.md in your notebook.")
    if (asks := next((w for w in wishes if w.question), None)) is not None:   # (last, so that you can just answer)
        out.append(asks.question if len(wishes) == 1 else f"About {asks.text}: {asks.question}")
    return out


# ---- what Puck needs to know about one ----

def asks_about(text: str = "") -> Wish | None:
    """The first wish Puck has a question about, or the one that says what this does."""
    want = _stems(text)
    return next((w for w in read() if w.question and (not want or want == _stems(w.text))), None)


def said_question(wish: Wish) -> str:
    return f"I have a question about your wish, {wish.text}: {wish.question}"


def answer(wish_key: str, text: str) -> str:
    """What you said to the question goes under the wish, for tonight's draft. (Said back: it may have been misheard.)"""
    try:
        if not note(wish_key, "Answered", text):
            return "That one isn't on your wish list any more."
    except OSError:
        log.exception("couldn't write the wish list")
        return "I couldn't write that down, so the question is still open."
    return f"Got it: {text.rstrip(' .!?')}. Tonight I'll try again to draft a skill for it."


def _told_file() -> Path:
    from . import fixes
    return fixes.folder() / "wishes-told.json"


def _told() -> set[str]:
    try:
        return {str(k) for k in json.loads(_told_file().read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        return set()


def _news(wish: Wish) -> str:
    """What a night found out about it, as a mark to know it by (none of its words are written down here); '' for nothing."""
    from .fixes import sha
    n = wish.last()
    return sha(f"{wish.key}\n{n.what} {n.day}\n{n.rest}".encode())[:16] if n is not None and n.what in ("Asked", "Cannot") and not wish.done else ""


def untold(today: date | None = None) -> list[Wish]:
    """Those that the last nights found can't be a skill, and then the first one Puck has a question about, if it hasn't said so
    yet. (One that was drafted is told as that: fixes.said_skills.)"""
    since, told = f"{(today or date.today()) - TOLD_FOR:%Y-%m-%d}", _told()
    new = [w for w in read() if (mark := _news(w)) and mark not in told and w.last().day >= since]
    return [w for w in new if not w.question][:2] + [w for w in new if w.question][:1]


def mark_told(told: list[Wish]) -> None:
    from . import fixes
    if marks := {m for w in told if (m := _news(w))}:
        there = {_news(w) for w in read()}
        fixes._write(_told_file(), json.dumps(sorted(_told() & there | marks)).encode())


def said_untold(new: list[Wish]) -> list[str]:
    out = []
    for w in new:
        why = _why_not(w.last())   # (the model's, which can take a quarter of a minute to say: nobody has asked)
        out.append(said_question(w) if w.question else f"I can't make a skill of your wish, {w.text}" + (
            f": {why}." if len(why) <= LONGEST_UNASKED else ". Ask me what's on the wish list to hear why."))
    return out


_AGAIN = re.compile(r"\W*(?:what|sorry|huh|hu|hm+|excuse me|pardon me|say what|i (?:didn'?t|did not) (?:catch|get|hear) (?:that|you|it))\W*", re.I)
_YES_OR_NO = re.compile(rf"\W*(?:{bugs._IS_IT})\b", re.I)
# ("...: sort the bottles, or something else?": a yes to that is a yes to the one thing it offers)
_ONE_OFFER = re.compile(r".*?(?:[\u2014\u2013:;]|\s-+\s)\s*(?P<offer>[^\u2014\u2013:;?]+?),?\s+or (?:something|anything|somewhere) else\W*", re.I)
_IT = r"(?:it|that|this|(?:that|this|the) (?:one|wish))"
# ("Take it off the list." and "It works now." are about the wish, and no answer to the question.)
_OFF = re.compile(rf"\W*(?:(?:okay|no|oh|actually|never ?mind|just|you can|please|well)[\s,.]+)*(?:"
                  rf"(?:take|cross|strike|scratch) {_IT} off (?:of )?(?:the|my|your) (?:wish ?)?list|"
                  rf"(?:take|remove|delete|drop) {_IT} from (?:the|my|your) (?:wish ?)?list|"
                  rf"(?:remove|delete|drop|forget|scrap|cancel)(?: about)? (?:that|this|the) (?:one|wish)|take (?:that|this|the) wish (?:off|back)|"
                  rf"i (?:don'?t|do not) (?:need|want) {_IT}(?: any ?more| any longer| now)|i no longer (?:need|want) {_IT}|"
                  rf"(?:it'?s |that'?s |it is |that is )?(?:not needed(?: any ?more| any longer| now)|no longer needed)|"
                  rf"(?:it|that|this) (?:already works|works (?:now|already|by now))|"
                  rf"you can (?:already do {_IT}|do {_IT} already))"
                  rf"(?:[\s,.]+(?:now|already|please|thanks|thank you))*\W*", re.I)
_NO = re.compile(r"\W*(?:no|nope|nah)(?:[\s,.]+(?:no|nope|it|you|they|that|not|don'?t|doesn'?t|shouldn'?t|isn'?t))*\W*", re.I)


def said_to(question: str, text: str) -> str | None:
    """What they say to a question of Puck's about a wish, if it is an answer: its words, or "" for none to give. None for
    anything else: a question of theirs, a "yeah" to "What should it go by?", or whatever Puck does when it is told to (a note
    for the lab is one, whatever was asked just before)."""
    words, cmd = text.strip(" .!?,;:"), commands.parse(text)
    flat, asked = (" ".join(re.findall(r"[\w']+", x.lower())) for x in (text, question))
    # (one of those it offered: "The date." is a question to Puck at any other time, and so is "What is on them.")
    if f" {flat} " in f" {asked} " and not asked.startswith(flat) and (cmd is None or cmd.kind in commands.ONLY_ASKS):
        return words
    if _YES_OR_NO.match(question) and (commands.only_a_yes(text) or _NO.fullmatch(text)):
        return words
    if (one := _ONE_OFFER.fullmatch(question)) is not None and commands.only_a_yes(text):
        return f"{words}, {one['offer']}"
    said = bugs.is_answer(text)
    if said and (cmd is not None and cmd.kind != "wish_add" or commands.only_a_yes(text) or commands.is_backchannel(text)):
        return None
    return said


class AboutWishes:
    """The session's part of it (session.Session): what they say to a question of Puck's about a wish."""

    _wish_ask: tuple | None = None    # (the wish it is about, when)

    def _ask_about(self, wish: Wish | None) -> None:
        """Puck asks what it needs to know about this one: what they say next may be the answer."""
        if wish is not None:
            self._wish_ask = (wish, time.monotonic())

    def _to_a_wish(self, text: str) -> commands.Command | None:
        """...as a command, if it is an answer; or the question again, for a "Sorry?"."""
        if self._wish_ask is None or text in (commands.CALLED, commands.OKAYED) or \
                time.monotonic() - max(self._wish_ask[1], self.conversation.spoke_at) > WAITS_S:
            return None
        if _AGAIN.fullmatch(text):
            return commands.Command("repeat")
        wish, cmd = self._wish_ask[0], commands.parse(text)
        if _OFF.fullmatch(text):   # (not "Forget my last wish.", which may be another)
            return commands.Command("wish_forget", label=wish.text)
        said = said_to(wish.question, text)
        if said is None or said and self._skill_for(text) is not None:
            return None
        if said and cmd is not None and cmd.kind == "wish_add":
            # ("I wish you could sort them by date": to this one, or a wish of its own)
            if _stems(cmd.text).isdisjoint(_stems(wish.text)):
                return None
            said = cmd.text
        return commands.Command("wish_answer", text=said, label=wish.key)
