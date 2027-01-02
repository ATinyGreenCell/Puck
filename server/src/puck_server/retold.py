"""A short question that changes one thing of the last one, told in full: "And at 500?" after "I pump 250 microliters a minute, how
long for 30 milliliters?" is that question with 500 in it.

Asked of the model as it was said, it is where the sums went wrong: "make it five to one" got five times the insert of three to one,
"and at 500" came to three and a half seconds, and "and for 20 liters" was looked for online (twenty conversations with the real
model, 2027-01-01). Told in full, it goes where the first one went: to the calculators, or to the model with all that checks a sum.

Only what has one reading is told: the last question has one number of that kind, or one that stands behind the same word ("for 30
milliliters", "and for 60"). Else it is "", and the model hears what was said, as before. What was said stays in the conversation.
"""
from __future__ import annotations

import re
from typing import NamedTuple

from . import quickparse

LONGEST = 90        # characters of what changes one thing of a question
LONGEST_LAST = 300  # ...and of that question

_MASS, _VOLUME = r"(?:(?:pico|nano|micro|milli|kilo)?grams?|kilos?|[pnuµμmk]?g)", r"(?:(?:nano|micro|milli)?liters?|[nuµμm]?l|gallons?)"
_KINDS = (   # (the longest first: "milligrams per milliliter" is no mass)
    ("by weight", rf"{_MASS} ?(?:per|/|an?) ?(?:{_VOLUME}|{_MASS}|plate|jar|well|reaction)\b"),
    ("molar", r"(?:milli|micro|nano)?molar\b|[mnuµμ]m\b"), ("percent", r"percent\b|%"), ("ppm", r"ppm\b|parts per million\b"), ("fold", r"x\b"), ("units", r"units? (?:per|an?) \w+"),
    ("weight", r"(?:grams? per mole|g ?/ ?mol|(?:kilo)?daltons?|k?da)\b"),
    ("volume", rf"{_VOLUME}\b"),
    ("turns", r"(?:rpm|rcf|(?:times |x ?)g|revolutions per minute)\b"),
    ("mass", rf"{_MASS}\b"),
    ("length", r"(?:(?:kilo|mega)?bases?(?: pairs?)?|kilobase pairs?|base pairs?|[km]bp?|bp)\b"),
    ("time", r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)\b"),
    ("heat", r"(?:degrees?(?: (?:celsius|fahrenheit|c|f))?|celsius|fahrenheit|kelvin)\b"),
    ("distance", r"(?:(?:centi|milli|micro|kilo)?meters?|cm|inch(?:es)?|feet|foot)\b"),
    ("moles", r"(?:(?:pico|nano|micro|milli)?moles?|[pnuµμm]mol|ppfd|par)\b"),
    ("volts", r"(?:volts?|(?:milli)?amps?|watts?)\b"),
    ("money", r"(?:dollars?|euros?|cents?)\b"),
)
_A_RATE = re.compile(r" ?(?:/|an?|per|each|every) ?(?P<of>second|minute|hour|day|week|month)\b")
_A_RATIO = re.compile(r"(?<![\w.:])(?P<a>\d+(?:\.\d+)?)(?: to |:)(?P<b>\d+(?:\.\d+)?)(?![\w:]|\.\d)(?! (?:" + "|".join(unit for _, unit in _KINDS) + r"))")
_A_NUMBER = re.compile(r"(?<![\w.,:-])\d+(?:\.\d+)?(?![\w:]*\d)")
_NO_NOUN = {"to", "and", "or", "of", "is", "are", "was", "were", "in", "on", "at", "for", "with", "how", "what", "when", "i", "we", "it", "that", "then", "from", "by", "a", "an", "the", "each", "per", "but", "if",
            "instead", "now", "please", "total", "too", "my", "so", "do", "does", "did", "have", "has", "had", "need", "want"}
