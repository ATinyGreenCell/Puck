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

And the answer is held against it: one with a number that is neither in the working nor in the question, or with a yes that
goes against it, is asked for once more, and then believed (says_another, contradicts; 2027-01-01). Unless it is a number of the very things
that Puck counted, or a yes that its sum denies: then what Puck's own sum came to is said (as_it_counted). "Four boxes." stood behind
ceil(400 / 96), twice, and went out.
"""

from __future__ import annotations

import itertools
import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from . import labcalc, quickparse, sums, times

log = logging.getLogger(__name__)

# Where a step ends: "24 - 5 - 7 = 12; 12 - 3 = 9, so nine". (Not the comma of 1,000, nor the point of 2.5.)
_APART = re.compile(r"[;\n→⇒]|[-=]>|,(?!\d{3}(?!\d))|\.(?=\s|$)|\b(?:so|then|and|but|hence|thus|because|while)\b", re.I)
_IS = re.compile(r"(?<![<>!=≠])([=≈])(?!=)")
# "16 + 2 = 18 reactions, plus 1 extra = 19", "= 360 ul, + 10% = 396 ul": it goes on from what the last step came to.
_GOES_ON = re.compile(r"\s*(?:[+*/×✕✖·∙⋅÷]|[-−–](?=\s*\d)|(?:plus|minus|times|less|divided by|multiplied by)\b)", re.I)
_A_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_STARTS_WITH = re.compile(r"\s*(?P<it>[^=≈+*/×✕✖·∙⋅÷\d]*\d[^=≈+*/×✕✖·∙⋅÷]*?)\s*(?:[+*/×✕✖·∙⋅÷]|[-−–](?=\s*\d))")
_COMES_TO = re.compile(rf"\s*(?P<about>about|roughly|around|approx(?:imately|\.)?|nearly|almost|~|≈)?\s*(?:only|just|exactly)?\s*"
                       rf"(?P<n>-?{_A_NUMBER})", re.I)
_ANY_NUMBER = re.compile(rf"(?<![\w.,]){_A_NUMBER}(?![\w.]*\d)")
_BY = re.compile(r"(?<=[\s\d)])x(?=\s*[\d(])", re.I)   # "5 plates x 20 mL"
_FOLD = re.compile(r"(?<=\d)x\b", re.I)   # "50 µl × 1x / 10x"
_SIGN = re.compile(r"[+*/×✕✖·∙⋅÷^]|(?<=[\d\s)a-zµμ%])[-−–](?=\s*[\d(])|"
                   r"\b(?:times|plus|minus|divided by|multiplied by)\b|%\s*of\b|\bpercent of\b", re.I)
_EACH = re.compile(r"/\s*[a-zµμ]+\b", re.I)   # "2 ml/well": what it is per is the sum's business, as "per well" is (sums._WORDS)
# What stands in front of a sum in the same breath: "10x in 50 µL needs 50 / 10 = 5 µL"
_LEADS_IN = re.compile(r"^.*(?:\b(?:needs?|takes?|makes?|gives?|leaves?|is|are|was|were|it'?s|that'?s|be|for|to|in|into|as|at|with|from|"
                       r"if|total|each|have|has|had|used?|want|left)\b|:(?!\d))", re.I | re.S)
# Times and days, which aren't sums of the numbers they are written with
_A_CLOCK = re.compile(r"\d:\d\d|\d\s*[ap]\.?m\b|\bo'?clock\b|\bnoon\b|\bmidnight\b|"
                      r"\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b|"
                      r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|"
                      r"nov(?:ember)?|dec(?:ember)?)\b", re.I)   # (whole words: a "margin" of ten percent was a day in March, 2027-01-01)
_A_TIME = re.compile(r"(?:s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?|w|wks?|weeks?|months?|y|yrs?|years?)", re.I)
_WORD = re.compile(r"[a-zµμ]+", re.I)
_NO_UNIT = frozenset("x of times plus minus per divided multiplied by the a an percent".split())
_WITH_UNITS = ("vol", "mass", "amount", "conc", "conc_mass")   # what is worked out in liters, grams, moles and their strengths
_A_DILUTION = re.compile(r"(?<![\w.:,])(?:1|one) ?(?:to|in|:) ?(?P<n>\d{1,6})(?![\w:]*\d|\.\d)(?! (?:to|minutes?|hours?|o'?clock))", re.I)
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
_SO_LONG = r"(?:\d+(?:\.\d+)?\s*(?:hours?|hrs?|h|minutes?|mins?|min|m|seconds?|secs?|s)(?![a-z])[\s,]*(?:and\s+)?)+(?:\d{1,2}(?![\w:.%]))?"   # ("1 h 27", "1h10m")
_WHAT_FOR = r"(?:(?:of |for |to )?[a-z]{3,}\s*){0,3}"   # "- 10 min walk", "- 1 hour for drying"
_A_CLOCK_SUM = re.compile(rf"\s*(?P<at>{_CLOCK})\s*(?P<more>(?:[+\-−–]\s*(?:\d{{1,2}}(?::\d\d){{1,2}}\s*|{_SO_LONG}{_WHAT_FOR}|\d+(?:\.\d+)?\s*(?![\w:.])))+)\s*", re.I)
_SO_OFTEN = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*(?:[a-z]+\s*)?[×✕✖·∙⋅*x]\s*(\d+(?:\.\d+)?)(?![\d:])", re.I)   # "+ 3 rinses × 5 min", "+ 15 min × 3"
_IN_SIGNS = ((re.compile(r"\b(?:noon|midnight)\b", re.I), "12:00"), (re.compile(r"\bplus\b", re.I), "+"), (re.compile(r"\b(?:minus|less)\b", re.I), "-"))
_AT = re.compile(r"(?:(?:at|by|around|about|until|till|before|after|from|just|shortly|almost|nearly|roughly|exactly)\s+)*", re.I)
_BEGINS_WITH_A_CLOCK = re.compile(rf"\s*(?:(?:about|around|roughly|~|≈|(?:the )?next (?:day|morning),?|tomorrow)\s*(?:at\s+)?)?(?P<at>{_CLOCK})", re.I)
_LONG = {"h": 60.0, "m": 1.0, "s": 1 / 60}
# A length of time: "353 min", "5 h 53 min", "12.99 days". (A lone "m" is meters.)
_PART = r"(?<!\d)\d[\d,]*(?:\.\d+)?\s*(?:weeks?|wks?|days?|d|hours?|hrs?|h|minutes?|mins?|seconds?|secs?|s)(?![a-z])"
_A_LENGTH = re.compile(rf"{_PART}(?:[\s,]*(?:and\s+)?(?:{_PART}|\d+(?:\.\d+)?\s*m\b))*", re.I)
_LENGTHS = {"w": 10080.0, "d": 1440.0, **_LONG}
_SO_MUCH = re.compile(r"\b(?:need|want|have|has|got|used?|took|takes?|only)(?: (?:about|only|just|exactly|at least))? (\d+(?:\.\d+)?)"
                      r"(?=\s*(?:$|[,.;:?!](?!\d)|(?:and|is|are|so|but|of(?! (?:the|my|our|them|these|those)\b)|for|from|will|do|does|can|to|now|left)\b))", re.I)
_SO_LONG_THEY_SAID = re.compile(r"(?<![\d.:])(\d+(?:\.\d+)?)[\s-]?(weeks?|days?|hours?|hrs?|h|minutes?|mins?|seconds?|secs?|s)\b", re.I)
_A_RATE = re.compile(r"(?<![\d.:])(\d+(?:\.\d+)?) ?(?!to\b|in\b)[a-zµμ]+(?: (?!in\b|for\b)[a-zµμ]+)? ?(?:/|\b(?:a|an|per|every|each)\b) ?(seconds?|secs?|s|minutes?|mins?|min|hours?|hrs?|h|days?|weeks?)\b", re.I)
_FROM_TO = re.compile(rf"(?P<a>{_CLOCK})\s*(?:[-−–]|to|until|till)\s*(?P<b>{_CLOCK})\s*$", re.I)
# What a working writes that isn't read as the sum it is, and that sum. Unread, a right answer was held back ("18 wells at 2 ml =
# 36 ml"), and a wrong one went through: "10^4 × 50 = 5×10^6 cells" (2027-01-01).
_A_COUNTED = (r"\d+ (?!\w*(?:lit(?:er|re)s?|grams?|molar|moles?)\b|"   # "18 wells", and no amount nor length
              r"(?:hours?|hrs?|min(?:ute)?s?|sec(?:ond)?s?|days?|weeks?|months?|percent|parts?|times|rpm|mol)\b)[a-z]{3,}")
_OF_EACH = r"(?:each|apiece|(?:per|a) (?:plate|well|tube|flask|dish|reaction|rxn|sample|column|bottle|pot|tray|lane|strip|jar|vial|prep|cuvette|slide|culture|mouse|plant|one))\b"
_IN_FIGURES = {"thousand": 3, "million": 6, "billion": 9}
_IT_MEANS = (
    (re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?:e([+-]?\d{1,2})|\s*(thousand|million|billion))(?![\w.]*\d|[a-z])", re.I),
     lambda m: format(Decimal(m[1]).scaleb(int(m[2] or _IN_FIGURES[m[3].lower()])), "f")),
    (re.compile(r"(?<=[=≈(])(\s*)[−–](?=\d)"), r"\1-"), (re.compile(r"(?<=[\d)])\s*²"), "^2"), (re.compile(r"(?<=[\d)])\s*³"), "^3"),
    (re.compile(r"\(\s*[x×*]\s*(\d+)\s*\)", re.I), r"× \1"),   # "15 min (×3)"
    (re.compile(r"(?<=[\w%.]) \([^()=≈]*\)"), ""),             # "36 × 1.1 (10% extra)": what that is, and not more of it
    (re.compile(r"(\d ?h(?:ou)?(?:rs?)?),? and (?=\d)", re.I), r"\1 "),
    (re.compile(r"(\d ?h(?:ou)?(?:rs?)?) ?(\d{1,2}(?:\.\d+)?)(?=\s*(?:$|[=≈;,)+\n→−–-]|\.(?!\d)))", re.I), r"\1 \2 min"),   # "1 h 45"
    (re.compile(r"\b(?:with|and) (?=\d+(?:\.\d+)? ?(?:%|percent) (?:extra|more|spare|margin|overage|excess|on top)\b)", re.I), "+ "),
    (re.compile(rf"\b({_A_COUNTED}) (?:at|of|with) (?=\d+(?:\.\d+)? ?(?:[munµμ]?[lg]|(?:micro|milli|nano)?(?:lit(?:er|re)|gram)s?)\b)", re.I), r"\1 × "),
    (re.compile(r"(?<![\d:])1:\d+(?:\s*[×x*]\s*1:\d+)+(?:\s*=\s*1:\d+)?"), lambda m: m[0].replace(":", "/")),   # "1:10 × 1:5 = 1:50"
    (re.compile(rf"\b({_A_COUNTED}),? (?:and )?(?=\d+ [a-z]{{3,}} {_OF_EACH})", re.I), r"\1 × "),   # "3 plates, 6 wells each, 2 ml each = 36 ml"
    (re.compile(rf"\b({_A_COUNTED})(?: {_OF_EACH})?,? (?:and )?(?=\d+(?:\.\d+)? ?(?:[munµμ]?[lg]|(?:micro|milli|nano)?(?:lit(?:er|re)|gram)s?) {_OF_EACH})", re.I), r"\1 × "),   # "12 plates, 25 ml each = 300 ml"
    (re.compile(rf"\b(\d+(?:\.\d+)? ?(?:[munµμ]?[lg]|(?:micro|milli|nano)?(?:lit(?:er|re)|gram)s?)) {_OF_EACH},? (?:and |for )?(?:(\d+) of (?:them|those|these)\b|({_A_COUNTED}))", re.I),
     lambda m: f"{m[1]} × {m[2] or m[3]}"),   # "25 ml per plate, 12 plates", "15 µl each for 96 wells"
    (re.compile(rf"({_CLOCK})\s*(?:→|->)\s*(?={_CLOCK}\s*=)", re.I), r"\1 to "),
    (re.compile(r"(?<![\d/.])(\d+) ?/ ?(\d+) of (?=\d)", re.I), r"(\1 / \2) × "), (re.compile(r"(?<![\d:])1:(\d+) (?:of|in) (?=\d)", re.I), r"(1 / \1) × "),
    (re.compile(r"(?<![\w.,])(\d[\d,]*(?:\.\d+)? ?[munµμ]?[lg]) per (\d[\d,]*(?:\.\d+)? ?k?[munµμ]?[lg])\b", re.I), r"(\1 / \2)"))
# "It's twenty to one", "6 in the evening": what times.every takes only behind an "at" (five to ten what?)
_AN_HOUR = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|1[0-2]|[1-9])"
_SAID_WITHOUT_AT = re.compile(
    rf"(?<!\bat )(?<!\btwenty[- ])\b(?:(?:half|(?:a )?quarter|five|ten|twenty(?:[- ]five)?)(?: minutes)? (?:past {_AN_HOUR}\b|to {_AN_HOUR}\b"
    r"(?=\s*(?:$|[.,;:!?]|(?:in the|on|this|now|today|tonight|tomorrow|yesterday|and|when|so|but|then|already|[ap]\.?m)\b)))|"
    rf"{_AN_HOUR}(?: o'?clock)?(?= (?:in the (?:morning|afternoon|evening)|at night)\b))", re.I)
# ...and an hour alone: "it's five now", "booked from 5 on", "since two", "between 2 and 4". (Not "from 5 to 10 minutes".)
_ITS_END = r"(?=\s*(?:$|[.,;:!?](?!\d)|(?:and|so|but|when|now|already|sharp|today|tonight|tomorrow)\b))"
_BY_NOW = re.compile(rf"\b(?P<hour>{_AN_HOUR}|\d?\d:\d\d)(?: right)? (?:now|already)\b", re.I)   # (behind a time, times.every takes neither)
_AN_HOUR_ALONE = re.compile(rf"\b(?P<before>(?:it['’]?s(?: now)?|it is(?: now)?|after|since|from) )(?P<hour>{_AN_HOUR})(?=(?: on(?:wards?)?)?{_ITS_END[3:]}|"
                            rf"\b(?P<between>(?:between|from) )(?P<one>{_AN_HOUR})(?P<and> (?:and|to|till|until) )(?P<other>{_AN_HOUR}){_ITS_END}", re.I)
_DIAL = 12 * 60     # a clock's hands come round after so many minutes: AM or PM isn't gone over, but where both have one (on_time)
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
    left_out: str = ""   # an amount of theirs that isn't in it, where they ask whether all of them together have some strength
    undiluted: str = ""  # ...or a dilution of theirs, whatever they ask
    mixed: tuple[str, str] | None = None   # two amounts of theirs in units of another size, one divided by the other as they stand
    given: set[float] = field(default_factory=set)     # the numbers in the question
    asked: str = ""    # ...and the question
    theirs: list[Step] = field(default_factory=list)   # ...its amounts
    per: list[Step] = field(default_factory=list)      # ...and its "200,000 cells per milliliter": what that is divided by is in those
    less: dict[float, tuple[Step, Step]] = field(default_factory=dict)   # what `behind` found to be one of them less another
    # Times of day, in minutes on the dial: those that stand anywhere in it or in the question, those it came to, and those
    # it only claims to have come to.
    long: set[tuple[float, str]] = field(default_factory=set)   # the lengths of time in the question, as they stand there: (90, "s")
    rates: dict[float, str] = field(default_factory=dict)       # ...and what goes by the minute: {250: "m"} for "250 mikes a minute"
    clocks: list[float] = field(default_factory=list)
    came_to: list[float] = field(default_factory=list)
    wrong_clocks: list[float] = field(default_factory=list)
    right_clocks: list[float] = field(default_factory=list)   # those of `came_to` that are known to be right
    one_step: list[float] = field(default_factory=list)   # the times of day in the question, later and earlier by a length in it
    timed: set[float] = field(default_factory=set)   # the numbers in it that are a length of time there
    told: tuple[set[float], set[tuple[str, float]], set[float]] | None = None   # every number in the question and in it (_told)
    of_heat: bool = False   # it, or the question, is about degrees
    half: str = ""     # "a" or "p": the last of them as it stands there, where it has an AM or PM
    bare: set[float] = field(default_factory=set)   # what "my DNA is at 250" has: in nanograms, or micromolar, of what they need so much of
    figures: set[float] = field(default_factory=set)   # theirs with "a million" and "5 times ten to the nine" in full: no steps from one unit to another
    halves: dict[float, str] = field(default_factory=dict)   # "a" or "p" for a time of day in the question, where they said which: "9 40 tonight"
    begins: str = ""   # the time of day the first of its sums with one begins at, as it stands there
    meant: dict[float, float] = field(default_factory=dict)   # what the sum behind one of `wrong_clocks` does come to, where that can only be one time
    counted: list[tuple[float, str]] = field(default_factory=list)   # those of its results that hold and say what they are so many of: (5.0, "box")

    def begins_elsewhere(self, now: datetime, theirs: str, told: str = "") -> tuple[str, str] | None:
        """(where it begins, what they gave), when its first sum begins at a time of day that is neither one of theirs nor
        now: "13:00 + 13.5 h", for "it's twenty to one and there are 13 and a half hours left" (2026-12-31). Nor one of those, later
        or earlier by what they said: "I started it an hour ago" begins an hour ago, and was moved to the seminar at four (2027-01-01).
        Nor one that it `told` them just before: "1:00 + 90 min = 2:30" went on from its own "One o'clock.", was asked for again, and came back as one o'clock."""
        if not self.begins or not (given := _their_clocks(theirs)):
            return None
        at, here, long = _minutes(self.begins), (now.hour * 60 + now.minute) % _DIAL, _lengths_in(theirs)
        if min(_apart_by(at, g) for g in (*given, *self.one_step, *(_their_clocks(told) if told else ()))) <= 1 or \
                any(_apart_by(at, (here + way * n) % _DIAL) <= 5 for n in {0.0, *long, sum(long)} for way in (1, -1)):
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
        for value, code in quickparse.written_quantities(sentence) if self.steps else ():   # ("20 to 30 microliters": both, as the guard has them)
            made = next((m for step in reversed(self.steps) if (m := _as_said(value, code, step, sentence)) is not None and not self._another_size(value, code, step)), None)
            kind, size = quickparse.measure(code)   # ("250 / 10 = 25 ml stock + 225 ml diluent": what is left stands there)
            if made is None and _OVER_OR_SHORT.search(sentence):
                made = next((m for over, m, unit in self._over_or_short() if _as_said(value, code, Step(over, unit, m), sentence) is not None), None)
            if made is None and (_OVER_OR_SHORT.search(sentence) or self.told and any(k == kind and _same(n, value * size) for k, n in self.told[1])):
                made = self._between(value, code, sentence)
            if made is not None and not (code == "%" and any(t.unit == "%" and _same(t.value, value) for t in self.theirs)):
                # (a percentage of theirs: nobody has to vouch for it. The 30 of "30 mils" is none)
                found.append((value, made))
        return found

    def _over_or_short(self) -> list[tuple[float, str, str]]:
        """What is left over where it doesn't come out even, and what the next one is short of, each with what it is made of: 130 tubes in racks of
        24 are "five racks and ten more tubes", and 118 milliliters at 3.5 are 33 tubes "with 2.5 milliliters left over"."""
        out = []
        for step in self.steps:
            m = _ONE_THROUGH_ANOTHER.fullmatch(step.made_of.strip())
            a, b = (float(m["a"]), float(m["b"])) if m else (0.0, 0.0)
            if b and 1 < (n := a / b) < 1e5 and abs(n - round(n)) > 1e-9:
                unit = next((t.unit for t in self.theirs if t.unit and _same(t.value, a)), "")
                out += [(a - math.floor(n) * b, f"{m['a']} - {math.floor(n)} * {m['b']}", unit), (math.ceil(n) * b - a, f"{math.ceil(n)} * {m['b']} - {m['a']}", unit)]
        return out

    def _another_size(self, value: float, code: str, step: Step) -> bool:
        """"20 / 10 = 2", of 20 picomoles and a 10 micromolar stock, and then "2 milliliters": in their units it is another amount."""
        meant = None if step.unit else _in_their_units(step.made_of.strip(" ()"), code, self)
        return meant is not None and abs((sums.evaluate(meant) or 0.0) - value) > 0.03 * value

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

    def says_another(self, sentence: str, now: datetime) -> bool:
        """Whether there is a number in a sentence that is neither theirs nor the working's, nor what lies between two of those:
        "You have thirteen tubes left.", behind 24 - 5 - 7 = 12. An amount that nobody vouches for isn't said (tiiny_brain.Given),
        but nothing looked at tubes, cells, hours and percents (2027-01-01)."""
        if self.told is None:
            return False
        text, here = _with_at(sentence), (now.hour * 60 + now.minute) % _DIAL
        if self.right_clocks and (said := _clocks_in(text)) and not _clocks_in(sentence) and \
                not any(_apart_by(c, k) <= 1 for c in said for k in (*self.came_to, *self.clocks)):
            return True   # ("Nine in the morning.")
        for w in reversed(times.every(_no_times(text), _ANY_DAY)):
            text = f"{text[:w.start]} {text[w.end:]}" if "clock" in w.pieces else text
        text = _SET_TO.sub(" ", text)   # ("It's done at 10:20, then keep it at 4.")
        if not any(_same(float(n), abs(s.value)) for n in _DEGREES.findall(text) for s in self.steps) and not self.of_heat:
            text = _DEGREES.sub(" ", text)
        below = re.search(r"(?<![-−–\d.])\b(\d+(?:\.\d+)?) ?(?:degrees?\b|°)", re.sub(r"\b(?:minus|negative) ", "-", quickparse.normalize(text), flags=re.I))
        if below and "below" not in text and any(_same(-float(below[1]), s.value) for s in self.steps):
            return True   # ("112 degrees Fahrenheit.", behind -80 × 1.8 + 32 = -112)
        (numbers, amounts, lengths), (bare, theirs, long) = _told(text), self.told
        most = 0.05 if re.search(_ROUGHLY, text, re.I) else 0.03
        made = {v for s in self.steps if not s.unit for v in (s.value, sums.evaluate(s.made_of) or 0.0)}
        clocks = {*self.came_to, *self.clocks, here}
        long = long | {v * size for v in made - self.timed for size in _LENGTHS.values()} | {(a - b) % _DIAL for a in clocks for b in clocks}
        over = {its for its, _, _ in self._over_or_short()} if _OVER_OR_SHORT.search(text) else set()
        made |= over
        as_said = {n for v in made for n in (math.ceil(v), math.floor(v), *((100 * v, abs(100 - 100 * v)) if v <= 20 else ()))}   # (2.6 boxes are 3, and 0.9 of them 90 percent)
        # (but 4.17 boxes for what they have are five and not four, and out of 400 milliliters come 13 plates and not 14)
        # ("Five racks and ten more tubes" says what is over. "Four boxes, with 16 to spare" has it the wrong way round)
        what_is_over = any(_same(n, v) for n in (*numbers, *(n for _, n in amounts)) for v in over) and not re.search(r"\b(?:spare|extra|room|empty)\b", text)
        to_the_wrong_side = set() if re.search(_ROUGHLY, text, re.I) or what_is_over or (up := self._rounds_up()) is None else \
            {float((math.floor if up else math.ceil)(v)) for v in made if 0.001 < v % 1 < 0.999 and v < 1000}

        def a_length(n: float) -> bool:   # (half hours may be rounded most, and 5 minutes more than 7)
            return _is_one_of(n, long, most if n % 30 == 0 or most > 0.03 else min(0.03, (3.0 if n % 5 == 0 else 1.0) / n))

        def a_number(n: float) -> bool:
            if most > 0.03 and n >= 1e6 and any(abs(n - v) <= min(0.08 * v, 0.5 * _last_place(n)) for v in made):
                return True   # ("About one billion copies.", of 1,073,741,824)
            return (n not in to_the_wrong_side or n in bare or any(_same(n, s.value) for s in self.steps)) and \
                (_is_one_of(n, bare | {s.value for s in self.steps}, most, True) or any(_same(n, round(k, 2)) or _same(n, round(k)) for k in as_said))

        def an_amount(kind: str, n: float) -> bool:   # (a number without a unit may be in any: 39.6, and then "39.6 milliliters")
            return _is_one_of(n, {v for k, v in theirs if k == kind} | {v * size for v in bare | made for size in (1.0, 1e-3, 1e-6, 1e-9)}, most)
        return not (all(a_length(n) for n in lengths if n) and all(a_number(n) for n in numbers - {0.0, 1.0}) and all(an_amount(kind, n) for kind, n in amounts if n))

    def has_it_written(self, sentence: str, working: str) -> bool:
        """Whether every number of the sentence stands in its working, or in the question, whatever it is made of there."""
        if _NOT_SO_MANY.search(sentence):
            return True   # ("Not four boxes.")
        def numbers(text: str) -> list[float]:
            return [float(n) for n in _WRITTEN.findall(_as_meant(_powers(quickparse.normalize(text))).replace(",", ""))]
        written = {*numbers(f"{working} ; {self.asked}"), *(s.value for s in self.steps)}
        if re.search(r"\bhal(?:f|v)", working, re.I):   # ("100 / 8 = 12.5; double volume halves it", and then 6.25)
            written |= {s.value / 2 for s in self.steps}
        if re.search(r"\b(?:double|twice|pair|both)\b", working, re.I):
            written |= {s.value * 2 for s in self.steps}
        return all(any(_same(n, w) or _same(n, round(w, 1)) for w in written) for n in numbers(sentence))

    def _rounds_up(self) -> bool | None:
        """Whether they ask how many it takes, or how many they can make. None: that can't be told."""
        takes, makes = (p.search(self.asked) is not None for p in (_HOW_MANY_IT_TAKES, _HOW_MANY_IT_MAKES))
        return None if takes == makes else takes

    def as_it_counted(self, sentence: str, now: datetime) -> str:
        """For one that says another number than it had worked out, and says it again when it is asked once more: where its working has
        that many of the very same things, Puck's own number is said. "Four boxes.", twice, behind ceil(400 / 96) = 5 boxes. And what it comes to,
        where a yes or a no goes against that."""
        if not self.steps and not self.counted or self.off or self.left_out:
            return sentence
        if self.contradicts(self.asked, sentence):
            came_to = {s.value for s in self.steps} | {n for n, _ in (*self.counted, *self.long)}
            by = self._is_enough(self.asked) if _IS_IT_ENOUGH.search(self.asked) else None
            its = self._as_it_is_said(by[1] if by else self.steps[-1])
            if any(_same(n, v) for n in quickparse.numbers_in(sentence) - self.given for v in came_to) or not re.search(r"[a-z%]", its) and (self.theirs or self.long or self.timed):
                return sentence   # (it says what its working came to: then it may be the yes or the no that was read wrong. Or that has no unit here: "It comes to 2,700.", of 30 cycles of 90 seconds)
            right = f"It comes to {its}."
        elif not self.says_another(sentence, now) or _NOT_SO_MANY.search(sentence):
            return sentence
        elif (right := self._in_its_place(quickparse.normalize(sentence))) is None:
            return sentence
        log.warning("the model said %r, twice, and its working came to something else: saying %r", sentence, right)
        return right

    def _in_its_place(self, text: str) -> str | None:
        from . import commands
        if (long := next((v * _SECONDS[w] for v, w in reversed(self.counted) if w in _SECONDS), None)) is not None and len(_lengths_in(text)) == 1 and \
                not _clocks_in(text) and len(text.split()) <= 9:
            return f"{commands.say_duration(round(long))}."
        if (its := _SO_MANY_THINGS.match(text)) is None:
            return None
        said, word = float(its["n"].replace(",", "")) * _SO_MANY.get((its["by"] or "").lower(), 1), _its_word(its["word"])
        if word == "degree" and any(_same(-said, s.value) for s in self.steps):
            return f"{its['front'] or 'Minus '}{'minus ' if its['front'] else ''}{its['n']} {its['word']}{its['rest']}"   # ("112 degrees Fahrenheit.", behind -112)
        if said in self.given or (many := self._so_many(word)) is None:
            return None
        if word != "percent" and many % 1 and (up := self._rounds_up()) is not None:
            many = math.ceil(many) if up else math.floor(many)
        rest = its["rest"] if not re.search(r"\d", its["rest"]) else "."   # ("Four boxes, with 16 to spare.": that goes with the four)
        from . import formulas
        return f"{its['front']}{formulas._so_many(many)} {its['word'] if its['word'] != '%' else 'percent'}{rest if rest.strip() else '.'}"

    def _as_it_is_said(self, step: Step) -> str:
        if step.unit:
            return f"{labcalc.fmt(step.value)} {labcalc._word(step.unit) if step.unit in labcalc.UNIT_WORDS else step.unit}"
        if 0 < step.value < 1 and any(t.unit == "%" for t in self.theirs):
            return f"{labcalc.fmt(100 * step.value)} percent"   # ("2 / 50 = 0.04", where they ask whether it is two percent)
        word = next((w for v, w in reversed(self.counted) if _same(v, step.value)), "")
        return f"{labcalc.fmt(step.value)}{f' {word}' if word else ''}{'s' if word and word != 'percent' and step.value != 1 and not word.endswith('s') else ''}"

    def _so_many(self, word: str) -> float | None:
        """How many of those its working came to: where it says so, where they ask "how many boxes" and its last result is a bare number, or where
        that is so many of theirs, more or less some others: 24 - 5 - 7, of 24 tubes."""
        if word in _SECONDS:
            return None
        said, last = next((v for v, w in reversed(self.counted) if w == word), None), self.steps[-1] if self.steps else None
        if said is not None or last is None or last.unit or last.value in self.timed:
            return said
        asked = {_its_word(w) for m in _HOW_MANY_OF_WHAT.finditer(self.asked) for w in m[1].split()}
        theirs = {float(m["n"].replace(",", "")) for m in _SO_MANY_NAMED.finditer(self.asked) if word in (_its_word(m["one"]), _its_word(m["two"] or ""))}
        only_more_or_less = re.search(r"[*/^]|e[+-]?\d", last.made_of) is None and bool(theirs & set(sums.made_of(last.made_of) or []))
        return last.value if word in asked or only_more_or_less else None

    def contradicts(self, asked: str, sentence: str) -> bool:
        """Whether a yes or a no goes against its own working: "Yes, that's right." to somebody who took 2000 microliters, behind
        = 1 ml, and "Yes, with 18 milliliters left over." to somebody with 150, behind 14 × 12 = 168 ml (2027-01-01)."""
        short = _TOO_LITTLE.search(sentence) is not None
        plenty = _ENOUGH_LEFT.search(_TOO_LITTLE.sub(" ", sentence)) is not None   # ("you don't have enough")
        yes, no = (_SAYS_YES.match(sentence) or plenty) and not short, (_SAYS_NO.match(sentence) or short) and not plenty
        if not self.steps or not yes and not no:
            return False
        if _IS_IT_ENOUGH.search(asked):
            return (enough := self._is_enough(asked)) is not None and enough[0] != bool(yes)
        bare = quickparse.bare_numbers(asked)
        if _MORE_OR_LESS.search(asked):   # ("is 30 cycles of 90 seconds under an hour": yes, and 45 minutes are no hour. The real model had that right three times out of three, 2027-01-01)
            return False
        return bool(yes and _IS_IT_RIGHT.search(asked)) and all(self._is_theirs(step, bare, _told(asked)[2]) is False for step in self.steps)

    def _is_theirs(self, step: Step, bare: set[float], asked_long: set[float] | frozenset = frozenset()) -> bool | None:
        """Whether what a step came to is an amount of theirs, give or take what a pipette does. None: theirs are of another kind."""
        (kind, size), units, inside = quickparse.measure(step.unit), {t.unit for t in self.theirs}, sums.made_of(step.made_of) or []
        if step.unit:   # (what it is made of is no other amount: "2000 microliters, is that one milliliter", and = 2 ml)
            its = [t.value * quickparse.measure(t.unit)[1] / size for t in self.theirs if quickparse.measure(t.unit)[0] == kind and not any(_same(t.value, n) for n in inside)]
        elif percents := [t.value for t in self.theirs if t.unit == "%"]:
            its = [n * part for n in percents for part in (1.0, 0.01)] + [t.value for t in self.theirs if t.unit != "%" and not any(_same(t.value, n) for n in inside)]   # ("300 × 0.015 = 4.5": their grams)
        else:
            its = [] if units else [*self.given]
        if step.value in self.timed and not step.unit:   # ("is 20 cycles at 3 minutes an hour", and = 60 min)
            its += [n / part for n in asked_long for part in (1.0, 60.0, 1 / 60)]
        return any(abs(step.value - n) <= 0.05 * n for n in (*its, *bare)) if its else None

    def _is_enough(self, asked: str) -> tuple[bool, Step] | None:
        """They have one amount, and the working came to what they need, or the other way round: which of the two it is, their own
        words in front of it say. None where they don't, or where it can't be told which amount that is. With the step that says so."""
        text, units = quickparse.normalize(quickparse.as_units(asked)).lower(), {t.unit for t in self.theirs}
        for step in reversed(self.steps):
            (kind, size), inside = quickparse.measure(step.unit), sums.made_of(step.made_of) or []
            if step.unit and len({n for n in inside if n not in _THOUSANDS}) < 2 and any(quickparse.measure(t.unit)[0] == kind and _same(t.value * quickparse.measure(t.unit)[1], step.value * size) for t in self.theirs):
                continue   # ("2 L = 2000 mL", behind 90 × 25 = 2250: what they have, in another unit. "No, you need 2250 milliliters." went against that: the real model, 2027-01-01)
            if step.unit:
                its = {t.value: t.value * quickparse.measure(t.unit)[1] / size for t in self.theirs if quickparse.measure(t.unit)[0] == kind}
            elif len(units) < 2 and step.value not in self.timed:
                its = {n: n for n in (self.told[0] & self.given if self.told else set()) | {t.value for t in self.theirs}}
            else:
                its = {}
            its = {n: v for n, v in its.items() if not any(_same(n, x) for x in inside)}
            if len(its) != 1 or (at := re.search(rf"(?<![\w.]){re.escape(f'{[*its][0]:g}')}(?![\w.]*\d)", text)) is None:
                continue
            word = next(iter(reversed(_HAVE_OR_NEED.findall(re.split(r"[.!?]\s", text[:at.start()])[-1]))), None)
            if word is None and re.match(r"[ -]?[a-zµμ]+(?: (?:be|still|even|of (?:it|that|them)))* enough\b", text[at.end():]):
                word = ("is", "")   # ("is 2 liters enough for 90 plates": that is what there is)
            [(_, theirs)] = its.items()
            if word is None or abs(theirs - step.value) <= 0.005 * step.value:
                return None
            return (theirs > step.value) == bool(word[0]), step
        return None

    def spelled_out(self, inside: str, theirs: set[float]) -> str:
        """A sum in the answer with each result of the working in it as what that was made of: "36 * 1.1"."""
        out = _ANY_NUMBER.sub(lambda m: self._as_made(m[0], theirs), inside) if self.steps else inside
        return out if out == inside or sums.made_of(out) is not None else inside

    def tells_another_time(self, sentence: str, before: str = "") -> bool:
        """Whether a sentence names a time of day, and none that its working came to or that was there before: "around
        twenty-two minutes past three", after 2:10 + 1 h 27 min 30 s = 3:37:30. Once the right one is said, there or in what
        was said `before`, any other is the time of something else: "It's done at 10:20, and lunch is at noon." (2027-01-01)"""
        if not (self.came_to or self.wrong_clocks):
            return False
        most = 5.0 if re.search(rf"{_ROUGHLY}|\bjust (?:before|after)\b|\bshortly (?:before|after)\b", sentence, re.I) else 1.0
        named = _clocks_in(sentence)
        answered = self.right_clocks and any(_apart_by(said, self.right_clocks[-1]) <= most for said in (*named, *_clocks_in(before)))
        return any(not answered and not any(_apart_by(said, c) <= most for c in (*self.came_to, *self.clocks))
                   or any(_apart_by(said, w) < 1 for w in self.wrong_clocks) for said in named)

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
        now, with 35 minutes to spare.", behind 6:00 - 40 min = 5:20, to somebody who has to know the latest (2026-12-31). Or only one
        that they gave: "At ten to twelve.", when it started, behind 11:50 + 20 min = 12:10 (2027-01-01)."""
        return bool(self.right_clocks and _ASKS_WHEN.search(asked) and not (_FROM_NOW.search(sentence) and _lengths_in(sentence))
                    and all(any(_apart_by(said, c) <= 1 for c in (*self.clocks, *self.came_to)) and _apart_by(said, self.right_clocks[-1]) > 5
                            for said in _clocks_in(_with_at(sentence))))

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

    def on_time(self, sentence: str, before: str = "") -> str:
        """The sentence with the time of day that was worked out in the place of another: "At 3:37." for "At twenty-two minutes
        past three.". And without its half of the day, where the working has the other: "At 1:40 in the afternoon.", after 9:40 pm +
        4 h = 1:40 am (2027-01-01)."""
        if not self.right_clocks:
            return sentence
        text = _noon_as_twelve(sentence)
        named = [w for w in times.every(_no_times(text), _ANY_DAY) if w.pieces.get("clock") is not None]
        other_half = len(named) == 1 and self.half and {self.half, _half_of(named[0])} == {"a", "p"} and \
            _apart_by(_clocks_in(sentence)[0], self.right_clocks[-1]) <= 1
        if not other_half and (not self.tells_another_time(sentence, before) or self.at_odds(sentence)):
            return sentence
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
    if code == "%" and not step.unit and step.value > 0 and abs(100 * step.value - value) < abs(step.value - value):
        made = _times(made, 100)   # ("312 / 480 = 0.65, so 65 percent", and 3 times as much on top is 300 percent)
    exact = sums.evaluate(made)
    if exact is None or not exact:
        return made if exact == value else None
    if _same(exact, value):
        return made
    off, size = abs(value - exact) / abs(exact), quickparse.measure(step.unit or code)[1] / quickparse.measure(code)[1]
    if off > 0.005 and not (off <= 0.025 and (   # ("5 / 3 = 1.7 µl", and then "1.7 microliters each.")
            _same(value, step.value * size) or re.search(rf"{_ROUGHLY} {re.escape(sums.spoken(value))}(?![\d.]*\d)", quickparse.normalize(sentence), re.I))):
        return None
    places = next((n for n in range(6, -4, -1) if _same(sums._round(exact, n), value)), None)
    return None if places is None else f"round({made}, {places})"


def _as_meant(text: str) -> str:
    text = quickparse._POWER_OF_TEN.sub(quickparse._power_of_ten, text)
    for written, meant in _IT_MEANS:
        text = written.sub(meant, text)
    return text


_LAST_NIGHT = re.compile(r"\b(?:last|yesterday) (?:night|evening)\b", re.I)
_TWELVE = re.compile(r"\b(?:noon|midday|midnight)\b", re.I)


# "1.5 × V1 = 0.5 × 30 → V1 = 10 ml" is V1 = (0.5 × 30) / 1.5 = 10 ml.
_TERM, _TIMES = r"\d[\d,]*(?:\.\d+)?(?: ?(?:[mnµμu]?[gLlM](?:/[mµμu]?[Ll])?|%|[Xx]))?", r" ?[×*·x] ?"
_SOLVED_FOR = re.compile(rf"(?<![\w.×*/+-])(?<![×*/+-] )(?:(?P<a>{_TERM}){_TIMES}\(?(?P<v>[VvCc][₁₂12]?|[xX])\)? ?= ?(?P<b>{_TERM}){_TIMES}(?P<c>{_TERM})|(?P<b2>{_TERM}){_TIMES}(?P<c2>{_TERM}) ?= ?(?P<a2>{_TERM}){_TIMES}\(?(?P<v2>[VvCc][₁₂12]?|[xX])\)?)"
                         r"\s*(?:→|⇒|⟹|->|=>|;|,|\.(?= )|\n|:)+\s*(?:so |then |thus |hence )?[VvCcXx][₁₂12]? ?= ?(?=\d[\d,]*(?:\.\d+)?(?! ?(?:[a-zµμ/%]+ ?)?[×*/·+]))")


def read(text: str, question: str = "") -> Working:
    """The working of an answer to `question`, whose own numbers stay as they are."""
    done, theirs, asked = Working(), quickparse.numbers_in(question) if question else set(), quickparse.normalize(question)
    done.given, done.asked = theirs, asked
    done.theirs = [Step(v, code, f"{v:.12g}") for v, code in quickparse.lab_quantities(question)] if question else []
    if len(units := {t.unit for t in done.theirs}) == 1:   # ("half of a 250 ml bottle is gone and I need 130": milliliters, too)
        done.theirs += [Step(float(n), *units, n) for n in _SO_MUCH.findall(asked) if float(n) not in {t.value for t in done.theirs}]
    figures = _in_full(asked)
    done.per = [Step(v, q.code, m[1]) for its in dict.fromkeys((asked, figures)) for m in _SO_MANY_PER.finditer(its) for q in _amounts(_plain(f"1 {m[3]}")) for v in {float(m[1]), float(m[1]) * _SO_MANY.get((m["by"] or "").lower(), 1)}]
    done.long = {(float(m[1]), m[2][0].lower()) for m in _SO_LONG_THEY_SAID.finditer(asked)}
    done.bare = {float(m[1]) for m in _A_BARE_STRENGTH.finditer(asked)}
    done.rates = {float(m[1]): m[2][0].lower() for m in _A_RATE.finditer(asked)}
    done.clocks, done.figures = _clocks_in(question), {float(n.replace(",", "")) for n in _ANY_NUMBER.findall(figures)} | {_SO_MANY[m[1].lower()] for m in _A_BARE_THOUSAND.finditer(asked)}
    both = {(float((c.hour * 60 + c.minute) % _DIAL), half) for w in times.every(_no_times(_noon_as_twelve(_LAST_NIGHT.sub("tonight", question))), _ANY_DAY)
            if (c := w.pieces.get("clock")) is not None and (half := _half_of(w))} if question else set()
    both |= {(0.0, "a" if m[0].lower() == "midnight" else "p") for m in _TWELVE.finditer(question)}
    done.halves = {at: half for at, half in both if (at, "ap".replace(half, "")) not in both}   # ("at 9 this morning, and I'm back at 9 tonight": either)
    lengths = _lengths_in(question) if question else []
    done.one_step = _in_one_step(question, lengths, done.clocks)
    text = sums.MARK.sub(lambda m: f"{m[1]} = {sums.work_out(m[1]) or '?'}", text)   # (a sum for Puck, where only it reads it)
    text = _SOLVED_FOR.sub(lambda m: f"{m['v'] or m['v2']} = ({m['b'] or m['b2']} × {m['c'] or m['c2']}) / {m['a'] or m['a2']} = ", _as_meant(text))
    if _IS.search(text):
        done.of_heat = re.search(r"degree|°|celsius|fahrenheit|kelvin", f"{question} {text}", re.I) is not None
        done.told = tuple(a | b for a, b in zip(_told(question), _told(text)))
        done.told[2].update(lengths)   # ("13 hours 30 left")
        done.timed = {n for m in _A_LENGTH.finditer(text) for n, _, _ in _parts(m[0])}
    last = length = began = ""   # what the last step came to (and that as a length of time), and what it began with
    for piece in _APART.split(text):
        if last and _GOES_ON.match(piece) and _IS.search(piece):
            # ("4 pm + 16 h = 8 am, + 18 h = 10 am": or both from the same start. And "-80 × 1.8 = -144; -144 + 32 = -112" doesn't go on)
            on, long, *others = (f"{it} {piece.strip()}" for it in (last, length, began))
            others += [piece] if re.match(r"\s*[-−–]\d", piece) else []
            if length and _holds(on, theirs, done) is False and _holds(long, theirs, done) is not False:
                on = long   # ("30 × 90 = 2700 s, + 5 min = 50 min")
            piece = next((way for way in others if _holds(way, theirs, done)), on) if _holds(on, theirs, done) is False else on
        elif (starts := _STARTS_WITH.match(piece)) is not None:
            began = starts["it"].strip()
        sides = _IS.split(piece)   # (what is on each side, and the signs between them)
        done.clocks += _clocks_in(sides[0]) if re.search(r"[:a-z]", sides[0], re.I) else []
        _go_over_all(sides, theirs, done)
        if len(sides) > 2:
            clock, said, long = _BEGINS_WITH_A_CLOCK.match(sides[-1]), _COMES_TO.match(sides[-1]), _A_LENGTH.match(sides[-1].lstrip(" ~≈"))
            length = long[0] if long else ""
            last = clock["at"] if clock else f"{said['n']} {_unit_behind(sides[-1], said)[0]}".strip() if said else ""
    if done.off:
        log.warning("the model's working doesn't add up (%s): %s", "; ".join(done.off), text[:200])
    if done.steps and question and quickparse.asks_if_so(question) and (out := _left_out(asked, text)):
        log.warning("the model's working leaves out their %s: %s", out, text[:200])
        done.left_out = out
    done.counted = [(n, word) for m in _SO_MANY_OF_THEM.finditer(text) if (word := _its_word(m["word"])) in _SECONDS or any(_same(float(m["n"].replace(",", "")), s.value) for s in done.steps)
                    for n in [float(m["n"].replace(",", ""))]]
    thinned = [m for m in _A_DILUTION.finditer(asked) if float(m["n"]) > 1]
    if done.steps and len(thinned) == 1 and not _has_the_dilution(float(thinned[0]["n"]), text):
        done.undiluted = f"1 to {thinned[0]['n']}"
    return done


# A result and what it is so many of: "= 5 boxes". And an answer that is such a number: "You need four boxes."
_SO_MANY_OF_THEM = re.compile(rf"[=≈]\s*(?:~|about )?\s*(?P<n>{_A_NUMBER})\s*(?P<word>%|[a-z]{{1,20}}\b)(?!\s*(?:/|per\b|[=*+×]))", re.I)
_SO_MANY_THINGS = re.compile(rf"(?P<front>\W*(?:[a-z']+ ){{0,4}}?)(?P<n>{_A_NUMBER})(?: (?P<by>thousand|million|billion)\b)?[ -]?(?P<word>%|[a-z]{{2,20}}\b)(?P<rest>.*)$", re.I | re.S)
_SO_MANY_NAMED = re.compile(rf"(?<![\w.,])(?P<n>{_A_NUMBER}) (?P<one>[a-z]{{3,20}})(?: (?P<two>[a-z]{{3,20}}))?\b", re.I)
_NOT_SO_MANY = re.compile(r"\b(?:not|never|no|more|less|fewer|short|extra|over|under|than|instead|if|or|per|each|every)\b|n['’]t\b", re.I)
_ONE_THROUGH_ANOTHER = re.compile(r"\(?(?:(?:floor|ceil|round|int)\()?\(?(?P<a>\d+(?:\.\d+)?)\)? ?[/÷] ?\(?(?P<b>\d+(?:\.\d+)?)\)*")
_WRITTEN = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
_HOW_MANY_IT_TAKES = re.compile(r"\bhow many\b[^.?!]*\b(?:(?:do|will|would|did|should) (?:i|we|you) (?:need|take|use|order|buy|get)|needed|necessary|for|to (?:hold|fit|store|take|keep|put))\b|\bneed\b[^.?!]*\bhow many\b", re.I)
_HOW_MANY_IT_MAKES = re.compile(r"\b(?:can|could|fills?|makes?|out of|from|fits?|enough|left|get)\b", re.I)
_HOW_MANY_OF_WHAT = re.compile(r"\bhow many ((?:[a-z]+ ){0,2}[a-z]+)\b", re.I)
_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800}
_SHORT_FOR = {"%": "percent", "pct": "percent", "s": "second", "sec": "second", "min": "minute", "h": "hour", "hr": "hour", "d": "day", "wk": "week"}


_A_BARE_THOUSAND = re.compile(r"(?<!\d )(?<!\d)\b(thousand|million|billion)\b", re.I)   # ("the thousand seed weight": 0.0027 g × 1000 = 2.7 g)


def _its_word(word: str) -> str:
    """"Boxes" and "box", "min" and "minutes", in one way."""
    w = word.lower()
    w = w[:-2] if re.search(r"(?:[sxz]|ch|sh)es$", w) else w[:-1] if len(w) > 2 and w.endswith("s") and not w.endswith("ss") else w
    return _SHORT_FOR.get(w, w)


def _has_the_dilution(n: float, text: str) -> bool:
    """120 colonies from a tenth of a milliliter of a one to a thousand are not 1200 per milliliter (the real model, 2027-01-01). As 1000, a
    thousandth, 10^3, or 1 in so many of its own steps: 100 µl into 900."""
    there = quickparse.numbers_in(text)
    return any(_same(x, n) or _same(x, 1 / n) or _same(x, n - 1) for x in there) or \
        any(b and a != b and (_same(a / b, n) or _same((a + b) / b, n)) for a in there for b in there) if len(there) <= 40 else True


def _left_out(asked: str, text: str) -> str:
    """The amount in "20 microliters of a 50 millimolar stock into 10 mils, is that one millimolar?" that the working has nowhere: "50 mM × 20
    µL / 1000 µL = 1 mM" has a 1000, and was said as a yes (the real model, 2027-01-01). In any of its units it counts as there, and so does a
    sum of two of theirs."""
    amounts = [q for q in quickparse._quantities(asked.lower())[:-1] if quickparse.measure(q.code)[0] in _WITH_UNITS]   # (the last is what they ask about)
    there, sizes = quickparse.numbers_in(text), {q: q.value for q in amounts}
    volumes = {q: q.value * quickparse.measure(q.code)[1] for q in amounts if q.family == "vol"}
    for q, value in sizes.items():
        may_be = {value, *(round((volumes[q] + v) / quickparse.measure(q.code)[1], 9) for other, v in volumes.items() if other is not q and q in volumes)}
        if not any(_same(n, its * 1000.0 ** k) for n in there for its in may_be for k in range(-3, 4)):
            return asked[q.start:q.end].strip()
    return ""


def _in_one_unit(left: str, done: Working) -> str:
    """"30 / 250", of 30 milliliters at 250 microliters a minute, as "(30 * 1000) / 250": the two as they stand came to seven seconds, three times
    out of three, and it is two hours (the real model, 2027-01-01). Both have to be theirs, and have one unit there."""
    if _ONLY_TIMES.fullmatch(left) is None:
        return left
    parts, counts = [*re.finditer(rf"([×✕✖·∙⋅*x/÷]?)\s*({_A_NUMBER})", left, re.I)], quickparse.bare_numbers(done.asked)
    over, under = [], []
    for m in parts:
        value = float(m[2].replace(",", ""))
        units = {t.unit for t in done.theirs if _same(t.value, value)}
        if value in _THOUSANDS and (len(parts) > 2 or not units):
            return left   # (from the one to the other, it may be)
        if len(units) == 1 and value not in counts:
            (under if m[1] in ("/", "÷") else over).append((m, value, *quickparse.measure(*units), *units))
    pairs = [(a, b) for a in over for b in under if a[2] == b[2]]
    if len(pairs) != 1 or pairs[0][0][3] == pairs[0][1][3]:
        return left
    [(a, b)] = pairs
    done.mixed = tuple(f"{value:g} {labcalc._word(unit) if unit in labcalc.UNIT_WORDS else unit}" for _, value, _, _, unit in (a, b))
    return f"{left[:a[0].start(2)]}({a[0][2]} * {a[3] / b[3]:.12g}){left[a[0].end(2):]}"


def _go_over_all(sides: list[str], theirs: set[float], done: Working) -> None:
    for i in range(0, len(sides) - 2, 2):
        before = len(done.wrong) + len(done.wrong_clocks) - _not_so_long(sides[i], sides[i + 2])
        _go_over_a_time(sides[i], sides[i + 2], done)
        try:
            _go_over(sides[i], sides[i + 2], sides[i + 1] == "≈", theirs, done)
        except (ValueError, ArithmeticError):   # (a number too long to be one)
            log.debug("couldn't read a step of the working: %r", sides[i][-80:])
        if len(done.wrong) + len(done.wrong_clocks) > before:
            done.off.append(f"{sides[i].strip()[-80:]} = {sides[i + 2].strip()[:40]}")


def _holds(piece: str, theirs: set[float], done: Working) -> bool | None:
    """Whether a step of it would add up, on a copy of what is known so far. None: that can't be told."""
    tried = Working(steps=[*done.steps], given=done.given, asked=done.asked, theirs=done.theirs, per=done.per, long={*done.long}, rates=done.rates, bare=done.bare, figures=done.figures)
    _go_over_all(_IS.split(piece), theirs, tried)
    return False if tried.off else bool(tried.right_clocks or len(tried.steps) > len(done.steps)) or None


