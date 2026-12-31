"""What they usually do, learned from their answers: Puck's feedback loop (asked for on 2026-12-24).

Aloud, almost nobody says how an answer was. In 13 days and 789 exchanges two were praised and five put right: whoever
waits for that learns nothing. What shows without a word is more -- 53 answers cut off, 45 things asked again, 24 times "go
on" -- but from what was asked none of it could be told beforehand any better than by luck, so nothing is changed by it:
the nightly report counts it (review.py). An answer to a question of Puck's own, though, is plain. "Did you mean 4.26 grams
per liter?" "Yes." -- "It's 4.27." -- "Leave it." That is what is learned from here, and from the lab entries whose amounts
fit together (entrycheck.py):

    ~/puck/notebook/usual.md

    # Your usual

    - MS salts: 4.26 grams per liter (2026-12-23, 2026-12-24)
    - kanamycin stock: 50 milligrams per milliliter (2026-12-24)
    - agarose: 1 percent, made as 1.2 percent, is right (2026-12-24)
    - reminders: 10 AM (2026-12-22, 2026-12-24)
    - no reminder to: check the plates (2026-12-20, 2026-12-24)
    - questions about lab entries: none (2026-12-24)

One thing a line, with the days on which it was so. What was so on two days is usual; a line without a day is one they wrote
themselves, and holds at once. The file is theirs: what they change or take out is so from then on, and nothing in it is
learned from what Puck or the model said, only from what they did or answered.
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import date, time
from pathlib import Path
from typing import NamedTuple

from . import entrycheck, notebook, which
from .entrycheck import Amount

log = logging.getLogger(__name__)

HEADER = ["# Your usual", "", "Learned by Puck from your lab entries and from your answers to its questions. Change or take out any line.", ""]
MOST_LINES = 400
MOST_DAYS = 4          # of one line: the latest
MOST_ALOUD = 8         # read out at once

# What isn't an amount of something:
HOUR = "reminders"                                # "10 AM": the hour of a day they name without one
NO_REMINDER = "no reminder to"
QUESTIONS, ON_TOP = "questions about lab entries", "lines on lab entries"
NONE = "none"
_NOT_AMOUNTS = frozenset({HOUR, NO_REMINDER, QUESTIONS, ON_TOP})

_LINE = re.compile(r"^\s*[-*]\s+(?P<what>[^:]+?)\s*:\s+(?P<value>.+?)\s*(?:\((?P<days>\d{4}-\d\d-\d\d(?:,\s*\d{4}-\d\d-\d\d)*)\)\s*)?$")
_AN_HOUR = re.compile(r"(?P<h>\d{1,2})(?::(?P<m>\d\d))? ?(?P<half>[ap])\.?m\b\.?", re.I)
_MADE_AS, _IS_RIGHT = ", made as ", ", is right"
_lock = threading.Lock()


class Line(NamedTuple):
    what: str                    # "MS salts"
    value: str                   # "4.26 grams per liter"
    days: tuple[str, ...] = ()   # on which it was so; none: they wrote it themselves

    @property
    def usual(self) -> bool:
        return not self.days or len(self.days) > 1

    def written(self) -> str:
        return f"- {self.what}: {self.value}" + (f" ({', '.join(self.days)})" if self.days else "")


def path() -> Path:
    return notebook.NOTEBOOK_DIR / "usual.md"


def _text() -> str:
    try:
        return path().read_text(encoding="utf-8-sig", errors=notebook.AS_SAVED)
    except FileNotFoundError:
        return ""


def _read(line: str) -> Line | None:
    m = _LINE.match(line)
    return Line(m["what"], m["value"], tuple(re.split(r",\s*", m["days"])) if m["days"] else ()) if m else None


_as_read: tuple = (None, None)   # (the file as it was, what is known by it)


def known() -> "Known":
    """What is in it now. Cheap: read again only when the file has changed."""
    global _as_read
    p = path()
    try:
        st = p.stat()
        looks = (str(p), st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return Known([])
    if _as_read[0] != looks:
        try:
            _as_read = (looks, Known([got for line in _text().splitlines() if (got := _read(line))]))
        except OSError as e:
            log.warning("couldn't read what is usual: %s", type(e).__name__)
            return Known([])
    return _as_read[1]


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace(":", " ").replace("(", " ").replace(")", " ")).strip(" .,;-")[:120]


def _change(change) -> bool:
    """The file with its lines changed, everything else in it left as it is. change(lines): what they are then, or None."""
    with _lock:
        lines = _text().splitlines() or [*HEADER]
        if (then := change(lines)) is None:
            return False
        notebook.write_list(path(), then)
        return True


def learn(what: str, value: str, day: date) -> bool:
    """It was so on that day. Whether that is news. (OSError: it couldn't be written.)"""
    what, value, on = _clean(what), re.sub(r"\s+", " ", value).strip(), day.isoformat()
    if not what or not value:
        return False

    def add(lines: list[str]) -> list[str] | None:
        at = None
        for i, line in enumerate(lines):
            got = _read(line)
            if got is None or not _same_name(got.what, what) or got.value.lower() != value.lower():
                continue
            if not got.days or on in got.days:
                return None   # (known: by their own hand, or since today)
            lines[i] = got._replace(days=tuple(sorted({*got.days, on}))[-MOST_DAYS:]).written()
            return lines
        mine = [i for i, line in enumerate(lines) if (got := _read(line)) and got.days]
        if len(mine) >= MOST_LINES:   # (the one that hasn't been so for longest makes room; never one of theirs)
            at = min(mine, key=lambda i: _read(lines[i]).days[-1])
            del lines[at]
        return [*lines, Line(what, value, (on,)).written()]
    return _change(add)


def unlearn(what: str, value: str = "") -> int:
    """How many lines about that were taken out."""
    gone = 0

    def out(lines: list[str]) -> list[str] | None:
        nonlocal gone
        stay = [line for line in lines if not ((got := _read(line)) and _same_name(got.what, what)
                                               and (not value or _same_task(got.value, value)))]
        gone = len(lines) - len(stay)
        return stay if gone else None
    _change(out)
    return gone


def drop(what: str, value: str) -> bool:
    """This one line taken out, as it is listed (the dashboard)."""
    def out(lines: list[str]) -> list[str] | None:
        stay = [line for line in lines if (got := _read(line)) is None or (got.what, got.value) != (what, value)]
        return stay if len(stay) < len(lines) else None
    return _change(out)


def not_so(what: str, value: str, day: date) -> None:
    """It wasn't so that day after all: taken back."""
    def out(lines: list[str]) -> list[str] | None:
        for i, line in enumerate(lines):
            got = _read(line)
            if got and day.isoformat() in got.days and _same_name(got.what, what) and got.value.lower() == value.lower():
                days = tuple(d for d in got.days if d != day.isoformat())
                return [*lines[:i], *([got._replace(days=days).written()] if days else []), *lines[i + 1:]]
        return None
    _try(lambda: _change(out))


def put(what: str, value: str | None) -> None:
    """A thing they have set (QUESTIONS, ON_TOP): this and nothing else, or nothing (None)."""
    def set_(lines: list[str]) -> list[str] | None:
        stay = [line for line in lines if not ((got := _read(line)) and _same_name(got.what, what))]
        then = [*stay, Line(what, value).written()] if value else stay
        return then if then != lines else None
    _change(set_)


def _same_name(a: str, b: str) -> bool:
    return a.lower() == b.lower() or bool(names := which.words(a)) and names == which.words(b)


_same_task = _same_name


class Known:
    """What is known of their ways: read from the file, never changed."""

    def __init__(self, lines: list[Line]):
        self.lines = lines
        self._strong: list[tuple[frozenset, Amount, bool]] = []
        self._right: list[tuple[frozenset, Amount, Amount]] = []
        for x in lines:
            if x.what.lower() in _NOT_AMOUNTS:
                continue
            found = [p.amount for p in entrycheck.places(x.value)]
            if len(found) == 2 and _MADE_AS in x.value:
                self._right.append((which.words(x.what), *found))
            elif len(found) == 1:
                self._strong.append((which.words(x.what), found[0], x.usual))

    def of(self, what: str) -> list[tuple[Amount, bool]]:
        """How strong they have made it, each with whether that is usual."""
        name = which.words(what)
        return [(a, usual) for of, a, usual in self._strong if name and of == name]

    def usually(self) -> list[tuple[str, Amount]]:
        """Everything they usually make one strength."""
        return [(x.what, a[0]) for x in self.lines if x.usual and x.what.lower() not in _NOT_AMOUNTS and _MADE_AS not in x.value
                and len(a := [p.amount for p in entrycheck.places(x.value)]) == 1]

    def is_right(self, what: str, said: Amount, made: float) -> bool:
        """They have said before that this is right as it stands: this strength, made this strong."""
        name = which.words(what)
        return any(of == name and entrycheck.same(said, a) and abs(made / m.size - 1) <= entrycheck.WEIGHED_OFF
                   for of, a, m in self._right)

    def _values(self, what: str) -> list[Line]:
        return [x for x in self.lines if x.what.lower() == what]

    def hour(self) -> time | None:
        """The hour they make of a day they name without one: of those it was on two days, the one it was last."""
        usual = [(x.days[-2:] if x.days else ("9999",), m) for x in self._values(HOUR) if x.usual and (m := _AN_HOUR.fullmatch(x.value))]
        for _, m in sorted(usual, key=lambda u: u[0], reverse=True):
            h, minute = int(m["h"]), int(m["m"] or 0)
            if 1 <= h <= 12 and minute < 60:
                return time(h % 12 + (12 if m["half"].lower() == "p" else 0), minute)
        return None

    def wants_no_reminder(self, task: str) -> bool:
        return any(x.usual and _same_task(x.value, task) for x in self._values(NO_REMINDER))

    @property
    def asks(self) -> bool:
        """Does Puck ask about lab entries? (Or only write down what doesn't fit.)"""
        return not any(x.value.lower() == NONE for x in self._values(QUESTIONS))

    @property
    def writes(self) -> bool:
        """...and does it put lines of its own on top of them?"""
        return not any(x.value.lower() == NONE for x in self._values(ON_TOP))

    def aloud(self, about: str = "") -> list[str]:
        """What Puck has learned, in sentences: all of it, or about one thing. Nothing when there is nothing."""
        name, strong, rest = which.words(about), {}, []
        for x in self.lines:
            amount = x.what.lower() not in _NOT_AMOUNTS
            if about and not (amount and name and name <= which.words(x.what)):
                continue
            if amount and _MADE_AS not in x.value:
                strong.setdefault(x.what, []).append(x.value)
            elif amount:
                said, made = x.value.removesuffix(_IS_RIGHT).split(_MADE_AS, 1)
                rest.append(f"{_first_big(x.what)} at {said} is right when it comes to {made}.")
        out = [f"{_first_big(what)}: {' or '.join(values)}." for what, values in strong.items()] + rest
        if not about:
            if (hour := self.hour()) is not None:
                out.append(f"Reminders at {_the_hour(hour)}, unless you say otherwise.")
            if tasks := [x.value for x in self._values(NO_REMINDER) if x.usual]:
                out.append(f"No reminder to {' or to '.join(tasks[:3])}.")
            if not self.asks:
                out.append("And no questions about your lab entries.")
        return out


def _first_big(text: str) -> str:
    return text[:1].upper() + text[1:]


def _the_hour(at: time) -> str:
    return f"{at.hour % 12 or 12}{f':{at.minute:02d}' if at.minute else ''} {'AM' if at.hour < 12 else 'PM'}"


# ---- what they say about it -------------------------------------------------------------------

_LEARNED = (r"(?:what (?:have|did|do) you (?:learn(?:ed|t)?|pick(?:ed)? up)|what(?:'?ve| have) you (?:learned|learnt|picked up)|"
            r"(?:have you|did you) (?:learn(?:ed|t)?|pick(?:ed)? up) anything)(?: (?:so far|yet))?"
            r"(?: (?:from|by|about) (?:me|us|my (?:answers|corrections|entries|lab entries|feedback)|(?:how|the way) (?:i|we) (?:work|do things)))?(?: (?:so far|yet))?")
_AMOUNTS = r"(?:amounts?|strengths?|concentrations?|recipes?|numbers?|values?)"
_LIST = re.compile(rf"{_LEARNED}|what (?:do|did) (?:i|we) usually (?:use|do|make|weigh)|"
                   rf"(?:what(?:'?s| is| are)|read(?: me)?|tell me|list|show me) (?:my|our) usual(?: {_AMOUNTS})?")
_OF_ONE = re.compile(
    rf"(?:what(?:'?s| is)|read(?: me)?|tell me) (?:my|our) usual {_AMOUNTS} (?:for|of) (?P<a>.+)|"
    rf"(?:what|which) {_AMOUNTS} (?:of|for) (?P<b>.+?) do (?:i|we) (?:usually|normally) (?:use|make|take|weigh)|"
    r"how much (?P<c>.+?) do (?:i|we) (?:usually|normally) (?:use|make|take|weigh)|"
    r"how strong do (?:i|we) (?:usually|normally) (?:use|make) (?P<d>.+)|"
    r"what(?:'?s| is) (?:my|our) usual (?P<e>.+)")
_NOT_USUAL = re.compile(
    rf"(?:forget|delete|remove|erase|drop) (?:my|our) usual(?: {_AMOUNTS} (?:for|of))? (?P<a>.+)|"
    r"(?:forget|delete|remove|erase) what you(?:'?ve| have)? learn(?:ed|t) about (?P<b>.+)|"
    r"(?P<c>.+) (?:isn't|is not|aren't|are not) (?:my|our) usual(?: .+)?")
_ENTRIES = r"(?:(?:my|our|the|any|these|those) )*(?:lab |notebook )?(?:entries|entry|notes?)"
_NOT = r"(?:stop|quit|no more|don't|do not|please don't|never|you don't have to|you do not have to|you can stop)"
_SURE = r"(?: (?:any ?more|again|ever|from now on|for now|at all|when i (?:end|finish|save) (?:them|one)))*"
_NO_QUESTIONS = re.compile(rf"{_NOT} (?:ask(?:ing)?|question(?:ing)?|quiz(?:zing)?|bother(?:ing)?|(?:any |the )?questions?)(?: me)?(?: (?:any |the |all these )?questions?)?"
                           rf"(?: (?:about|on|over|with|for))? {_ENTRIES}{_SURE}")
_NO_LINES = re.compile(
    rf"{_NOT} (?:(?:put(?:ting)?|writ(?:e|ing)|add(?:ing)?) )?(?:(?:a|an|any|the|your|those|these) )?(?:short versions?|summar(?:y|ies)|lines|tidy versions?|comments?)"
    rf"(?: (?:on|to|in|above|over|at|of|for)(?: the)?(?: top of)?)* {_ENTRIES}{_SURE}|"
    rf"{_NOT} (?:put(?:ting)?|writ(?:e|ing)|add(?:ing)?) (?:anything|things|stuff|something)(?: (?:on|to|in|above|over|at|of)(?: the)?(?: top)?)+ {_ENTRIES}{_SURE}|"
    rf"{_NOT} (?:summari[sz](?:e|ing)|sum(?:ming)? up|tidy(?:ing)?(?: up)?|chang(?:e|ing)|writ(?:e|ing) (?:on|in|into|over)) {_ENTRIES}{_SURE}")
_NO_CHECKS = re.compile(rf"{_NOT} (?:check(?:ing)?|look(?:ing)? (?:over|at|through)|review(?:ing)?|go(?:ing)? (?:over|through)|correct(?:ing)?) {_ENTRIES}{_SURE}|"
                        rf"leave {_ENTRIES} alone{_SURE}")
_CHECK_AGAIN = re.compile(rf"(?:(?:you can|please|start|do|i want you to|keep) )*(?:check(?:ing)?|look(?:ing)? (?:over|through)|go(?:ing)? over|review(?:ing)?) {_ENTRIES}(?: (?:again|from now on|for (?:me|mistakes|errors)))+|"
                          rf"(?:(?:you can|please|start|do|i want you to) )*ask(?:ing)? me (?:questions )?about {_ENTRIES}(?: (?:again|from now on))*")


def parse(text: str):
    """"What have you learned from me?", "What's my usual strength for MS salts?" -> usual_list (label: of what); "Forget my
    usual MS salts." -> usual_forget; "Stop asking me about my lab entries." -> entry_checks (text: "no questions", "no
    lines", "off", "on"). None for everything else."""
    if len(text) > 200 or not re.search(r"\b(?:usual|usually|normally|learn\w*|pick\w* up|entry|entries|notes?)\b", text, re.I):
        return None
    from .commands import Command, _clean, _strip_lead
    t = re.sub(r"(?:[\s,]+(?:please|puck|thanks|thank you))+$", "", _strip_lead(_clean(text)).strip(" .,!?")).strip()
    if _LIST.fullmatch(t):
        return Command("usual_list")
    for pattern, kind in ((_OF_ONE, "usual_list"), (_NOT_USUAL, "usual_forget")):
        if (m := pattern.fullmatch(t)) is not None:
            what = next(x for x in m.groups() if x).strip()
            return Command(kind, label=what) if which.words(what) and what not in ("me", "us", "everything", "anything", "all") else None
    for pattern, what in ((_NO_QUESTIONS, "no questions"), (_NO_LINES, "no lines"), (_NO_CHECKS, "off"), (_CHECK_AGAIN, "on")):
        if pattern.fullmatch(t):
            return Command("entry_checks", text=what)
    return None


def set_checks(how: str) -> str:
    """What becomes of their lab entries from now on; and what Puck says to that. (OSError: it couldn't be written.)"""
    put(QUESTIONS, NONE if how in ("no questions", "off") else None if how == "on" else NONE if not known().asks else None)
    put(ON_TOP, NONE if how in ("no lines", "off") else None if how == "on" else NONE if not known().writes else None)
    return {"no questions": "Okay, no more questions about your lab entries." +
                            (" What doesn't add up I'll only write above them." if known().writes else ""),
            "no lines": "Okay, I won't write anything on your lab entries." +
                        (" I'll still ask when something doesn't add up." if known().asks else ""),
            "off": "Okay, I'll leave your lab entries alone.",
            "on": "Okay. I'll check your lab entries, and ask when something doesn't add up."}[how]


# ---- what is learned, and when ----------------------------------------------------------------

def made(what: str, amount: Amount, day: date) -> None:
    """A lab entry says so, and its amounts bear it out; or they have just said so."""
    _try(lambda: learn(what, amount.aloud(), day))


def right_as_it_is(what: str, said: Amount, made: Amount, day: date) -> None:
    """Puck asked, and they left it: it isn't asked again about just that."""
    _try(lambda: learn(what, f"{said.aloud()}{_MADE_AS}{made.aloud()}{_IS_RIGHT}", day))


def hour_changed(to: time, day: date) -> None:
    """A reminder at the hour Puck takes for a day without one, and they made it another hour of that day."""
    _try(lambda: learn(HOUR, _the_hour(to), day))


def reminder_wanted(task: str, wanted: bool, day: date) -> None:
    """Their answer to "Shall I remind you ... to check the plates?"."""
    _try(lambda: unlearn(NO_REMINDER, task) if wanted else learn(NO_REMINDER, task, day))


def _try(do) -> None:
    """Nothing they do waits for this, or fails with it."""
    try:
        do()
    except (OSError, UnicodeError) as e:
        log.warning("couldn't write down what is usual: %s", type(e).__name__)