_FRONT = re.compile(r"(?:\b(?P<word>[a-z]+) )?(?:(?:an?|the|my|only|just|about|around|another|all|it|its) )*$")
_ON_EACH = re.compile(r" ?(?:per|/|an?|(?:(?:on|in|to|for) )?(?:each|every))\b")
_IT_IS = re.compile(r"\b([a-z]+) (?:is|was|are|were|has|had)(?: (?:about|only|just|at|now))* $")
_IN_FULL = {"ml": "milliliter", "ul": "microliter", "µl": "microliter", "μl": "microliter", "l": "liter", "nl": "nanoliter", "mg": "milligram", "ug": "microgram", "µg": "microgram", "μg": "microgram", "ng": "nanogram",
            "pg": "picogram", "g": "gram", "kg": "kilogram"}
_AT_THAT = {"by weight", "molar", "percent", "ppm", "fold", "units", "turns", "heat", "volts"}   # ("and at 0.75": how strong or how fast, and never how much)
_PREPOSITIONS = {"for", "at", "with", "in", "from", "to", "of", "by", "on", "every", "over", "after", "per"}


class Amount(NamedTuple):
    start: int
    end: int           # of the number and its unit, without "a minute"
    number: str
    after: int         # where the number itself ends
    kind: str          # "volume", "strength", "ratio", ...; "" without a unit
    noun: str          # "35 cycles", "a 2 kilobase insert": what it is of
    front: str         # the word in front of it: "for", "at", "plated"
    rate: str          # "minute", of "250 microliters a minute"
    unit: str = ""     # "microliter", however it was written


def amounts(t: str) -> list[Amount]:
    """The numbers of a sentence that has been normalized, each with what it is a number of."""
    found, taken = [], 0
    ratios = {m.start(): m for m in _A_RATIO.finditer(t)}
    for m in _A_NUMBER.finditer(t):
        if m.start() < taken:
            continue
        kind, end, rate, ratio = "", m.end(), "", ratios.get(m.start())
        if ratio is not None:
            kind, end = "ratio", ratio.end()
        else:
            gap = end + (t[end:end + 1] in (" ", "-"))
            for name, unit in _KINDS:
                if u := re.compile(unit).match(t, gap):
                    kind, end = name, u.end()
                    break
            if kind and (r := _A_RATE.match(t, end)):
                rate = r["of"]
        behind = _A_RATE.sub("", t[end:], count=1) if rate else t[end:]
        words = re.match(r"(?: of)?(?: (?:an?|the|my))?((?: [a-z][a-z'-]*){0,2})", behind)[1].split()
        noun = "" if not words or words[0] in _NO_NOUN else words[0] if len(words) < 2 or words[1] in _NO_NOUN else " ".join(words)
        if not noun and not kind and _ON_EACH.match(behind):
            noun = "each"   # ("8 per plate", "with 10 on each")
        elif not noun and (its := _IT_IS.search(t[:m.start()])):
            noun = its[1]   # ("the insert is 1 kb")
        front = _FRONT.search(t[:m.start()])
        unit = t[m.end():end].strip(" -") if kind and ratio is None else ""
        found.append(Amount(m.start(), end, m[0], ratio.end() if ratio else m.end(), kind, noun, (front["word"] or "") if front else "", rate, _IN_FULL.get(unit, _stem(unit))))
        taken = end
    return found


_LEAD = re.compile(
    r"^(?:(?:and|so|ok|okay|now|then|well|um|uh|oh|no|nope|sorry|actually|wait|but|great|thanks|thank you|cool|right|hey|puck|hmm?)[ ,.]+)*"
    r"(?:(?:what|how) (?:about|if)|what (?:is|would|was) (?:it|that)(?: be)?|what'?s (?:it|that)|let'?s say|say|suppose|if|the same|same(?: thing| again)?|make (?:it|that|this)|do (?:it|that|this))?[ ,]*"
    r"(?:(?:i|we|you) (?:(?:had|have|only|just|would|want(?:ed)? to|need(?:ed)? to) )*(?:(?P<verb>[a-z]+) )?|(?:it|its|it's|that|that's|they|there|this|the (?P<thing>[a-z]+))(?: (?:is|was|were|are|has|had|be))? )?")
