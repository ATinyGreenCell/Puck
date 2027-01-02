"""Reminders for a day or a time of day ahead: "Remind me on Friday to order agar." One plain markdown list beside the lab
notebook, as the to-do list is one (todo.py), easy to read and edit for people and for AIs:

    ~/puck/notebook/reminders.md

    # Reminders

    - [ ] check the plates (set 2026-12-24, for 2026-12-30 09:00)
    - [x] order agar (set 2026-12-24, for 2026-12-26 09:00, told 2026-12-26 09:00)
    - [x] call Jen (set 2026-12-24, for 2026-12-25 15:00, cancelled 2026-12-24)

A length of time of up to a day ("remind me in ten minutes") stays a timer, which the watch counts by itself and rings
for (commands.py). What is on this list Puck tells when its time has come, as it tells of a printer that needs you
(machines/alerts.py): in the conversation that is open, or else on your watch, which buzzes and opens one.

What the words mean is told by rule (times.py), never by the model; the day and the hour are said back.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from . import notebook, times, which
from .quickparse import trimmed

log = logging.getLogger(__name__)

HEADER = "# Reminders\n"
MOST_CHARS = 300       # of what one is for
MOST_READ = 6          # read out at once
_ITEM = re.compile(r"^(?P<lead>\s*[-*] \[)(?P<done>[ xX])(?P<mid>\] )(?P<text>.*?)\s*$")
_META = re.compile(r"\s*\((?P<set>(?:set (?P<day>\d{4}-\d\d-\d\d), )?for (?P<at>\d{4}-\d\d-\d\d(?: \d\d:\d\d)?))(?P<then>, [^)]*)?\)\s*$")
_lock = threading.Lock()
CHANGED = threading.Event()   # the list has changed: whoever waits for the next one looks again (tend)


# ---- the list ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Reminder:
    text: str          # in their words: "check my plates"
    at: datetime       # by the box's own clock
    day: str = ""      # when it was set
    done: str = ""     # "told 2026-12-26 09:00", "cancelled 2026-12-24"; "" while it waits

    @property
    def key(self) -> str:
        """What it is known by where its words aren't written (the alerts kept for a restart)."""
        return hashlib.sha256(f"{self.text}\n{self.at:%Y-%m-%d %H:%M}\n{self.day}".encode()).hexdigest()[:16]

    @property
    def told_at(self) -> datetime | None:
        try:
            return datetime.strptime(self.done, "told %Y-%m-%d %H:%M")
        except ValueError:
            return None


def path() -> Path:
    return notebook.NOTEBOOK_DIR / "reminders.md"


def _lines() -> list[str]:
    p = path()
    return p.read_text(encoding="utf-8-sig", errors=notebook.AS_SAVED).splitlines() if p.exists() else []


def _write(lines: list[str]) -> None:
    notebook.write_list(path(), lines)
    CHANGED.set()


def _read(line: str) -> tuple[Reminder, re.Match] | None:
    m = _ITEM.match(line)
    meta = m and _META.search(m["text"])
    if not meta:
        return None   # (a heading, a note of theirs, an item without a time)
    at = meta["at"]
    try:
        when = datetime.strptime(at, "%Y-%m-%d %H:%M") if " " in at else \
            datetime.strptime(at, "%Y-%m-%d").replace(hour=(early := times.morning()).hour, minute=early.minute)
    except ValueError:   # (the 31st of February)
        return None
    done = (meta["then"] or "").strip(", ") or ("done" if m["done"] != " " else "")
    return Reminder(m["text"][:meta.start()].strip(), when, meta["day"] or "", done), m


def items() -> list[Reminder]:
    """All of them, in file order."""
    with _lock:
        return [got[0] for line in _lines() if (got := _read(line))]


def waiting() -> list[Reminder]:
    """Those that are still to come, or to be told, the soonest first."""
    return sorted((r for r in items() if not r.done), key=lambda r: r.at)


def clean(text: str) -> str:
    """What it is for, as written down: one line, and nothing behind it that could be taken for its dates."""
    return trimmed(re.sub(r"\s+", " ", text), " .,;:!?-\"'")[:MOST_CHARS].rstrip()


def add(text: str, at: datetime, now: datetime | None = None) -> tuple[Reminder, bool]:
    """Written down; and whether it is new: the one that is there already, for the same thing at the same time, isn't
    written twice."""
    now = now or datetime.now()
    r = Reminder(clean(text), at.replace(second=0, microsecond=0), f"{now:%Y-%m-%d}")
    if not r.text:
        raise ValueError("a reminder of nothing")
    with _lock:
        lines = _lines() or [HEADER.rstrip("\n"), ""]
        for line in lines:
            if (got := _read(line)) and not got[0].done and (got[0].text.lower(), got[0].at) == (r.text.lower(), r.at):
                return got[0], False
        lines.append(f"- [ ] {r.text} (set {r.day}, for {r.at:%Y-%m-%d %H:%M})")
        _write(lines)
    return r, True