def _go_over(left: str, right: str, roughly: bool, theirs: set[float], done: Working) -> None:
    """One step: what it comes to goes to `done`, as one that holds or as one that doesn't. What can't be told (another
    unit on the other side, a time of day) goes nowhere."""
    if (two := _A_RANGE.search(left)) and (both := _A_RANGE.match(right)) and _a_range(f"{two['a']}-{two['b']}") and _a_range(f"{both['a']}-{both['b']}"):
        # "2-3 µl × 10 = 20-30 µl" (but 24 - 5 - 7 = 12 - 3 = 9)
        for n in "ab":
            _go_over(f"{left[:two.start('a')]}{two[n]}{left[two.end('b'):]}", f"{both[n]}{right[both.end('b'):]}", roughly, theirs, done)
        return
    upto = max((m.end() for m in re.finditer(r"\d", left)), default=0)   # ("18 × 2 ml each": with nothing behind it, that leads into nothing)
    its = _LEADS_IN.match(left[:upto])
    left = _in_figures(_FOLD.sub(" ", _BY.sub("* ", left[its.end():] if its else left)), done)
    if (said := _COMES_TO.match(right)) is None or not re.search(r"\d", left) or _A_CLOCK.search(left) or _A_CLOCK.search(right) or _AN_UNKNOWN.search(right):
        return
    value, places = float(said["n"].replace(",", "")), len(said["n"].partition(".")[2])
    (unit, per), ends = _unit_behind(right, said), said.end()
    left = left if unit else _in_one_unit(left, done)
    if (part := _A_FRACTION.match(right)) is not None:
        value, places, ends = 1 / float(part[1]), 0, part.end()
    behind, more = right[ends:], _SIGN.search(_BY.sub("*", right), ends)
    # "= 3 × 4", "10 mM × 50 ml = 1000 mM × 0.5 ml": no result, but another way to put it. Or both: "3 × 6 × 2 = 36 × 1.1 = 39.6"
    goes_on = more is not None and (not right[ends:more.start()].strip() or re.search(r"\d", right[more.end():]) is not None and _as_much(left, right, theirs, done))
    a_sum = _SIGN.search(_EACH.sub(" ", left)) is not None
    if not a_sum and (its and re.search(r"\d", its[0]) or re.search(r"\d[^=]*\b(?:each|apiece|every|per)\b", left, re.I)):
        return   # ("2 hours at 5 ml/min = 600 ml", "5 µl in 50 µl = 45 µl of water", "25 ml each, 12 of them = 300 ml": half of a sum, and no telling which)
    if (a_sum or _A_LENGTH.fullmatch(left.strip())) and _another_length(left, right, roughly or bool(said["about"]), done.long, done.rates):
        done.wrong += [] if goes_on else [value]
        return
    if a_sum and (long := _A_LENGTH.match(right.lstrip(" ~≈"))) and len(_parts(long[0])) == 1:
        done.long.add((value, re.search(r"[a-z]", long[0], re.I)[0].lower()))
    a_percent = _PERCENT.match(behind) is not None
    if a_percent and not a_sum and (of := _A_STRENGTH.fullmatch(left)) is not None:   # "0.005 g/mL = 0.5%", "5 mg/ml = 0.5%"
        made = _times(done._as_made(of["n"], theirs), (0.1 if of["milligrams"] else 100) / (100 if of["hundred"] else 1) / (1 if of["milliliters"] else 1000))
        if _comes_to(sums.evaluate(made) or 0.0, value, places, True, roughly or bool(said["about"])):
            done.steps.append(Step(value, unit, made))
        else:
            done.wrong += [] if goes_on else [value]
        return
    if not a_sum and not (a_percent and _ANY_NUMBER.fullmatch(left.strip())) and (
            not unit or [quickparse.measure(a.code)[0] for a in _amounts(_plain(left))] != [quickparse.measure(unit)[0]]):
        return   # ("x = 36", "a box = 96 tips"; but "10,000 ug = 10 mg", and "0.9 = 90%")
    if any(_same(float(n.replace(",", "")), w) for n in _ANY_NUMBER.findall(left) for w in done.wrong if w not in theirs):
        done.wrong += [] if goes_on else [value]   # (right or not, it is made of one that is wrong)
        return
    if unit and (meant := _in_their_units(left, unit, done)) is not None:
        if _comes_to(sums.evaluate(meant) or 0.0, value, places, True, roughly or bool(said["about"])):
            # (in its own numbers where those come to the same: the next guard knows their 600 and their 120, and no 1e-09)
            alone = " ".join(f"{sign} {n}" for sign, n, _ in _EACH_OF_THEM.findall(left)).strip()
            done.steps.append(Step(value, unit, alone if _same(sums.evaluate(re.sub("[×✕✖·∙⋅x]", "*", alone.replace("÷", "/"))) or 0.0, round(sums.evaluate(meant) or 0.0, 9)) else meant))
        else:
            done.wrong += [] if goes_on else [value]
        return
    in_one, numbers = _in_one_size(left, theirs, done) if unit else None, {float(n.replace(",", "")) for n in _ANY_NUMBER.findall(left)}
    word, by_thousands = _WORD.match(behind.strip()), bool(numbers & _THOUSANDS - theirs - done.figures)
    factors = [float(n.replace(",", "")) for n in re.findall(_A_NUMBER, left, re.I)]   # ("42 × 1000 × 1000 / 200": of the one in a thousand, and from microliters)
    if a_sum and not by_thousands and not any(factors.count(n) > 1 for n in _THOUSANDS) and (each := _TO_EACH.match(behind)) is not None:   # ("45 × 1000000 / 100 = 450000 pfu/ml", of 100 microliters)
        its = quickparse.measure(_amounts(_plain(f"1 {each[1]}"))[0].code)
        over = {float(n.replace(",", "")) for n in re.findall(rf"[/÷]\s*\(?\s*({_A_NUMBER})(?!\s*[a-zµμ.\d])", left, re.I)}
        if {size for t in done.theirs if t.value in over and quickparse.measure(t.unit)[0] == "vol" for size in quickparse.measure(t.unit)[1:]} - {its[1]}:
            done.wrong += [] if goes_on else [value]
            return
    size = _as_they_gave_it(numbers, unit, done) if unit and in_one is None and not by_thousands else 1.0
    alone = _PER_KILO.sub("", left)   # ("10 mg/kg × 0.025": that is in kilos then)
    ways = []   # (in numbers alone, as it stands; and with every amount in liters and grams, for units of two sizes)
    # (Where each of them has its unit, the numbers alone prove nothing: "20 pmol / 10 µM = 2 ml" was believed, and is 2 µl, 2027-01-01.)
    if (a_sum or not unit) and (in_one is None or in_one[1]) and not sums._mixed_units(alone if in_one is None or by_thousands or word is None else f"{alone} {word[0]}"):
        def as_it_stands(words: str) -> str:
            return _times(re.sub("[µμ]", "u", _EACH.sub(" ", _ANY_NUMBER.sub(lambda m: done._as_made(m[0], theirs), words))), size)
        ways.append(as_it_stands(left))
        if a_percent:   # "180/200 = 90%"; and percent on both sides: "100% - 15% = 85%" was no sum that adds up (the real model, 2027-01-01)
            ways += [as_it_stands(_PERCENT.sub(" ", left))] * bool(_PERCENT.search(left)) + [_times(ways[0], 100)]
    if in_one is not None:
        ways.append(_times(in_one[0], per / quickparse.measure(unit)[1]))
    read = False
    for way in ways:
        if (made := sums._prepared(way)) is None or (v := sums.evaluate(made)) is None:
            continue
        if _comes_to(v, value, places, bool(unit), roughly or bool(said["about"])):
            if sums.made_of(made) is not None and (a_sum or not a_percent):   # (too long a sum would count as made of nothing, and so of nothing wrong)
                done.steps.append(Step(value, unit, made))
            return
        read = True
    words = {w.lower() for w in _WORD.findall(left)} - _NO_UNIT
    alike = word is None or word[0].lower() in words or not words and not _A_TIME.fullmatch(word[0])
    # (one amount, by counts: "5 µl / 3 = 1.67 ml". Or by a thousand: that may be from one unit to the other)
    one = in_one is not None and not by_thousands and in_one[2] == [quickparse.measure(unit)[0]]
    if read and not goes_on and not _a_range(left) and (alike or size != 1 or one or in_one is not None and not in_one[1]):
        done.wrong.append(value)