_IN_FRONT = re.compile(r"(?:(?:for|with|at|in|from|to|of|by|on|every|over|after|there|were|was|are|is|an?|the|my|only|just|about|around|another|all|say) )*")
_ANY_VERB = {None, "have", "had", "want", "wanted", "need", "needed", "make", "made", "use", "used", "take", "took", "do", "did", "get", "got"}
_TAIL = re.compile(r"(?:,? (?:instead|then|now|total|in total|in all|as well|too|please|of (?:it|that|them|those)|ratio))*[ .?!]*$")
_ASKS = re.compile(r"\b(?:how|what|when|where|why|which|who|can|could|should|does|do|is|are|remind|timer|set|start|stop|turn)\b")
_ON_TOP = re.compile(r"\b(?:extra|more|less|fewer|spare|loss|margin|on top|again|left|over|too much|too little|plus|minus|times)\b")
_BEGINS = re.compile(r"^(?:and|so|ok|okay|now|then|no|nope|sorry|actually|wait|but|what about|what if|how about|if|the same|same|make|do|let'?s say|say|suppose|at|for|with|from|in|to)\b")


def _stem(word: str) -> str:
    return re.sub(r"(?:es|s)$", "", word)


def _the_one(new: Amount, last: list[Amount]) -> Amount | None:
    """Which number of the last question this takes the place of, where that can be told."""
    if new.kind:
        its = [a for a in last if a.kind == new.kind and (not new.rate or a.rate == new.rate)]
    elif new.noun:
        its = [a for a in last if a.noun and {*map(_stem, new.noun.split())} & {*map(_stem, a.noun.split())} and not a.kind]
    else:
        its = last
    if len(its) > 1 and new.noun and new.kind:   # ("a 2 kilobase insert")
        its = [a for a in its if {*map(_stem, new.noun.split())} & {*map(_stem, a.noun.split())}]
    if len(its) > 1 and new.front:
        same = [a for a in its if a.front == new.front]
        if not same and not new.kind and new.front == "for" and not any(a.noun and not a.kind for a in its):   # ("in 1.5 liters", "and for 500": a volume. But "12 jars")
            same = [a for a in its if a.kind == "volume" and not a.rate]
        if not same and new.front == "at":   # ("and at 500": a speed, and not what stands behind another such word)
            same = [a for a in its if a.rate] or [a for a in its if a.kind in _AT_THAT] or [a for a in its if a.front not in _PREPOSITIONS]
        if not same and not new.kind and new.front == "for" and float(new.number) >= 100:   # ("what rpm is 5000 g in a 15 centimeter rotor", "and for 10000")
            same = [a for a in its if a.kind == "turns" or a.kind == "mass" and a.unit in ("g", "gram") and any(b.kind == "distance" for b in its)]
        its = same or _by_its_unit(new, its) or [a for a in its if not a.rate and new.kind and new.front != "at"]
    elif len(its) > 1 and new.kind and not new.rate:   # ("what about 20 milliliters": of the bottle, not of the pump)
        its = _by_its_unit(new, its) or [a for a in its if not a.rate]
    return its[0] if len(its) == 1 else None


def _by_its_unit(new: Amount, its: list[Amount]) -> list[Amount]:
    """"What if it's 80 microliters", of 60 milliliters at 125 microliters a minute: the pump's. (It told how long 80 microliters take, 2027-01-01.)"""
    same = [a for a in its if a.unit == new.unit]
    return same if new.unit and len(same) == 1 else []


