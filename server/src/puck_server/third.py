"""Two of them make the third: an amount, how strong and how much liquid; grams, moles and grams per mole; so much, how fast and how long.

"I need 30 picomoles from a 10 micromolar tube, how much do I take?" is the sum made most often at a bench, and the model that gets it right nine
times out of ten said "You need a dilution first" the tenth time (2027-01-01). Two things with a number, both used, nothing left over: then there is
one answer, and Puck works it out itself. Anything beside them, a third number, a "stock", a "left", and it is the model's again.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from . import figures, formulas, labcalc, molar_masses, quickparse

_SIZE = {"": 1.0, "k": 1e3, "kilo": 1e3, "m": 1e-3, "milli": 1e-3, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "micro": 1e-6, "n": 1e-9, "nano": 1e-9, "p": 1e-12, "pico": 1e-12, "f": 1e-15, "femto": 1e-15}
_N = r"(?<![\w.,:/-])(?P<n>\d+(?:\.\d+)?)"
_MANY = r"(?: ?(?P<by>thousand|million|billion))?"
_THING = r"cells?|protoplasts?|spores?|conidia|phages?|[pc]fus?|particles?|plaques?|bacteria|virions?"
_LIQUID = r"(?P<vsize>milli|micro|nano|[mnuµμ])?(?:lit(?:er|re)s?|l)\b"
# an amount: grams, moles, enzyme units or cells. (The last with no word for them: "I want 2 million")
_AMOUNT = re.compile(rf"{_N}{_MANY}[ -]?(?:(?P<gsize>kilo|milli|micro|nano|pico|[kmuµμnp])?(?:(?P<mass>grams?|g)|(?P<moles>mol(?:es?)?))|(?P<msize>femto|f)mol(?:es?)?|(?P<units>units?|u)|(?P<things>{_THING}))\b"
                     r"(?! ?(?:/|per (?:mol|[mnuµμ]?l\b|milli|micro|nano|lit)|an? (?:mol|[mnuµμ]?l\b|milli|micro|nano|lit)))")
_A_MILLION = re.compile(rf"{_N} ?(?P<by>million|billion)\b(?! ?(?:/|per|an?|in an?)\b)")
_OF_IT = r"(?: of (?:[a-z][a-z'-]* ){1,3}?(?=per|an?|/|in))?"
_PER_LIQUID = rf" ?(?:/|per|an?|in (?:an?|one|1|each|every)|(?:for )?(?:each|every)) ?(?:1 )?{_LIQUID}"
_STRENGTH = re.compile(rf"{_N}{_MANY}[ -]?(?:(?P<gsize>kilo|milli|micro|nano|pico|[kmuµμnp])?(?:(?P<mass>grams?|g)|(?P<moles>mol(?:es?)?))|(?P<units>units?|u)|(?P<things>{_THING})){_OF_IT}{_PER_LIQUID}")
_MOLAR = re.compile(rf"{_N}[ -]?(?P<size>milli|micro|nano|pico)?molar\b|{_N.replace('<n>', '<n2>')}[ -]?(?P<short>[muµμnp]?)m\b(?! ?(?:/|per))")
_MUCH = re.compile(rf"{_N}[ -]?{_LIQUID}(?! ?/)")
_WEIGHT = re.compile(rf"{_N}[ -]?(?:(?P<kilo>kilodaltons?|kda)|(?P<mega>megadaltons?|mda)|(?P<da>daltons?|da)|(?P<gmol>grams? (?:per|a) mole?|g ?/ ?mol))\b")


# ("My cells are at 10 million per milliliter and I need 1 million")
_BARE_STRENGTH = re.compile(rf"{_N}{_MANY}{_PER_LIQUID}")
_SO_MANY_OF_THEM_IN_ALL = re.compile(rf"{_N}(?=,? (?:how|what|do|so|and how|in all|of them)\b|[ .?!]*$)")


class Its(NamedTuple):
    kind: str      # "mass" in grams, "moles", "units", "things"; "vol" in liters
    value: float
    start: int
    end: int


def _times_so_many(m: re.Match) -> float:
    return float(m["n"]) * {"thousand": 1e3, "million": 1e6, "billion": 1e9}.get(m["by"] or "", 1.0)


def _kind(m: re.Match) -> str:
    return next((kind for kind in ("mass", "moles", "units", "things") if m.groupdict().get(kind)), "moles")


def _apart(t: str) -> tuple[list[Its], list[Its], list[Its], str]:
    """The strengths in it, the amounts and the volumes, and what is left of the text without them."""
    strengths, amounts = [], []
    for m in _STRENGTH.finditer(t):
        strengths.append(Its(_kind(m), _times_so_many(m) * _SIZE[m["gsize"] or ""] / _SIZE[m["vsize"] or ""], *m.span()))
    if not strengths and re.search(rf"\b(?:{_THING})\b", t):
        strengths = [Its("things", _times_so_many(m) / _SIZE[m["vsize"] or ""], *m.span()) for m in _BARE_STRENGTH.finditer(t) if _times_so_many(m) >= 1000]
    t = _blank(t, strengths)
    for m in _MOLAR.finditer(t):
        strengths.append(Its("moles", float(m["n"] or m["n2"]) * _SIZE[m["size"] or m["short"] or ""], *m.span()))
    t = _blank(t, strengths)
    for m in _AMOUNT.finditer(t):
        amounts.append(Its(_kind(m), _times_so_many(m) * _SIZE[m["gsize"] or m["msize"] or ""], *m.span()))
    t = _blank(t, amounts)
    liquid = [Its("vol", float(m["n"]) * _SIZE[m["vsize"] or ""], *m.span()) for m in _MUCH.finditer(t)]
    t = _blank(t, liquid)
    if not amounts and [s.kind for s in strengths] == ["things"]:
        amounts = [Its("things", _times_so_many(m), *m.span()) for m in _A_MILLION.finditer(t)]
        amounts = amounts or [Its("things", float(m["n"]), *m.span()) for m in _SO_MANY_OF_THEM_IN_ALL.finditer(t) if float(m["n"]) >= 1000]
        t = _blank(t, amounts)
    return strengths, amounts, liquid, t


def _blank(t: str, its: list[Its]) -> str:
    """The same text, as long as it was, with blanks where those stood."""
    for it in its:
        t = f"{t[:it.start]}{' ' * (it.end - it.start)}{t[it.end:]}"
    return t


# What makes another sum of it, or leaves something open.
_MORE_TO_IT = re.compile(r"\b(?:stocks?|dilut\w*|left|remain\w*|more|less|another|already|lost|lose|extra|spare|plus|minus|cost\w*|price\w*|times|twice|half|triple|double|total volume|final|between|percent|instead|"
                         r"average|each of|reactions?|cycles?|fold|diluents?|add(?:ed|ing)? (?:it|that|this) to|od|a260|absorbance|ligat\w*|insert|vector|ratio|titer|titre|moi|colon(?:y|ies)|plated|doubl\w*)\b|%")
_IN_MOLES = ((1.0, "mole"), (1e-3, "millimole"), (1e-6, "micromole"), (1e-9, "nanomole"), (1e-12, "picomole"), (1e-15, "femtomole"))
_IN_GRAMS = ((1e3, "kilogram"), (1.0, "gram"), (1e-3, "milligram"), (1e-6, "microgram"), (1e-9, "nanogram"), (1e-12, "picogram"))
_ASKED_IN = re.compile(r"\bhow many (?P<size>kilo|milli|micro|nano|pico|femto|[kmuµμnpf])?(?P<what>grams?|g|mol(?:es?)?|units?|lit(?:er|re)s?|l|cells?|protoplasts?|spores?|phages?|kilodaltons?|kda|daltons?)\b|"
                       r"\b(?:in|into|to) (?P<size2>kilo|milli|micro|nano|pico|femto)(?P<what2>grams|moles|lit(?:er|re)s)\b")
_HOW_MUCH = re.compile(r"\bhow much\b|\bwhat (?:volume|amount|mass|weight)\b")
_HOW_STRONG = re.compile(r"\b(?:what|which)(?:'?s| is| are)?(?: \w+){0,3} (?:concentration|strength)\b|\bhow (?:strong|concentrated)\b|\bwhat(?:'?s| is| would)? (?:that|it|this|they|those|the \w+) ?(?:be |come to |in |as )?"
                         r"(?P<per>per (?:1 )?(?:milli|micro)?lit(?:er|re))\b|\b(?:grams|nanograms|micrograms|milligrams|units|cells|how much|how many)(?: \w+)? (?P<per2>per (?:1 )?(?:milli|micro)?lit(?:er|re))\b(?! )?")
_SO_MANY_PERCENT = re.compile(r"\b(?:what|how many) percent\w*\b(?! (?:of|is|are|more|less) (?:the|my|left|lost|gone))")


def _in(value: float, sizes: tuple, asked: str = "") -> str:
    """"85.56 millimoles", or in the unit they ask for. (Asked how many moles, a micromole is no 0.000001.)"""
    size, word = next(((s, w) for s, w in sizes if w == asked and (s != 1.0 or value >= 0.01)), None) or next(((s, w) for s, w in sizes if value >= 0.9995 * s), sizes[-1])
    x = float(f"{value / size:.4g}")
    n = f"{x:,.0f}" if x >= 1000 else f"{x:.12f}".rstrip("0").rstrip(".")
    return f"{n} {word}{'' if n == '1' else 's'}"


_IN_FULL = {"k": "kilo", "m": "milli", "u": "micro", "µ": "micro", "μ": "micro", "n": "nano", "p": "pico", "f": "femto"}


def _asked_in(t: str) -> tuple[str, str]:
    """(what they ask how many of, "moles", in which unit, "nanomole"), or "", ""."""
    if (m := _ASKED_IN.search(t)) is None:
        return "", ""
    size, what = m["size"] or m["size2"] or "", (m["what"] or m["what2"]).rstrip("s") or "s"
    size = _IN_FULL.get(size, size)
    kind = "mass" if what in ("g", "gram") else "moles" if what.startswith("mol") else "units" if what == "unit" else "vol" if what in ("l", "liter", "litre") else "weight" if "da" in what else "things"
    return kind, size + {"mass": "gram", "moles": "mole", "vol": "liter"}.get(kind, what)


def amounts(text: str) -> str:
    """"3 microliters.": 30 picomoles from a 10 micromolar tube. "13.29 grams.": 4.43 grams per liter for 3 liters. "3 milligrams per milliliter.": 12 milligrams in 4 milliliters."""
    t = formulas._plain(text)
    if len(t) > 200 or _MORE_TO_IT.search(t) or _SO_MANY_PERCENT.search(t):
        return _so_many_percent(t)
    strengths, its, liquid, rest = _apart(t)
    if len(strengths) + len(its) + len(liquid) != 2 or max(map(len, (strengths, its, liquid))) > 1 or figures.left_over(rest) or _ONE_OF_THEM.search(rest) and _ALL_OF_THEM.search(rest):
        return ""
    kind, unit = _asked_in(rest)
    if strengths and its:   # how much liquid that is in
        if strengths[0].kind != its[0].kind or kind not in ("", "vol") or not kind and not _HOW_MUCH.search(rest):
            return ""
        liters = its[0].value / strengths[0].value if strengths[0].value else 0
        if not 1e-9 <= liters < 1e5:
            return ""
        return f"{labcalc._finish(labcalc._volume_phrase(liters, 'L'), liters).replace(' of stock', '')}."
    if strengths and liquid:   # how much is in that
        what, strong = strengths[0].kind, strengths[0]
        if what == "moles" and kind != "moles" or kind not in ("", what):
            return ""   # (grams of something molar: with its molar mass, which is weighed out elsewhere)
        per_liter = re.search(r"(?:per|an?|/|each|every) ?(?:1 )?(?:lit(?:er|re)|l)\b", t[strong.start:strong.end]) is not None
        if not kind and (not _HOW_MUCH.search(rest) or not (per_liter or _IN_THERE.search(rest))):
            return ""   # ("50 milligrams per milliliter, how much for 300 milliliters": of a stock, and for which strength?)
        each = 1 if what != "moles" or not _ONE_KIND_OF.search(t) else _in_each(t, known.name) if (known := molar_masses.lookup(text)) is not None else None
        return _so_much(what, strong.value * liquid[0].value * each, unit) if each and not (what == "moles" and _OF_A_PART.search(t)) else ""
    if its and liquid and (asks := _HOW_STRONG.search(rest)) is not None and not kind:
        strong = its[0].value / liquid[0].value if liquid[0].value else 0
        per = re.search(r"micro|milli|lit", asks["per"] or asks["per2"] or "")
        if its[0].kind == "mass" and not per and molar_masses.lookup(text) is not None:
            return ""   # (5 grams of a salt in 100 milliliters: how strong that is, is molar, and its hydrate is asked for)
        return _so_strong(its[0].kind, strong, its[0], t, {"micro": 1e-6, "milli": 1e-3, "lit": 1.0}[per[0]] if per else 0.0)
    return ""


# ("Each plant gets 12.5 milliliters, how much is that in total": and how many plants are there?)
_ONE_OF_THEM = re.compile(r"\b(?:each|every|apiece|per (?!cent\b)[a-z]+|an? (?:plants?|pots?|plates?|jars?|tubes?|flasks?|bottles?|wells?|trays?|mouse|animal|person|sample|lane|gel))\b")
_ALL_OF_THEM = re.compile(r"\b(?:in (?:all|total)|altogether|all together|(?:the )?total)\b")
_IN_THERE = re.compile(r"\bhow much (?!of\b)(?:[a-z-]+ ){1,3}(?:is|are|was|were|do i have|have i got) in\b|\b(?:do|did|have) (?:i|we) (?:have|got|get|make|made)\b|\b(?:is|are) (?:in )?(?:it|there|that)\b|\bin (?:it|there|that|all|total)\b|\baltogether\b|\btotal\b|\bthat\b|\bmy yield\b")


def _so_much(kind: str, value: float, unit: str) -> str:
    if value <= 0:
        return ""
    return f"{_in(value, _IN_GRAMS, unit)}." if kind == "mass" else f"{_in(value, _IN_MOLES, unit)}." if kind == "moles" else \
        f"{formulas._so_many(value)} {'units' if kind == 'units' else 'of them'}." if kind != "things" or unit == "" else f"{formulas._so_many(value)} {unit}s."


def _so_strong(kind: str, per_liter: float, its: Its, t: str, asked: float) -> str:
    """How strong that is, in the unit they ask for or the one that is usual."""
    if per_liter <= 0:
        return ""
    if kind == "moles":
        return f"{formulas._strength(per_liter, 'M')}."
    if kind == "mass":
        if not asked:
            return f"{formulas._strength(per_liter, 'mg/mL')}."
        return f"{_in(per_liter * asked, _IN_GRAMS)} per {({1e-6: 'microliter', 1e-3: 'milliliter', 1.0: 'liter'}[asked])}."
    per = asked or 1e-3
    return f"{formulas._so_many(per_liter * per)} {'units ' if kind == 'units' else ''}per {({1e-6: 'microliter', 1e-3: 'milliliter', 1.0: 'liter'}[per])}."


def _so_many_percent(t: str) -> str:
    """"1.5 percent.": 6 grams of agar in 400 milliliters. Grams in a hundred milliliters, as every gel and medium has it."""
    if not _SO_MANY_PERCENT.search(t) or _NO_SOLUTION.search(t):
        return ""
    strengths, its, liquid, rest = _apart(t)
    if [s.kind for s in strengths] == ["mass"] and not its and not liquid and not figures.left_over(rest) and re.search(r"\bin(?:to)?\b", t[strengths[0].start:strengths[0].end]):   # ("125 milligrams in a liter")
        return f"{labcalc.fmt(strengths[0].value / 10)} percent." if strengths[0].value <= 1000 else ""
    if strengths or len(its) != 1 or len(liquid) != 1 or its[0].kind != "mass" or figures.left_over(rest) or not re.search(r"\b(?:in|into|to|with|for|per)\b", t[min(its[0].end, liquid[0].end):max(its[0].start, liquid[0].start) + 1] + rest):
        return ""
    return f"{labcalc.fmt(its[0].value / liquid[0].value / 10)} percent." if liquid[0].value and its[0].value / liquid[0].value <= 1000 else ""


_NO_SOLUTION = re.compile(r"\b(?:stocks?|dilut\w*|left|remain\w*|lost|lose|more|less|already|another|plus|minus|weighs?|moisture|yield|recover\w*|of (?:my|the) (?:total|protein|dna|rna))\b")


# ── grams, moles, grams per mole ──

# What a compound comes apart into, and how many of each: 5 grams of ammonium nitrate are 62.5 millimoles of it, and 125 of nitrogen. (It said 62.5, 2027-01-01.)
_COMES_APART = {name: {ion: int(n or 1) for n, ion in re.findall(r"(\d)? ?([a-z]+)", ions)} for name, ions in (line.split(": ") for line in (
    "sodium chloride: sodium, chloride|potassium chloride: potassium, chloride|lithium chloride: lithium, chloride|ammonium chloride: ammonium, chloride|magnesium chloride: magnesium, 2 chloride|"
    "calcium chloride: calcium, 2 chloride|zinc chloride: zinc, 2 chloride|magnesium sulfate: magnesium, sulfate|copper sulfate: copper, sulfate|ammonium sulfate: 2 ammonium, sulfate|"
    "potassium sulfate: 2 potassium, sulfate|potassium nitrate: potassium, nitrate|ammonium nitrate: ammonium, nitrate|calcium nitrate: calcium, 2 nitrate|silver nitrate: silver, nitrate|"
    "sodium phosphate monobasic: sodium, phosphate|sodium phosphate dibasic: 2 sodium, phosphate|potassium phosphate monobasic: potassium, phosphate|potassium phosphate dibasic: 2 potassium, phosphate|"
    "sodium acetate: sodium, acetate|potassium acetate: potassium, acetate|sodium bicarbonate: sodium, bicarbonate|trisodium citrate: 3 sodium, citrate|boric acid: boron|"
    "urea: 2 nitrogen|L-glutamine: 2 nitrogen|glycine: nitrogen|proline: nitrogen").split("|"))}
_SAME_AS = {"chlorine": "chloride", "cl": "chloride", "sulfur": "sulfate", "sulphur": "sulfate", "sulphate": "sulfate", "phosphorus": "phosphate", "phosphorous": "phosphate", "p": "phosphate", "borate": "boron"}
_ONE_KIND_OF = re.compile(r"\b(?:milli|micro|nano|pico|femto|[mnpuµμ])?mol(?:e|es|s)? (?:of )?(?:the )?(?P<what>nitrogen|n|sodium|potassium|calcium|magnesium|ammonium|ammonia|nitrate|nitrite|chlorine|chloride|cl|sul(?:f|ph)ate|sul(?:f|ph)ur|phosphate|phosph\w*rous|phosphorus|p|boron|borate|lithium|zinc|copper|silver|iron|"
                          r"manganese|cobalt|molybdenum|acetate|citrate|(?:bi)?carbonate|carbon|hydrogen|oxygen|water|iodide|iodine|ions?|cations?|anions?|atoms?|particles)\b(?: (?:ions?|atoms?))?"
                          r"(?! (?:chloride|nitrate|sul(?:f|ph)ate|phosphate|acetate|citrate|bicarbonate|carbonate|hydroxide|iodide|bromide|sulfite|azide|molybdate|oxide|acid|dihydrogen|hydrogen|salts?|dibasic|monobasic)\b)")
_SO_MANY_OF_THEM = {2: "two", 3: "three"}


def _in_each(t: str, name: str) -> int | None:
    """How many of what they ask for are in one of that compound: 2 for nitrogen in ammonium nitrate, 1 where they ask for the compound itself; None where it isn't known here."""
    if (asked := _ONE_KIND_OF.search(t)) is None:
        return 1
    its, what = _COMES_APART.get(name, {}), _SAME_AS.get(asked["what"], asked["what"])
    return its.get("nitrogen", its.get("nitrate", 0) + its.get("ammonium", 0)) or None if what in ("nitrogen", "n") else its.get(what)


