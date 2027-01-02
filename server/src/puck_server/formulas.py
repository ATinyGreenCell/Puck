"""What two or three amounts of theirs come to by a formula that leaves nothing to choose: so much of a stock in so much more, a rotor's speed
and its force, colonies per milliliter, a doubling time, the strength of DNA by its A260, and others that are asked for at a bench every day.

The model mostly sets these up right, and not every time: asked the same fifty sums three times over, it got eleven of them wrong at least
once (2027-01-01). "What rpm is 12,000 g with an 8.4 centimeter rotor": "About 11,303,946 rpm." A doubling time without the ln 2 in it, 120
colonies from a one to a thousand without the thousand, 20 microliters into 1 milliliter in place of their 10. So these are worked out here
(answer), where every number in the question has its place in the formula; one number more, and it is left to the model. Of moles the model's own
are said, where they are what they have to be (so_many_moles).
"""

from __future__ import annotations

import math
import re
import statistics
from datetime import datetime, timedelta

from . import figures, labcalc, molar_masses, quickparse, safety, times, working

RCF = 1.118e-5   # times the radius in cm, times rpm squared: so many g
_ONE_IN = re.compile(r"(?<![\w.:,])(?<!\bod )(?:an? |one )?(?:1|one)(?: part)?(?: ?: ?| (?:to|in) )(?P<n>\d{1,10})(?![\w:.,]*\d)|(?<![\w.,])(?P<fold>\d{1,10})(?:-| )?fold\b", re.I)
_INTO = re.compile(r"\b(?:in|into|to|with|plus|and|add|adding|added|up)(?: (?:a|an|my|the|about|another|total|final|of|volume|to|up|it|i|we|then|made|make|bring|fill|filled))*\s*$", re.I)
_ADDED = re.compile(r"\b(?:plus|and|with|add|adding|added to|on top of)(?: (?:a|an|my|the|about|another))*\s*$", re.I)
_IN_ALL = re.compile(r"\b(?:to|up to|total|final|altogether)(?: (?:a|an|about|volume|of|total|final))*\s*$", re.I)
_OF_LIQUID = re.compile(r"\s*(?:more )?(?:of )?(?:my |the |more |plain |sterile |fresh )?(?:water|buffer|medi(?:a|um)|lb|ms|te|pbs|tbs|tris|ethanol|dmso|diluent|saline|broth|solvent|culture)\b", re.I)
_TOTAL_BEHIND = re.compile(r"\s*(?:in )?(?:total|final|altogether|all together|all in all)\b", re.I)


def is_it_so(text: str) -> str:
    """"Yes, that's 1 millimolar." or "No, that's 0.1 millimolar.", for somebody who mixes a stock with something and asks if that has the
    strength they name; "" where it isn't plain which amount is which."""
    if not quickparse.asks_if_so(text):
        return ""
    t = quickparse.normalize(text).lower()
    found = [q for q in quickparse._quantities(t) if q.family == "vol" or q.family.startswith("conc")]
    strengths, volumes = [q for q in found if q.family != "vol"], [q for q in found if q.family == "vol"]
    if len(strengths) != 2 or found[-1] is not strengths[1]:
        return ""
    stock, asked = strengths
    (kind, size), (its_kind, its_size) = quickparse.measure(stock.code), quickparse.measure(asked.code)
    parts = [m for m in _ONE_IN.finditer(t) if m.end() <= asked.start]
    if kind != its_kind or not stock.value or not asked.value:
        return ""
    strong = stock.value * size / its_size   # (in the unit they ask in)
    if not volumes and len(parts) == 1:   # "is a one to fifty dilution of a 50 millimolar stock one millimolar"
        by = float(parts[0]["n"] or parts[0]["fold"])
        return _said(asked, strong / by, strong / by) if by > 1 else ""
    if len(volumes) != 2 or parts or stock.start > volumes[1].start:
        return ""
    little, much = volumes
    between = t[(stock if stock.start > little.start else little).end:much.start]
    if stock.start > little.start and not re.fullmatch(r"\s*(?:of )?(?:an? |my |the |our |some |that )?(?:[a-z]+ )?", t[little.end:stock.start]) or not _INTO.search(between):
        return ""
    a, b = (q.value * quickparse.measure(q.code)[1] for q in volumes)
    if not 0 < a <= b or re.search(r"\b(?:from|out of|then|again|twice|times|each)\b", t[:asked.start]):
        return ""
    in_all, added = strong * a / b, strong * a / (a + b)
    if _IN_ALL.search(between) or _TOTAL_BEHIND.match(t[much.end:]):
        added = in_all
    elif _ADDED.search(between) or _OF_LIQUID.match(t[much.end:]) and a / b > 0.03:
        in_all = added
    return _said(asked, in_all, added, labcalc._volume_phrase(much.value, much.code))


def _said(asked: quickparse.Qty, in_all: float, added: float, volume: str = "") -> str:
    if any(abs(its - asked.value) <= 0.025 * asked.value for its in (in_all, added)):
        return f"Yes, that's {_strength(asked.value, asked.code)}."
    if abs(in_all - added) <= 0.03 * in_all:
        return f"No, that's {_strength(in_all, asked.code)}."
    return f"No. That's {_strength(in_all, asked.code)} if the {volume} are everything together, and {_strength(added, asked.code)} if they come on top."


_SMALLER = {"M": "mM", "mM": "uM", "uM": "nM", "mg/mL": "ug/mL", "ug/mL": "ng/mL", "g/L": "mg/L"}


def _strength(value: float, code: str) -> str:
    while value < 0.0995 and code in _SMALLER:
        value, code = value * 1000, _SMALLER[code]
    return f"{labcalc.fmt(value)}{'' if code == 'X' else ' '}{labcalc._word(code)}"


# ── a rotor: RCF = 1.118e-5 × r × rpm² ──

_LONG = r"(?<![\w.,])(?P<n>\d+(?:\.\d+)?)[ -]?(?P<unit>cm|centimet(?:er|re)s?|mm|millimet(?:er|re)s?|in(?:ch(?:es)?)?)\b(?! ?(?:tubes?|dish|plate|petri))"
_RADIUS = re.compile(_LONG)
_TURNS = re.compile(r"(?<![\w.,])(?P<n>\d+(?:\.\d+)?)(?P<k> ?k| thousand)? ?(?:rpms?|revolutions (?:per|a) minute)\b")
_PULLS = re.compile(r"(?<![\w.,])(?P<n>\d+(?:\.\d+)?)(?P<k> ?k| thousand)? ?(?:(?:x|×|times|\*) ?g(?:'s)?|g[ -]?force|g'?s|rcf|g)\b(?! ?(?:of|/|per)\b)")
_ROTORS = re.compile(r"\b(?:rotors?|rpms?|rcf|centrifuge\w*|spin\w*|spun|g[ -]?force|revolutions)\b")
_HOW_FAST = re.compile(r"\b(?:(?:what|how many|which)(?:'?s| is| are| does)?(?: the| that)?(?: \w+)? (?:rpms?|speed|revolutions)|how fast|in(?:to)? rpms?|rpms? (?:is|are|for|do|to))\b")
_HOW_HARD = re.compile(r"\b(?:(?:what|how many|how much|which)(?:'?s| is| are| does)?(?: the| that)?(?: \w+)? (?:g|g'?s|rcf|g[ -]?force|times g|x g)|in(?:to)? (?:g|gs|rcf|times g|x g)|(?:g[ -]?force|rcf) (?:is|are|for|do))\b")


_BESIDE_A_ROTOR = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)? ?(?:(?:more |full )?(?:minutes?|mins?|seconds?|secs?|hours?|hrs?)|(?:degrees?|°)(?: ?(?:celsius|centigrade|c))?|c)\b|"
                             r"(?<![\w.])\d+(?:\.\d+)? ?(?:milliliters?|ml|microliters?|[uµμ]l|liters?|l)\b(?:[ -](?:\w+ )?(?:tubes?|rotors?|bottles?|falcons?|conicals?|buckets?|eppendorfs?|culture))?")


def a_rotor(text: str) -> str:
    """"About 11,300 rpm.": what makes that force at that radius, or the force it is; "" without both, or with anything else."""
    t = re.sub(r"\s+", " ", quickparse.normalize(text).lower())
    if not _ROTORS.search(t):
        return ""
    radii, turns, pulls = [*_RADIUS.finditer(t)], [*_TURNS.finditer(t)], [*_PULLS.finditer(t)]
    if len(radii) != 1 or len(turns) + len(pulls) != 1:
        return ""
    unit = radii[0]["unit"]
    r = float(radii[0]["n"]) * (0.1 if unit.startswith(("mm", "milli")) else 2.54 if unit.startswith("in") else 1.0) / (2 if re.search(r"\bdiameter\b|\bacross\b", t) else 1)
    given = (turns or pulls)[0]
    n = float(given["n"]) * (1000 if given["k"] else 1)
    if not 1 <= r <= 50 or n <= 0 or _ANY.search(_BESIDE_A_ROTOR.sub(" ", _taken_out(t, radii[0], given))):
        return ""   # ("I have two rotors, 8 and 15 centimeters": which?)
    if pulls and _HOW_FAST.search(t):
        return f"About {labcalc.fmt(math.sqrt(n / (RCF * r)))} rpm."
    if turns and _HOW_HARD.search(t):
        return f"About {labcalc.fmt(RCF * r * n * n)} times g."
    return ""


# ── what they all read ──