def _mark(r: Reminder, what: str) -> bool:
    with _lock:
        lines = _lines()
        for i, line in enumerate(lines):
            if (got := _read(line)) and got[0] == r:
                m = got[1]
                meta = _META.search(m["text"])
                text = m["text"][:meta.start()].strip()
                lines[i] = f"{m['lead']}x{m['mid']}{text} ({meta['set']}, {what})"
                _write(lines)
                return True
    return False


def told(r: Reminder, when: datetime | None = None) -> bool:
    return _mark(r, f"told {when or datetime.now():%Y-%m-%d %H:%M}")


def cancel(r: Reminder, when: datetime | None = None) -> bool:
    """It stays on the list, ticked off: a word misheard loses nothing."""
    return _mark(r, f"cancelled {when or datetime.now():%Y-%m-%d}")


def move(r: Reminder, at: datetime, now: datetime | None = None) -> Reminder | None:
    """The same one, for another time."""
    at = at.replace(second=0, microsecond=0)
    with _lock:
        lines = _lines()
        for i, line in enumerate(lines):
            if (got := _read(line)) and got[0] == r:
                day = r.day or f"{now or datetime.now():%Y-%m-%d}"
                lines[i] = f"{got[1]['lead']} {got[1]['mid']}{r.text} (set {day}, for {at:%Y-%m-%d %H:%M})"
                _write(lines)
                return Reminder(r.text, at, day)
    return None


def has_one(text: str, at: datetime, among: list) -> bool:
    """Is there one for this already, on that day? ("Remind me on Friday to check the plates", and the entry says so too.)"""
    words = which.words(text)
    return any(r.at.date() == at.date() and words and (words <= which.words(r.text) or which.words(r.text) <= words) for r in among)


def last_told(now: datetime | None = None, within_s: float = 12 * 3600.0) -> Reminder | None:
    """The one they were told of last, for "remind me of that again tomorrow"."""
    now = now or datetime.now()
    return max((r for r in items() if r.told_at is not None and (now - r.told_at).total_seconds() <= within_s),
               key=lambda r: r.told_at, default=None)


_ORDINALS = {"first": 0, "next": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "last": -1}


def find(asked: str, among: list[Reminder] | None = None) -> tuple[str, list[Reminder]]:
    """Which of those that wait `asked` means: ("one", [it]), ("several", them), ("near", those it could be) or
    ("none", [])."""
    among = waiting() if among is None else among
    q = trimmed(asked.lower(), " .,!?")
    if (m := re.fullmatch(r"(?:the |my )?(\w+)(?: (?:one|1))?", q)) and m[1] in _ORDINALS and among:
        n = _ORDINALS[m[1]]
        return ("one", [among[n]]) if n < len(among) else ("none", [])
    texts = [r.text for r in among]
    fit = which.fitting(asked, texts)
    if fit:
        got = [r for r in among if r.text in fit]
        return ("one" if len(got) == 1 else "several"), got
    near = which.nearest(asked, texts)
    return ("near" if near else "none"), [r for r in among if r.text in near]


# ---- said -------------------------------------------------------------------------------------

_YOURS = {"my": "your", "mine": "yours", "me": "you", "myself": "yourself", "i": "you", "i'm": "you're", "i've": "you've",
          "i'll": "you'll", "i'd": "you'd", "am": "are"}
_MINE = re.compile(r"(?<![\w'\u2019-])(?:my(?:self)?|mine|me|i(?:['\u2019](?:m|ve|ll|d))?|(?<=i )am)(?![\w'\u2019-])", re.I)


def to_them(text: str) -> str:
    """What they said of themselves, said to them: "check my plates" -> "check your plates"."""
    text = re.sub(r"\b([Ii]) was\b", lambda m: "you were", text)

    def yours(m: re.Match) -> str:
        if m[0] == "i" and re.match(r"\W*[).]", text[m.end():]):   # ("part i.")
            return m[0]
        word = _YOURS[m[0].lower().replace("\u2019", "'")]
        return word.capitalize() if m[0][0].isupper() and m[0].lower()[0] != "i" else word
    return _MINE.sub(yours, text)


def said(r: Reminder) -> str:
    """As it is told when its time has come."""
    return f"Reminder: {to_them(r.text)}."


def set_aloud(text: str, at: datetime, now: datetime, how: str = "to") -> str:
    """"I'll remind you on Friday at 9 AM to order agar." """
    return f"I'll remind you {times.aloud(at, now)} {how or 'to'} {to_them(clean(text))}."


def list_aloud(these: list[Reminder], now: datetime) -> list[str]:
    if not these:
        return ["You have no reminders."]
    said = [f"{'it was due ' + commands_when(r.at, now) if r.at <= now else times.aloud(r.at, now)}: {to_them(r.text)}"
            for r in these[:MOST_READ]]
    said = [f"{s[0].upper()}{s[1:]}." for s in said]
    if len(these) == 1:
        return ["You have one reminder.", *said]
    return [f"You have {len(these)} reminders.", *said, *([f"And {len(these) - MOST_READ} more after that."] if len(these) > MOST_READ else [])]