_A_FRACTION = re.compile(r"\s*1\s*/\s*(\d+)(?=\s*(?:$|[a-z]))", re.I)   # "1/10 × 1/5 = 1/50"
_A_RANGE = re.compile(rf"\s*(?<![\w.,])(?P<a>{_A_NUMBER})\s*(?:[-–]|to)\s*(?P<b>{_A_NUMBER})(?![\w.]*\d)")
_AN_UNKNOWN = re.compile(r"[*×✕✖·∙⋅]\s*[A-Z]\d?(?![\w/])")   # "10 mM × 50 ml = 1000 mM × V": an equation, and no result
_PERCENT = re.compile(r"\s*(?:%|percent\b)", re.I)
_A_STRENGTH = re.compile(rf"\s*(?P<n>{_A_NUMBER})\s*(?:g|grams?|(?P<milligrams>mg|milligrams?))\s*(?:/|per)\s*(?P<hundred>100\s*)?"
                         r"(?:(?P<milliliters>ml|millilit(?:er|re)s?)|l|lit(?:er|re)s?)\s*", re.I)
_PER_KILO = re.compile(r"(?:/|\bper)\s*kg\b", re.I)
_THOUSANDS = frozenset((1e3, 1e6, 1e9, 1e-3, 1e-6, 1e-9))
_SO_MANY_PER = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)(?: (?P<by>thousand|million|billion)\b)?(?: (?!\w*(?:grams?|mol\w*|lit(?:er|re)s?)\b)(?:[pc]fu|i?u|[a-z]{4,}))? "
                          r"(?:per|an?|(?<=units )1|(?<=cells )1|(?<=fu )1|(?<=lion )1|(?<=sand )1|in (?:each|every|an?|one)) ([munµμ]?l|(?:milli|micro)?lit(?:er|re))\b", re.I)   # ("20 units a microliter" is "20 units 1 microliter" by now)