_SMALL = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
_COUNT = rf"(?:\d+|{'|'.join(w for w in _SMALL if w != 'zero')})"
_TENTHS = re.compile(r"(?<![\w.])(?:10 ?(?:\^|\*\*|to the (?:power of )?) ?(?:-|−|minus |negative )|1 ?e-)(?P<power>\d{1,2})(?:th)?\b(?! ?(?:cells|per)\b)")
_PER_ML = re.compile(r"\b(?:per|a|in (?:a|one|1)) (?:1 )?(?:ml|millilit(?:er|re))\b|/ ?ml\b|\btit(?:er|re)\b")
_ANY = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")


def _n(word: str) -> float:
    return float(_SMALL[word] if word in _SMALL else word)


def _plain(text: str) -> str:
    """Their words with the numbers in figures, "two dozen" as well (figures.py), and "one to ten" wherever it stands as "1 to 10" ("four one to 2 dilutions")."""
    t = figures.in_figures(re.sub(r"\s+", " ", quickparse.normalize(text).lower()).replace("’", "'"))
    t = re.sub(r"\b(last|first|next|final|this|that|each|other|new|old) 1\b", r"\1 one", t)
    return re.sub(rf"(?<![\w.])(?:one|1) (to|in) (?:(\d{{1,5}})|({'|'.join([*_SMALL][2:])}))s?\b", lambda m: f"1 {m[1]} {m[2] or _SMALL[m[3]]}", t)


def _taken_out(t: str, *spans: re.Match | tuple[int, int] | None) -> str:
    """The text without what has been read of it: a number that is left is one that the formula has no place for."""
    for a, b in sorted((m.span() if isinstance(m, re.Match) else m for m in spans if m), reverse=True):
        t = f"{t[:a]} {t[b:]}"
    return t


def _by_how_much(t: str) -> tuple[float, re.Match] | None:
    """The one dilution they name, "1 to 1000", "10 to the minus 5", "fiftyfold"; (1, None) for none at all, and None for what isn't plain."""
    found = [(float(m["n"] or m["fold"]), m) for m in _ONE_IN.finditer(t)] + [(10.0 ** int(m["power"]), m) for m in _TENTHS.finditer(t)]
    if len(found) == 1 and found[0][0] > 1:
        return found[0]
    return None if found or re.search(r"(?<!un)dilut|\btenfold|\bhundredfold|\bthousandfold", t) else (1.0, None)


