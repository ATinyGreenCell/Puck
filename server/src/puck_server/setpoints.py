"""What a step is set to: temperatures, times, speeds and enzyme units, and whether an answer's are its source's.

Nothing is calculated with them, so they are no quantities of quickparse's, and the number guard didn't look at them:
off a page with 72 degrees and 30 seconds, "Extend at 68 degrees Celsius for 2 minutes, according to NEB." was said (an
audit, 2026-12-22). They are looked at only with a source in view that sets something of the same kind itself; from
memory they may be said, as before. The source is read generously ("30-60 s", "37C", "1 h 30 min", a table's heading),
the answer strictly: a time only where it is how long something is done, not in "the flight takes 7 hours" or "two days
ago"."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

from .quickparse import _AND_BEFORE, _BETWEEN, _COMMA_BEFORE, _RANGE_START, normalize

TEMPERATURE, TIME, RPM, FORCE, UNITS, STRENGTH = (
    "a temperature", "a time", "a speed in rpm", "a speed in g", "enzyme units", "enzyme units per volume")
_SECONDS = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0}
_N = r"(?<![\w.,])(?P<n>\d+(?:\.\d+)?)"
_TIME = r"(?P<unit>s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?|w|wks?|weeks?)"
_TIME_SAID = r"(?P<unit>sec(?:ond)?s?|min(?:ute)?s?|h(?:ou)?rs?|days?|weeks?)"
_DEGREES = r"(?:[°º˚]|degrees?\b|deg\b)"
_PER_VOLUME = r" ?(?:/|per) ?(?P<unit>ml|millil\w*|[uµμ]l|microl\w*|l|lit\w*)\b"
# Every number of a kind, however it is written. A time in an answer is another matter (_HOW_LONG).
_WRITTEN = {
    TEMPERATURE: re.compile(rf"{_N}(?: ?-?{_DEGREES} ?(?P<unit>c|f|celsius|centigrade|fahrenheit)?(?![a-z])|"
                            r" ?[o8]?(?P<bare>c|f)(?!\w)| (?P<word>celsius|centigrade|fahrenheit)\b)"),
    TIME: re.compile(rf"{_N} ?-?{_TIME}(?![a-z])"),
    RPM: re.compile(rf"{_N} ?(?P<unit>k)? ?(?:rpm|revolutions per minute)\b"),
    FORCE: re.compile(rf"{_N} ?(?P<unit>k)? ?(?:(?:x|×|times|\*) ?g|rcf|g-force)\b"),
    UNITS: re.compile(rf"{_N} ?-?(?:u|iu|units?)\b(?!{_PER_VOLUME})".replace("?P<unit>", "?:")),
    STRENGTH: re.compile(rf"{_N} ?-?(?:u|iu|units?){_PER_VOLUME}"),
}
_FOR = (r"\bfor (?:(?:about|around|another|a|an|the|further|first|next|last|at|least|most|up|to|only|just|over|"
        r"roughly) ){0,3}")
_HOW_LONG = (
    re.compile(rf"{_FOR}(?:(?P<low>\d+(?:\.\d+)?) ?(?:-|–|to|or|and) ?)?(?P<n>\d+(?:\.\d+)?)[ -]?{_TIME_SAID}\b"
               r"(?! (?:ago|old|now|left|later|earlier|already|so far)\b)"),
    re.compile(rf"{_N}[ -]{_TIME_SAID} (?:at|on ice|each|per (?:kb|kilobase|cycle)|incubations?|spins?|digest\w*|"
               r"extensions?|denaturation|annealing|steps?|holds?|wash(?:es)?|soaks?|heat shock)\b"),
    re.compile(rf"(?:{_DEGREES}(?: ?[cf]\b| celsius| fahrenheit)?|\d ?c\b)[\s,;:|/()–-]{{0,4}}(?:then )?"
               rf"(?P<n>\d+(?:\.\d+)?)[ -]?{_TIME_SAID}\b"),
)
_COUNTED_FROM_A_DATE = re.compile(r"\b(?:been|since)\b")   # "they've been in the dark for five days"
# A temperature as a note writes it, with no unit at all: "the -80", "at 37", "to 4". Read in a source only, and
# never in an answer. Not part of a longer number, and not where a unit of its own follows: "at 13,000 rpm", "at 50
# mg/L" and "at 350°F" say what they are.
_A_UNIT_AFTER = (r"(?!\s*(?:[°º˚%]|deg|celsius|centigrade|fahrenheit|[munpkµμ]?(?:g|l|m|mol)\b|min|sec|h|hr|hrs|"
                 r"hours?|minutes?|seconds?|days?|weeks?|months?|years?|rpm|psi|rcf|x\b|times|units?|u\b|inches|"
                 r"inhg|bar|kpa|atm|v\b|volts?|ph\b|od\b))")
_BARE_DEGREES = re.compile(r"(?:(?<![\w.,])-\s?|\b(?:at|to|the|minus)\s+)(?P<n>\d{1,3})(?!\d|[.,]\d)" + _A_UNIT_AFTER)
_SETS_A_TEMPERATURE = re.compile(rf"\d ?-?(?:{_DEGREES}|(?:celsius|centigrade|fahrenheit)\b)", re.I)
_CAPITAL_C = re.compile(r"(?<![\w.,])\d{2,3} ?C\b")
_IN_GRAMS = re.compile(r"(?<![\w.,])(?P<n>\d{3,6}) ?g\b")   # "centrifuge at 12,000 g": in a source only
_SPINS = re.compile(r"centrifug|\bsp[iu]n|\bpellet")
_ABOUT = re.compile(r"\b(?:about|around|roughly|approximately|nearly|almost|some|just (?:over|under)) $")
_SLASH_BEFORE = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?) ?°? ?[cf]? ?/ ?$")   # "46/35 °F"
# A table with its unit in the heading, "Temp (°C)": then any number of the source may be one.
_HEADINGS = {
    TEMPERATURE: re.compile(r"[(\[] ?[°º˚o]? ?(?P<unit>[cf]) ?[)\]]"), TIME: re.compile(rf"[(\[] ?{_TIME} ?[)\]]"),
    RPM: re.compile(r"[(\[] ?rpm(?P<unit>) ?[)\]]"), FORCE: re.compile(r"[(\[] ?(?:[x×] ?g|rcf)(?P<unit>) ?[)\]]"),
    UNITS: re.compile(r"[(\[] ?(?:u|units)(?P<unit>) ?[)\]]"),
    STRENGTH: re.compile(rf"[(\[] ?(?:u|units){_PER_VOLUME} ?[)\]]"),
}
_AN_HOUR = r"(hours?|hrs?|minutes?|mins?|days?|weeks?)\b"
_WORDED = [(re.compile(p), r) for p, r in (
    (rf"\bhalf an? (?={_AN_HOUR})", "0.5 "), (r"\b(?:an?|one) (?=(?:hour|minute|day|week)\b)", "1 "),
    (r"\b(\d+) (hour|minute|day|week)s? and a half\b", r"\1.5 \2s"), (rf"\b(\d+) and a half (?={_AN_HOUR})", r"\1.5 "))]
_AND_MINUTES = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?) ?(?:h|hrs?|hours?)(?: and)? ?(\d+) ?(?:m|mins?|minutes?)\b")


def _read(text: str) -> str:
    t = re.sub(r"\s+", " ", normalize(text).lower())
    for pattern, digits in _WORDED:
        t = pattern.sub(digits, t)
    return _AND_MINUTES.sub(lambda m: f"{float(m[1]) * 60 + float(m[2]):g} minutes", t)


def _sizes(kind: str, n: float, unit: str) -> list[float]:
    """The number in the unit its kind is compared in. A temperature without a scale may be either."""
    unit = unit or ""
    if kind == TEMPERATURE:
        fahrenheit = (n - 32) / 1.8
        return [fahrenheit] if unit.startswith("f") else [n] if unit else [n, fahrenheit]
    if kind == TIME:
        return [n * _SECONDS[unit[0]]]
    if kind == STRENGTH:
        return [n / (1000 if unit.startswith(("ml", "mil")) else 1e6 if unit.startswith("l") else 1)]
    return [n * 1000 if unit == "k" else n]


def _unit(m: re.Match) -> str:
    groups = m.groupdict()
    return groups.get("unit") or groups.get("bare") or groups.get("word") or ""


def _in_a_source(t: str, kind: str) -> Iterator[tuple[float, float]]:
    """Every setting of a kind, from ... to: a range is one, a list is several."""
    for m in (*_WRITTEN[kind].finditer(t), *(_IN_GRAMS.finditer(t) if kind == FORCE else ())):
        unit = _unit(m)
        for high in (sizes := _sizes(kind, float(m["n"]), unit)):
            yield high, high
        before = t[max(0, m.start("n") - 60):m.start("n")]
        for low in (_RANGE_START, _BETWEEN):
            if (first := low.search(before)):
                yield from ((min(a, b), max(a, b)) for a, b in zip(_sizes(kind, float(first[1]), unit), sizes))
        while (one := next((x for p in (_COMMA_BEFORE, _AND_BEFORE, _SLASH_BEFORE) if (x := p.search(before))), None)):
            yield from ((size, size) for size in _sizes(kind, float(one[1]), unit))
            before = before[:one.start(1)]
    if kind == TEMPERATURE:
        # A lab notebook writes a temperature without any unit: "in the -80", "1 hour at 37 in SOC", "stratified at
        # 4 for two weeks". Only a temperature is written that way -- a time, a speed and enzyme units always carry
        # theirs -- so where the source sets temperatures at all, these are its temperatures too. Without them an
        # answer that spells one out ("They're in the minus 80 degree freezer") was held back as a number the note
        # doesn't have (an audit, 2026-12-22).
        for m in _BARE_DEGREES.finditer(t):
            yield from ((size, size) for size in _sizes(kind, float(m["n"]), ""))
    for heading in _HEADINGS[kind].finditer(t):
        for n in re.findall(r"(?<![\w.,])\d+(?:\.\d+)?", t):
            yield from ((size, size) for size in _sizes(kind, float(n), heading["unit"]))
    if kind == TIME and "overnight" in t:
        yield 8 * 3600.0, 20 * 3600.0


def _in_an_answer(t: str) -> Iterator[tuple[str, float, str, bool]]:
    """(kind, number, unit, whether it is said with an "about") for each setting an answer names."""
    for kind, pattern in _WRITTEN.items():
        if kind != TIME:
            for m in pattern.finditer(t):
                about = bool(_ABOUT.search(t[max(0, m.start() - 20):m.start()]))
                yield kind, float(m["n"]), _unit(m), about
                if (first := _RANGE_START.search(t[max(0, m.start() - 20):m.start()])):
                    yield kind, float(first[1]), _unit(m), about
    if not _COUNTED_FROM_A_DATE.search(t):
        for pattern in _HOW_LONG:
            for m in pattern.finditer(t):
                about = "about" in m[0] or "around" in m[0] or "roughly" in m[0]
                yield TIME, float(m["n"]), m["unit"], about
                if m.groupdict().get("low"):
                    yield TIME, float(m["low"]), m["unit"], about


class Setpoints:
    """What the source of an answer sets its steps to: read once, and only when a sentence of the answer names any."""

    def __init__(self, source: str, rest: str = "") -> None:
        """rest: what else was said or shown. It may be said again, but it is no reason to check anything."""
        self._source, self._rest = source, rest
        self._sets: dict[str, list[tuple[float, float]]] = {}   # kind -> its settings; [] when the source has none

    def _settings(self, kind: str) -> list[tuple[float, float]]:
        if kind not in self._sets:
            t = _read(self._source)
            sets = any(p.search(t) for p in _HOW_LONG) if kind == TIME else \
                _SETS_A_TEMPERATURE.search(t) or _CAPITAL_C.search(self._source) if kind == TEMPERATURE else \
                _WRITTEN[kind].search(t) or kind == FORCE and _IN_GRAMS.search(t) and _SPINS.search(t)
            self._sets[kind] = list(_in_a_source(f"{t} . {_read(self._rest)}", kind)) if sets else []
        return self._sets[kind]

    def not_there(self, sentence: str, ours: Iterable[float] = ()) -> str:
        """What the sentence sets something to that its source doesn't, for the log; "" when nothing. ours: what Puck
        worked out for it just now."""
        ours = tuple(ours)
        for kind, n, unit, about in _in_an_answer(_read(sentence)):
            if any(abs(n - v) <= 1e-6 * max(1.0, abs(v)) for v in ours) or not (known := self._settings(kind)):
                continue
            give = (1.5 if about else 0.6) if kind == TEMPERATURE else 0
            share = 0.0 if kind == TEMPERATURE else 0.1 if about else 0.01
            if not any(a * (1 - share) - give <= size <= b * (1 + share) + give
                       for size in _sizes(kind, n, unit) for a, b in known):
                return f"{n:g} {unit} ({kind})"
        return ""