_A_BARE_STRENGTH = re.compile(r"\b(?:at|is|it['’]?s|are|they['’]?re|was|runs?|measured|read)(?: (?:about|only|around|roughly|at))* (\d+(?:\.\d+)?)(?= (?:and|how|what|so|i|in the|but|right now|now|then)\b|\s*[.,?!](?!\d)|\s*$)", re.I)
_TO_EACH = re.compile(r"\s*(?:[a-zµμ]+\s*)?(?:/|\bper\b)\s*([munµμ]?l|(?:milli|micro)?lit(?:er|re))\b", re.I)
_SO_MANY = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
_TEN_TO_THE = re.compile(r"(?:\b(\d+(?:\.\d+)?) (?:times|x|×) )?\b10 to the (?:power of )?(\d{1,2})(?:th)?\b", re.I)


# "1 billion 73 million 741824" and "8 dollars and 40 cents": one number each
_IN_ONE_NUMBER = re.compile(r"(?<![\w.,])(?:(?P<b>\d{1,3}) billion(?:,? (?:and )?(?P<bm>\d{1,3}) million)?|(?P<m>\d{1,3}) million)(?:,? (?:and )?(?P<k>\d{1,3}(?:000|,000)) (?:and )?(?P<u>\d{1,3})|,? (?:and )?(?P<r>\d{4,6}|\d{1,3},\d{3})|,? and (?P<s>\d{1,3}))?(?![\w,]*\d|\.\d)", re.I)
_AND_CENTS = re.compile(r"(?<![\w.,])(\d{1,6}) (dollars?|euros?|pounds?|francs?)(?:(?:,? and)? (\d{1,2}) (?:cents?|pence)\b| (\d{2})(?=$|[.,;?!]| (?:per|each|a)\b))", re.I)