def in_full(text: str, last: str) -> tuple[str, str]:
    """The last question with what this one changes in it, and what that is ("20 liters"); two times "" where it isn't such a one,
    or where it can't be told what it changes."""
    if not text or len(text) > LONGEST or not last or len(last) > LONGEST_LAST:
        return "", ""
    t, whole = _plain(text), _plain(last)
    if (told := _some_more_of_it(t, whole))[0] or _ADDS_TO_IT.match(t) and _HOW_STRONG_THEN.search(whole) or _IN_SO_MUCH.match(t) and _PER_ML.search(whole):
        return told   # ("and in 50 milliliters", after a titer: how many are in there, and not how much was plated)
    if (told := _another_figure(t, whole))[0] or (told := _another_row(t, whole))[0] or (told := _so_much_of_that(t, whole))[0] or not _BEGINS.match(t):
        return told
    lead = _LEAD.match(t)
    core = _TAIL.sub("", t[lead.end():])
    found, its = amounts(core), amounts(whole)
    if len(found) != 1 or not its or _ASKS.search(core) or _ON_TOP.search(core) or not _IN_FRONT.fullmatch(core[:found[0].start]) or len(core[found[0].end:].split()) > 3 or \
            lead["verb"] not in _ANY_VERB and re.search(rf"\b{lead['verb']}\b", whole) is None:
        return "", ""
    new = found[0]._replace(front=found[0].front or lead["verb"] or "", noun=found[0].noun or lead["thing"] or "")
    # ("and with 5 mils of water": that is another thing, where they haven't spoken of water)
    old = _the_one(new, its) if new.noun in ("", "each") or any(re.search(rf"\b{re.escape(_stem(word))}", whole) for word in new.noun.split()) else None
    if old is None:
        return "", ""
    said = core[new.start:new.end]
    if not new.kind and old.kind == "volume" and not old.rate:   # ("for 1 liter", "and for 250": milliliters. But a pump stays at its microliters)
        unit = quickparse._quantities(whole[old.start:old.end])
        put = quickparse._volume_instead(quickparse.Another(number=float(new.number)), unit[0].value, unit[0].code) if unit else None
        if put is None:
            return "", ""
        said = f"{put[0]:.10g} {_SAID[put[1]]}"
    elif not new.kind:
        said = f"{new.number}{whole[old.after:old.end]}"
    said = _SEVERAL.sub(lambda m: m[0] if float(m[1]) == 1 else f"{m[0]}s", said)
    what = said if new.kind or old.kind else f"{said} {old.noun}"
    return f"{whole[:old.start]}{said}{whole[old.end:]}", f"{what} {'an' if old.rate == 'hour' else 'a'} {old.rate}" if old.rate else _A_RATE.sub("", what).strip()


_SEVERAL = re.compile(r"^(\d+(?:\.\d+)?) ?(?:(?:pico|nano|micro|milli|centi|kilo)?(?:gram|liter|meter|mole)|unit|second|minute|hour|day|week|month|volt)\b")


# ── and some more of it ──

_WATERED = r"(?:water|buffer|medium|media|broth|lb|diluent|solvent|saline|pbs|te|tris|ethanol|dmso|glycerol)"
_ADDS_TO_IT = re.compile(rf"^(?:(?:and|so|ok|okay|now|then|what if|if|i|we|also|suppose|say) )*(?:(?P<adds>add|put in|pour in|top it up with) )?(?P<another>another |an extra |one more )?(?P<n>\d+(?:\.\d+)?) ?(?P<unit>{_VOLUME})(?P<more> more)?(?: of)?(?: the| that| my)?(?: (?P<of>{_WATERED}))?"
                         r"(?: (?P<more2>more|to (?:it|that)|on top|extra))*(?: (?:then|now|too|as well))*[ .?!]*$")
_HOW_STRONG_THEN = re.compile(r"\bhow (?:strong|concentrated)\b|\bwhat(?:'?s| is| are| do| does| will| would)?\b.*\b(?:concentration|strength|molarity|percent|get|have)\b")
_IT_WENT_INTO = re.compile(rf"(?P<n>\d+(?:\.\d+)?) ?(?P<unit>{_VOLUME})(?= (?:of )?(?:(?:the|my|plain|sterile|more) )?{_WATERED}\b)")
_IN_SO_MUCH = re.compile(rf"^(?:(?:and|so|ok|okay|now|then|what about|how about) )*(?:how many (?:(?:is|are|do i have|would be) )?(?:that |it |there |those |cells |phages? |colonies )?)?(?:in|for) (?:all |the |my )*\d+(?:\.\d+)? ?{_VOLUME}(?: of (?:it|that))?[ .?!]*$")
_PER_ML = re.compile(r"\b(?:per|a) (?:ml|millilit(?:er|re))\b|/ ?ml\b|\btit(?:er|re)\b")


