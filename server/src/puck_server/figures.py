"""Numbers that don't look like one. "Two dozen", "an hour and 20 minutes", "a gram and 200 milligrams" and "a quarter of 450 milliliters" are put in
figures here, before a calculator reads them (in_figures). And what has no figure but changes the sum as one would, "both", "in triplicate", "per kilo",
"and as much water", counts as a number left over (left_over).

A calculator steps back where a number of theirs has no place in its formula; that is what makes it safe to answer at all. It looked for digits. So two
liters for two dozen tubes were a liter each, an hour and 20 minutes at 5 milliliters a minute were 100 milliliters, and "10 milligrams per kilo from 2
milligrams per milliliter" was 5 milliliters for an animal of any size: 1,154 of 1,787 questions of that kind, made up with their answers, were
answered wrong, and none of them by the model (2027-01-01).
"""

from __future__ import annotations

import re

from . import quickparse

_N = r"\d+(?:\.\d+)?"
_IN_WORDS = {"a": 1, "an": 1} | {w: n for w, n in quickparse._SMALL.items() if 1 <= n <= 12}   # ("four and three quarters hours": left in words, as "four and three" is no number)
_SO_MANY = rf"(?<![\w.,:/-])(?P<n>{_N}|{'|'.join(_IN_WORDS)})"


def _value(word: str) -> float:
    return float(_IN_WORDS.get(word, word))


def _shown(x: float) -> str:
    return quickparse._plain(round(x, 9))


# ── a dozen, a couple ──

_DOZENS = re.compile(rf"(?<![\w.,:/-])(?:(?P<half>half an?) |(?P<n>{_N}|{'|'.join(_IN_WORDS)}) )?dozen(?P<s>s)?\b(?: of(?= (?:the|my|our|these|those|them)\b))?")
_A_COUPLE = re.compile(r"\b(?:an?|one|1) (?:couple|pair)(?: of)?(?: (?:the|my|our|these|those))? (?=(?!(?:of|more|hundreds?|thousands?|millions?|times|tens|primers?|gloves|tweezers|forceps|scissors|goggles)\b)[a-z]|\d+(?:\.\d+)?[ -]?(?:milli|micro)?(?:lit(?:er|re)s?|ml|l)[ -][a-z]+s\b)")


def _dozens(m: re.Match) -> str:
    if m["s"] and m["n"] is None and m["half"] is None:
        return m[0]   # ("dozens of tubes")
    return _shown(6 if m["half"] else 12 * _value(m["n"] or "a"))


# ── an hour and 20 minutes, two hours and a quarter ──

_SECONDS = {"week": 604800, "day": 86400, "hour": 3600, "hr": 3600, "minute": 60, "min": 60, "second": 1, "sec": 1}
_LONG = r"(?P<unit>week|day|hour|hr|minute|min|second|sec)s?"
_A_PART = r"(?:(?P<k>an?|one|1|three|3)[ -])?(?P<nth>half|quarter)s?"
_LONG_AND_A_PART = (
    re.compile(rf"{_SO_MANY} {_LONG} and {_A_PART}\b(?! (?:past|to|of|an?|hours?|minutes?)\b)"),   # "2 hours and a quarter"
    re.compile(rf"{_SO_MANY} and {_A_PART}[ -]{_LONG}\b"),                                         # "2 and a quarter hours"
    re.compile(rf"(?<!\band )(?<!\band a )(?<![\w.,:/-])(?P<n>){_A_PART}(?:(?: of)?(?: an?| 1) |[ -]){_LONG}\b"))      # "half an hour", "three quarters of an hour", "a half hour"
_LONG_AND_LONG = re.compile(rf"{_SO_MANY} {_LONG}(?: and | )(?P<m>{_N}) (?P<small>day|hour|hr|minute|min|second|sec)s?\b(?! (?:at|later|after|from)\b)")
_FOR_A_TIME = re.compile(r"\b(in|for|over|within|takes?|lasts?) an? (?=(?:week|day|hour|minute|second)\b(?! (?:and|or|from|after|before|ago)\b))")


def _long_and_a_part(m: re.Match) -> str:
    k = {None: 1, "three": 3, "3": 3}.get(m["k"], 1)
    return f"{_shown((_value(m['n']) if m['n'] else 0) + k / (2 if m['nth'] == 'half' else 4))} {m['unit']}s"


def _long_and_long(m: re.Match) -> str:
    big, small = _SECONDS[m["unit"]], _SECONDS[m["small"]]
    if not float(m["m"]) * small < big:
        return m[0]
    return f"{_shown(_value(m['n']) * big / small + float(m['m']))} {m['small']}s"


