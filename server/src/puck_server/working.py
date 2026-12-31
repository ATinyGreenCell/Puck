"""The working that the model writes in front of an answer (handback.THINK), gone over by Puck.

    THINK: 3 plates × 6 wells × 2 ml = 36 ml; 36 × 1.1 = 39.6 ml
    You'll need 39.6 milliliters.

They never see the first line, and the second has a number in it that nobody gave: the guard for such numbers
(tiiny_brain.a_number_nobody_gave) held it back, and Puck said that it couldn't work that out. That was three of a dozen
questions the model had got right (2026-12-31).

So the working is read as the sums it is made of, and each is worked out here, with its units. A result that goes into
the next step is put back as what it was made of: 39.6 is (3 * 6 * 2) * 1.1. That sum is what the guard then judges, by
the rules it has for a sum written into an answer ("[= 3 * 6 * 2 * 1.1] milliliters", tiiny_brain.Given): made of their own
numbers it may be said, made of a strength out of the model's memory it may not. The working vouches for nothing by
itself. A step that doesn't add up is no evidence for what comes of it, and an answer that repeats it isn't said.

Times of day are gone over as well ("2:10 + 1 h 27 min = 3:37"), for another reason: nothing guarded one in an answer, and
"around twenty-two minutes past three" was said after just that working. The model adds them up well and then reads the
clock wrong, so an answer that names another time gets the one that was worked out. Days aren't gone over.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime

from . import quickparse, sums, times

log = logging.getLogger(__name__)

# Where a step ends: "24 - 5 - 7 = 12; 12 - 3 = 9, so nine". (Not the comma of 1,000, nor the point of 2.5.)
_APART = re.compile(r"[;\n→⇒]|[-=]>|,(?!\d{3}(?!\d))|\.(?=\s|$)|\b(?:so|then|and|but|hence|thus|because|while)\b", re.I)
_IS = re.compile(r"(?<![<>!=≠])([=≈])(?!=)")
# "16 + 2 = 18 reactions, plus 1 extra = 19", "= 360 ul, + 10% = 396 ul": it goes on from what the last step came to.
_GOES_ON = re.compile(r"\s*(?:[+*/×✕✖·∙⋅÷]|[-−–](?=\s*\d)|(?:plus|minus|times|less|divided by|multiplied by)\b)", re.I)
_A_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_STARTS_WITH = re.compile(r"\s*(?P<it>[^=≈+*/×✕✖·∙⋅÷]*?\d[^=≈+*/×✕✖·∙⋅÷]*?)\s*(?:[+*/×✕✖·∙⋅÷]|[-−–](?=\s*\d))")
_COMES_TO = re.compile(rf"\s*(?P<about>about|roughly|around|approx(?:imately|\.)?|nearly|almost|~|≈)?\s*(?:only|just|exactly)?\s*"
                       rf"(?P<n>-?{_A_NUMBER})", re.I)
_ANY_NUMBER = re.compile(rf"(?<![\w.,]){_A_NUMBER}(?![\w.]*\d)")
_BY = re.compile(r"(?<=[\s\d)])x(?=\s*[\d(])", re.I)   # "5 plates x 20 mL"
_SIGN = re.compile(r"[+*/×✕✖·∙⋅÷^]|(?<=[\d\s)a-zµμ%])[-−–](?=\s*[\d(])|"
                   r"\b(?:times|plus|minus|divided by|multiplied by)\b|%\s*of\b|\bpercent of\b", re.I)
_EACH = re.compile(r"/\s*[a-zµμ]+\b", re.I)   # "2 ml/well": what it is per is the sum's business, as "per well" is (sums._WORDS)
# What stands in front of a sum in the same breath: "10x in 50 µL needs 50 / 10 = 5 µL"
_LEADS_IN = re.compile(r"^.*(?:\b(?:needs?|takes?|makes?|gives?|leaves?|is|are|was|were|it'?s|that'?s|be|for|to|in|into|as|at|with|from|"
                       r"if|total|each|have|has|had|used?|want|left)\b|:(?!\d))", re.I | re.S)
# Times and days, which aren't sums of the numbers they are written with
_A_CLOCK = re.compile(r"\d:\d\d|\d\s*[ap]\.?m\b|\bo'?clock\b|\bnoon\b|\bmidnight\b|"
                      r"\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b|"
                      r"\b(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\b", re.I)
_A_TIME = re.compile(r"(?:s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?|w|wks?|weeks?|months?|y|yrs?|years?)", re.I)
_WORD = re.compile(r"[a-zµμ]+", re.I)
_NO_UNIT = frozenset("x of times plus minus per divided multiplied by the a an percent".split())
_WITH_UNITS = ("vol", "mass", "amount", "conc", "conc_mass")   # what is worked out in liters, grams, moles and their strengths
# A share in words: "a quarter of 12 = 3", and "half = 0.6" of what the last step came to.
_SHARE = re.compile(r"\b(?:(?P<many>\d+|two|three|four)\s+|an?\s+|one\s+)?(?P<of>hal(?:f|ves)|thirds?|quarters?|fifths?|eighths?|tenths?)\b(?:\s+of\b)?|"
                    r"\b(?P<times>twice|double|triple)\b(?:\s+of\b)?", re.I)
_OF_WHAT = {"hal": 2, "thi": 3, "qua": 4, "fif": 5, "eig": 8, "ten": 10}
_MANY = {"two": 2, "three": 3, "four": 4, "twice": 2, "double": 2, "triple": 3}
_OVER_OR_SHORT = re.compile(r"\b(?:short|shy|left|over|more|less|extra|spare|remain\w*|missing|another|too (?:much|little)|"
                            r"needs?|leaves?|enough|by)\b", re.I)
_ROUGHLY = r"\b(?:about|around|roughly|approximately|some|nearly|almost|close to|just (?:over|under)|a (?:bit|little|touch) (?:over|under|more than|less than))"

# A time of day, and what is added to it or taken off: "2:10 + 1 h 27 min 30 s", "8:00 AM - 7 h"
_CLOCK = r"\d{1,2}:\d\d(?::\d\d)?(?:\s*[ap]\.?m\b\.?)?|\d{1,2}\s*[ap]\.?m\b\.?"
_SO_LONG = r"(?:\d+(?:\.\d+)?\s*(?:hours?|hrs?|h|minutes?|mins?|min|m|seconds?|secs?|s)\b[\s,]*(?:and\s+)?)+(?:\d{1,2}(?![\w:.%]))?"   # ("1 h 27")
_WHAT_FOR = r"(?:(?:of |for |to )?[a-z]{3,}\s*){0,3}"   # "- 10 min walk", "- 1 hour for drying"
_A_CLOCK_SUM = re.compile(rf"\s*(?P<at>{_CLOCK})\s*(?P<more>(?:[+\-−–]\s*(?:\d{{1,2}}(?::\d\d){{1,2}}\s*|{_SO_LONG}{_WHAT_FOR}|\d+(?:\.\d+)?\s*(?![\w:.])))+)\s*", re.I)
_SO_OFTEN = re.compile(r"(\d+(?:\.\d+)?)\s*(?:[a-z]{3,}\s*)?[×✕✖·∙⋅*x]\s*(\d+(?:\.\d+)?)(?![\d:])", re.I)   # "+ 3 rinses × 5 min"
_IN_SIGNS = ((re.compile(r"\b(?:noon|midnight)\b", re.I), "12:00"), (re.compile(r"\bplus\b", re.I), "+"), (re.compile(r"\b(?:minus|less)\b", re.I), "-"))
_AT = re.compile(r"(?:(?:at|by|around|about|until|till|before|after|from|just|shortly|almost|nearly|roughly|exactly)\s+)*", re.I)
_BEGINS_WITH_A_CLOCK = re.compile(rf"\s*(?:(?:about|around|roughly|~|≈)\s*)?(?P<at>{_CLOCK})", re.I)
_LONG = {"h": 60.0, "m": 1.0, "s": 1 / 60}
# A length of time: "353 min", "5 h 53 min", "12.99 days". (A lone "m" is meters.)
_PART = r"\d[\d,]*(?:\.\d+)?\s*(?:weeks?|wks?|days?|d|hours?|hrs?|h|minutes?|mins?|seconds?|secs?|s)\b"
_A_LENGTH = re.compile(rf"{_PART}(?:[\s,]*(?:and\s+)?(?:{_PART}|\d+(?:\.\d+)?\s*m\b))*", re.I)
_LENGTHS = {"w": 10080.0, "d": 1440.0, **_LONG}
# "It's twenty to one", "6 in the evening": what times.every takes only behind an "at" (five to ten what?)
_AN_HOUR = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|1[0-2]|[1-9])"
_SAID_WITHOUT_AT = re.compile(
    rf"(?<!\bat )\b(?:(?:half|(?:a )?quarter|five|ten|twenty(?:[- ]five)?)(?: minutes)? (?:past {_AN_HOUR}\b|to {_AN_HOUR}\b"
    r"(?=\s*(?:$|[.,;:!?]|(?:in the|on|this|now|today|tonight|tomorrow|yesterday|and|when|so|but|then|already|[ap]\.?m)\b)))|"
    rf"{_AN_HOUR}(?: o'?clock)?(?= (?:in the (?:morning|afternoon|evening)|at night)\b))", re.I)
# ...and an hour alone: "it's five now", "booked from 5 on", "since two", "between 2 and 4". (Not "from 5 to 10 minutes".)
_ITS_END = r"(?=\s*(?:$|[.,;:!?](?!\d)|(?:and|so|but|when|now|already|sharp|today|tonight|tomorrow)\b))"
_BY_NOW = re.compile(rf"\b(?P<hour>{_AN_HOUR}|\d?\d:\d\d)(?: right)? (?:now|already)\b", re.I)   # (behind a time, times.every takes neither)
_AN_HOUR_ALONE = re.compile(rf"\b(?P<before>(?:it['’]?s(?: now)?|it is(?: now)?|after|since|from) )(?P<hour>{_AN_HOUR})(?=(?: on(?:wards?)?)?{_ITS_END[3:]}|"
                            rf"\b(?P<between>(?:between|from) )(?P<one>{_AN_HOUR})(?P<and> (?:and|to|till|until) )(?P<other>{_AN_HOUR}){_ITS_END}", re.I)
_DIAL = 12 * 60     # a clock's hands come round after so many minutes: AM or PM isn't gone over
_ANY_DAY = datetime(2026, 1, 1, 12)


@dataclass(frozen=True)
class Step:
    value: float       # what it is said to come to,
    unit: str          # ...in this unit ("": none, or none that this knows)
    made_of: str       # the sum of what it all began with, which comes to that

    @property
    def said(self) -> str:
        return f"{self.value:.12g} {self.unit}".strip()


@dataclass
class Working:
    """What the working comes to, step by step, and what it only claims to."""
    steps: list[Step] = field(default_factory=list)
    wrong: list[float] = field(default_factory=list)
    off: list[str] = field(default_factory=list)       # the steps that don't add up, as they stand there
    theirs: list[Step] = field(default_factory=list)   # the amounts in the question
    less: dict[float, tuple[Step, Step]] = field(default_factory=dict)   # what `behind` found to be one of them less another
    # Times of day, in minutes on the dial: those that stand anywhere in it or in the question, those it came to, and those
    # it only claims to have come to.
    clocks: list[float] = field(default_factory=list)
    came_to: list[float] = field(default_factory=list)
    wrong_clocks: list[float] = field(default_factory=list)
    right_clocks: list[float] = field(default_factory=list)   # those of `came_to` that are known to be right
    one_step: list[float] = field(default_factory=list)   # the times of day in the question, later and earlier by a length in it
    begins: str = ""   # the time of day the first of its sums with one begins at, as it stands there
    meant: dict[float, float] = field(default_factory=dict)   # what the sum behind one of `wrong_clocks` does come to, where that can only be one time

    def begins_elsewhere(self, now: datetime, theirs: str) -> tuple[str, str] | None:
        """(where it begins, what they gave), when its first sum begins at a time of day that is neither one of theirs nor
        now: "13:00 + 13.5 h", for "it's twenty to one and there are 13 and a half hours left" (2026-12-31)."""
        given = _their_clocks(theirs)
        at = _minutes(self.begins) if self.begins else 0.0
        if not self.begins or not given or min(_apart_by(at, g) for g in given) <= 1 or \
                _apart_by(at, (now.hour * 60 + now.minute) % _DIAL) <= 5:
            return None
        log.warning("the model's working begins at %s, which is no time of theirs", self.begins)
        return self.begins, " or ".join(dict.fromkeys(_on_the_dial(g) for g in given[-3:]))

    def moved_to_their_time(self, asked: str) -> bool:
        """For one that begins elsewhere: is that all that's wrong with it? They gave one time of day, and what it adds to its
        own is a length they gave. Then what it came to is moved by the difference: 13:00 + 13.5 h = 2:30 is 2:10 for somebody
        who said twenty to one. (Asked once more it began at 13:00 again, one time out of three: 2026-12-31.)"""
        given = _their_clocks(asked)
        if len(given) != 1 or not self.right_clocks:
            return False
        moved = [(c + given[0] - _minutes(self.begins)) % _DIAL for c in self.right_clocks]
        if not any(_apart_by(moved[-1], t) <= 1 for t in self.one_step):
            return False
        log.warning("...so what it came to is moved to %s", _on_the_dial(moved[-1]))
        self.came_to = [c for c in self.came_to if c not in self.right_clocks] + moved
        self.right_clocks, self.begins = moved, _on_the_dial(given[0])
        return True

    def behind(self, sentence: str) -> list[tuple[float, str]]:
        """The numbers in a sentence of the answer that the working arrived at, each with the sum it is made of, rounded as
        it is said there: "about 509 microliters" for 508.75."""
        found = []
        for value, code in quickparse.lab_quantities(sentence) if self.steps else ():
            made = next((m for step in reversed(self.steps) if (m := _as_said(value, code, step, sentence)) is not None), None)
            if made is None and _OVER_OR_SHORT.search(sentence):
                made = self._between(value, code, sentence)
            if made is not None:
                found.append((value, made))
        return found

    def _between(self, value: float, code: str, sentence: str) -> str | None:
        """What it comes to and what they have, one less the other: "you're about 18 milliliters short", after 14 × 12 =
        168 ml, of somebody with 150. That last step it takes without writing it down."""
        for i, step in reversed(list(enumerate(self.steps))):
            for its in (*self.theirs, *reversed(self.steps[:i])):   # ("the 24-well plate, by 2.4 milliliters")
                if its.unit and (not step.unit or quickparse.measure(step.unit)[0] == quickparse.measure(its.unit)[0]):
                    size = quickparse.measure(its.unit)[1] / quickparse.measure(step.unit or its.unit)[1]
                    a, b = step.made_of, _times(its.made_of, size)
                    first = (sums.evaluate(a) or 0) >= (sums.evaluate(b) or 0)
                    less = f"({a}) - ({b})" if first else f"({b}) - ({a})"
                    if (made := _as_said(value, code, Step(value, step.unit or its.unit, less), sentence)) is not None:
                        self.less[value] = (step, its)
                        return made
        return None

    def spelled_out(self, inside: str, theirs: set[float]) -> str:
        """A sum in the answer with each result of the working in it as what that was made of: "36 * 1.1"."""
        out = _ANY_NUMBER.sub(lambda m: self._as_made(m[0], theirs), inside) if self.steps else inside
        return out if out == inside or sums.made_of(out) is not None else inside

    def tells_another_time(self, sentence: str) -> bool:
        """Whether a sentence names a time of day, and none that its working came to or that was there before: "around
        twenty-two minutes past three", after 2:10 + 1 h 27 min 30 s = 3:37:30."""
        if not (self.came_to or self.wrong_clocks):
            return False
        most = 5.0 if re.search(rf"{_ROUGHLY}|\bjust (?:before|after)\b|\bshortly (?:before|after)\b", sentence, re.I) else 1.0
        return any(not any(_apart_by(said, c) <= most for c in (*self.came_to, *self.clocks))
                   or any(_apart_by(said, w) < 1 for w in self.wrong_clocks) for said in _clocks_in(sentence))

    def at_odds(self, sentence: str) -> tuple[str, str] | None:
        """(the time of day it worked out, the one it says), where the second is no slip in reading a clock: it is what one of
        their times comes to with a length they gave. "Leave by 5:20", after 4:45 + 40 min = 5:25, to somebody with 40 minutes
        to go to a shop that closes at six: that was right, and Puck put the 5:25 in its place (2026-12-31)."""
        if not self.right_clocks or not self.tells_another_time(sentence):
            return None
        said = next((c for c in _clocks_in(sentence) if any(_apart_by(c, t) <= 1 for t in self.one_step)), None)
        return None if said is None else (_on_the_dial(self.right_clocks[-1]), _on_the_dial(said))

    def leaves_out_when(self, asked: str, sentence: str) -> bool:
        """They ask when, the working came to a time of day, and what is said has none, nor in how long that is: "You can leave
        now, with 35 minutes to spare.", behind 6:00 - 40 min = 5:20, to somebody who has to know the latest (2026-12-31)."""
        return bool(self.right_clocks and _ASKS_WHEN.search(asked) and not _clocks_in(sentence)
                    and not (_FROM_NOW.search(sentence) and _lengths_in(sentence)))

    def put_right(self, sentence: str) -> None:
        """For one that is off by the same when it was asked for again: where that is a single time of day, and what the answer
        says, the calculator's own takes its place (on_time). "Noon minus 1 hour drying minus 40 minutes pouring = 10:40", twice,
        and then Puck wouldn't say anything at all (2026-12-31)."""
        said = _clocks_in(sentence)
        if self.wrong or len(self.off) != 1 or len(self.wrong_clocks) != 1 or self.wrong_clocks[0] not in self.meant or \
                not said or any(_apart_by(c, self.wrong_clocks[0]) > 1 for c in said):
            return
        wrong = self.wrong_clocks.pop()
        self.off, self.clocks = [], [c for c in self.clocks if _apart_by(c, wrong) > 1]
        self.came_to.append(self.meant[wrong])
        self.right_clocks.append(self.meant[wrong])

    def on_time(self, sentence: str) -> str:
        """The sentence with the time of day that was worked out in the place of another: "At 3:37." for "At twenty-two minutes
        past three."."""
        if not self.right_clocks or not self.tells_another_time(sentence) or self.at_odds(sentence):
            return sentence
        text = _noon_as_twelve(sentence)
        named = [w for w in times.every(text, _ANY_DAY) if w.pieces.get("clock") is not None]
        clock = _on_the_dial(self.right_clocks[-1])
        if len(named) == 1:
            phrase = text[named[0].start:named[0].end]
            ends = re.search(r"(?:[ap]\.\s?m\b\.?|[ap]m\b)?(?P<ends>[\s.,;:!?]*)$", phrase, re.I)["ends"]
            right = f"{text[:named[0].start]}{_AT.match(phrase)[0]}{clock}{ends}{text[named[0].end:]}"
            right += "" if right.rstrip()[-1:] in ".,;:!?" else "."
        elif not any(_apart_by(said, c) <= 1 for said in _clocks_in(text) for c in self.clocks):
            right = f"At {clock}."   # ("At twenty-five to four, at half past three.": no part of that is worth keeping)
        else:
            return sentence
        log.warning("the model said another time than it had worked out (%r): saying %r", sentence, right)
        return right

    def _as_made(self, number: str, theirs: set[float], unit: str = "") -> str:
        value = float(number.replace(",", ""))
        if not any(_same(value, n) for n in theirs):
            for step in reversed(self.steps):
                if _same(value, step.value) and (not unit or not step.unit or unit == step.unit):
                    return f"({step.made_of})"
        return number