def _so_many(x: float) -> str:
    """"45 million", "1,600"."""
    for size, word in ((1e15, None), (1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
        if x >= 0.9995 * size:
            return f"{labcalc.fmt(x / size)} {word}" if word else f"{x / 10 ** math.floor(math.log10(x)):.3g} times 10 to the {math.floor(math.log10(x))}"
    return labcalc.fmt(x)


def _so_long(minutes: float) -> str:
    from . import commands
    if minutes >= 2880:
        return f"{labcalc.fmt(minutes / 1440)} days"
    if minutes < 1 and labcalc.fmt(minutes * 60) != "1":   # (3.24 seconds are no 3)
        return f"{labcalc.fmt(minutes * 60)} seconds"
    return commands.say_duration(round(minutes * 60) if minutes < 10 else round(minutes) * 60)


# ── growth ──

_DOUBLES = re.compile(r"\b(?:doubling|generation) times?\b|\bhow (?:long|fast|often|quick(?:ly)?)\b.*\bdoubl(?:e|es|ed|ing)\b")
_CLOCK = re.compile(r"\b(?:at|since|from|until|till|by) (?:(?P<named>noon|midnight)|(?:(?P<part>half|(?:a )?quarter|\d{1,2})(?: minutes)? (?P<way>past|to) )?"
                    r"(?P<h>\d{1,2})(?:[: ](?P<m>[0-5]\d))?)(?: o'?clock)?\b(?!\.?\d| ?(?:%|percent|degrees?|°|c\b|rpm|x\b|[munµ]?[lgm]\b|million|thousand|cells|hours?|minutes?|days?))")
_OTHER_HALF = re.compile(r"\b(?:yesterday|tomorrow|overnight|tonight|last night|next (?:day|morning)|(?:this|in the) (?:morning|afternoon|evening)|[ap]\.?m)\b")
_WEEKDAY = re.compile(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b")
_DAYS = ("mon", "tues", "wednes", "thurs", "fri", "satur", "sun")
_BESIDE_IT = re.compile(r"(?<=\bod) ?(?:600|595|578|550)\b|\b(?:at )?\d{2}(?:\.\d)? ?(?:degrees?(?: celsius)?|°c?|c)\b|\b\d+ ?rpm\b")


def doubling(text: str) -> str:
    """"1 hour. It doubled 3 times in 3 hours.": from 0.1 to 0.8 in 3 hours, or at 10 and at 11:30, or on Monday and on Thursday."""
    t = _BESIDE_IT.sub(" ", _plain(text))
    if not _DOUBLES.search(t) or re.search(r"\bevery\b|\bdoubling time (?:is|of)\b", t):
        return ""
    clocks, days = [] if working._told(t)[2] else [*_CLOCK.finditer(t)], _WEEKDAY.findall(t)
    rest = _taken_out(t, *clocks)
    bare, amounts, long = working._told(rest)
    if len(bare) != 2 or amounts or len(long) + bool(clocks) + bool(days) != 1:
        return ""
    where = {n: next((m.start() for m in re.finditer(r"(?<![\w.])\d+(?:\.\d+)?(?: (?:thousand|million|billion))?", rest) if n in working._told(m[0])[0]), -1) for n in bare}
    first, last = sorted(bare, key=where.get)
    if long:
        minutes = [*long][0]
    elif days:
        minutes = 1440.0 * ((_DAYS.index(days[1]) - _DAYS.index(days[0])) % 7) if len(days) == 2 else 0.0
    else:   # (which half of the day isn't said: then less than twelve hours lie between them)
        minutes = (_on_the_dial(clocks[1]) - _on_the_dial(clocks[0])) % 720 if len(clocks) == 2 and not _OTHER_HALF.search(t) else 0.0
    if not minutes or not 0 < first < last:
        return ""
    times = math.log2(last / first)
    so_often = {1.0: "once", 2.0: "twice"}.get(round(times, 2), f"{float(f'{times:.2g}'):g} times")
    its = f"{'' if abs(times - round(times)) < 0.005 else 'About '}{_so_long(minutes / times)}."
    return its if so_often == "once" else f"{its} It doubled {so_often} in {_so_long(minutes)}."


def _on_the_dial(m: re.Match) -> float:
    if m["named"]:
        return 0.0
    part = {None: int(m["m"] or 0), "half": 30}.get(m["part"], 15 if "quarter" in (m["part"] or "") else int(m["part"] or 0) if (m["part"] or "").isdigit() else 0)
    return (60 * int(m["h"]) + (-part if m["way"] == "to" else part)) % 720


# ── what grows on a plate ──

_COLONIES = re.compile(r"(?<![\w.])(?P<n>\d+)(?: (?!per\b|to\b|in\b|ml\b|of\b)[a-z]+)? (?:colon(?:y|ies)|plaques?|cfus?|pfus?)\b|\bcount(?:ed|s)?(?: about)? (?P<counted>\d+)\b(?! cells)")
_ON_A_PLATE = re.compile(r"\b(?:plat(?:e[ds]?|ing)|spread|streaked|count(?:ed|s)?|tit(?:er|re)|dilut\w*|undiluted|from)\b")
_NO_PLATING = re.compile(r"\b(?:resuspend\w*|pick(?:ed|ing)?|inoculat\w*|agar|dish(?:es)?)\b|\b(?:ml|milliliters?) (?:plates?|agar)\b")
_PLATED = re.compile(r"\bplat(?:ed|ing) (?:only |just )?(?:(?:a|one|1) (?P<part>half|quarter|fifth|tenth|twentieth|hundredth)|(?P<half>half)) (?:of )?(?:it|them|that|the (?:mix|cells|reaction|recovery|transformation|culture|outgrowth))\b")
_PARTS = {"half": 2, "quarter": 4, "fifth": 5, "tenth": 10, "twentieth": 20, "hundredth": 100}
_SO_MUCH_OF_SO_MUCH = re.compile(r"\bplated (?:only |just )?(?P<n>\d+(?:\.\d+)?)(?: ?(?P<unit>microliters?|ul|µl|μl|milliliters?|ml))? (?:out )?of (?:the |my |a )?(?:total )?(?P<all>\d+(?:\.\d+)?)(?: ?(?P<unit2>microliters?|ul|µl|μl|milliliters?|ml))?\b")


def colonies(text: str) -> str:
    """"45 million per milliliter, undiluted.": 45 colonies from 100 microliters of a ten to the minus five."""
    t = _plain(text)
    counts, by = [*_COLONIES.finditer(t)], _by_how_much(t)
    volumes = [q for q in quickparse._quantities(t) if q.family == "vol"]
    if len(counts) != 1 or by is None or len(volumes) != 1 or not _PER_ML.search(t) or "efficien" in t or not _ON_A_PLATE.search(t) or _NO_PLATING.search(t) or \
            figures.left_over(_taken_out(t, counts[0], by[1], (volumes[0].start, volumes[0].end))):
        return ""
    plated = volumes[0].value * quickparse.measure(volumes[0].code)[1] * 1000
    return f"{_so_many(float(counts[0]['n'] or counts[0]['counted']) * by[0] / plated)} per milliliter{', undiluted' if by[1] else ''}." if plated else ""


def efficiency(text: str) -> str:
    """"1.5 million per microgram.": 150 colonies from a tenth of what 1 nanogram was put into."""
    t = _plain(text)
    counts, masses, part = [*_COLONIES.finditer(t)], [*_MASS.finditer(t)], _PLATED.search(t)
    volumes = [q for q in quickparse._quantities(t) if q.family == "vol"]
    if "efficien" not in t or not re.search(r"\btransform|\bcompeten|\bcolon|\bcfu", t) or len(counts) != 1 or len(masses) != 1 or _by_how_much(t) != (1.0, None):
        return ""
    share, of = 1.0 / _PARTS[part["part"] or part["half"]] if part else 1.0, []
    if not part and len(volumes) == 1 and (one := _SO_MUCH_OF_SO_MUCH.search(t)) and (one["unit"] or one["unit2"]) and not (one["unit"] and one["unit2"]):
        unit = one["unit"] or one["unit2"]   # ("50 of 1000 microliters", "100 microliters out of 500")
        t = f"{t[:one.start()]}plated {one['n']} {unit} of {one['all']} {unit}{t[one.end():]}"
        counts, masses, volumes = [*_COLONIES.finditer(t)], [*_MASS.finditer(t)], [q for q in quickparse._quantities(t) if q.family == "vol"]
    if not part and len(volumes) == 2 and re.search(r"\bin (?:an? |about )?$", t[:volumes[0].start]) and re.search(r"\bplated (?:only |just |about )?$", t[:volumes[1].start]):
        volumes = volumes[::-1]   # ("5 nanograms in 1000 microliters, and plated 100")
        of = [(v.start, v.end) for v in volumes]
        small, all_of_it = (v.value * quickparse.measure(v.code)[1] for v in volumes)
        share = small / all_of_it if all_of_it else 0.0
    elif not part and len(volumes) == 2 and re.fullmatch(r" (?:out )?of (?:the |my |a )?(?:total )?", t[volumes[0].end:volumes[1].start]):
        of = [(v.start, v.end) for v in volumes]
        small, all_of_it = (v.value * quickparse.measure(v.code)[1] for v in volumes)
        share = small / all_of_it if all_of_it else 0.0
    elif volumes or not part and re.search(r"\bplated\b.*\b(?:part|some|half|third|quarter|fifth|tenth)\b", t):
        return ""
    micrograms = float(masses[0]["n"]) * {"pico": 1e-6, "p": 1e-6, "nano": 1e-3, "n": 1e-3}.get(masses[0]["size"], 1.0)
    if figures.left_over(_taken_out(t, counts[0], masses[0], part, *of), rates=False) or not 0 < share <= 1 or not micrograms:
        return ""
    return f"{_so_many(float(counts[0]['n'] or counts[0]['counted']) / share / micrograms)} per microgram."


# ── DNA ──

_MASS = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) ?(?P<size>pico|nano|micro|p|n|u|µ|μ)(?:grams?|g)\b(?! ?(?:/|per|a)\b| ?/)")
_A260 = re.compile(r"\b(?:a|od|absorbance(?: (?:at|of))?|abs) ?_?260(?: ?(?:nm|nanometers?))?\b")
_ONE_CM = re.compile(r"(?<![\w.])(?:1(?:\.0)?[ -]?(?:cm|centimet(?:er|re)s?)|10[ -]?(?:mm|millimet(?:er|re)s?))\b")
_LENGTH = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?)[ -]?(?P<kilo>kb|kbp|kilobases?|kilo ?base ?pairs?)?(?(kilo)|(?:bp|base ?pairs?))\b")
_HOW_MANY_OF_IT = re.compile(r"\bhow many (?:(?P<copies>copies|molecules)|(?P<size>femto|pico|nano|f|p|n)mol(?:e|es|s)?)\b(?P<ends> (?:of )?(?:the |dna )?ends)?|\b(?:in|into) (?P<into>femto|pico|nano)moles\b")
A_PAIR = 650.0   # grams per mole of a base pair


def by_its_light(text: str) -> str:
    """"500 nanograms per microliter, as double-stranded DNA.": an A260 of 0.2 after a one to fifty."""
    t = _plain(text)
    at, by = _A260.search(t), _by_how_much(t)
    if at is None or by is None or re.search(r"\b2[38]0\b|a2[38]0|\bratio|oligo|primer|\bvol|extinction", t) or [*quickparse._quantities(t)] or \
            not re.search(r"\bconcentrat|\bhow much (?:dna|rna|plasmid|is|do)|\bper (?:micro|milli)|\bhow many (?:nano|micro)grams|\bwhat(?:'?s| is| do i)", t):
        return ""
    kind = ("RNA", 40.0) if re.search(r"\brna\b|\bm?rnas?\b", t) else ("single-stranded DNA", 33.0) if re.search(r"\bss ?dna\b|\bsingle[- ]strand", t) else \
        ("double-stranded DNA", 50.0) if re.search(r"\b(?:ds|g|c)?dnas?\b|\bplasmids?\b|\b(?:mini|midi|maxi)?preps?\b|\bamplicon|\bpcr\b", t) else None
    rest = _taken_out(t, at, by[1], *_ONE_CM.finditer(t))
    numbers = _ANY.findall(rest)
    if kind is None or len(numbers) != 1 or figures.words_left(rest) or not 0 < float(numbers[0]) <= 100 or re.search(r"\bcdna\b", t) or re.search(r"\brna\b", t) and "dna" in t:
        return ""
    return f"{labcalc.fmt(float(numbers[0]) * kind[1] * by[0])} nanograms per microliter, as {kind[0]}."


_A280 = re.compile(r"\b(?:a|od|absorbance(?: (?:at|of))?|abs) ?_?280(?: ?(?:nm|nanometers?))?\b")
_EXTINCTION = re.compile(r"\bextinction(?: coefficient)?(?: (?:is|of|at))? ?(?P<n>\d+(?:\.\d+)?)(?P<grams>(?: ?(?:per|/|a) ?(?:1 )?(?:mg|milligrams?) ?(?:per|/|a) ?(?:ml|millilit(?:er|re)))?)\b")


def protein(text: str) -> str:
    """"2 milligrams per milliliter.": an A280 of 1.2, of a protein that has 0.6 at a milligram per milliliter. (A coefficient in the ten thousands is by the mole.)"""
    t = _plain(text)
    at, by, its = _A280.search(t), _by_how_much(t), _EXTINCTION.search(t)
    if at is None or by is None or its is None or not re.search(r"\bconcentrat|\bhow much|\bper milli|\bwhat", t):
        return ""
    numbers, each = _ANY.findall(rest := _taken_out(t, at, by[1], its, *_ONE_CM.finditer(t))), float(its["n"])
    if len(numbers) != 1 or figures.words_left(rest) or not 0 < float(numbers[0]) <= 100:
        return ""
    if 0.05 <= each <= 5:
        return f"{_strength(float(numbers[0]) / each * by[0], 'mg/mL')}."
    return f"{_strength(float(numbers[0]) / each * by[0], 'M')}." if 1000 <= each <= 1e6 and not its["grams"] else ""


def copies(text: str) -> str:
    """"About 370 billion copies.", "About 1.03 picomoles of ends.": so much of a plasmid that is so long."""
    t = _plain(text)
    masses, lengths, asks = [*_MASS.finditer(t)], [*_LENGTH.finditer(t)], _HOW_MANY_OF_IT.search(t)
    if asks is None or len(masses) != 1 or len(lengths) != 1 or re.search(r"\brna\b|\bsingle|\boligo|\bprimers?\b|\bssdna\b|\bratio\b", t) or \
            figures.left_over(_taken_out(t, masses[0], lengths[0])) or not float(lengths[0]["n"]):
        return ""
    grams = float(masses[0]["n"]) * {"pico": 1e-12, "p": 1e-12, "nano": 1e-9, "n": 1e-9}.get(masses[0]["size"], 1e-6)
    moles = grams / (float(lengths[0]["n"]) * (1000 if lengths[0]["kilo"] else 1) * A_PAIR)
    if asks["copies"]:
        return f"About {_so_many(float(f'{moles * 6.022e23:.2g}'))} {asks['copies']}."
    size = {"f": "femto", "p": "pico", "n": "nano"}.get(asks["size"], asks["size"]) or asks["into"]
    return f"About {labcalc.fmt(moles * (2 if asks['ends'] else 1) / {'femto': 1e-15, 'pico': 1e-12, 'nano': 1e-9}[size])} {size}moles{' of ends' if asks['ends'] else ''}."


# ── a culture, thinned to an OD ──

_OD = re.compile(r"\b(?:od|optical density)\b")
_AT_AN_OD = re.compile(r"(?: (?:of )?(?:my |the )?(?:cells|bacteria|(?:over ?night|pre)? ?(?:culture|agro\w*|overnight|starter)))?(?: (?:is|are|that is|that are|(?:resuspended|taken up|spun down)(?: (?:and )?(?:resuspended|taken up))?))? ?(?:at|of|with|to|for) (?:an? )?(?:starting |start |final )?(?:od ?)?(?:of )?(?P<n>\d+(?:\.\d+)?)\b")
_HOW_MUCH_CULTURE = re.compile(
    r"\bhow much (?:of )?(?:an? |my |the )?od (?:of )?\d+(?:\.\d+)? [a-z]+ (?:do|should|must) (?:i|we)\b|\bhow (?:much|many)(?: (?:of )?(?:it|the|my|that|this|our))?(?: (?:more|fresh))? ?(?:(?:over ?night|pre)? ?(?:culture|overnight|starter|inoculum|medium|media|lb|yeb|tb|broth|agro\w*|bacteria|cells?|"
    r"e\.? ?coli|buffer|water|mils?|milliliters?|ml|microliters?|ul)|do (?:i|we)|should (?:i|we)|to (?:put|add|take|use|inoculate|spin)|is that|for\b|$)|\bwhat volume\b")
_SPUN = re.compile(r"\b(?:spin|spun|pellet\w*|resuspend\w*|centrifug\w*|take (?:it|them) up)\b")
_OD_IN = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) (?:in|for) (?:an? |my )?$")
# "...from an overnight at 4 in 50 milliliters": the 50 are what they want, and 4 is what the overnight has
_FROM_A_CULTURE = re.compile(r"\b(?:from|using) (?:(?:an?|my|the|our|this|that) )?(?:[a-z]+ ){0,2}?(?:culture|over ?night|starter|pre ?culture|agro\w*|inoculum|stock|flask|tube|cells|bacteria|coli|one)(?: (?:that'?s|that is|which is|is))?(?: (?:at|of|with|an?|od))* $")
# (spun down: is it what they have, or what they want?)
_ITS_WHAT_THEY_HAVE = re.compile(r"\b(?:have|has|had|got|spin(?:ning)?|spun|pellet(?:ed|ing)?|centrifuged?|resuspend(?:ed|ing)?|take|took|(?:culture|flask|it|that) (?:is|was|has)|harvest(?:ed)?|collect(?:ed)?)(?: (?:down|up|my|the|our|about|around|all|an?|of|only|just|these|those|cells|from))* $")
_ITS_WHAT_THEY_WANT = re.compile(r"\b(?:for|get|need|want|make|in|into|to|fill)(?: (?:up|an?|the|my|about|around|exactly|only))* $")
_TO_BE_TAKEN_UP_AT = re.compile(r"\b(?:resuspend\w*|take (?:it|them) up|bring (?:it|them)|concentrate)(?: (?:it|them|this|that|the (?:cells|pellet)))?(?: (?:at|to|in))+ (?:an? )?(?:od )?(?:of )?(?P<n>\d+(?:\.\d+)?)\b(?! ?(?:ml|milliliters?|liters?|l|microliters?)\b)")
_HOW_MUCH_TO_SPIN = re.compile(r"\bhow (?:much|many)(?: \w+){0,5}? (?:do|should|must|would) (?:i|we) (?:have to |need to )?(?:spin|pellet|centrifuge|harvest|collect)\b(?! (?:\w+ ){0,4}(?:resuspend|take (?:it|them) up))|\bhow much (?:\w+ )?to (?:spin|pellet)\b")
_AND_HOW_MUCH_OF_THE_OTHER = re.compile(r"\band (?:then )?how (?:much|many) (?:\w+ )?(?:medium|media|lb|broth|buffer|water|culture|overnight|starter)\b")