def commands_when(at: datetime, now: datetime) -> str:
    from . import commands   # (it reads its sentences with this module)
    return commands.say_when(f"{at:%Y-%m-%d %H:%M}", now)


# ---- understood -------------------------------------------------------------------------------

_LEAD = (r"\W*+(?:(?:hey|hi|ok(?:ay)?|alright|all right|so|um+|uh+|oh|yeah|yes|well|and|also|but|now|then|just|actually|please|puck|"
         r"(?:can|could|would|will) you|go ahead and|let'?s|i (?:need|want|would like) (?:you )?to|i'?d like (?:you )?to|"
         r"(?:remember|don'?t forget) to(?= remind))[\s,.!]++)*")
_REMIND = re.compile(
    rf"{_LEAD}(?:(?P<plain>remind me)|(?:set|make|create|add|put in|schedule|leave|give)(?: me| up| in)? (?:an?|another|one|1|the|my) "
    r"(?:new |quick )?(?P<noun>reminder|nudge)(?: for me)?|i (?:need|want|would like) (?:an?|another) (?P<noun2>reminder)|"
    r"(?:set|make|create|add) (?:an?other |a new )?(?P<one>one|1)(?= (?:for|on|at|tomorrow|next) )|"
    r"(?P<forget>(?:don'?t|do not|never) let me forget|make sure (?:that )?i (?:don'?t forget|do not forget|remember))|"
    r"(?P<tell>(?:ping|alert|notify|nudge|tell|warn|buzz) me))\b(?P<rest>.*)$", re.I | re.S)
_FIRST_THE_TIME = re.compile(r"[\s,]*(?:please |can you |could you |will you )*(?P<me>(?:remind|ping|alert|notify|nudge|tell) me\b.*)$", re.I | re.S)
_HOW = re.compile(r"[\s,]*(?:please[\s,]+)?(?P<how>to|that|about|of|for)\b[\s,:]*", re.I)
_I_NEED = re.compile(r"(?:(?:that )?(?:i|we)(?:'?ve|\s+have)?\s+(?:(?:still|also|really)\s+)?(?:need|have|want|got|ought)\s+to|"
                     r"(?:that )?(?:i|we) (?:must|should))\s+(?=\w)", re.I)
_POLITE_END = re.compile(r"(?:[\s,.!]+(?:please|puck|thanks|thank you|okay|ok|for me|again|instead|would you|will you))+[\s.!?]*$", re.I)
# What is only pointed at: "remind me of that tomorrow"
_POINTS = re.compile(r"(?:(?:to do |do )?(?:that|it|this|so|them|those|these|something|one)|do so)?", re.I)
# "Remind me what EDTA is": a question for the model
_ASKS = re.compile(r"[\s,]*(?:again[\s,]+)?(?:what|why|how|if|whether|when|which|who|where|do|does|did|is|are|was|should)\b", re.I)
# "Store the plates at four": as cold as that
_AS_COLD = re.compile(r"(?:(?:to |and )?(?:store|keep|spin|centrifuge|pellet|incubate|leave|shake|hold|cool|chill|grow|put)\b)", re.I)
_BARE_HOUR = re.compile(rf"(?:at|to) {times._N}", re.I)
# "...that the seminar is at three": when that is, and not when to be reminded
_SAYS_WHEN = re.compile(r"\b(?:is|are|was|will be|starts?|begins?|ends?|opens?|closes?|comes?|leaves?|arrives?|runs?|due|open|closed|until|from|by)\s*$", re.I)


def parse(text: str):
    """"Remind me on Friday to order agar" -> reminder_set (text: what, place: the time, in their words, called: what
    stands before it, "to"); with a time that nobody can tell ("today"), or without what it is for -> reminder_ask; "What
    are my reminders?" -> reminder_list; "Cancel the reminder about the plates." -> reminder_cancel; "Move the agar
    reminder to Friday." -> reminder_move; "Remind me every Friday ..." -> reminder_once. None for whatever else it is,
    also for a length of up to a day, and for one without any time, which are a timer's to set and to ask about
    (commands.py; what it is for: task)."""
    if len(text) > 2000 or "remind" not in (low := text.lower()) and not re.search(
            r"\b(?:forget|remember|nudge|ping me|alert me|notify me|tell me|warn me|buzz me|to (?:nag|poke|prod|bug|pester) me)\b", low):
        return None
    return _parse_list(text) or _parse_cancel(text) or _parse_move(text) or _parse_set(text)


def _command(kind: str, **what):
    from .commands import Command
    return Command(kind, **what)


_EVERY_SO_LONG = re.compile(r"\b(?:every|each) (?:[\w.]+ ){0,3}?(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b", re.I)