def _some_more_of_it(t: str, last: str) -> tuple[str, str]:
    """"And another 250 milliliters of water", after 50 milliliters of a stock and 150 of water, and how strong that is: 400 of water. (It took 250 for the 150, 2027-01-01.)"""
    m, its = _ADDS_TO_IT.match(t), [*_IT_WENT_INTO.finditer(last)]
    if m is None or not _HOW_STRONG_THEN.search(last) or len(its) != 1 or not (m["another"] or m["more"] or m["more2"] or m["adds"] and re.match(r"(?:\w+ )*?(?:then|now)\b", t)) or \
            m["of"] and m["of"] not in last:
        return "", ""
    more, was = (quickparse._quantities(f"{x['n']} {x['unit']}") for x in (m, its[0]))
    if not more or not was:
        return "", ""
    now = was[0].value + more[0].value * quickparse.measure(more[0].code)[1] / quickparse.measure(was[0].code)[1]
    said = f"{now:.10g} {_SAID.get(was[0].code, its[0]['unit'])}"
    return f"{last[:its[0].start()]}{said}{last[its[0].end():]}", f"{said} of {m['of'] or 'it'} in all"


_FIGURE = r"(?P<figure>average|mean|median|standard deviation|standard error|sem|sd|sum|total|coefficient of variation|cv|range|minimum|maximum|smallest|largest|biggest|highest|lowest)"
_THE_FIGURE = re.compile(rf"^(?:(?:and|so|ok|okay|now|then|what about|how about|what is|what's|whats|give me) )+(?:the |their |its )?{_FIGURE}(?: of (?:them|those|that|these))?[ .?!]*$")


def _another_figure(t: str, last: str) -> tuple[str, str]:
    """"And the median?", after the average of a few numbers."""
    asked, its = _THE_FIGURE.match(t), [*re.finditer(rf"\b{_FIGURE}\b", last)]
    if asked is None or len(its) != 1 or len(amounts(last)) < 3:
        return "", ""
    return f"{last[:its[0].start()]}{asked['figure']}{last[its[0].end():]}", ""


_TO_BEGIN = r"(?:(?:and|so|ok|okay|now|then|oh|no|sorry|wait|actually|but|what about|how about|what if i|what if|if i|if|can you|could you|please|i forgot(?: to add)?)[ ,]+)*"
_ITS_N = r"(?<![\w.])(?P<n>-?\d+(?:\.\d+)?)(?![\w:]*\d)(?: ?(?:percent|%|grams?|(?:milli|micro|nano)?(?:grams?|lit(?:er|re)s?)|colonies|cells))?"
_IT_STOPS = r"(?: (?:too|as well|also|to (?:it|that|them|those|the list|the row)|in there|in it|instead|please))*[ .?!]*$"
_ONE_MORE = re.compile(rf"^{_TO_BEGIN}(?:(?:also |just )?(?:add|adding|added|include|including|with|plus|put in|there'?s also|there is also|i also have|i also got)(?: in)? )?(?:an? |another |one more,? |the )?{_ITS_N}{_IT_STOPS}")
_ONE_LESS = re.compile(rf"^{_TO_BEGIN}(?:(?:without|minus|except|leave out|leaving out|leave off|take out|taking out|take away|drop|dropping|skip|ignore|ignoring|remove|not counting)) (?:the )?{_ITS_N}{_IT_STOPS}")
_ONE_ELSE = re.compile(rf"^{_TO_BEGIN}(?:the )?(?P<which>first|second|third|fourth|last|-?\d+(?:\.\d+)?)(?: (?:one|number|value|plate|reading|weight|count))? (?:is|was|were|should be|should have been|had been|has)(?: actually| really)? (?:an? )?{_ITS_N}{_IT_STOPS}")
_NTH = {"first": 0, "second": 1, "third": 2, "fourth": 3, "last": -1}