_JUST_WANTS_IT = re.compile(r"\b(?:i|we)(?: (?:need|want|have to (?:get|make))|'?d like) (?:about )?\d+(?:\.\d+)? (?:ml|milliliters?|microliters?|liters?|l) (?:of (?:it|them|culture) )?(?:at|of|with) (?:an? )?(?:od ?)?(?:of )?\d+(?:\.\d+)?$")


def to_an_od(text: str) -> str:
    """"Use 1.25 milliliters of the culture, plus 48.8 milliliters of medium.": 50 milliliters at 0.1, from an overnight at 4."""
    t = re.sub(r"(?<=\bod) ?(?:600|595|578|550)\b", " ", _plain(text))
    t = re.sub(r"\s+", " ", t)
    volumes = [q for q in quickparse._quantities(t) if q.family == "vol"]
    if not _OD.search(t) or len(volumes) != 1 or not (_HOW_MUCH_CULTURE.search(t) or _JUST_WANTS_IT.search(t.strip(" .?!"))) or \
            [*_ONE_IN.finditer(t)] or not re.search(r"\b(?:want|need|make|dilut\w*|start|inoculate|set up|bring|get|for|resuspend)\b", t) or working._told(t)[2]:
        return ""
    v = volumes[0]
    rest = _taken_out(t, (v.start, v.end))
    numbers = [float(n) for n in _ANY.findall(rest)]
    if len(numbers) != 2 or not 0 < min(numbers) < max(numbers) <= 100 or figures.words_left(_AND_HOW_MUCH_OF_THE_OTHER.sub(" ", rest)):
        return ""
    thin, thick = sorted(numbers)
    behind, before = _AT_AN_OD.match(t[v.end:]), _OD_IN.search(t[:v.start])
    if behind is None and before is None:
        return ""
    at, liters = float((behind or before)["n"]), v.value * quickparse.measure(v.code)[1]
    if behind is None and _FROM_A_CULTURE.search(t[:before.start()]):
        at = thin if at == thick else thick
    if at == thick and not _HOW_MUCH_CULTURE.search(t):
        return ""   # ("od is 1.5, I need 30 mils at 37": that is how warm)
    if _SPUN.search(t):   # (the cells of so much of it go into fresh medium, and the old one goes away)
        its_other = thin if at == thick else thick
        other, to = liters * at / its_other, _TO_BE_TAKEN_UP_AT.search(t)
        if _ITS_WHAT_THEY_HAVE.search(t[:v.start]) or to is not None and float(to["n"]) == its_other:   # ("50 milliliters at 0.6, resuspend at 10": in 3, and it said to spin down three, and take them up in 50, 2027-01-01)
            return "" if _HOW_MUCH_TO_SPIN.search(t) else f"Take the cells up in {labcalc._volume_phrase(other, 'L')}."
        return f"Spin down {labcalc._volume_phrase(other, 'L')}, and take the cells up in {labcalc._volume_phrase(liters, 'L')}." if _ITS_WHAT_THEY_WANT.search(t[:v.start]) else ""
    if at == thin:
        return f"Use {labcalc._volume_phrase(liters * thin / thick, 'L')} of the culture, plus {labcalc._volume_phrase(liters * (1 - thin / thick), 'L')} of medium."
    return f"Add {labcalc._volume_phrase(liters * (thick / thin - 1), 'L')} of medium, for {labcalc._volume_phrase(liters * thick / thin, 'L')} in all."


# ── the same again, several times ──

_SO_OFTEN = re.compile(rf"(?<![\w.])(?P<often>{_COUNT}) (?:more |times )?(?:serial |successive |consecutive )?(?:dilutions? of )?1 ?(?:to|in|:) ?(?P<by>\d{{1,5}})s?(?: serial)?(?: dilutions?| steps?)?\b|"
                       rf"(?<![\w.])1 ?(?:to|in|:) ?(?P<then_by>\d{{1,5}})(?: dilutions?)?,? (?P<then>{_COUNT}) times\b")
_ONE_AFTER_THE_OTHER = re.compile(r"\b(?:serial(?:ly)?|successive|consecutive|in a row|steps?|times|each time|one after (?:the other|another)|last|final(?:ly)?|end up|at the end|where am i)\b")
_INTO_MORE = re.compile(rf"\b(?P<into>in|into|to) (?P<much>\d+(?:\.\d+)?)(?: (?:microliters|milliliters|ul|µl|ml))?(?: of [a-z]+)?,? (?P<often>{_COUNT}) times\b")
_A_POWER = re.compile(r"(?<![\w.])(?:(?P<by>\d+(?:\.\d+)?) ?(?:x|times) )?10 ?(?:\^|to the (?:power of )?) ?(?P<power>\d{1,2})(?:th)?\b")


def again_and_again(text: str) -> str:
    """"6.25 micromolar.": what is left of 100 after four one to twos; "1 to 1,000." for somebody who only wants to know that."""
    t = _plain(text)
    t = re.sub(r"\b1 (to|in) (tens|twos|fives|hundreds|thousands)\b", lambda m: f"1 {m[1]} { {'tens': 10, 'twos': 2, 'fives': 5, 'hundreds': 100, 'thousands': 1000}[m[2]]}", t)
    found, volumes = [*_SO_OFTEN.finditer(t)], [q for q in quickparse._quantities(t) if q.family == "vol"]
    strengths = [q for q in quickparse._quantities(t) if q.family.startswith("conc")]
    if re.search(r"\b(?:tubes?|wells?|columns?|plates?|(?<!in a )rows?)\b", t) or not _ONE_AFTER_THE_OTHER.search(t) or not re.search(r"\bwh(?:at|ere)|\bhow (?:much|many|strong|concentrated)\b", t):
        return ""   # (is the first tube of them diluted already?)
    if len(found) == 1:
        by, often = float(found[0]["by"] or found[0]["then_by"]), _n(found[0]["often"] or found[0]["then"])
    elif not found and (into := _INTO_MORE.search(t)) and len(volumes) in (1, 2) and re.fullmatch(r" (?:of (?:it|that|the \w+|my \w+|a \w+) )?", t[volumes[0].end:into.start("into")]):
        unit = quickparse.measure(volumes[0].code)[1]
        more = float(into["much"]) * (quickparse.measure(volumes[1].code)[1] / unit if len(volumes) == 2 else 1)
        by, often, found, volumes = (volumes[0].value + more) / volumes[0].value if volumes[0].value else 0, _n(into["often"]), [into, (volumes[0].start, volumes[0].end)], []
    else:
        return ""
    if by <= 1 or not 2 <= often <= 12 or volumes or len(strengths) > 1:
        return ""
    rest = _taken_out(t, *found)
    if strengths:
        rest = _taken_out(t, *found, (strengths[0].start, strengths[0].end))
        return "" if figures.left_over(rest) else f"{_strength(strengths[0].value / by ** often, strengths[0].code)}."
    if (power := _A_POWER.search(rest)) and _PER_ML.search(rest):
        rest = _taken_out(rest, power)
        return "" if figures.left_over(rest) else f"{_so_many(float(power['by'] or 1) * 10.0 ** int(power['power']) / by ** often)} per milliliter."
    if figures.left_over(rest) or re.search(r"\bcells\b|\bper\b", rest):
        return ""
    return f"1 to {f'{by ** often:,.0f}' if by ** often < 1e6 and by == round(by) else labcalc.fmt(by ** often) if by ** often < 1e6 else _so_many(by ** often)}."   # (4 to the fifth is 1,024, and not 1,020)