def task(text: str) -> str:
    """What "Remind me to order more tips." is for, all of it and as they said it: a timer's name is five words."""
    m = _REMIND.match(text)
    if m is None or m["tell"] or (h := _HOW.match(m["rest"])) is None or h["how"].lower() not in ("to", "that", "about"):
        return ""
    return _bare(_FILLER_END.sub("", _bare(_POLITE_END.sub("", m["rest"][h.end():]))))


def _and_to(words: str) -> str:
    """The second thing they are to be reminded of, where the time stands between the two."""
    from . import commands   # (it reads its sentences with this module)
    return words.rstrip(" ,.!?") if commands._AND_TO.fullmatch(words.rstrip(" ,.!?")) else ""


# ("Remind me at four, not before, to check the plates.": "not before, to check the plates" is what they were reminded of)
_EXACTLY_THEN = re.compile(r"[\s,]*(?:not (?:before|earlier|later|sooner|a (?:minute|second) (?:before|earlier|later|sooner))|on the dot|sharp|at the (?:latest|earliest)|precisely)(?=[\s,]+(?:to|that|about)\b)", re.I)


def _parse_set(text: str):
    if _EVERY_SO_LONG.search(text):
        return None   # (a timer rings once, and says so)
    now = datetime.now()
    m = _REMIND.match(text)
    head = None
    if m is None:   # "On Friday, remind me to order agar."
        lead = re.match(_LEAD, text, re.I).end()
        named = [w for w in times.every(text[lead:], now)[:1] if w.start == 0]
        behind = named and _FIRST_THE_TIME.match(text[lead:], named[0].end)
        if not behind or (m := _REMIND.match(behind["me"])) is None:
            return told_behind(text, now)
        said_first, head = text[lead:lead + named[0].end], named[0]
    rest, again = m["rest"], None
    sure = any(m[g] is not None for g in ("plain", "noun", "noun2"))
    if head is None:
        if again := re.match(r"[\s,]*again\b(?=\W|$)", rest, re.I):
            rest = rest[again.end():]
        skip = re.match(r"[\s,:]*", rest).end()
        named = [w for w in times.every(rest[skip:], now)[:1] if w.start == 0]
        if named:
            head, said_first, rest = named[0], rest[skip:skip + named[0].end], rest[skip + named[0].end:]
            if (behind := re.match(r"[\s,]*again\b", rest, re.I)) is not None:
                again, rest = behind, rest[behind.end():]
        if again and not _bare(rest):
            return None if head is not None and _a_timers(head, now) or not sure else \
                _command("reminder_again", place=said_first if head else "")
    if head is not None and (exactly := _EXACTLY_THEN.match(rest)) is not None:
        rest = rest[exactly.end():]
    if head is not None and (put_right := _put_right(head, rest, now)) is not None:   # ("tomorrow, no, on Friday, to call Jen")
        head, rest = put_right
        said_first = f"{head.at:%Y-%m-%d %H:%M}"
    if head is None and sure and _ASKS.match(rest) or not sure and head is None and m["forget"] is None and not re.search(r"\bto\b", rest):
        return None
    how, task = "to", rest
    if (h := _HOW.match(rest)):
        how, task = h["how"].lower(), rest[h.end():]
        how = "about" if how in ("of", "for") else how
    elif _bare(rest) and not _I_NEED.match(rest.strip(" ,")) and (head is None or not sure):
        return None   # ("Remind me tomorrow order agar": the recognizer drops a word like that; "tell me tomorrow's date")
    if need := _I_NEED.match(task.strip(" ,")):
        how, task = "to", task.strip(" ,")[need.end():]
    second = None
    for m2 in re.finditer(r"[\s,;.]+and[\s,]+(?:then |also |please )*(?:remind me )?", task, re.I) if head is not None else ():
        other = next((w for w in times.every(task[m2.end():], now)[:1] if w.start == 0), None)
        if other is not None and re.match(r"[\s,]*(?:to|that|about)\b", task[m2.end() + other.end:], re.I):
            second = _parse_set("remind me " + task[m2.end():])
            task = task[:m2.start()]
            break
    if _TAKEN_BACK.search(task):
        return None   # ("..., never mind")
    task = _FILLER_END.sub("", _POLITE_END.sub("", task).strip(" ,.!?;:-\n"))
    if not sure and how != "to":
        return None   # ("Tell me about ...", "Alert me that ...")
    tail, more = None, ""
    named = times.every(task, now)
    if head is None and how == "to" and named and (then := _and_to(task[named[-1].end:])):
        task, more = task[:named[-1].end], then   # ("... to check the gel at five and wash the membrane")
    if named and not task[named[-1].end:].strip(" ,.!?") and not (
            how == "that" and _SAYS_WHEN.search(task[:named[-1].start])) and not (
            _BARE_HOUR.fullmatch(task[named[-1].start:named[-1].end].strip()) and _AS_COLD.match(task)):
        tail = named[-1]
    when, place = head, said_first if head is not None else ""
    if tail is not None:
        its_words = task[tail.start:tail.end].strip(" ,")
        whole = f"{place}\n{its_words}"
        both = times.joined(head, tail, now) if head is not None and how != "that" else None
        if head is None or both is not None:
            when, place = both or tail, its_words if head is None else whole.replace("\n", " ")
            task = _FILLER_END.sub("", task[:tail.start].strip(" ,.!?;:-")) + more
        elif (put_right := _put_right(head, task[(cut := _before_it(task, tail)):], now)) is not None:
            when, task = put_right[0], task[:cut].strip(" ,.!?;:-")   # ("tomorrow at three to call Jen, no, at four")
            place = f"{when.at:%Y-%m-%d %H:%M}"
    task = "" if _POINTS.fullmatch(_bare(task)) else task
    if when is None:
        return _command("reminder_ask", text=task, called=how) if how == "that" and named and m["plain"] else None
    if _a_timers(when, now):   # (the watch counts that by itself)
        first = _timers_own(place, task) if (second is not None or m["forget"] is not None) and task else None   # ("Don't let me forget to call Tom in ten minutes.")
        return replace(first, then=second) if first is not None else None
    if not sure and not task:
        return None   # ("Ping me tomorrow.")
    if when.why == "every":
        return _command("reminder_once", text=task, called=how)
    if when.at is None or not task:
        return _command("reminder_ask", text=task, called=how, place=place if when.at is not None else "", label=when.why)
    return _command("reminder_set", text=task, place=place, called=how, then=second)