# ── a gram and 200 milligrams ──

_SIZES = {name: (kind, size) for kind, sizes in (
    ("mass", {1e3: "kilo kilos kilogram kilograms kg", 1.0: "gram grams g", 1e-3: "milligram milligrams mg", 1e-6: "microgram micrograms ug µg μg", 1e-9: "nanogram nanograms ng"}),
    ("vol", {1.0: "liter liters litre litres l", 1e-3: "milliliter milliliters millilitre millilitres ml", 1e-6: "microliter microliters microlitre microlitres ul µl μl"}),
    ("long", {1.0: "meter meters metre metres m", 1e-2: "centimeter centimeters cm", 1e-3: "millimeter millimeters mm"})) for size, names in sizes.items() for name in names.split()}
_UNIT = "|".join(sorted(_SIZES, key=len, reverse=True))
_MUCH_AND_MUCH = re.compile(rf"{_SO_MANY} ?(?P<unit>{_UNIT}) and (?P<m>{_N}) ?(?P<small>{_UNIT})\b(?! ?(?:/|(?:per|an?|each|every)\b))")
_PUT_TOGETHER = re.compile(r"\b(?:mix\w*|combin\w*|pool\w*|add\w*|plus|each|both|between|respectively|or|than|averages?|mean|median)\b")   # (then they may be two)


def _much_and_much(m: re.Match) -> str:
    (kind, big), (its, small) = _SIZES[m["unit"]], _SIZES[m["small"]]
    if kind != its or not float(m["m"]) * small < big * (1 - 1e-9) or small >= big:
        return m[0]
    return f"{_shown(_value(m['n']) + float(m['m']) * small / big)} {m['unit']}{'' if len(m['unit']) < 4 or m['unit'].endswith('s') else 's'}"


# ── a quarter of 450 milliliters ──

_A_PART_OF = re.compile(rf"(?<!\band )(?<!\bper )(?<![\w.,:/-])(?:(?P<k>an?|one|[1-9]) (?P<nth>{'|'.join(quickparse._PARTS)})s?|(?P<half>half|quarter)) of (?:(?:an?|my|the|our|those|these|all) )*"
                        rf"(?P<n>{_N})(?![\w:]*\d)(?! ?(?:(?:to|in|and|or) \d|%|percent|x\b|fold))")


def _a_part_of(m: re.Match) -> str:
    return _shown(float(m["n"]) * _value(m["k"] or "a") / quickparse._PARTS[m["nth"] or m["half"]])


# ── 5 times ten to the 6 ──

_POWER = re.compile(rf"(?<![\w.,:/-])(?P<n>{_N}) ?(?:times|x|×|\*) ?10 ?(?:\^|to the(?: power(?: of)?)?) ?(?P<k>\d{{1,2}})(?:th)?(?: power)?\b|(?<![\w.,:/-])(?P<m>{_N})e\+?(?P<e>\d{{1,2}})\b(?! ?(?:coli|\.))")


_FOLDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "ten": 10, "twenty": 20, "fifty": 50, "hundred": 100, "thousand": 1000}
_FOLD = re.compile(rf"\b(?:a |one )?({'|'.join(_FOLDS)})[ -]?fold\b")


def _in_full(m: re.Match) -> str:
    """"5000000" for "5 times 10 to the 6", where that is a whole number and not longer than anybody says one."""
    x = round(float(m["n"] or m["m"]) * 10.0 ** (k := int(m["k"] or m["e"])), 6)
    return f"{x:.0f}" if k <= 12 and x == round(x) and x < 1e15 else m[0]


def in_figures(t: str) -> str:
    """The same sentence (normalized, in small letters) with what is a number in figures."""
    t = _FOLD.sub(lambda m: f"{_FOLDS[m[1]]} fold", _POWER.sub(_in_full, t))
    t = _A_COUPLE.sub("2 ", _DOZENS.sub(_dozens, t))
    for some in _LONG_AND_A_PART:
        t = some.sub(_long_and_a_part, t)
    for _ in range(2):   # ("2 hours 15 minutes and 30 seconds")
        t = _LONG_AND_LONG.sub(_long_and_long, t)
    t = _FOR_A_TIME.sub(r"\1 1 ", t)
    t = re.sub(r"(?<=\d )kilos?\b(?! ?(?:bases?|daltons?|meters?|met(?:er|re)s?|watts?|volts?|pascals?|hertz)\b)", "kilograms", t)
    if not _PUT_TOGETHER.search(re.sub(r"\bhow much (?:(?:is|goes|do i (?:put|pour)|for|in|into|per) )*(?:each|every)\b", " ", t)):   # ("a liter and 200 milliliters for 30 plates, how much each")
        t = _MUCH_AND_MUCH.sub(_much_and_much, t)
    return _A_PART_OF.sub(_a_part_of, t)