# ── a cycler's steps ──

_A_STEP = re.compile(r"(?:\bat |\bof )?(?<![\w.])(?P<hot>\d{2}(?:\.\d+)?)(?: ?(?:degrees?(?: celsius)?|°c?|c))?(?: for) (?P<n>\d+(?:\.\d+)?|a|an|1|half a)(?: ?(?P<unit>seconds?|secs?|s|minutes?|mins?|min))?\b")
_CYCLES = re.compile(r"(?<![\w.])(?P<n>\d{1,3}) (?:pcr )?(?:cycles|rounds|times)\b")


def cycles(text: str) -> str:
    """"37 minutes 30 seconds, without the ramps.": 25 cycles at 95 for 20 seconds, 58 for 20 and 72 for 50."""
    t = _plain(text)
    many, steps = [*_CYCLES.finditer(t)], [*_A_STEP.finditer(t)]
    if len(many) != 1 or not steps or not re.search(r"\bhow long\b|\bhow much time\b", t) or _ANY.search(_taken_out(t, many[0], *steps)) or \
            re.search(r"\b(?:half|quarter|minutes?|seconds?|then|final(?:ly)?|initial(?:ly)?|first|before|after(?:wards)?|followed|hold|start|end|plus|per|each)\b", _taken_out(t, *steps)) or not any(s["unit"] for s in steps) or any(float(s["hot"]) > 105 for s in steps):
        return ""
    units = [(s["unit"] or "")[:1] for s in steps]
    for i, unit in enumerate(units):   # (one that isn't said is that of the step before it)
        units[i] = unit or next((u for u in (*reversed(units[:i]), *units[i:]) if u))
    seconds = sum((0.5 if s["n"] == "half a" else 1.0 if s["n"] in ("a", "an") else float(s["n"])) * (60 if u == "m" else 1) for s, u in zip(steps, units))
    from . import commands
    return f"{commands.say_duration(round(float(many[0]['n']) * seconds))}, without the ramps."


# ── two strengths together, light, and numbers in a row ──

_WHAT_COMES_OUT = re.compile(r"\bwhat(?:'?s| is) the final\b|\bwhat (?:do|did|will|would|have) (?:i|we)\b|\bwhat(?:'?s| is| does)? (?:that|it|this|the (?:result|mix|final|concentration|percentage|strength)|now|percent\w*|concentration|strength)\b|\bhow (?:strong|concentrated)\b")
_TOGETHER = re.compile(r"\b(?:mix\w*|combin\w*|pool\w*|pour\w*|add\w*|put|plus|with|and)\b")


def mixed(text: str) -> str:
    """"9.5 percent.": 30 milliliters of 20 percent with 70 of 5 percent. ("What final concentration do you need?", to somebody who asks for just that.)"""
    t = _plain(text)
    found = [q for q in quickparse._quantities(t) if q.family == "vol" or q.family.startswith("conc")]
    if [q.family == "vol" for q in found] != [True, False, True, False] or found[1].family != found[3].family or not _WHAT_COMES_OUT.search(t) or not _TOGETHER.search(t):
        return ""
    gaps = [t[a.end:b.start] for a, b in zip(found, found[1:])]
    if any(re.fullmatch(r" (?:of )?(?:an? |my |the |our )?(?:[a-z]+ )?(?:at )?", gap) is None for gap in (gaps[0], gaps[2])) or figures.left_over(_taken_out(t, *((q.start, q.end) for q in found))) or \
            re.search(r"\bmore\b|\bthen\b(?![ ?.!]*$)|\btimes\b|\beach\b", t):
        return ""
    (v1, v2), (c1, c2) = ([q.value * quickparse.measure(q.code)[1] for q in pair] for pair in (found[::2], found[1::2]))
    return f"{_strength((v1 * c1 + v2 * c2) / (v1 + v2) / quickparse.measure(found[1].code)[1], found[1].code)}." if v1 + v2 else ""


_DLI = re.compile(r"\bdli\b|\bdaily light integral\b")
_LIGHT = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) ?(?:micromoles?|micro ?mol|[uµμ]mol|ppfd|par)\b(?: ?(?:/|per|a)? ?(?:square meters?|m2|m²|m\^2)?(?: ?(?:/|per|a) ?(?:seconds?|s))?)?")
_HOURS = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) ?(?:hours?|hrs?|h)\b(?: (?:a|per) day)?|(?<![\w.])(?P<on>\d{1,2})(?: ?/ ?| (?:on |hours? on )?(?:and )?)(?P<off>\d{1,2})(?: off)?(?= (?:photoperiod|light|cycle|day)|$)")


_HOW_STRONG = re.compile(r"\b(?:what(?:'?s| is| are| would be| will be)?(?: the| its| my)?(?: final| resulting| new| total)? (?:strength|concentration|molarity)|how (?:strong|concentrated))\b")
_WHAT_X = re.compile(r"\bwhat (?:x|strength|concentration|percent\w*) (?:is|are|do|does|did|will|would|have)\b|\bwhat(?:'?s| is) (?:the )?final\b")
_UP_TO = re.compile(r"\b(?:up to|(?:to|in) (?:an? |the )?(?:total|final)(?: volume)?(?: of)?|(?:mak\w+|made|bring\w*|brought|fill\w*|top\w*|dilut\w*)(?: (?:it|that|this|them|up|out|volume))* to)(?: (?:about|exactly|an?|the))? ?$")
_VERB = re.compile(r"\b(?:(?P<adds>add\w*|put\w*|pipett?\w*|drop\w*|spik\w*|mix\w*|pour\w*|inject\w*|combin\w*)|(?P<thins>dilut\w*|take|took|use[ds]?|using|have|has|got|need|want|make|made))\b")
_A_REACTION = re.compile(r" (?:pcrs?|reactions?|rxns?|digests?|ligations?)\b")   # "2 microliters to a 50 microliter reaction": of everything
_HAS_SOME = re.compile(r"\balready\b|\banother\b|\b(?:to|into|with) (?:\w+ )?(?:my|the|our|that|this|a) (?:\w+ )?stock\b|\bof (?:my|the|our|that|this|a) (?:\w+ )?stock\b(?! (?:to|into|in|with|and|up)\b)")   # (it isn't plain water)
_BETWEEN = re.compile(r"[ ,]+(?:(?:of|in|into|to|with|plus|and|up|it|that|this|them|then|i|we|an?|my|the|our|some|about|another|more|total|final|volume|add\w*|bring\w*|brought|fill\w*|top\w*|mak\w+|made|dilut\w*|stock|"
                      r"(?!(?:need|want|have|got|only|gives?|makes)\b)(?P<name>[a-z][a-z-]*))[ ,]+)*")


def how_strong(text: str) -> str:
    """"200 micromolar.": 40 nanomoles in 200 microliters. And "49.8 micromolar.": 5 microliters of 10 millimolar, added to 1 milliliter. (Both
    were the model's own arithmetic, and not said, 2027-01-01.)"""
    t = _plain(text)
    if (bare := [*_IN_SO_MANY.finditer(t)]) and len(liquid := [q for q in quickparse._quantities(t) if q.family == "vol"]) == 1 == len(bare) and liquid[0].end <= bare[0].start():
        t = f"{t[:bare[0].end()]} {labcalc._word(liquid[0].code)}{t[bare[0].end():]}"   # ("20 microliters in 125": of the same)
    its = sorted(((start, value, code) for value, code, start in quickparse._located(t) if start >= 0))
    kinds = [quickparse.measure(code)[0] for _, _, code in its]
    if not its or len(its) != len(_ANY.findall(t)) or any(not value for _, value, _ in its) or re.search(r"\b(?:each|every|per|times|twice|again|then|from|out of|\w*fold|wells?|plates?|more|half)\b(?! (?:in(?:to)?|to) it)", _bare(t, its)) or \
            figures.words_left(re.sub(r"\b(?:half|same amount|as much)\b(?= (?:in(?:to)?|to) it)", " ", _bare(t, its))):
        return ""
    if sorted(kinds) == ["amount", "vol"] and _HOW_STRONG.search(t) and not re.search(r"\bstock\b|\balready\b", t):   # (so many grams are so many moles of something: labcalc)
        what, volume = ([value * quickparse.measure(code)[1] for (_, value, code), k in zip(its, kinds) if (k == "vol") == v][0] for v in (False, True))
        return f"{_strength(what / volume, 'M')}."
    found = [q for q in quickparse._quantities(t) if q.family == "vol" or q.family.startswith("conc")]
    strengths, volumes = [q for q in found if q.family != "vol"], [q for q in found if q.family == "vol"]
    if len(found) != 3 or len(its) != 3 or _HAS_SOME.search(t) or len(strengths) != 1 or not (_WHAT_COMES_OUT.search(t) or _WHAT_X.search(t) or _HOW_STRONG.search(t)):
        return ""
    if strengths[0] is found[2]:
        return _the_second_is_it(t, *volumes, strengths[0])
    (little, much), stock = volumes, strengths[0]
    first, between = t[found[0].end:found[1].start], t[found[1].end:much.start]
    if not re.fullmatch(r" (?:(?:of|a|an|my|the|our|at|in|from|stock|[a-z][a-z0-9-]*) ){0,4}", first) or _BETWEEN.fullmatch(between) is None:
        return ""
    a, b = (q.value * quickparse.measure(q.code)[1] for q in volumes)
    verb = next(iter([*_VERB.finditer(t[:found[0].start])][-1:]), None)
    whole = _UP_TO.search(between) is not None or _TOTAL_BEHIND.match(t[much.end:]) is not None or _A_REACTION.match(t[much.end:]) is not None or verb is not None and verb["thins"] and verb["thins"].startswith("dilut") and re.search(r"\bto $", between)
    on_top = not whole and (verb is not None and verb["adds"] and re.search(r"\b(?:to|into|with|and|plus)\b", between) or re.search(r"\b(?:with|plus|add\w*)\b", between) and not re.search(r"\bin(?:to)?\b", between) or
                            re.fullmatch(r"(?: of)?(?: [a-z-]+)?,? and (?:an?other )?", between) and _OF_LIQUID.match(t[much.end:]))
    if not 0 < a < b and not on_top:
        return ""
    if not (whole or on_top or a <= 0.005 * b):   # ("5 milliliters of it in 50": is that fifty of everything, or fifty and five?)
        return f"{_strength(stock.value * a / b, stock.code)} if the {labcalc._volume_phrase(much.value, much.code)} are everything together, and " \
               f"{_strength(stock.value * a / (a + b), stock.code)} if they come on top." if re.search(r"\bin(?:to)?\b", between) else ""
    return f"{_strength(stock.value * a / (b if whole else a + b), stock.code)}."