# "I need to order agar tomorrow. Remind me at nine."
_THEN_REMIND = re.compile(r"\W*+(?:(?:hey|okay|ok|puck|so|and|also|oh|um+|uh+|well|now)[\s,.!]++)*(?P<what>[^.!?]{4,200}?)\s*[,.;!]+\s*(?:so |and |then |please |can you |could you )*remind me"
                          r"(?: (?:of|about) (?:that|it|this))?\b(?P<rest>[^.!?]+?)(?:[\s,]+(?:please|puck|thanks))*[\s.!?]*$", re.I)


def told_behind(text: str, now: datetime | None = None):
    """What it is for, and then when: the two are one request."""
    now = now or datetime.now()
    if len(text) > 400 or "remind" not in text.lower() or (m := _THEN_REMIND.match(text)) is None:
        return None
    then = times.every(m["rest"], now)
    if len(then) != 1 or _bare(m["rest"][:then[0].start] + m["rest"][then[0].end:]) or then[0].why == "every":
        return None
    what, its = m["what"], times.every(m["what"], now)
    if its and its[0].start == 0:   # ("Tomorrow I need to ...")
        what = what[its[0].end:].strip(" ,")
    elif its and not _bare(what[its[-1].end:]):
        what = _bare(what[:its[-1].start])
    if (need := _I_NEED.match(what)) is None or not (what := clean(what[need.end():])):
        return None
    when = then[0]
    if its and "day" in its[-1].pieces and "day" not in when.pieces and not when.exact:
        when = times.joined(when, its[-1]._replace(pieces={"day": its[-1].pieces["day"]}), now) or when
    if when.at is None or _a_timers(when, now):
        return _timers_own(_bare(m["rest"]), what) if when.at is not None else _command("reminder_ask", text=what, called="to", label=when.why)
    return _command("reminder_set", text=what, called="to", place=stamp(when.at))


_NO_THAT = re.compile(r"[\s,.!]*\b(?:no|nope|sorry|wait|actually|i mean(?:t)?|make (?:that|it)|or rather|rather|scratch that)\b"
                      r"(?:[\s,.!]+(?:no|sorry|wait|actually|i mean(?:t)?|make (?:that|it)|on second thought))*[\s,.!]*", re.I)
_TAKEN_BACK = re.compile(r"[,.!?]\s*(?:oh |no |actually |wait )*(?:never ?mind|forget (?:it|that)|scratch that|cancel that|no,? don'?t)\W*$", re.I)
_FILLER_END = re.compile(r"(?:[\s,]+(?:um+|uh+|erm?|like|say|maybe|perhaps))+$", re.I)


def _put_right(before: times.When, rest: str, now: datetime) -> tuple[times.When, str] | None:
    """What they say behind a time to put it right ("no, on Friday"), and what comes after that."""
    if (no := _NO_THAT.match(rest)) is None:
        return None
    named = next((w for w in times.every(rest[no.end():], now)[:1] if w.start == 0), None)
    if named is None or named.at is None:
        return None
    if not (named.exact or before.exact) and "day" not in named.pieces and "day" in before.pieces:   # (its day stays)
        named = times.joined(named, before._replace(pieces={"day": before.pieces["day"]}), now) or named
    return (named, rest[no.end() + named.end:]) if named.at is not None else None