def _in_one(m: re.Match) -> str:
    n = {k: int((v or "0").replace(",", "")) for k, v in m.groupdict().items()}
    return f"{n['b'] * 10 ** 9 + (n['bm'] + n['m']) * 10 ** 6 + n['k'] + n['u'] + n['r'] + n['s']}" if sum(v is not None for v in m.groupdict().values()) > 1 else m[0]


def _powers(text: str) -> str:
    """"3.5 times 10 to the 5" as 350000: behind 3500 / 0.01 = 350,000 it was another number, and not said. And "one billion seventy-three million ..."
    behind 1,073,741,824, and "eight dollars and forty cents" behind 8.4, which are right as well."""
    text = _AND_CENTS.sub(lambda m: f"{int(m[1]) + int(m[3] or m[4]) / 100:.2f} {m[2]}", _IN_ONE_NUMBER.sub(_in_one, text))
    return _TEN_TO_THE.sub(lambda m: f"{float(m[1] or 1) * 10 ** int(m[2]):.0f}" if int(m[2]) <= 15 else m[0], text)


def _in_full(asked: str) -> str:
    """"A million", "5 times 10 to the 9" and "5e9", in figures."""
    asked = re.sub(r"\b(?:an?|one|1) (thousand|million|billion)\b", lambda m: f"{_SO_MANY[m[1].lower()]:.0f}", asked, flags=re.I)
    return _as_meant(_TEN_TO_THE.sub(lambda m: f"{float(m[1] or 1) * 10 ** int(m[2]):.0f}", asked))