_IN_SO_MANY = re.compile(r"\bin(?:to)? (?:an? (?:total|final)(?: volume)?(?: of)? )?\d+(?:\.\d+)?(?=$|[,.?!](?!\d)| (?:in )?(?:total|final|altogether|what\w*|how)\b)")


def _the_second_is_it(t: str, one: quickparse.Qty, other: quickparse.Qty, stock: quickparse.Qty) -> str:
    """"16.7 percent.": of a milliliter of culture with half a milliliter of 50 percent glycerol (33, said the model, one time in three, 2027-01-01)."""
    between, behind = t[one.end:other.start], t[other.end:stock.start]
    name = re.match(r" (?:stock )?(?:of )?([a-z]{3,})", t[stock.end:])
    if not re.fullmatch(r" (?:of )?(?:an? |my |the |our )?", behind) or not re.fullmatch(r"(?: of)?(?: (?:my|the|our|an?))?(?: [a-z-]+){0,2},? (?:with|plus|and|to|on|onto|on top of)(?: (?:add|i add|another|then))*(?: an?)? ?", between) or \
            name and re.search(rf"\b{re.escape(name[1])}\b", between) or re.search(r"\b(?:up to|total|final)\b", between):
        return ""
    a, b = (q.value * quickparse.measure(q.code)[1] for q in (one, other))
    return f"{_strength(stock.value * b / (a + b), stock.code)}." if a and b else ""


def _bare(t: str, its: list[tuple[int, float, str]]) -> str:
    """The text without what belongs to an amount: the "per" of "milligrams per milliliter"."""
    return re.sub(r"(?<![a-z])(?:(?:milli|micro|nano)?grams?|[munµμ]?g) per (?:(?:milli|micro)?liter|[muµμ]?l)\b", " ", t)


def light(text: str) -> str:
    """"2.88 moles per square meter a day.": 50 micromoles for 16 hours."""
    t = _plain(text)
    much, long = [*_LIGHT.finditer(t)], [*_HOURS.finditer(t)]
    if not _DLI.search(t) or len(much) != 1 or len(long) != 1 or figures.left_over(_taken_out(t, much[0], long[0]), rates=False) or long[0]["on"] and int(long[0]["on"]) + int(long[0]["off"]) != 24:
        return ""
    hours = float(long[0]["n"] or long[0]["on"])
    return f"{labcalc.fmt(float(much[0]['n']) * hours * 3600 / 1e6)} moles per square meter a day." if 0 < hours <= 24 else ""


_SPREAD = re.compile(r"\b(?:(?P<sd>standard deviation|std(?: dev)?|stdev)|(?P<sem>standard error(?: of the mean)?|sem)|(?P<cv>coefficient of variation|cv))\b(?: (?:of|for|from|on))?(?: (?:these|those|my|the))?(?: (?:numbers|values|readings|weights|counts|replicates))?:? ?")
_IN_A_ROW = re.compile(r"(?:-?\d+(?:\.\d+)?(?: ?(?:percent|%|[munµ]?[gl]|(?:milli|micro|nano|centi)?(?:grams?|liters?|meters?)|cm|mm))?(?:,? and |, ?| )?)+")


def spread(text: str) -> str:
    """"2, with n minus 1.": of 4, 6 and 8. (1.63 is that of all there are; what is measured at a bench is a sample.)"""
    t = _plain(text).rstrip(" .?!")
    asks = _SPREAD.search(t)
    row = asks and _IN_A_ROW.fullmatch(t[asks.end():])
    if not row or _ANY.search(t[:asks.start()]) or len(values := [float(n) for n in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?", row[0])]) < 3 or len(values) > 40:
        return ""
    sd, mean = statistics.stdev(values), statistics.fmean(values)
    if asks["cv"] and not mean:
        return ""
    its = sd if asks["sd"] else sd / math.sqrt(len(values)) if asks["sem"] else 100 * sd / abs(mean)
    return f"{labcalc.fmt(its)}{' percent' if asks['cv'] else ''}, with n minus 1. The mean is {labcalc.fmt(mean)}."


_SO_MANY_OF = re.compile(r"(?<![\w.])(?P<n>\d+) (?:[a-z]+ )?(?:out )?of (?:the |my )?(?P<all>\d+)\b")


def combined(text: str) -> str:
    """"33.3 percent, 30 of 90.": 12 of 40 and 18 of 50, together."""
    t = re.sub(r"\b(plate|tube|dish|batch|row|tray|flat|box|group|line|replicate|rep|day|week|round) \d+(?= (?:had|has|gave|got|was|is|with)\b|[:,]| \d+ (?:out )?of )", r"\1", _plain(text))
    pairs = [(int(m["n"]), int(m["all"]), m) for m in _SO_MANY_OF.finditer(t)]
    if not 2 <= len(pairs) <= 12 or not re.search(r"\bcombined\b|\b(?:al)?together\b|\boverall\b|\b(?:in|the) total\b|\bin all\b", t) or not re.search(r"\bpercent\w*|\brate\b|%", t) or \
            _ANY.search(_taken_out(t, *(m for _, _, m in pairs))) or any(n > of or not of for n, of, _ in pairs):
        return ""
    n, of = sum(n for n, _, _ in pairs), sum(of for _, of, _ in pairs)
    return f"{labcalc.fmt(100 * n / of)} percent, {n:,} of {of:,}."


_A_PART_OF = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) parts? (?:of )?(?P<name>[a-z][a-z'-]*(?: [a-z][a-z'-]*){0,2}?)(?= (?:to|and|plus|with|for|how|what|i|we|in all|makes?|total)\b| ?[,;.:?]| \d|$)")
_A_ROW = re.compile(r"(?<![\w.:/])\d+(?:\.\d+)?(?:(?: to |:| : )\d+(?:\.\d+)?){1,4}(?![\w:/]|\.\d)(?: (?:ratio|mix(?:ture)?|blend))?(?: of)?")
_NAMES = r"[a-z][a-z'-]*(?:(?:,? and |, ?| to | plus | with | )[a-z][a-z'-]*){1,7}"
_BEFORE_THE_ROW, _BEHIND_THE_ROW = re.compile(rf"(?P<names>{_NAMES})(?: (?:at|in|as))?(?: an?)? $"), re.compile(rf" (?P<names>{_NAMES}?)(?= (?:for|how|what|makes?|i|we|in all|total)\b| ?[,;.:?]| \d|$)")
_TO_MIX = re.compile(r"^(?:.*\b(?:mix(?:ing|ed)?|combine|combining|make|making|need|want|have|use|using|is|of) )?(?:(?:an?|the|my|some|our) )*")
_NO_NAME = re.compile(r"\b(?:insert|vector|backbone|ligat\w*|primers?|template|molar|moles?|equimolar|dilut\w*|stock|from|by|i|we|it|that|this|went|dropped|score|won|lost|ratio|between|pages?|steps?|not|then|or)\b")
_THINNED_WITH = re.compile(r"\b(?:water|buffer|medium|media|broth|pbs|tbs|tae|tbe|te|saline|milk|diluent|ethanol|methanol|isopropanol)\b")
_SO_HEAVY, _GRAMS = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) ?(?P<unit>kilograms?|kilos?|kg|grams?|g|milligrams?|mg)\b(?! ?(?:/|per))"), {"k": 1000.0, "g": 1.0, "m": 0.001}
_LIQUIDS = {"phenol", "chloroform", "glycerol", "ethanol", "methanol", "isopropanol", "acetone", "acetic acid", "isoamyl", "isoamyl alcohol", "dmso", "tween", "triton"}
_ALL_OF_IT = re.compile(r" (?:of (?:the |my |a |that |this )?(?:final |potting |soil |fresh |whole )?(?:mix(?:ture)?|substrate|blend|solution|total|it)|in (?:all|total)|altogether|total)\b")