def _before_it(task: str, tail: times.When) -> int:
    """Where a "no" begins that stands right in front of a time at the end."""
    before = task[:tail.start]
    return next((m.start() for m in _NO_THAT.finditer(before) if m.end() == len(before)), tail.start)


def _timers_own(length: str, task: str):
    from . import commands
    cmd = commands.parse_one(f"remind me {length} to {task}")
    return cmd if cmd is not None and cmd.kind == "timer_set" else None


def _bare(text: str) -> str:
    return text.strip(" ,.!?;:-\n")


def _a_timers(when: times.When, now: datetime) -> bool:
    """A length of up to a day: "in ten minutes", "in 24 hours"."""
    from .commands import MAX_TIMER_S
    return when.exact and when.at is not None and when.seconds(now) <= MAX_TIMER_S


# Only words like these in it, and "reminders": "What's a good reminder app?" is a question.
_OF_THE_LIST = frozenset("""what what's which are is there's there the my i i've have has got do does did you me us any all of read out list
    show tell see hear check go through give how many set still left open waiting pending active current currently coming up upcoming next
    for on at this today tomorrow tonight week month now again please puck can could would will to and a an in aloud right hey hi okay ok so
    um uh monday tuesday wednesday thursday friday saturday sunday when when's look first last soonest yet already scheduled planned
    got written down""".split())
_WHAT_OF = re.compile(rf"{_LEAD}what (?:(?:are|were) you (?:going to|gonna|supposed to)|will you|did i (?:ask|tell) you to|do you have to) "
                      r"remind me (?:of|about|to do)\b[\s?.!]*(?:(?:today|tomorrow|this week|next)[\s?.!]*)?$", re.I)
# "Did I already ask you to nag me about anything later?": the model said "No, nothing's set.", which it can't see (2026-12-31).
_NAGS = r"(?:remind|nag|nudge|ping|poke|prod|alert|warn|bug|pester)"
_IS_THERE_ONE = re.compile(
    rf"{_LEAD}(?:(?:did|have|had) i (?:already |ever |even )?(?:asked|ask|told|tell|set|got|get) (?:you|puck) (?:up )?to {_NAGS} me|"
    rf"(?:is there |have you got |do you have )?anything (?:(?:that )?you(?:['\u2019]?re| are) (?:supposed|meant|going|due) to|you (?:have|need|want) to|to) {_NAGS} me|"
    rf"(?:are|were) you (?:still )?(?:supposed|meant|going|due) to {_NAGS} me)\b(?:[\s,]+(?:of|about|to|that|for|on|later|today|tonight|tomorrow)\b.*)?[\s?.!]*$",
    re.I | re.S)
_ENDS_IT = r"(?:cancel|delete|remove|clear|drop|scrap|kill|dismiss|get rid of|call off|take off|turn off|undo|forget(?: about)?)"
_CANCEL = re.compile(rf"{_LEAD}(?:{_ENDS_IT}|never ?mind)[\s,]+(?P<what>.*\breminders?\b.*?)[\s.!?]*$", re.I | re.S)
_DONT = re.compile(rf"{_LEAD}(?:(?:you )?(?:don'?t|do not|needn'?t)(?: need to| have to)?|stop|no need to) remind(?:ing)? me"
                   r"(?: (?:any ?more|again))?(?:[\s,]+(?:to|about|of|that)[\s,]+(?P<what>.+?))?(?: any ?more)?[\s.!?]*$", re.I | re.S)
_WHICH = re.compile(r"(?:(?P<all>(?:all|both|every(?: one)?)(?: of)?(?: (?:my|the|those|these|\d+|two|three|four|five))*)|"
                    r"(?:the|my|that|this|our|an?|any)\b)?[\s,]*(?P<before>.*?)[\s,]*\breminder(?P<many>s)?\b"
                    r"(?:[\s,]+(?:for|about|to|of|that|on|at|called|with)?\b[\s,]*(?P<behind>.*?))?$", re.I | re.S)
_JUST_SET = re.compile(r"(?:last|latest|(?:i|you) (?:have |'ve )?(?:just )?(?:set|made|added)(?: (?:just now|a moment ago))?|just now)?", re.I)
_MOVE = re.compile(rf"{_LEAD}(?:move|change|postpone|push(?: back)?|reschedule|shift|switch|delay|bump|put)[\s,]+(?P<what>.*?\breminder\b"
                   r"(?:(?! (?:to|until|till|for|by)\b).)*?)[\s,]+(?:to|until|till|for|by|back to)[\s,]+(?P<when>.+?)[\s.!?]*$", re.I | re.S)


_WHAT_WAS_IT = re.compile(rf"{_LEAD}(?:what (?:was|were|is) (?:that|the|my|this)(?: last)? reminder(?: (?:about|for|again|just now))*|what did you "
                          r"(?:just )?remind me (?:of|about)(?: (?:again|just now))?|(?:say|read|repeat) (?:that|the|my)(?: last)? reminder(?: again)?)"
                          r"[\s?.!]*$", re.I)