def _another_row(t: str, last: str) -> tuple[str, str]:
    """"Add a 23", "without the 12" and "no, the last one was 21", after the average of a few numbers. (It went to the model, and "and the median?"
    behind it was that of the numbers there were before, 2027-01-01.)"""
    if len([*re.finditer(rf"\b{_FIGURE}\b", last)]) != 1:
        return "", ""
    from . import formulas
    rows = [m for m in formulas._IN_A_ROW.finditer(last) if len(re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?", m[0])) > 1]
    if len(rows) != 1:
        return "", ""
    its = [m for m in re.finditer(r"(?<![\w.])-?\d+(?:\.\d+)?", rows[0][0])]
    now = [m[0] for m in its]
    if less := _ONE_LESS.match(t):
        here = [i for i, n in enumerate(now) if float(n) == float(less["n"])]
        if len(here) != 1 or len(now) < 3:
            return "", ""
        del now[here[0]]
    elif other := _ONE_ELSE.match(t):
        i = _NTH.get(other["which"]) if other["which"] in _NTH else next((i for i, n in enumerate(now) if float(n) == float(other["which"])), None)
        if i is None or not -len(now) <= i < len(now) or other["which"] not in _NTH and sum(float(n) == float(other["which"]) for n in now) > 1:
            return "", ""
        now[i] = other["n"]
    elif more := _ONE_MORE.match(t):
        if re.match(r"^(?:(?:and|so|ok|okay|now|then|oh|no|sorry|wait|actually|but|what about|how about|what if|if)[ ,]+)*(?:the )?-?\d", t) and not re.search(r" (?:too|as well|also)\b", t):
            return "", ""   # ("And 23?" may be anything)
        now.append(more["n"])
    else:
        return "", ""
    front, back = last[:rows[0].start() + its[0].start()], last[rows[0].start() + its[-1].end():]   # (with the unit behind the last of them)
    so_many = re.compile(rf"(?<![\w.,]){len(its)}(?![\w.,]*\d)(?= [a-z])")   # ("4 plates have 31, 28, 35 and 30 colonies")
    return f"{so_many.sub(str(len(now)), front)}{', '.join(now[:-1])} and {now[-1]}{back}", ""


_OF_THAT = re.compile(r"^(?:(?:and|so|ok|okay|now|then|what about|how about|what if it's|make it) )*(?:(?:at|with|for|in) )?(?:(?P<word>half|twice|double|triple|a quarter|a third|a tenth)|(?P<n>\d+) times)(?: of)? "
                      r"(?:that|the|this) (?P<of>strength|concentration|dose|volume|speed|time|length)[ .?!]*$")
_OF_WHAT = {"strength": ("by weight", "molar", "percent", "ppm", "fold", "units"), "volume": ("volume",), "speed": ("turns",), "time": ("time",), "length": ("length",)}
_BY = {"half": 0.5, "twice": 2.0, "double": 2.0, "triple": 3.0, "a quarter": 0.25, "a third": 1 / 3, "a tenth": 0.1}


def _so_much_of_that(t: str, last: str) -> tuple[str, str]:
    """"And half that strength?" (It was looked for online.)"""
    if (m := _OF_THAT.match(t)) is None:
        return "", ""
    kinds = _OF_WHAT.get(m["of"], _OF_WHAT["strength"])
    its = [a for a in amounts(last) if a.kind in kinds and not (a.rate and a.kind == "volume")]
    if len(its) != 1:
        return "", ""
    a = its[0]
    now = f"{float(a.number) * (_BY[m['word']] if m['word'] else float(m['n'])):.6g}{last[a.after:a.end]}"
    return f"{last[:a.start]}{now}{last[a.end:]}", now


def added(text: str, last: str) -> str:
    """The last question with something they tell afterwards ("I had diluted it one to ten")."""
    t = _plain(text)
    return "" if len(t) > LONGEST or len(last) > LONGEST_LAST or not re.search(r"\d", t) or _ASKS.search(t) or "?" in text else f"{_plain(last)}, {_LEAD_IN.sub('', t)}"


_LEAD_IN = re.compile(r"^(?:(?:and|so|ok|okay|now|then|well|um|uh|oh|no|sorry|actually|wait|but|by the way|hey|puck)[ ,.]+)*")
_SAID = {"L": "liters", "mL": "milliliters", "uL": "microliters"}


def _plain(text: str) -> str:
    from . import formulas   # (which asks this module nothing)
    return formulas._plain(text).strip()