def _so_heavy(grams: float) -> str:
    size, word = next((its for its in ((1e3, "kilogram"), (1.0, "gram"), (1e-3, "milligram")) if grams >= 0.9995 * its[0]), (1e-6, "microgram"))
    return f"{(n := labcalc.fmt(grams / size))} {word}{'' if n == '1' else 's'}"


_WHAT_IS_IN_IT = r"(?:(?:the|my|our|your|pure|neat|concentrated|distilled|sterile) )*(?P<{n}>[a-z][a-z-]*(?: (?!for\b|do\b|to\b|and\b|in\b|if\b|is\b|should\b|would\b|at\b|when\b|i\b)[a-z][a-z-]*){{0,2}})"
_A_RATIO = re.compile(rf"\bratio (?:of )?{_WHAT_IS_IN_IT.format(n='a')} (?:to|and|versus|vs) {_WHAT_IS_IN_IT.format(n='b')}(?=$|[ ,.?!])|"
                      rf"\bhow many parts (?:of )?{_WHAT_IS_IN_IT.format(n='c')} (?:to|per|for(?: (?:each|every))?)(?: (?:(?:1|one|a|an|each|every) )?part(?: of)?)? {_WHAT_IS_IN_IT.format(n='d')}(?=$|[ ,.?!])")


def so_many_parts(text: str) -> str:
    """"4 parts water to 1 part sulfuric acid, 5 in all.": the ratio for a one in five. ("One part water to five parts acid.", said the model of it, one time
    in three, 2027-01-01.)"""
    t = _plain(text).rstrip(" .?!")
    its, thin = _A_RATIO.search(t), _by_how_much(t)
    if its is None or thin is None or thin[1] is None or not 2 <= thin[0] <= 1e6 or len(t) > 160 or \
            thin[1].start() < its.end() and its.start() < thin[1].end() or figures.left_over(_taken_out(t, its, thin[1])):
        return ""
    names = [re.sub(r" (?:dilution|solution|stock|mix)$", "", n) for n in (its["a"] or its["c"], its["b"] or its["d"])]
    water = [_THINNED_WITH.search(n) is not None for n in names]
    if all(water):   # ("methanol to water")
        water = [re.search(r"\bwater\b", n) is not None for n in names]
    if sum(water) != 1:
        return ""
    rest = thin[0] - 1
    parts = [f"{labcalc.fmt(rest)} part{'' if rest == 1 else 's'} {n}" if w else f"1 part {n}" for n, w in zip(names, water)]
    return f"{parts[0]} to {parts[1]}, {labcalc.fmt(thin[0])} in all."


def in_parts(text: str) -> str:
    """"6 liters of soil and 2 liters of perlite.": three parts to one, eight liters in all. ("I can't work that one out exactly", it said, with "8 / 4 = 2" worked out.)"""
    t = _plain(text)
    amounts = [(q.start, q.end, q.value * quickparse.measure(q.code)[1], "vol") for q in quickparse._quantities(t) if q.family == "vol"]
    amounts += [(m.start(), m.end(), float(m["n"]) * _GRAMS[m["unit"][0]], "mass") for m in _SO_HEAVY.finditer(t)]
    if len(amounts) != 1 or not re.search(r"\bhow (?:much|many)\b|\bwhat\b|\b(?:mix|make|need|want|for)\b", t) or re.search(r"(?<!much of )\beach\b|\b(?:per|every|already|more|left|weigh|dissolve)\b", t) or safety.strong_acid(text):
        return ""
    (begins, ends, much, kind), of_these = amounts[0], ""
    parts = [(float(m["n"]), m["name"], m) for m in _A_PART_OF.finditer(t)]
    if len(parts) < 2:
        rows = [m for m in _A_ROW.finditer(t) if not (m.start() <= begins < m.end())]
        if len(rows) != 1:
            return ""
        row, n = rows[0], [float(x) for x in re.findall(r"\d+(?:\.\d+)?", rows[0][0])]
        beside = [_BEHIND_THE_ROW.match(t[row.end():]), _BEFORE_THE_ROW.search(t[:row.start()])]
        for names in (re.sub(r" (?:at|in|as)(?: an?)?$", "", _TO_MIX.sub("", m["names"])) for m in beside if m):
            its = re.split(r",? and |, ?| to | plus | with ", names)
            if len(its) != len(n) and re.search(r" (?:to|plus|with) ", names) is None:   # ("phenol chloroform isoamyl": a word each)
                its = re.sub(r",| and\b", "", names).split()
            if len(its) == len(n):
                break
        else:
            return ""
        # ("bleach and water 1 to 10" is as often one in ten)
        if len(n) == 2 and n[0] == 1 and n[1] >= 4 or any(map(_THINNED_WITH.search, its)) and n != [1.0, 1.0]:
            return ""
        parts, of_these = [(x, name, row) for x, name in zip(n, its)], f" of {names}"
    names = [name for _, name, _ in parts]
    behind = t[ends:]
    if not 2 <= len(parts) <= 5 or len({*names}) != len(names) or any(map(_NO_NAME.search, names)) or _ANY.search(_taken_out(t, (begins, ends), *{m for *_, m in parts})) or \
            kind == "vol" and any(molar_masses.lookup(name) and name not in _LIQUIDS for name in names) or \
            re.match(r" of ", behind) and not _ALL_OF_IT.match(behind) and not (of_these and behind.startswith(of_these)) or not (whole := sum(n for n, *_ in parts)) or any(n <= 0 for n, *_ in parts):
        return ""
    its = [f"{labcalc._volume_phrase(much * n / whole, 'L') if kind == 'vol' else _so_heavy(much * n / whole)} of {name}" for n, name, _ in parts]
    return f"{', '.join(its[:-1])} and {its[-1]}."


_PROTONS = re.compile(r"\bh ?(?:\+|plus\b)|\bprotons?\b|\bhydrogen ions?\b|\bhydronium\b")
_ITS_PH = re.compile(r"\bph ?(?:of |is |= ?|at )?(?P<n>\d{1,2}(?:\.\d+)?)\b(?! ?(?:%|percent|m[lm]\b))")


def protons(text: str) -> str:
    """"1 millimolar.": of H+ at a pH of 3."""
    t = _plain(text)
    its = [*_ITS_PH.finditer(t)]
    if len(its) != 1 or not _PROTONS.search(t) or not re.search(r"\bhow (?:much|many)\b|\bwhat\b|\bconcentration\b", t) or _ANY.search(_taken_out(t, its[0])) or not 0 <= float(its[0]["n"]) <= 14:
        return ""
    return f"{_strength(10 ** -float(its[0]['n']), 'M')}."


_WHICH_DAY = re.compile(r"^(?:(?:and|so|hey|puck|ok|okay)[, ]+)*(?:what|which) (?P<week>week ?)?day(?P<of> of the week)? (?P<was>is|was|will|does|did|are)\b(?: (?:it be|it|fall|the))?(?: on)? ?", re.I)


_SO_LONG_FROM = re.compile(r"\b(?:days?|weeks?|months?|years?|fortnights?)\b.*\b(?:from|after|before|past|since|until|till)\b|\b(?:before|after)\b")


def which_day(text: str, now: datetime | None = None) -> str:
    """"January 20th is a Wednesday.": the model went online to find out."""
    asks, now = _WHICH_DAY.match(text.strip()), now or datetime.now()
    found = [w for w in times.every(text, now) if w.at is not None and (day := w.pieces.get("day")) is not None and getattr(day, "dated", False)] if asks else []
    rest = text.strip()[asks.end():] if asks else ""
    if len(found) != 1 or set(found[0].pieces) != {"day"} or len(rest.split()) > 6 or _SO_LONG_FROM.search(_plain(rest)):
        return ""   # ("What day is 90 days from December 31?" was told that December 31st is a Friday, 2027-01-01)
    at = found[0].at
    if asks["was"].lower() in ("was", "did") and at > now and not re.search(r"\b20\d\d\b", text):
        at = at.replace(year=at.year - 1)
    return f"{at:%B} {times.nth(at.day)}{f', {at.year},' if at.year != now.year else ''} {'was' if at.date() < now.date() else 'is'} a {at:%A}."


# ── what Puck has just said, in the next question ──

_ITS = re.compile(r"\b(?:it|that|this|them|there)\b")
_HOW_MUCH_OF_IT = re.compile(r"\bhow (?:much|many)\b|\bwhat (?:volume|mass|amount)\b")
_IN_GRAMS = ((1e3, "kilogram"), (1.0, "gram"), (1e-3, "milligram"), (1e-6, "microgram"), (1e-9, "nanogram"), (1e-12, "picogram"))
_IN_MOLES = ((1.0, "mole"), (1e-3, "millimole"), (1e-6, "micromole"), (1e-9, "nanomole"), (1e-12, "picomole"), (1e-15, "femtomole"))


_WILL_BE_AT = re.compile(r"^(?:(?:and|so|ok|okay|then) )*(?:(?P<when>when|(?:at )?what time|how long) (?:(?:will|would|does|do|is|until|till|before|'s|'ll) )*(?:(?:it|it's|they|they're|that|the \w+|my \w+|i|we) )?(?:(?:be|is|are|at|reach(?:es)?|"
                         r"gets?|to|hits?|has|have|an?|the|od|of|up) )*|(?:what about |how about )?(?:at|for|to|until) (?:(?:an?|od|of|the) )*)(?P<n>\d+(?:\.\d+)?)[ .?!]*$")