_OF_A_PART = re.compile(r"\b(?:mono|di|tri|tetra|penta|hexa|octa|multi)mers?\b|\bsub ?units?\b|\bsites?\b|\bends\b|\bchains?\b|\bheads?\b")


def by_its_weight(text: str) -> str:
    """"0.4 micrograms.": 20 picomoles of a protein of 20 kilodaltons. "85.56 millimoles, at 58.44 grams per mole for sodium chloride.": 5 grams of it."""
    t = formulas._plain(text)
    kind, unit = _asked_in(t)
    if len(t) > 200 or kind not in ("mass", "moles", "weight") or _MORE_TO_IT.search(t):
        return ""
    weights = [*_WEIGHT.finditer(t)]
    rest = formulas._taken_out(t, *weights)
    strengths, its, liquid, rest = _apart(rest)
    if strengths or liquid or figures.left_over(rest) or len(weights) > 1:
        return ""
    if kind == "weight":
        mass, moles = ([i for i in its if i.kind == k] for k in ("mass", "moles"))
        return f"{labcalc.fmt(mass[0].value / moles[0].value / 1000)} kilodaltons." if len(mass) == len(moles) == 1 and len(its) == 2 and not weights and moles[0].value else ""
    if len(its) != 1 or its[0].kind == kind or its[0].kind not in ("mass", "moles"):
        return ""
    if weights:
        w = weights[0]
        its_weight, said = float(w["n"]) * (1e3 if w["kilo"] else 1e6 if w["mega"] else 1.0), ""
    elif (known := molar_masses.lookup(text)) is not None and known.mw and (each := _in_each(t, known.name)):
        its_weight, said = known.mw / each, f", at {molar_masses.spoken(known)}{f', with {_SO_MANY_OF_THEM[each]} in each' if each > 1 else ''}"
    else:
        return ""
    if weights and (_ONE_KIND_OF.search(t) or _OF_A_PART.search(t)):
        return ""   # ("how many picomoles of monomer, of a 40 kilodalton dimer")
    value = its[0].value * its_weight if kind == "mass" else its[0].value / its_weight if its_weight else 0
    return f"{_in(value, _IN_GRAMS if kind == 'mass' else _IN_MOLES, unit)}{said}." if value > 0 else ""