def _as_they_gave_it(numbers: set[float], unit: str, done: Working) -> float:
    """What the numbers alone come to is in the unit that theirs had: 5 / 3 = 1.67 ml, for somebody with 5 microliters, was
    said, and 1,000,000 / 200,000 = 5 µl with "200,000 per milliliter" (2027-01-01). So many of `unit` it is then; 1 where
    that can't be told: another unit of theirs among them (20 µM of 10 mM), or one that they gave in two."""
    kind, size = quickparse.measure(unit)
    found = {quickparse.measure(t.unit) for t in (*done.theirs, *done.per, *done.steps) if t.unit and t.value in numbers}
    found |= {(k, its / 1000) for t in done.theirs if t.value not in numbers and t.value * 1000 in numbers for k, its in [quickparse.measure(t.unit)]}   # ("1500 / 6 = 250 ml", of 1.5)
    sizes = {its for k, its in found if k == kind}
    return sizes.pop() / size if len(sizes) == 1 and not any(k != kind and k in _WITH_UNITS for k, _ in found) else 1.0


_MADE_OF = {"vol": (0, 0, 1), "mass": (0, 1, 0), "amount": (1, 0, 0), "conc": (1, 0, -1), "conc_mass": (0, 1, -1), "gmol": (-1, 1, 0)}   # moles, grams and liters
_ITS_UNIT = r"(?: ?(?!x\b)[a-zµμ]+(?:/[a-zµμ]+)?\b)?"
_EACH_OF_THEM = re.compile(rf"([×✕✖·∙⋅*x/÷]?)\s*({_A_NUMBER})({_ITS_UNIT})", re.I)
_ONLY_TIMES = re.compile(rf"\s*{_A_NUMBER}{_ITS_UNIT}(?:\s*[×✕✖·∙⋅*x/÷]\s*{_A_NUMBER}{_ITS_UNIT})+\s*", re.I)


def _in_their_units(left: str, unit: str, done: Working) -> str | None:
    """The sum with the units they gave, where each of its numbers had one, and they make what it says it comes to: "20 / 10 = 2 ml", of 20
    picomoles and a 10 micromolar stock, and "10 × 5 / 1 = 50 ml", of 10 µM in 5 ml from 1 mM, were believed for their numbers, and
    are a thousand times too much (2027-01-01)."""
    if _ONLY_TIMES.fullmatch(left) is None:
        return None
    comes, out, its = [0, 0, 0], "", ("", 0.0)
    for sign, n, own in _EACH_OF_THEM.findall(left):
        value = float(n.replace(",", ""))
        units = {q.code for q in _amounts(_plain(f"{n} {own.strip()}"))} if own.strip() else {t.unit for t in done.theirs if _same(t.value, value)}
        if not units and not own.strip() and value in _THOUSANDS and value not in done.given | done.figures:
            continue   # ("× 1000": from one unit to another, and what it comes to says into which)
        sizes = {quickparse.measure(u) for u in units} or {(k, size / 1000) for t in done.theirs if _same(t.value * 1000, value) for k, size in [quickparse.measure(t.unit)]}
        if not sizes and value in done.bare and its[1] <= 1e-6:   # ("I need 1000 nanograms and my DNA is at 250": a microliter has that, and 4 ml were said)
            sizes = {"amount": {("conc", 1e-6)}, "mass": {("conc_mass", its[1] / 1e-6)}}.get(its[0], set())
        if len(sizes) != 1 or (its := [*sizes][0])[0] not in _MADE_OF:
            return None
        over = sign in ("/", "÷")
        comes = [a + (-b if over else b) for a, b in zip(comes, _MADE_OF[its[0]])]
        out += f"{' / ' if over else ' * ' if sign else ''}({value:.12g} * {its[1]:.12g})"
    kind, size = quickparse.measure(unit)
    return _times(out, 1 / size) if tuple(comes) == _MADE_OF.get(kind) else None