def _parse_list(text: str):
    if _WHAT_WAS_IT.match(text):
        return _command("reminder_list", label="told")
    if _WHAT_OF.match(text) or _IS_THERE_ONE.match(text):
        return _command("reminder_list")
    said = [w.replace("\u2019", "'") for w in re.findall(r"[\w'\u2019]+", text.lower())]
    if not ("reminders" in said or "reminder" in said) or len(said) > 16:
        return None
    others = [w for w in said if w not in ("reminders", "reminder", "timers", "timer")]
    if not _OF_THE_LIST.issuperset(others) or re.search(r"\bset (?:an?|the|me|my)\b|\ba reminder\b|\bmy reminder (?:to|for|on|at)\b", text, re.I) \
            and not re.search(r"\b(?:do|have) i\b|\bis there\b", text, re.I):
        return None
    # ("The reminders.", "Any reminders?", "What's my next reminder?"; not "Reminder." nor "A reminder for Friday")
    and_timers = _command("timer_query") if {"timers", "timer"} & {*said} else None
    return _command("reminder_list", then=and_timers) if "reminders" in said or {"next", "what's", "what", "when", "when's", "any"} & {*others} else None


def _parse_cancel(text: str):
    if m := _DONT.match(text):
        what = _bare(m["what"] or "")
        named = times.every(what, datetime.now())
        if named and not what[named[-1].end:].strip():   # ("... to order agar on Friday")
            what = _bare(what[:named[-1].start]) or what
        return _command("reminder_cancel", text=what)
    if (m := _CANCEL.match(text)) is None or (w := _WHICH.fullmatch(_POLITE_END.sub("", m["what"]).strip())) is None:
        return None
    from . import commands
    if two := re.search(r"[\s,]+and[\s,]+(?:then |also )?(?=(?:set|start|make|create|remind|put|add)\b)", m["what"], re.I):
        first = _parse_cancel(f"cancel {m['what'][:two.start()]}")   # ("... and set one for Friday to order tips")
        behind = m["what"][two.end():]
        return first and replace(first, then=_parse_set(behind) or commands.parse_one(behind) or
                                 _command("not_done", text=commands.LEFT_OUT))
    before, behind = _bare(w["before"] or ""), _bare(w["behind"] or "")
    what = " ".join(x for x in (before, behind) if x)
    if _JUST_SET.fullmatch(before) and _JUST_SET.fullmatch(behind) and not w["all"] and not w["many"]:
        what = ""
    named = times.every(what, datetime.now())
    if named and named[0].at is not None and not _bare(what[:named[0].start] + what[named[0].end:]):
        return _command("reminder_cancel", place=what)   # ("the reminder for Friday")
    every = bool(w["all"]) or bool(w["many"]) and not what
    return _command("reminder_cancel", text="" if every else what, every=every,
                    label="" if every else commands.timer_name(what))   # (what a timer of that name is called)


def _parse_move(text: str):
    if (m := _MOVE.match(text)) is None or (w := _WHICH.fullmatch(m["what"].strip())) is None:
        return None
    named = times.every(m["when"], datetime.now())
    if not named or named[0].start or m["when"][named[0].end:].strip(" .!?"):
        return None
    before, behind = _bare(w["before"] or ""), _bare(w["behind"] or "")
    what = " ".join(x for x in (before, behind) if x)
    return _command("reminder_move", text="" if _JUST_SET.fullmatch(what) else what, place=m["when"])


_ANOTHER_TIME = re.compile(rf"{_LEAD}(?:(?:no|nope|sorry|wait|i mean(?:t)?|rather|make (?:it|that)|change (?:it|that) to|move (?:it|that) to|"
                           r"(?:remind|tell) me|better|how about|what about|let'?s (?:say|do|make it)|yes|yeah|sure|but|do it|on second thought)"
                           r"[\s,.!]+)*(?P<when>.+?)(?:[\s,]+(?:instead|then|please|rather|is better|would be better|puck|thanks))*[\s.!?]*$",
                           re.I | re.S)


def another_time(text: str, now: datetime) -> str:
    """"Make it Thursday.", "No, at ten.", "Yes, but tomorrow at three", said of a reminder just set or offered: the time
    in it, or "" when that isn't all there is to it."""
    if (m := _ANOTHER_TIME.match(text)) is None:
        return ""
    said = f"at {hour['h']}" if (hour := _BARE_NUMBER.fullmatch(m["when"])) else m["when"]   # ("make it ten")
    when = times.every(said, now)
    if not when or when[0].start or said[when[0].end:].strip(" .!?,") or when[0].why == "every":
        return ""
    return said[:when[0].end]