def will_be_at(text: str, asked: list[str]) -> str:
    """"At about 2:30, if it goes on like that.": "and at 1.6?", behind "OD was 0.2 at 10 and 0.4 at 11:30, what's my doubling time" and "when will it be
    at 0.8". (That one was right, and then it was one o'clock again: the real model, one time out of two, 2027-01-01.) asked: what they asked before, the last one last."""
    m = _WILL_BE_AT.match(_BESIDE_IT.sub(" ", _plain(text)).replace("  ", " "))
    between = list(reversed(asked))
    which = next((i for i, one in enumerate(between) if doubling(one)), None)
    if m is None or which is None or which > 3 or not all((its := _WILL_BE_AT.match(_BESIDE_IT.sub(" ", _plain(one)).replace("  ", " "))) for one in between[:which]) or \
            m["when"] is None and not which:
        return ""
    t = _BESIDE_IT.sub(" ", _plain(between[which]))
    (bare, _, long), clocks = working._told(_taken_out(t, *(clocks := [] if working._told(t)[2] else [*_CLOCK.finditer(t)]))), clocks
    first, last = sorted(bare)   # (it grew: doubling() has said so)
    if not (long or len(clocks) == 2) or not last < (wanted := float(m["n"])) <= 1000 * last:
        return ""
    minutes = [*long][0] if long else (_on_the_dial(clocks[1]) - _on_the_dial(clocks[0])) % 720
    more = minutes * math.log2(wanted / last) / math.log2(last / first)
    if long or more >= 660:   # (and which half of the day isn't said)
        return f"About {_so_long(more)} after the last one, if it goes on like that."
    hour, minute = divmod(round(_on_the_dial(clocks[1]) + more) % 720, 60)
    return f"At about {hour or 12}:{minute:02}, if it goes on like that."


def of_it(text: str, said: str) -> str:
    """"10 micrograms.": 40 microliters of what Puck has just `said` to be 250 nanograms per microliter. "8 microliters.": for 2 micrograms of it.
    (It was the model's to work out, whose 250 nobody had given: "I can't work that one out exactly".)"""
    t = _plain(text)
    strong, theirs = quickparse.lab_quantities(said), quickparse.lab_quantities(t)
    if len(strong) != 1 or len(theirs) != 1 or len(quickparse.numbers_in(t)) != 1 or len(t) > 120 or not _ITS.search(t) or not _HOW_MUCH_OF_IT.search(t):
        return ""
    ((c, its_code),), ((n, code),) = strong, theirs
    (its, size), (kind, big) = quickparse.measure(its_code), quickparse.measure(code)
    sizes = _IN_GRAMS if its == "conc_mass" else _IN_MOLES if its == "conc" else ()
    if not sizes or not c or not n:
        return ""
    if kind == "vol":
        much = c * size * n * big
        worth, word = next((of for of in sizes if much >= 0.9995 * of[0]), sizes[-1])
        return f"{(shown := labcalc.fmt(much / worth))} {word}{'' if shown == '1' else 's'}."
    return f"{labcalc._volume_phrase(n * big / (c * size), 'L')}." if kind == ("mass" if its == "conc_mass" else "amount") else ""


_SO_MANY_PER_ML = re.compile(r"(?P<n>\d[\d,]*(?:\.\d+)?)(?: (?P<by>million|billion|trillion)| times 10 to the (?P<power>\d+))? per milliliter")
_IN_SO_MUCH = re.compile(r"^(?:(?:and|so|ok|okay|now|then|what about|how about) )*(?:how many (?:(?:is|are|do i have|would be) )?(?:that |it |there |those |cells |phages? |colonies )?)?(?:in|for) (?:all |the |my )*"
                         r"(?P<n>\d+(?:\.\d+)?) ?(?P<size>milli|micro|m|u|µ|μ)?(?:l|lit(?:er|re)s?)(?: of (?:it|that))?[ .?!]*$")


def so_many_in(text: str, said: str) -> str:
    """"2.25 billion in 50 milliliters.": after "45 million per milliliter, undiluted." (The 50 went in for what had been plated, 2027-01-01.)"""
    m, its = _IN_SO_MUCH.match(_plain(text)), [*_SO_MANY_PER_ML.finditer(said)]
    if m is None or len(its) != 1:
        return ""
    per_ml = float(its[0]["n"].replace(",", "")) * {None: 1.0, "million": 1e6, "billion": 1e9, "trillion": 1e12}[its[0]["by"]] * 10.0 ** int(its[0]["power"] or 0)
    liters = float(m["n"]) * {None: 1.0, "milli": 1e-3, "m": 1e-3}.get(m["size"], 1e-6)
    return f"{_so_many(per_ml * liters * 1000)} in {labcalc._volume_phrase(liters, 'L')}."


_FOR_SO_MANY = re.compile(r"^(?:(?:and|so|ok|okay|now|then|what about|how about|what if i have) )*(?:for )?(?:all |the )*(?P<n>\d{1,3}) (?P<noun>(?:[a-z]+[ -])?[a-z]+s)[ .?!]*$")
_NOT_COUNTED = re.compile(r"(?:seconds|minutes|hours|days|weeks|months|years|times|degrees|cycles|rounds|percents?|dollars|euros|cells|kilos|volts|rpms|gs|(?:[a-z]*(?:gram|liter|meter|mole|base|pair|dalton)s))$")


def for_so_many(text: str, last: str, said: str) -> str:
    """"For 6 wells: 30 milliliters, at 5 milliliters each.": after "Five milliliters." (The model took 100 microliters for each well, out of nowhere.)"""
    m, its = _FOR_SO_MANY.match(_plain(text)), quickparse.lab_quantities(said)
    if m is None or _NOT_COUNTED.search(m["noun"]) or len(its) != 1 or len(quickparse.numbers_in(said)) != 1 or not 2 <= int(m["n"]) <= 500 or \
            re.search(rf"\b{re.escape(m['noun'].split()[-1][:-1])}|\b(?:each|per|every)\b", re.sub(r"\bper (?:ml|milliliter|liter|l|microliter)\b", "", _plain(last))):
        return ""
    (value, code), = its
    kind, size = quickparse.measure(code)
    if kind not in ("vol", "mass"):
        return ""
    say = (lambda x: labcalc._volume_phrase(x, "L")) if kind == "vol" else _so_heavy
    return f"For {m['n']} {m['noun']}: {say(value * size * int(m['n']))}, at {say(value * size)} each."


_WHEN = re.compile(r"\b(?:when|what time)\b")
_IS_DONE = re.compile(r"\b(?:done|ready|finish\w*|over|through|ends?|empty|full|stops?|up)\b")
_NOW = re.compile(r"\b(?:start\w*|begin\w*|put|go|turn\w*) (?:\w+ ){0,3}(?:right )?now\b|\bfrom now\b|^now\b")
_SO_LONG = re.compile(r"(?<![\w.])(?:(?P<h>\d+(?:\.\d+)?) hours?)?(?:,? ?(?:and )?(?P<m>\d+(?:\.\d+)?) minutes?)?(?:,? ?(?:and )?(?P<s>\d+(?:\.\d+)?) seconds?)?\b")


def done_at(text: str, said: str, now: datetime | None = None) -> str:
    """"At 4:31 PM.": "If I start now, when is it done?", after "Two hours." (The model has no clock: it asked Puck for the time, and Puck told the time.)"""
    t = _plain(text)
    if len(t) > 160 or not _WHEN.search(t) or not _IS_DONE.search(t) or not _NOW.search(t):
        return ""
    for where in (t, _plain(said)):
        if long := [m for m in _SO_LONG.finditer(where) if m[0].strip()]:
            break
    else:
        return ""
    if len(long) != 1 or len(_ANY.findall(where)) != sum(x is not None for x in long[0].groups()):
        return ""
    now = now or datetime.now()
    at = now + timedelta(hours=float(long[0]["h"] or 0), minutes=float(long[0]["m"] or 0), seconds=float(long[0]["s"] or 0))
    if (days := (at.date() - now.date()).days) > 6:
        return ""
    return f"{'At' if not days else 'Tomorrow at' if days == 1 else f'On {at:%A} at'} {times.the_hour(at)}."


def answer(text: str) -> str:
    """What one of these formulas makes of their numbers, or ""."""
    from . import counting, everyday   # (which read with what is above)
    if len(text) > 300 or not re.search(r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twelve|twenty|half)\b", text, re.I):
        return everyday.since(text) or everyday.on_what_day(text) or counting.what_is_a_mike(text)   # ("How many days until Christmas?", "What's the date a week from Monday?")
    return next((said for one in (is_it_so, a_rotor, doubling, colonies, efficiency, by_its_light, protein, copies, to_an_od, again_and_again, cycles,
                                         mixed, how_strong, so_many_parts, in_parts, protons, light, spread, combined, which_day, everyday.answer) if (said := one(text))), "")


# ── moles ──

def so_many_moles(said: tuple[float, str], text: str) -> bool:
    """Whether an amount in moles is what a volume of theirs has in it at a strength of theirs, or so much of something whose grams per mole they gave."""
    kind, size = quickparse.measure(said[1])
    if kind != "amount":
        return False
    its: dict[str, list[float]] = {}
    for value, code in quickparse.lab_quantities(text):
        of, big = quickparse.measure(code)
        its.setdefault(of, []).append(value * big)
    made = [c * v for c in its.get("conc", []) for v in its.get("vol", [])] + [m / w for m in its.get("mass", []) for w in its.get("gmol", []) if w]
    return any(abs(said[0] * size - m) <= 0.005 * m for m in made)