def _as_said(value: float, code: str, step: Step, sentence: str) -> str | None:
    """The sum behind an amount in the answer when it is what this step came to, or None."""
    made = step.made_of
    if step.unit and step.unit != code:   # (0.0396 liters, said as 39.6 milliliters)
        (kind, size), (its_kind, its_size) = quickparse.measure(code), quickparse.measure(step.unit)
        if kind != its_kind:
            return None
        made = _times(made, its_size / size)
    exact = sums.evaluate(made)
    if exact is None or not exact:
        return made if exact == value else None
    if _same(exact, value):
        return made
    off = abs(value - exact) / abs(exact)
    if off > 0.005 and not (off <= 0.025 and re.search(rf"{_ROUGHLY} {re.escape(sums.spoken(value))}(?![\d.]*\d)", quickparse.normalize(sentence), re.I)):
        return None
    places = next((n for n in range(6, -4, -1) if _same(sums._round(exact, n), value)), None)
    return None if places is None else f"round({made}, {places})"


def read(text: str, question: str = "") -> Working:
    """The working of an answer to `question`, whose own numbers stay as they are."""
    done, theirs = Working(), quickparse.numbers_in(question) if question else set()
    done.theirs = [Step(v, code, f"{v:.12g}") for v, code in quickparse.lab_quantities(question)] if question else []
    done.clocks = _clocks_in(question)
    done.one_step = _in_one_step(question) if question else []
    text = sums.MARK.sub(lambda m: f"{m[1]} = {sums.work_out(m[1]) or '?'}", text)   # (a sum for Puck, where only it reads it)
    last = began = ""   # what the last step came to, and what it began with
    for piece in _APART.split(text):
        if last and _GOES_ON.match(piece) and _IS.search(piece):
            # ("4 pm + 16 h = 8 am, + 18 h = 10 am": or both from the same start)
            on, anew = (f"{it} {piece.strip()}" for it in (last, began))
            piece = anew if began and _is_off(on, theirs, done) and not _is_off(anew, theirs, done) else on
        elif (starts := _STARTS_WITH.match(piece)) is not None:
            began = starts["it"].strip()
        sides = _IS.split(piece)   # (what is on each side, and the signs between them)
        done.clocks += _clocks_in(sides[0])
        _go_over_all(sides, theirs, done)
        if len(sides) > 2:
            clock, said = _BEGINS_WITH_A_CLOCK.match(sides[-1]), _COMES_TO.match(sides[-1])
            last = clock["at"] if clock else f"{said['n']} {_unit_behind(sides[-1], said)}".strip() if said else ""
    if done.off:
        log.warning("the model's working doesn't add up (%s): %s", "; ".join(done.off), text[:200])
    return done