# ── how much, how fast, how long ──

_LONG = {"second": 1 / 60, "minute": 1.0, "hour": 60.0, "day": 1440.0, "week": 10080.0}
_TIME = r"(?P<{0}>seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|s|h)"
_OF_A_SIZE = r"(?:kilo|milli|micro|nano|centi)?(?:lit(?:er|re)|gram|met(?:er|re))s?|[munµμ]?l|[mkµμu]?g|[mck]?m|miles?|feet|foot|inch(?:es)?"
_RATE = re.compile(rf"{_N} ?(?P<unit>{_OF_A_SIZE}|[a-z]{{3,20}}) ?(?:per|an?|each|every|/) ?(?:1 )?{_TIME.format('time')}\b")
_SO_MUCH = re.compile(rf"{_N} ?(?P<unit>{_OF_A_SIZE}|[a-z]{{3,20}})\b")
_SO_LONG = re.compile(rf"{_N} ?{_TIME.format('time')}\b")
_ASKS_HOW_LONG = re.compile(r"\bhow long\b|\bhow many (?:seconds|minutes|hours|days|weeks)\b|\bhow much time\b")
_ASKS_HOW_MUCH = re.compile(r"\bhow (?:much|many|far)\b(?! (?:seconds|minutes|hours|days|weeks|time)\b)")
_ASKS_HOW_FAST = re.compile(r"\b(?:what|which)(?:'?s| is)?(?: (?:the|my|a))? (?:flow ?rate|flow|rate|speed)\b|\bhow fast\b|\bhow (?:much|many(?: \w+)?) (?:per|an?|each|every) (?P<per>second|minute|hour|day|week)\b")
_NOT_ONLY_THAT = re.compile(r"\b(?:stocks?|dilut\w*|left|remain\w*|already|another|plus|minus|then|extra|break|pause|ramp\w*|each|both|channels?|lanes?|doubl\w*|half|twice|faster|slower|instead|when|what time|until|till|"
                            r"started|since|percent|cycles?|rounds?|volts?|rpm|g-force|cost\w*|dollars?|euros?)\b|%|\$")