def _as_much(left: str, right: str, theirs: set[float], done: Working) -> bool:
    its, other = (sums.evaluate(in_one[0]) if (in_one := _in_one_size(side, theirs, done)) else None for side in (left, _BY.sub("* ", right)))
    return its is not None and other is not None and abs(its - other) <= 0.005 * abs(its)


def _not_so_long(left: str, right: str) -> bool:
    """"14:10 - 9:40 = 5 h 30 min": how long it is from one time of day to another, and not that long (2027-01-01)."""
    for words, sign in _IN_SIGNS:
        left = words.sub(sign, left)
    two, long = _FROM_TO.search(left), _A_LENGTH.match(right.lstrip(" ~≈"))
    if two is None or long is None:
        return False
    minutes, apart = _as_minutes(long[0]), _minutes(two["a"]) - _minutes(two["b"])
    return min(_apart_by(apart, minutes), _apart_by(-apart, minutes)) > max(1.0, 0.05 * minutes if _COMES_TO.match(right)["about"] else 0.0)


# "12:07 + 15 min (3×5) = 12:22": what the 15 are made of, and not 15 more. (It turned down a right answer, 2026-12-31.)
_AN_ASIDE = re.compile(r"(?<=[\w%.])\s*\([^()]*\)")


def _in_brackets(m: re.Match) -> str:
    inside = _A_LENGTH.sub(lambda m: f"{_as_minutes(m[0]):.12g} ", m[1])
    return m[0] if (v := sums.evaluate(inside)) is None else f"{v:.12g}{' min' if inside != m[1] else ''}"


def _go_over_a_time(left: str, right: str, done: Working) -> None:
    """One step that comes to a time of day: "2:10 + 1 h 27 min 30 s = 3:37:30", "noon minus 35 min packing = 11:25"."""
    for words, sign in _IN_SIGNS:
        left, right = words.sub(sign, left), words.sub(sign, right)
    left = _EACH.sub(" ", _AN_ASIDE.sub(" ", left))
    left = re.sub(r"\(([^()]*)\)", _in_brackets, left)   # "- (90 + 20) min", "- (1 h drying + 40 min pouring)"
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
        its = {u for n, u in done.long if n == abs(lengths[0][0])} if len(lengths) == 1 and not done.given & {24.0, 60.0} else set()
        if lengths[0][1] and len(its) == 1:
            lengths = [(lengths[0][0], its.pop())]   # ("+ 40 h", of their 40 minutes; but 60 times 5 minutes are 5 h)
        ends = [_minutes(m["at"])]   # (where it can end: a number without a unit is minutes, or hours, "8:00 + 2 + 30")
        for n, unit in lengths:
            ends = [end + n * _LONG[u] for end in ends for u in unit or "mh"][:64]
        if min(_apart_by(end, said) for end in ends) > 1:
            done.wrong_clocks.append(said)
            if len({round(end) % _DIAL for end in ends}) == 1:
                done.meant[said] = ends[0] % _DIAL
            return
        its, hour = done.halves.get(_minutes(m["at"]), ""), int(re.match(r"\D*(\d*)", m["at"])[1] or 0)
        if its and (_half(m["at"]) or ("p" if hour > 12 else its)) != its and _minutes(m["at"]) not in done.came_to:
            done.wrong_clocks.append(said)   # ("by 8 tomorrow morning", and "8 pm - 10 h = 10 am")
            return
        done.right_clocks.append(said)
        begins, comes = _half(m["at"]) or done.halves.get(_minutes(m["at"]), ""), next(end for end in ends if _apart_by(end, said) <= 1)
        done.half = ("a" if (comes + _DIAL * (begins == "p")) % (2 * _DIAL) < _DIAL else "p") if begins else _half(at["at"])
    done.came_to.append(said)


def _a_range(text: str) -> bool:
    """"10-15 ml": from one to the other. ("243-212" goes down: one less the other.)"""
    return any(float(b.replace(",", "")) > float(a.replace(",", "")) for a, b in re.findall(rf"({_A_NUMBER})[-–]({_A_NUMBER})", text))


_LONG_SAID = r"(?:hour|minute|second|day|week)s?"
_QUARTERS = (   # "an hour and three quarters", "one and a half hours"; "half an hour", "three quarters of an hour"
    re.compile(rf"\b(?P<whole>\d+(?:\.\d+)?)(?P<unit> {_LONG_SAID})? and (?:(?P<n>an?|3|three) )?(?P<of>half|quarters?)"
               rf"(?P<behind> {_LONG_SAID})?\b(?! (?:past|to)\b)"),
    re.compile(rf"\b(?P<whole>)(?:(?P<n>an?|1|3|three) )?(?P<of>half|quarters?)(?P<unit>)(?: of)? (?:an?|1)(?P<behind> {_LONG_SAID})\b"))


_MILLIONS = re.compile(r"(?<!of )\b(?:(\d+) and )?(?:half an?|an? half|an?) (thousand|million|billion)\b", re.I)   # "two and a half million"
_MOST = 1e15   # (past this it is no number of theirs: 600 digits are infinity, and that can't be rounded)


def _in_decimals(m: re.Match) -> str:
    """"1 and 3 quarters hours" (_QUARTERS) as "1.75 hours"."""
    unit = m["behind"] or m["unit"]
    part = 0.5 if m["of"] == "half" else 0.75 if m["n"] in ("3", "three") else 0.25
    return f"{float(m['whole'] or 0) + part:g}{unit}" if unit else m[0]


def _told(text: str) -> tuple[set[float], set[tuple[str, float]], set[float]]:
    """Every number in a text but its times of day: those by themselves, the amounts (in liters, grams, moles), and the
    lengths of time (in minutes)."""
    text = _MILLIONS.sub(lambda m: f"{float(m[1] or 0) + (0.5 if 'half' in m[0].lower() else 1):g} {m[2]}", _powers(quickparse.normalize(text)))
    plain = _plain(re.sub(rf"(?<![\d:])(?:{_CLOCK})", " ", _as_meant(text), flags=re.I))
    plain = re.sub(rf"(?<!half )(?<!of )\ban? (?={_LONG_SAID}\b)", "1 ", plain)
    for quarters in _QUARTERS:
        plain = quarters.sub(_in_decimals, plain)
    plain = re.sub(r"\b3 quarters\b", " ", plain)   # ("three quarters of them": not three)
    long, amounts = {_as_minutes(m[0]) for m in _A_LENGTH.finditer(plain)}, _amounts(plain)
    for q in reversed(amounts):
        plain = plain[:q.start] + " " + plain[q.end:]
    return {n for f in _ANY_NUMBER.findall(_A_LENGTH.sub(" ", plain)) if (n := float(f.replace(",", ""))) < _MOST}, \
        {(k, q.value * size) for q in amounts for k, size in [quickparse.measure(q.code)] if q.value < _MOST}, {n for n in long if n < _MOST}


def _is_one_of(n: float, known: set[float], most: float, as_written: bool = False) -> bool:
    """Whether n is one of them, rounded (by `most` of it, and with `as_written` in no more places than n has: 300 may stand for
    297, and 301 not for 300), or what lies between two of them."""
    last = (0.5 if most > 0.03 and n % 1 == 0.5 else _last_place(n)) if as_written else math.inf   # ("about two and a half", for 2.6)
    between = [abs(a - b) for a, b in itertools.combinations(known, 2) if a and b] if len(known) <= 40 else []
    return any(abs(n - k) <= min(most * abs(k), 0.999 * last) or _same(n, k) for k in (*known, *between))


def _last_place(n: float) -> float:
    """That of its last digit which isn't a nought: 100 for 300, and 0.1 for 2.5."""
    for place in (10.0 ** p for p in range(9, -7, -1)):
        if 0 < round(n / place) and abs(n / place - round(n / place)) < 1e-6:
            return place
    return 1e-6