def its_time(phrase: str, now: datetime, of: datetime | None = None) -> times.When | None:
    """The time a phrase of theirs names. of: the time it had until now, which a new hour or a new day leaves as it was in
    the other ("make it ten", "Thursday, rather")."""
    named = times.every(phrase, now)
    if len(named) == 2 and (both := times.joined(named[0], named[1], now)) is not None:
        named = [both]
    if not named:
        return None
    when = named[0]
    if of is not None and when.at is not None and not when.exact:
        if "day" not in when.pieces and of.date() > now.date():   # (only an hour: on that day)
            moved = times.on_the_day(when, of.date(), now)
            return moved if moved.at is not None else when
        if {*when.pieces} == {"day"}:   # (only a day: at that hour)
            return when._replace(at=when.at.replace(hour=of.hour, minute=of.minute))
    return when


_BARE_NUMBER = re.compile(rf"\W*(?:(?:um+|uh+|maybe|say|about|around)\W+)*(?P<h>{times._N})\W*", re.I)


def answer_when(text: str, now: datetime) -> tuple[str, times.When | None]:
    """The answer to "When?": (its words, the time). A length counts ("in ten minutes", "two hours"), and a number is an
    hour."""
    t = _POLITE_END.sub("", text).strip()
    if m := _BARE_NUMBER.fullmatch(t):
        t = f"at {m['h']}"
    elif re.fullmatch(rf"\W*(?:an?|half an|another|a couple of|{times._N}) (?:and a half )?(?:hour|minute|min|day|week|month)s?(?: and a half)?\W*", t, re.I):
        t = f"in {_bare(t)}"
    elif re.fullmatch(rf"\W*(?:the )?{times._NTH}\W*", t, re.I):
        t = "on the " + re.sub(r"^the ", "", _bare(t), flags=re.I)
    found = times.every(t, now)
    if len(found) == 2 and (both := times.joined(found[0], found[1], now)) is not None:
        found = [both]
    around = _bare(t[:found[0].start] + " " + t[found[0].end:]) if len(found) == 1 else "x"
    if len(found) != 1 or len(re.sub(rf"{_LEAD}|\b(?:maybe|make it|let'?s say|how about|remind me|do it|sometime)\b", "", around, flags=re.I).split()) > 2:
        return "", None
    return t[found[0].start:found[0].end], found[0]


def what_for(text: str) -> str:
    """The answer to "What should I remind you of?": "To order agar, please." -> "order agar"."""
    t = _POLITE_END.sub("", re.sub(rf"^{_LEAD}", "", text, flags=re.I))
    if (m := _REMIND.match(t)) is not None and m["plain"]:
        t = m["rest"]
    t = t[h.end():] if (h := _HOW.match(t)) is not None else t
    t = t.strip(" ,")
    t = t[n.end():] if (n := _I_NEED.match(t)) is not None else t
    t = clean(_FILLER_END.sub("", _bare(t)))
    return "" if _POINTS.fullmatch(t) else t


def stamp(at: datetime) -> str:
    """A time as Puck writes it for itself, and times.py reads it again."""
    return f"{at:%Y-%m-%d %H:%M}"


# ---- telling ----------------------------------------------------------------------------------

LOOK_EVERY_S = 60.0   # the list may have been changed by hand


def next_due(now: datetime | None = None) -> float | None:
    """Seconds until the next one, or None. (As of the last look at the list, which any change of it brings about: _KNOWN.
    This is asked on the event loop, and reads no file.)"""
    now = now or datetime.now()
    return min((max(0.0, (r.at - now).total_seconds()) for r in _KNOWN), default=None)


_KNOWN: list[Reminder] = []   # those that wait


def look(now: datetime | None = None) -> tuple[list[Reminder], list[Reminder]]:
    """(those to be told now, those told within the last day), as the list has them."""
    now = now or datetime.now()
    all_of_them = items()
    _KNOWN[:] = sorted((r for r in all_of_them if not r.done), key=lambda r: r.at)
    return [r for r in _KNOWN if r.at <= now], [
        r for r in all_of_them if r.told_at is not None and 0 <= (now - r.told_at).total_seconds() < 24 * 3600]


async def tend(ctx) -> None:
    """For as long as Puck runs: each reminder is told once its time has come (machines/alerts.py), and ticked off once it
    has reached a device."""
    from .machines import alerts
    look_at, due = 0.0, []
    while True:
        try:
            now = datetime.now()
            if CHANGED.is_set() or time.monotonic() >= look_at or any(r.at <= now and r not in due for r in _KNOWN):
                CHANGED.clear()
                due, lately = await asyncio.to_thread(look)
                alerts.WATCHER.remind(due, lately)
                look_at = time.monotonic() + LOOK_EVERY_S
            if alerts.WATCHER.unheard():
                await alerts.tell_open(ctx, reminders=True)
            has = alerts.WATCHER.reminded()
            for r in [r for r in due if r.key in has]:
                await asyncio.to_thread(told, r)   # (which has the list looked at again)
                log.info("a reminder has reached them")
            if due or has:
                await alerts.keep()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 -- never a reason to stop telling them
            log.exception("couldn't see to the reminders")
            look_at = time.monotonic() + LOOK_EVERY_S
        await asyncio.sleep(1.0)