_LENGTHS = {"millimeter": 1e-3, "mm": 1e-3, "centimeter": 1e-2, "cm": 1e-2, "meter": 1.0, "m": 1.0, "kilometer": 1e3, "km": 1e3, "mile": 1609.344, "foot": 0.3048, "feet": 0.3048, "inch": 0.0254, "inche": 0.0254, "micrometer": 1e-6}


def _of_what(unit: str) -> tuple[str, float]:
    """("vol", 0.001) for a milliliter, and ("plate", 1) for plates."""
    u = unit.replace("litre", "liter").replace("metre", "meter")
    bare = u[:-1] if u.endswith("s") and len(u) > 2 else u
    if (m := re.fullmatch(r"(kilo|milli|micro|nano|[mnuµμ])?(liter|l)", bare)):
        return "vol", _SIZE[m[1] or ""]
    if (m := re.fullmatch(r"(kilo|milli|micro|nano|[mkuµμ])?(gram|g)", bare)):
        return "mass", _SIZE[m[1] or ""]
    return ("length", _LENGTHS[bare]) if bare in _LENGTHS else (bare, 1.0)


def _time(word: str) -> str:
    return next(name for name in _LONG if name.startswith(word.rstrip("s") or "s") or name[:1] == word[:1] and word in ("s", "h", "hr", "hrs", "min", "mins", "sec", "secs"))