def _parts(length: str) -> list[tuple[float, float, int]]:
    """"1 h 27.5 min": how many of each, how many minutes that is, and how many places it has."""
    return [(float(n.replace(",", "")), _LENGTHS[u[0].lower()], len(n.partition(".")[2])) for n, u in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*([a-z])", length, re.I)]


def _as_minutes(length: str) -> float:
    return sum(n * size for n, size, _ in _parts(length))


def _units_of(left: str, long: set[tuple[float, str]], rates: dict[float, str] | None = None) -> list[float]:
    """What the numbers alone may come to, in minutes: 300 ml at 0.85 ml a minute are 353 minutes, and 5.9 hours. Where one of
    them has a unit, or had one with them, only that, and what a factor that stands there makes of it: "60 days × 24 = 1440 h".
    (2700 s = 45 h was a right step, and "45 hours" said for 30 cycles of 90 seconds: 2027-01-01.)"""
    bare = {float(n.replace(",", "")) for n in _ANY_NUMBER.findall(_A_LENGTH.sub(" ", left))}
    found = {_parts(m[0])[-1][1]} if (m := _A_LENGTH.search(left)) else {_LENGTHS[u] for n, u in long if n in bare}
    if not found and rates:   # (divided by so much a minute, in any unit: "30000 / 250 = 120 seconds = 2 minutes" was said for two hours, 2027-01-01)
        under = [float(n.replace(",", "")) for n in re.findall(rf"[/÷]\s*({_A_NUMBER})", left)]
        found = {_LENGTHS[u] for n, u in rates.items() if any(_same(d, n * 1000.0 ** k) for d in under for k in (-2, -1, 0, 1, 2))}
    if len(found) != 1:
        return [*_LENGTHS.values()]
    its, by = found.pop(), bare & {7.0, 24.0, 60.0, 1440.0, 3600.0}
    return [its, *(its * n for n in by), *(its / n for n in by)]


def _another_length(left: str, right: str, roughly: bool, long: set[tuple[float, str]], rates: dict[float, str] | None = None) -> bool:
    """Whether a step that comes to a length of time comes to another one: "300 / 0.85 = 255 min", "255 min = 4 h 30 min"."""
    said = _A_LENGTH.match(right.lstrip(" ~≈"))
    if said is None or _a_range(left):
        return False
    minutes, (_, unit, places) = _as_minutes(said[0]), _parts(said[0])[-1]
    in_minutes = _A_LENGTH.sub(lambda m: f"({_as_minutes(m[0]):.12g})", left)
    came = [(sums.evaluate(made), sizes) for way, sizes in (*(((in_minutes, (1.0,)),) if in_minutes != left else ()), (left, _units_of(left, long, rates)))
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
    return [float((c.hour * 60 + c.minute) % _DIAL) for w in times.every(_no_times(_noon_as_twelve(text)), _ANY_DAY)
            if (c := w.pieces.get("clock")) is not None]


# What times.every takes for a time of day and is none: "put 1.25 ml in each", "diluted 1:50", "keep it at 4", "you need about 3".
# 10:40 was put in its place (2027-01-01).
_BEHIND_A_TIME = r"(?![\w:.]*\d| ?(?:[ap]\.?m\b|o'?clock))"
_AN_AMOUNT = re.compile(   # (but "at 3.30 the gel is done" is a time: two digits, and no unit behind them)
    r"(?<![\w:.])\d+\.(?:\d|\d{3,})(?!\d)|"
    r"(?<![\w:.])\d+\.\d+(?=\s*(?:[%°]|(?!(?:[ap]\.?m|in|on|and|or|so|but|then|to|today|tonight|tomorrow|sharp|at|when|if|as|which|for|"
    r"the|it|you|we|they|i|this|that|after|before)\b)[a-zµμ]))|"
    r"(?<!\bat )(?<!\bby )(?<!\btill )(?<!\buntil )(?<!\bfrom )(?<!\bto )(?<!\bbefore )(?<!\bafter )(?<![\w:.])\d+\.\d+"
    r"(?!\d| ?(?:[ap]\.?m|(?:this|in the) (?:morning|afternoon|evening)|today|tonight|tomorrow)\b)|"
    rf"\b(?:at|by|about|around) {_AN_HOUR} and a (?:half|quarter)\b", re.I)
_SET_TO = re.compile(
    r"\b(?:dilut\w*|ratio|use (?:it|them) (?=1:))[^.!?\d]{0,20}\b1:\d\d\b|\b1:\d\d(?= (?:dilution|ratio)\b)|"
    rf"\b(?:(?:keep|store|hold|chill|incubate)(?: [\w']+){{0,2}}|(?:leave|put|spin|set) (?:it|them|that)) at {_AN_HOUR}\b{_BEHIND_A_TIME}|"
    rf"\bat {_AN_HOUR}\b{_BEHIND_A_TIME}(?=[^.!?]{{0,40}}\b(?:freezer|fridge|cold room)\b)", re.I)
_DEGREES = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?) ?(?:degrees?\b|°)", re.I)
_ABOUT_SO_MANY = re.compile(rf"\b(?:about|around) {_AN_HOUR}\b{_BEHIND_A_TIME}", re.I)
_A_TIME_COMES = re.compile(r"(?:^|\b(?:done|finish\w*|ready|over|ends?|ending|start\w*|begin\w*|leave|stop\w*|free|back|be|until|till|at|by|or|is|it['’]?s|"
                           r"that['’]?s|yes|no|so)\b(?: [\w']+){0,3})[\s,]*$", re.I)


def _no_times(text: str) -> str:
    """The text with those crossed out, and everything where it was."""
    for none in (_AN_AMOUNT, _SET_TO):
        text = none.sub(lambda m: re.sub(r"[\w.:]", "x", m[0]), text)
    return _ABOUT_SO_MANY.sub(lambda m: m[0] if _A_TIME_COMES.search(text[max(0, m.start() - 60):m.start()]) else "x" * len(m[0]), text)


def _half(clock: str) -> str:
    """"a" or "p" for "1:40 am" and "21:40", and "" for "1:40"."""
    half, hour = re.search(r"([ap])\.?m", clock, re.I), int(re.search(r"\d+", clock)[0])
    return half[1].lower() if half else "p" if hour > 12 else "a" if not hour else ""


def _half_of(named: times.When) -> str:
    """"a" or "p", for "1:40 am", "1:40 in the afternoon" and "9:40 tonight", or ""."""
    part, clock = getattr(named.pieces.get("part") or named.pieces.get("day"), "part", ""), named.pieces["clock"]
    night = {"night": "p" if 5 <= clock.hour <= 11 else "a"}
    return {"a": "a", "p": "p"}.get(clock.half) or {"morning": "a", "afternoon": "p", "evening": "p", **night}.get(part, "")


_SAYS_YES = re.compile(r"\s*(?:yes|yeah|yep|yup|correct|exactly|that['’]?s (?:right|correct|enough|plenty))\b", re.I)
_SAYS_NO = re.compile(r"\s*(?:no|nope)\b", re.I)
_TOO_LITTLE = re.compile(r"\b(?:short|shy|too little|missing)\b|(?:\bnot|n['’]t)(?: \w+){0,2} enough\b", re.I)
_ENOUGH_LEFT = re.compile(r"\b(?:left over|to spare|enough|plenty)\b", re.I)
_IS_IT_ENOUGH = re.compile(r"\benough\b|\bsuffic\w+|\bdo i have\b|\bwill (?:that|it|this|they) (?:do|last|reach)\b|\b(?:do|does) \d[^.?!]{0,40}? do for\b", re.I)
_MORE_OR_LESS = re.compile(r"\b(?:under|over|above|below|within|beyond|(?:more|less|fewer|longer|shorter|higher|lower|bigger|smaller|stronger|weaker|faster|slower|greater|heavier|lighter|sooner|later) than|at (?:least|most)|up to|inside|past|too (?:much|little|many|few|long|short|strong|weak|high|low)|between)\b", re.I)
_IS_IT_RIGHT = re.compile(
    r"\b(?:is|was|were|are|did|does|sounds?|looks?)\b(?:[^.?!]|\.(?=\d))*\b(?:right|correct|ok|okay)\b|\b(?:right|correct|ok|okay|yeah|yes)\W*$|"
    # ("is that one milliliter", "is 2 grams in 50 mils a two percent gel", "that's 10 micromolar": a number behind it, or "an hour")
    r"\b(?:is|are|was|were|makes?|gives?|that['’]?s)\b(?:[^.?!]|\.(?=\d))*(?:\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|half|an? (?:hour|minute|day|week|quarter|third))\b)", re.I)
# In front of an amount: what they have (1), or what they need
_HAVE_OR_NEED = re.compile(r"(\b(?:have|has|had|got|there(?:['’]?s| is| are)|left|only|holds?|made|contains?)\b|['’]ve\b|"
                           r"\b(?:is|are|will|do|does|would|with|from|out of) (?:the |my |this |these |those )?$)|"
                           r"(\b(?:need\w*|want\w*|takes?|requires?|uses?|for|must|should)\b)", re.I)
_FROM_NOW = re.compile(r"\b(?:in|within|after|from now)\b", re.I)
_ASKS_WHEN = re.compile(r"\b(?:when(?:'?s)?|what time|how late|(?:the )?latest|by when)\b", re.I)


def _their_clocks(text: str, known: list[float] | None = None) -> list[float]:
    """...and as they say them of now, or of a shop: "it's a quarter to five", "they close at six". (known: what _clocks_in has of
    it, where nothing is said like that.)"""
    said = _with_at(_BY_NOW.sub(r"\g<hour>,", plain := _noon_as_twelve(text)))
    said = _AN_HOUR_ALONE.sub(lambda m: f"{m['before']}at {m['hour']}," if m["hour"] else f"{m['between']}at {m['one']},{m['and']}at {m['other']},", said)
    return known if known is not None and said == plain else _clocks_in(said)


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


def _in_one_step(question: str, lengths: list[float], clocks: list[float]) -> list[float]:
    """Each time of day in it, later and earlier by each length of time in it, and by all of those together."""
    theirs = _their_clocks(question, clocks) if lengths else []
    return [(at + way * long) % _DIAL for at in theirs for long in {*lengths, sum(lengths)} if long for way in (1, -1)]


def _on_the_dial(minutes: float) -> str:
    return f"{int(minutes) // 60 or 12}:{int(minutes) % 60:02d}"


def _with_at(text: str) -> str:
    """"Eight in the morning.": with the "at" that times.every wants in front of it."""
    return _SAID_WITHOUT_AT.sub(r"at \g<0>", _noon_as_twelve(text))


# "0.4 at 11 30 whats my doubling time": an hour and its minutes as they are typed, and the next word right behind them (times.every wants a mark there)
_TYPED_APART = re.compile(
    r"\b(?P<at>(?:at|since|from|until|till|by|around|about|before|after) )(?P<h>[1-9]|1\d|2[0-3]) (?P<m>[0-5]\d)(?= [a-z])(?! (?:%|percent|per ?cent|degrees?|celsius|c|f|k|rpm|rcf|x|g|kg|mg|ug|ng|"
    r"l|ml|ul|nl|mm|cm|m|um|nm|molar|(?:micro|milli|nano|pico|kilo|centi)\w+|mikes?|mics?|mils?|lit(?:er|re)s?|grams?|million|thousand|hundred|billion|point|cells?|colonies|plates?|tubes?|wells?|plants?|"
    r"h|hrs?|hours?|mins?|minutes?|secs?|seconds?|days?|weeks?|times|cycles?|volts?|bar|psi|units?|parts?|more|each|per|to|by|and a half)\b)", re.I)


def _noon_as_twelve(text: str) -> str:
    text = _TYPED_APART.sub(r"\g<at>\g<h>:\g<m>", text)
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
        not an_amount and places == 0 and off < 1 and said >= 1


def _plain(text: str) -> str:
    return quickparse.normalize(quickparse.as_units(text)).lower()


def _amounts(plain: str) -> list[quickparse.Qty]:
    """The amounts in a text (as _plain has it) that an answer is guarded for, in order."""
    found = quickparse._quantities(plain)
    for m in quickparse._EXTRA_UNITS.finditer(plain):
        if not any(q.start < m.end() and m.start() < q.end for q in found):
            code = next(k for k, v in m.groupdict().items() if v)
            found.append(quickparse.Qty(float(m[1]), quickparse.measure(code)[0], code, m.start(), m.end()))
    return sorted((q for q in found if quickparse.measure(q.code)[0] in (*_WITH_UNITS, "gmol")), key=lambda q: q.start)


_PER_ITS = re.compile(r"\s*(?:/|per)\s*(?:an? )?(k?g|kilo(?:gram)?s?|[munµμ]g|(?:milli|micro)?grams?|[munµμ]?l|(?:milli|micro)?lit(?:er|re)s?)\b")


def _per(plain: str, at: int) -> tuple[float, int]:
    """What an amount is for each of, behind it: "10 mg/kg", "0.015 g/ml". In grams and liters, and where that ends; 1 for
    nothing that is known here. (Left out, 10 mg/kg × 0.025 kg = 0.25 mg didn't add up, and it is right: 2027-01-01.)"""
    its = next(iter(_amounts(f"1 {m[1]}")), None) if (m := _PER_ITS.match(plain, at)) else None
    return (1.0, at) if its is None else (quickparse.measure(its.code)[1], m.end())


def _unit_behind(right: str, said: re.Match) -> tuple[str, float]:
    """The unit of the number a step comes to, if it has one that an answer is guarded for, and what it is for each of."""
    first = next(iter(_amounts(plain := _plain(right[said.start('n'):]))), None)
    return (first.code, _per(plain, first.end)[0]) if first is not None and first.start == 0 else ("", 1.0)


def _in_one_size(left: str, theirs: set[float], done: Working) -> tuple[str, bool, list[str]] | None:
    """The sum with each amount in liters, grams, moles or their strengths, whether a number without a unit is left in it,
    and what those amounts are; None without one."""
    t, out, at, bare = _plain(left), "", 0, False
    amounts = _amounts(t)
    if not amounts:
        return None

    def between(piece: str) -> str:
        nonlocal bare
        bare = bare or _ANY_NUMBER.search(piece) is not None
        return _EACH.sub(" ", _ANY_NUMBER.sub(lambda m: done._as_made(m[0], theirs), piece))
    kinds = []
    for q in amounts:
        kind, size = quickparse.measure(q.code)
        out, (per, ends) = out + between(t[at:q.start]), _per(t, q.end)
        out, at = out + _times(done._as_made(f"{q.value:.12g}", theirs, q.code), size / per), ends
        kinds.append(kind if ends == q.end else f"{kind} per")
    return out + between(t[at:]), bare, kinds


def _times(made: str, factor: float) -> str:
    return made if factor == 1 else f"(({made}) * {factor:.12g})"


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