def _go_over_all(sides: list[str], theirs: set[float], done: Working) -> None:
    for i in range(0, len(sides) - 2, 2):
        before = len(done.wrong) + len(done.wrong_clocks)
        _go_over_a_time(sides[i], sides[i + 2], done)
        try:
            _go_over(sides[i], sides[i + 2], sides[i + 1] == "≈", theirs, done)
        except (ValueError, ArithmeticError):   # (a number too long to be one)
            log.debug("couldn't read a step of the working: %r", sides[i][-80:])
        if len(done.wrong) + len(done.wrong_clocks) > before:
            done.off.append(f"{sides[i].strip()[-80:]} = {sides[i + 2].strip()[:40]}")


def _is_off(piece: str, theirs: set[float], done: Working) -> bool:
    """Whether a step of it wouldn't add up, on a copy of what is known so far."""
    tried = Working(steps=[*done.steps], theirs=done.theirs)
    _go_over_all(_IS.split(piece), theirs, tried)
    return bool(tried.off)


def _go_over(left: str, right: str, roughly: bool, theirs: set[float], done: Working) -> None:
    """One step: what it comes to goes to `done`, as one that holds or as one that doesn't. What can't be told (another
    unit on the other side, a time of day) goes nowhere."""
    left = _in_figures(_BY.sub("* ", _LEADS_IN.sub("", left)), done)
    if (said := _COMES_TO.match(right)) is None or not re.search(r"\d", left) or _A_CLOCK.search(left) or _A_CLOCK.search(right):
        return
    value, places = float(said["n"].replace(",", "")), len(said["n"].partition(".")[2])
    unit, behind = _unit_behind(right, said), right[said.end():]
    a_sum = _SIGN.search(left) is not None
    if (a_sum or _A_LENGTH.fullmatch(left.strip())) and _another_length(left, right, roughly or bool(said["about"])):
        done.wrong.append(value)
        return
    if not a_sum and (not unit or [quickparse.measure(a.code)[0] for a in _amounts(_plain(left))] != [quickparse.measure(unit)[0]]):
        return   # ("x = 36", "a box = 96 tips"; but "10,000 ug = 10 mg")
    if (more := _SIGN.search(behind)) is not None and not behind[:more.start()].strip():
        return   # ("= 3 × 4": not what it comes to, but another way to put it)
    if any(_same(float(n.replace(",", "")), w) for n in _ANY_NUMBER.findall(left) for w in done.wrong if w not in theirs):
        done.wrong.append(value)   # (right or not, it is made of one that is wrong)
        return
    in_one = _in_one_size(left, theirs, done) if unit else None
    ways = []   # (in numbers alone, as it stands; and with every amount in liters and grams, for units of two sizes)
    if a_sum and not sums._mixed_units(left):
        ways.append(_EACH.sub(" ", _ANY_NUMBER.sub(lambda m: done._as_made(m[0], theirs), left)))
    if in_one is not None:
        ways.append(_times(in_one[0], 1 / quickparse.measure(unit)[1]))
    read = False
    for way in ways:
        if (made := sums._prepared(way)) is None or (v := sums.evaluate(made)) is None:
            continue
        if _comes_to(v, value, places, bool(unit), roughly or bool(said["about"])):
            if sums.made_of(made) is not None:   # (too long a sum would count as made of nothing, and so of nothing wrong)
                done.steps.append(Step(value, unit, made))
            return
        read = True
    word, words = _WORD.match(behind.strip()), {w.lower() for w in _WORD.findall(left)} - _NO_UNIT
    alike = word is None or word[0].lower() in words or not words and not _A_TIME.fullmatch(word[0])
    if read and not _a_range(left) and (alike or in_one is not None and not in_one[1]):
        done.wrong.append(value)