def _so_much_of_it(liters: float) -> str:
    """With four digits: a pump's 33.75 milliliters are not 33.7."""
    unit, size = next(((u, s) for u, s in (("liter", 1.0), ("milliliter", 1e-3), ("microliter", 1e-6)) if liters >= 0.99995 * s * (0.1 if s == 1e-6 else 1)), ("nanoliter", 1e-9))
    x = float(f"{liters / size:.4g}")
    n = f"{x:,.0f}" if x >= 1000 else f"{x:.6f}".rstrip("0").rstrip(".")
    return f"{n} {unit}{'' if n == '1' else 's'}"


def at_a_rate(text: str) -> str:
    """"2 hours.": 30 milliliters at 250 microliters a minute. Two times out of three it was "I can't work that one out". And how much that is
    in so long, and how fast for so much in so long."""
    t = formulas._plain(text)
    if len(t) > 200 or _NOT_ONLY_THAT.search(_ASKS_HOW_FAST.sub(" ", t)):
        return ""
    asks_fast = _ASKS_HOW_FAST.search(t)
    rates = [*_RATE.finditer(t)]
    rest = formulas._taken_out(t, *rates)
    long = [*_SO_LONG.finditer(rest)]
    rest = formulas._taken_out(rest, *long)
    much = [*_SO_MUCH.finditer(rest)]
    if len(rates) + len(long) + len(much) != 2 or max(map(len, (rates, long, much))) > 1 or figures.left_over(_ASKS_HOW_FAST.sub(" ", formulas._taken_out(rest, *much))):
        return ""
    from . import commands
    if rates and much and _ASKS_HOW_LONG.search(t):
        (of, size), (its, big) = _of_what(rates[0]["unit"]), _of_what(much[0]["unit"])
        if of != its or not float(rates[0]["n"]):
            return ""
        minutes = float(much[0]["n"]) * big / (float(rates[0]["n"]) * size) * _LONG[_time(rates[0]["time"])]
        if _time(rates[0]["time"]) == "week" and (weeks := labcalc.fmt(minutes / 10080)) != "1" and minutes >= 10080:
            return f"{weeks} weeks."
        return f"{formulas._so_long(minutes)}." if minutes >= 1 / 60 else ""
    if rates and long and _ASKS_HOW_MUCH.search(t) and not asks_fast:
        of, size = _of_what(rates[0]["unit"])
        n = float(rates[0]["n"]) / _LONG[_time(rates[0]["time"])] * float(long[0]["n"]) * _LONG[_time(long[0]["time"])]
        return f"{_so_much_of_it(n * size)}." if of == "vol" else f"{_in(n * size, _IN_GRAMS)}." if of == "mass" else f"{round(n, 2):,.10g} {rates[0]['unit'].rstrip('s')}{'' if n == 1 else 's'}." \
            if of not in ("foot", "feet", "inch") else ""
    if long and much and asks_fast:
        of, size = _of_what(much[0]["unit"])
        per = asks_fast["per"] or "minute"
        n = float(much[0]["n"]) / (float(long[0]["n"]) * _LONG[_time(long[0]["time"])] or 1) * _LONG[per]
        return f"{_so_much_of_it(n * size)} {'an' if per == 'hour' else 'a'} {per}." if of == "vol" else ""
    return ""


def answer(text: str) -> str:
    """What one of these makes of their numbers, or ""."""
    return next((said for one in (by_its_weight, amounts, at_a_rate) if (said := one(text))), "")