# ── the same, more plainly ──

_TO_BEGIN_WITH = re.compile(r"^(?:(?:u[hm]+|er+m?|ok(?:ay)?|so|(?:hey )?puck|all ?right|well|hi|hey|yeah)\b[ ,]*)+(?=\w)")
# "In a mike", "of a gram". Not "60 nanograms a mike" or "30 units a mil": there it is "per", and no number.
_ONE_OF_IT = re.compile(rf"(?:^|(?<![\w'])(?:{'|'.join('in into of for from to on at by with and as is was be are i put add added take took need want have has had got get give use used using make made weigh weighed dissolve dissolved feed pump only just about that dilute diluted plate plated spread pipette pipetted load loaded inject injected mix mixed pour poured transform transformed resuspend resuspended digest'.split())}) )"
                        r"(?P<a>an?) (?=(?:(?:pico|nano|micro|milli|kilo)?(?:grams?|lit(?:er|re)s?)|(?:femto|pico|nano|micro|milli)?moles?|kilos?|mikes?|mils?|[mnµμu]?[gl]|k[g]|[fpnµμum]mol)\b(?! (?:or (?:two|so|2)|and (?:a|1) (?:half|quarter|bit))\b))")


def plainer(text: str) -> str:
    """What they said without the "um" and "ok so" in front, with "a gram" as 1 gram and every number in figures; "" where that is no different.

    For a question that nothing here can answer as it was said: of 198 that were left to the model, and worked out by it, 31 were ours to answer (2027-01-01)."""
    t = quickparse.normalize(text).lower().replace("’", "'")
    return "" if (plain := in_figures(with_ones(t))) == t else plain


def with_ones(t: str) -> str:
    """"1 gram" for "a gram", and nothing in front of what they say."""
    t = re.sub(r"\ba (?=(?:million|billion)\b)", "1 ", t)
    return _ONE_OF_IT.sub(lambda m: f"{m[0][:m.start('a') - m.start()]}1 ", _TO_BEGIN_WITH.sub("", t))


# ── what is as good as a number ──

_A_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
_HOW_MANY_OF_THEM = re.compile(
    r"\b(?:both|several|(?:a )?few|dozens?|couple|(?<!base )pairs? of|twice|thrice|(?:double|triple|quadruple)[ds]?(?![- ]?(?:strand|digest|distil|deioni|check|helix|sided))|"
    r"hal(?:f|ve[sd]?)|(?:du|tri|quadru)plicates?|(?:an?|one|two|three|\d) (?:third|quarter|fifth|sixth|eighth|tenth|hundredth)s?|the (?:whole|entire) (?:plate|box|rack|tray|bottle|batch)|"
    r"(?:just )?as (?:much|many)|(?:the )?same (?:amount|volume|weight|mass|number)|equal (?:volumes?|amounts?|parts?|weights?)|"
    r"an? (?:kilo(?:gram)?|(?:milli|micro|nano)?(?:gram|mole)) and|top(?:ped|ping)? (?:it |that |them )?(?:up|off)|pour(?:ed|ing)? (?:\w+ )?off|spill\w*|evaporat\w*|"
    r"(?:for|of) all of (?:them|those|these))\b|"
    r"(?<=[^\n]{12})\b(?:sorry|i mean|no wait|wait no|scratch that)\b")
_FOR_SO_MUCH_OR_SO_LONG = re.compile(
    r"\b(?:(?:per|(?:for |in )?(?:each|every)) (?:kilo(?:gram)?|kg|gram|g|milligram|mg|microgram|square|cubic|m2|hour|day|week|month|minute|second|year)|"
    r"an? (?:kilo(?:gram)?|kg|hour|day|week|month|minute|year)|hourly|daily|weekly|monthly)\b")
_ASKS_TWICE = re.compile(r"\b(?:how|what|when|which)\b.*\band (?:then )?(?:how|what|when|which|where)\b")


def left_over(rest: str, rates: bool = True) -> bool:
    """Whether anything is left that the formula has no place for, once all that it has read is taken out: a number, a word that is as good as one, or a
    second question. Without `rates`, "a day" and "per square meter" don't count: for a formula that has them in it."""
    return bool(_A_NUMBER.search(rest) or words_left(rest, rates))


def words_left(rest: str, rates: bool = True) -> bool:
    return bool(_HOW_MANY_OF_THEM.search(rest) or rates and _FOR_SO_MUCH_OR_SO_LONG.search(rest) or _ASKS_TWICE.search(rest))