# "12:07 + 15 min (3×5) = 12:22": what the 15 are made of, and not 15 more. (It turned down a right answer, 2026-12-31.)
_AN_ASIDE = re.compile(r"(?<=[\w%.])\s*\([^()]*\)")


def _go_over_a_time(left: str, right: str, done: Working) -> None:
    """One step that comes to a time of day: "2:10 + 1 h 27 min 30 s = 3:37:30", "noon minus 35 min packing = 11:25"."""
    for words, sign in _IN_SIGNS:
        left, right = words.sub(sign, left), words.sub(sign, right)
    left = _AN_ASIDE.sub(" ", left)
    left = _SO_OFTEN.sub(lambda m: f"{float(m[1]) * float(m[2]):g}", left)
    left = left if re.search(r"[-−–]\s*\(", left) else re.sub(r"[()]", "", left)
    if (at := _BEGINS_WITH_A_CLOCK.match(right)) is None:
        return
    said = _minutes(at["at"])
    if (m := _A_CLOCK_SUM.search(left)) is not None and not left[m.end():].strip():
        done.begins = done.begins or m["at"].strip()
        more = re.sub(r"(\d{1,2}):(\d\d)(?::(\d\d))?", lambda m: f"{m[1]} h {m[2]} min {m[3] or 0} s", m["more"])   # ("+ 1:27:30")
        lengths = [((1 if sign == "+" else -1) * float(n), u.lower()) for sign, long in re.findall(r"([+\-−–])\s*([^+\-−–]+)", more)
                   for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*([hms])?", long, re.I)]
        ends = [_minutes(m["at"])]   # (where it can end: a number without a unit is minutes, or hours, "8:00 + 2 + 30")
        for n, unit in lengths:
            ends = [end + n * _LONG[u] for end in ends for u in unit or "mh"][:64]
        if min(_apart_by(end, said) for end in ends) > 1:
            done.wrong_clocks.append(said)
            if len({round(end) % _DIAL for end in ends}) == 1:
                done.meant[said] = ends[0] % _DIAL
            return
        done.right_clocks.append(said)
    done.came_to.append(said)


def _a_range(text: str) -> bool:
    """"10-15 ml": from one to the other. ("243-212" goes down: one less the other.)"""
    return any(float(b.replace(",", "")) > float(a.replace(",", "")) for a, b in re.findall(rf"({_A_NUMBER})[-–]({_A_NUMBER})", text))


def _another_length(left: str, right: str, roughly: bool) -> bool:
    """Whether a step that comes to a length of time comes to another one: "300 / 0.85 = 255 min", "255 min = 4 h 30 min".
    What the numbers alone come to may be in any unit: 300 ml at 0.85 ml a minute are 353 minutes, and 5.9 hours."""
    said = _A_LENGTH.match(right.lstrip(" ~≈"))
    if said is None or _a_range(left):
        return False

    def parts(text: str) -> list[tuple[float, float, int]]:
        return [(float(n.replace(",", "")), _LENGTHS[u[0].lower()], len(n.partition(".")[2]))
                for n, u in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*([a-z])", text, re.I)]
    minutes, (_, unit, places) = sum(n * size for n, size, _ in parts(said[0])), parts(said[0])[-1]
    in_minutes = _A_LENGTH.sub(lambda m: f"({sum(n * size for n, size, _ in parts(m[0])):.12g})", left)
    came = [(sums.evaluate(made), sizes) for way, sizes in ((in_minutes, (1.0,)), (left, _LENGTHS.values()))
            if (made := sums._prepared(_EACH.sub(" ", way))) is not None]
    found = [v * size for v, sizes in came if v is not None for size in sizes]
    most = max((0.05 if roughly else 0.01) * minutes, 0.5000001 * 10 ** -places * unit)
    return bool(found) and all(abs(v - minutes) > most for v in found)


def _minutes(clock: str) -> float:
    """"3:37:30", "8 AM": where the hands are, in minutes since twelve."""
    h, m, s = (*(int(n) for n in re.findall(r"\d+", clock)), 0, 0)[:3]
    return (h * 60 + m + s / 60) % _DIAL


def _clocks_in(text: str) -> list[float]:
    """The times of day in a text, as people say them: "twenty to four", "3:37", "twenty past midnight"."""
    return [float((c.hour * 60 + c.minute) % _DIAL) for w in times.every(_noon_as_twelve(text), _ANY_DAY)
            if (c := w.pieces.get("clock")) is not None]


_FROM_NOW = re.compile(r"\b(?:in|within|after|from now)\b", re.I)
_ASKS_WHEN = re.compile(r"\b(?:when(?:'?s)?|what time|how late|(?:the )?latest|by when)\b", re.I)


def _their_clocks(text: str) -> list[float]:
    """...and as they say them of now, or of a shop: "it's a quarter to five", "they close at six"."""
    text = _SAID_WITHOUT_AT.sub(r"at \g<0>", _BY_NOW.sub(r"\g<hour>,", _noon_as_twelve(text)))
    return _clocks_in(_AN_HOUR_ALONE.sub(lambda m: f"{m['before']}at {m['hour']}," if m["hour"] else
                                         f"{m['between']}at {m['one']},{m['and']}at {m['other']},", text))


# Lengths as they are typed, in the words the timers read: "2h25", "13 hours 30 left", "13:30 to go"
_AS_TIMERS_SAY = (
    (re.compile(r"\b(\d{1,3}):(\d\d)(?= (?:left|to go|remaining|long|more)\b)"), r"\1 hours \2 minutes"),
    (re.compile(r"\b(\d+) ?(?:h|hrs?|hours?) ?(?:and )?(\d{1,2})\b(?! ?(?:h|hrs?|hours?|m|mins?|minutes?|s|secs?|seconds?)\b|[:.]?\d| ?%)"), r"\1 hours \2 minutes"),
    (re.compile(r"\b(\d+(?:\.\d+)?) ?h(?=\b|\d)"), r"\1 hours "), (re.compile(r"\b(\d+(?:\.\d+)?) ?m\b"), r"\1 minutes"))


def _lengths_in(text: str) -> list[float]:
    """The lengths of time in it, in minutes."""
    from . import commands   # (the timers read every way there is to say one)
    text = quickparse.normalize(text.lower())
    for typed, said in _AS_TIMERS_SAY:
        text = typed.sub(said, text)
    return [d.seconds / 60 for d in commands._durations(re.sub(r"\s+", " ", text))]


def _in_one_step(question: str) -> list[float]:
    """Each time of day in it, later and earlier by each length of time in it, and by all of those together."""
    lengths = _lengths_in(question)
    return [(at + way * long) % _DIAL for at in _their_clocks(question) for long in {*lengths, sum(lengths)} if long for way in (1, -1)]


def _on_the_dial(minutes: float) -> str:
    return f"{int(minutes) // 60 or 12}:{int(minutes) % 60:02d}"


def _noon_as_twelve(text: str) -> str:
    return re.sub(r"\b(past|after|to|before)\s+(?:midnight|noon)\b", r"\1 twelve", text, flags=re.I)


def _apart_by(a: float, b: float) -> float:
    return min((a - b) % _DIAL, (b - a) % _DIAL)


def _in_figures(left: str, done: Working) -> str:
    """The shares in it as a sum has them: "a quarter of 12" is (1 / 4) * 12, "half" half of what the last step came to."""
    if not _SHARE.search(left):
        return left

    def as_sum(m: re.Match) -> str:
        if m["times"]:
            return f" {_MANY[m['times'].lower()]} * "
        many = (m["many"] or "1").lower()
        return f" ({_MANY.get(many, many)} / {_OF_WHAT[m['of'][:3].lower()]}) * "
    out = _SHARE.sub(as_sum, left)
    return out + f"{done.steps[-1].value:.12g}" if out.rstrip().endswith("*") and done.steps else out


def _comes_to(v: float, said: float, places: int, an_amount: bool, roughly: bool) -> bool:
    """Whether a step is said to come to what it does, as rounded as it is written. A count may be rounded to a whole one
    either way (2.5 runs are 3, and 2 full ones), an amount may not."""
    off = abs(v - said)
    return off <= (0.05 if roughly else 0.005) * abs(v) or places > 0 and off <= 0.5000001 * 10 ** -places or \
        not an_amount and places == 0 and off < 1


def _plain(text: str) -> str:
    return quickparse.normalize(quickparse.as_units(text)).lower()


def _amounts(plain: str) -> list[quickparse.Qty]:
    """The amounts in a text (as _plain has it) that an answer is guarded for, in order."""
    found = quickparse._quantities(plain)
    for m in quickparse._EXTRA_UNITS.finditer(plain):
        if not any(q.start < m.end() and m.start() < q.end for q in found):
            code = next(k for k, v in m.groupdict().items() if v)
            found.append(quickparse.Qty(float(m[1]), quickparse.measure(code)[0], code, m.start(), m.end()))
    return sorted((q for q in found if quickparse.measure(q.code)[0] in _WITH_UNITS), key=lambda q: q.start)


def _unit_behind(right: str, said: re.Match) -> str:
    """The unit of the number a step comes to, if it has one that an answer is guarded for."""
    first = next(iter(_amounts(_plain(right[said.start('n'):]))), None)
    return first.code if first is not None and first.start == 0 else ""


def _in_one_size(left: str, theirs: set[float], done: Working) -> tuple[str, bool] | None:
    """The sum with each amount in liters, grams, moles or their strengths, and whether a number without a unit is left in
    it; None without an amount."""
    t, out, at, bare = _plain(left), "", 0, False
    amounts = _amounts(t)
    if not amounts:
        return None

    def between(piece: str) -> str:
        nonlocal bare
        bare = bare or _ANY_NUMBER.search(piece) is not None
        return _EACH.sub(" ", _ANY_NUMBER.sub(lambda m: done._as_made(m[0], theirs), piece))
    for q in amounts:
        out += between(t[at:q.start]) + _times(done._as_made(f"{q.value:.12g}", theirs, q.code), quickparse.measure(q.code)[1])
        at = q.end
    return out + between(t[at:]), bare


def _times(made: str, factor: float) -> str:
    return made if factor == 1 else f"(({made}) * {factor:.12g})"


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
