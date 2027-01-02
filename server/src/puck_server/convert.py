"""Asked outright to put an amount in other units, Puck works it out itself.

The model is told never to do lab arithmetic, and the guards drop a strength it can't account for, so
a plain question like "what's 5 ppm in milligrams per litre?" had nowhere to go: on 2026-12-22 it was
sent to a web search, and in a trial on the box the model answered it by multiplying by the molar mass
of 2,4-D and offering 1.105 milligrams per litre -- which the number guard then withheld, leaving "I
found something about it, but I'm not sure of the exact number." A conversion has one right answer and
needs no page and no memory, so it is done here, exactly, in milliseconds.

What it will do:

- within one kind of unit: molar (M, mM, uM, nM, pM), mass per volume (g/L, mg/mL, ug/mL, ng/uL ...),
  volume, mass, how long, how far, how big a piece of DNA is, and temperature;
- between parts per million, milligrams per litre and micrograms per millilitre, which for anything
  dilute and water-based are the same number -- said so, because for a solvent that is not water they
  are not;
- between percent and mass per volume, the lab's own reading of a percentage: 1 percent is 10 grams
  per litre, said as "by weight in water";
- between molar and mass per volume, but only with a molar mass: the one in the question, or one the
  chemistry table knows for a reagent named in it (molar_masses.py). With no molar mass it asks for
  it, and never guesses one.

What it will not do: it is not a calculator for how much to weigh out or how to dilute something
(labcalc.py and quickparse.py own those), nor for a sum with a conversion behind it ("12 times 25
milliliters in liters"), and anything it cannot read exactly it leaves alone, so the question goes on
to whoever can answer it.
"""

from __future__ import annotations

import logging
import re

from . import molar_masses, sums
from .quickparse import normalize

log = logging.getLogger(__name__)

# Each unit: (kind, how much of the kind's base unit it is worth, how it is said).
# The base units are: molar M, mass per volume g/L, volume L, mass g, time s, length m, DNA bp, and
# for temperature the scales are handled apart.
_UNITS: list[tuple[str, str, float, str]] = []


def _unit(kind: str, worth: float, said: str, *spellings: str) -> None:
    for spelling in spellings:
        _UNITS.append((kind, spelling, worth, said))


# ---- molar ------------------------------------------------------------------------------------
_unit("molar", 1.0, "molar", r"molar", r"moles? per lit(?:er|re)", r"mol/l", r"m")
_unit("molar", 1e-3, "millimolar", r"millimolar", r"millimoles? per lit(?:er|re)", r"mmol/l", r"mm")
_unit("molar", 1e-6, "micromolar", r"micromolar", r"micromoles? per lit(?:er|re)", r"[uµμ]mol/l", r"[uµμ]m")
_unit("molar", 1e-9, "nanomolar", r"nanomolar", r"nanomoles? per lit(?:er|re)", r"nmol/l", r"nm")
_unit("molar", 1e-12, "picomolar", r"picomolar", r"picomoles? per lit(?:er|re)", r"pmol/l", r"pm")
# ---- mass per volume --------------------------------------------------------------------------
# Every spelling of each, written out: "3 nanograms per ul in micrograms per ml" mixes a long mass with a short
# volume, and with only the two tidy spellings in the table both sides fell back to the bare mass unit -- "3
# nanograms is 0.003 micrograms", a thousandfold out, on the very conversion a NanoDrop reading needs (found in
# review, 2026-12-25).
_MASSES = {"grams": (1.0, r"grams?|gm?s?"), "milligrams": (1e-3, r"milligrams?|mgs?"),
           "micrograms": (1e-6, r"micrograms?|[uµμ]gs?|mcgs?"), "nanograms": (1e-9, r"nanograms?|ngs?")}
_VOLUMES = {"liter": (1.0, r"lit(?:er|re)s?|l"), "milliliter": (1e-3, r"millilit(?:er|re)s?|mls?|mils?"),
            "microliter": (1e-6, r"microlit(?:er|re)s?|[uµμ]ls?")}
for _mass, (_m, _mp) in _MASSES.items():
    for _vol, (_v, _vp) in _VOLUMES.items():   # worth: grams in a litre, this kind's base unit
        _unit("per volume", _m / _v, f"{_mass} per {_vol}",
              rf"(?:{_mp})\s*(?:/|\s+per\s+)\s*(?:{_vp})")
_unit("per volume", 1000.0, "grams per milliliter", r"grams? ?(?:/|per) ?millilit(?:er|re)s?")
_unit("per volume", 1000.0, "kilograms per liter", r"kilograms? ?(?:/|per) ?lit(?:er|re)s?", r"kg/l")
# Parts per million and percent, in the same kind: both are read as mass in water (see `_IN_WATER`).
_unit("per volume", 1e-3, "parts per million", r"parts per million", r"ppmv?", r"ppmw")
_unit("per volume", 1e-6, "parts per billion", r"parts per billion", r"ppb")
_unit("per volume", 10.0, "percent", r"percent", r"%", r"per cent")
# ---- volume -----------------------------------------------------------------------------------
_unit("volume", 1.0, "liters", r"lit(?:er|re)s?", r"l")
_unit("volume", 1e-3, "milliliters", r"millilit(?:er|re)s?", r"mls?", r"mils?")
_unit("volume", 1e-6, "microliters", r"microlit(?:er|re)s?", r"[uµμ]ls?")
_unit("volume", 1e-9, "nanoliters", r"nanolit(?:er|re)s?", r"nls?")
_unit("volume", 3.785411784, "gallons", r"gal(?:lons?)?")
# ---- mass -------------------------------------------------------------------------------------
_unit("mass", 1000.0, "kilograms", r"kilograms?", r"kgs?")
_unit("mass", 1.0, "grams", r"grams?", r"gs?", r"gms?")
_unit("mass", 1e-3, "milligrams", r"milligrams?", r"mgs?")
_unit("mass", 1e-6, "micrograms", r"micrograms?", r"[uµμ]gs?", r"mcgs?")
_unit("mass", 1e-9, "nanograms", r"nanograms?", r"ngs?")
_unit("mass", 1e-12, "picograms", r"picograms?", r"pgs?")
_unit("mass", 453.59237, "pounds", r"pounds?", r"lbs?")
_unit("mass", 28.349523125, "ounces", r"ounces?", r"ozs?")
# ---- how long ---------------------------------------------------------------------------------
_unit("time", 86400.0, "days", r"days?")
_unit("time", 3600.0, "hours", r"hours?", r"hrs?")
_unit("time", 60.0, "minutes", r"minutes?", r"mins?")
_unit("time", 1.0, "seconds", r"seconds?", r"secs?")
_unit("time", 1e-3, "milliseconds", r"milliseconds?", r"msecs?", r"ms")
# ---- how far ----------------------------------------------------------------------------------
_unit("length", 1000.0, "kilometers", r"kilomet(?:er|re)s?", r"kms?")
_unit("length", 1.0, "meters", r"met(?:er|re)s?", r"ms?")
_unit("length", 1e-2, "centimeters", r"centimet(?:er|re)s?", r"cms?")
_unit("length", 1e-3, "millimeters", r"millimet(?:er|re)s?", r"mms?")
_unit("length", 1e-6, "micrometers", r"microm(?:eter|etre)s?", r"microns?", r"[uµμ]ms?")
_unit("length", 1e-9, "nanometers", r"nanomet(?:er|re)s?", r"nms?")
_unit("length", 0.0254, "inches", r"inch(?:es)?", r"in")
_unit("length", 0.3048, "feet", r"feet", r"foot", r"ft")
# ---- pressure ---------------------------------------------------------------------------------
# A gauge shows one of these, and a page has it in another.
_unit("pressure", 6894.757293168, "psi", r"psi", r"pounds? per square inch")
_unit("pressure", 1e5, "bar", r"bars?")
_unit("pressure", 1e2, "millibar", r"millibars?", r"mbars?")
_unit("pressure", 1e6, "megapascals", r"megapascals?", r"mpa")
_unit("pressure", 1e3, "kilopascals", r"kilopascals?", r"kpa")
_unit("pressure", 1.0, "pascals", r"pascals?")
_unit("pressure", 101325.0, "atmospheres", r"atmospheres?", r"atms?")
_unit("pressure", 133.322387415, "millimeters of mercury", r"millimet(?:er|re)s? of mercury", r"mm ?hg", r"torrs?")
_unit("pressure", 3386.388640341, "inches of mercury", r"inch(?:es)? of mercury", r"in ?hg", r"inches ?hg")
# ---- a piece of DNA -----------------------------------------------------------------------------
_unit("DNA", 1.0, "base pairs", r"base ?pairs?", r"bps?", r"bases?")
_unit("DNA", 1000.0, "kilobases", r"kilobases?", r"kbs?", r"kbps?")
_unit("DNA", 1e6, "megabases", r"megabases?", r"mbs?", r"mbps?")

# What a short unit means where two kinds spell it the same. "m" is molar at a bench, never metres;
# "ms" is milliseconds, "mm" millimolar, not millimetres -- unless the question is plainly about a
# distance, which is what `_A_DISTANCE` says. Written in full ("millimeters") it is never in doubt.
_AMBIGUOUS = {"m": ("molar", "length"), "mm": ("molar", "length"), "ms": ("time", "length"),
              "nm": ("molar", "length"), "um": ("molar", "length"), "µm": ("molar", "length"),
              "μm": ("molar", "length"), "pm": ("molar", "length"), "g": ("mass", ""),
              "mg": ("mass", ""), "l": ("volume", ""), "in": ("", "length")}
_A_DISTANCE = re.compile(r"\b(?:wide|width|long|length|tall|height|thick|thickness|deep|depth|across|apart|"
                         r"distance|diameter|radius|gap|spacing|away|far|wavelength)\b", re.I)
# Parts per million, percent and mass per volume are the same number only in water, and only when
# little is dissolved. Said, so nobody carries it to a solvent where it is wrong (ethanol: 1 ppm by
# weight is 0.79 mg/L).
_ONE_OF = {"feet": "foot", "inches": "inch", "millimeters of mercury": "millimeter of mercury", "inches of mercury": "inch of mercury"}   # ("1 inches", "1 inche": neither is what the voice should say)
_IN_WATER = {"parts per million", "parts per billion", "percent"}
_WATER_PPM = " For water-based solutions, parts per million and milligrams per liter are the same number."
_WATER_PCT = " That reads the percentage as weight in volume, in water."
_NOT_WATER = re.compile(r"\b(?:ethanol|methanol|isopropanol|acetone|chloroform|hexane|dmso|dimethyl sulf\w+|"
                        r"glycerol|oil|buffer-free|organic solvent|in alcohol)\b", re.I)

# Longest spelling first, so "milligrams per liter" is never read as "milligrams": one unnamed
# alternation, because it stands twice in the same pattern (what it is in now, and what was asked for).
_ORDER = sorted(range(len(_UNITS)), key=lambda i: -len(_UNITS[i][1]))
_UNIT_RE = "|".join(f"(?:{_UNITS[i][1]})" for i in _ORDER)
_NUMBER = r"(?P<n>-?\d+(?:\.\d+)?)"

# "What's 5 ppm in mg/L?", "how many millimolar is 0.15 molar", "convert 500 nanograms to micrograms",
# "0.5 molar in millimolar". The number is always with the unit it is in now; the unit asked for comes
# after "in", "into", "to", "as" or before "is"/"are".
_INTO = re.compile(
    rf"(?:^|\b)(?:what(?:'?s| is| are| would)?|how (?:much|many)|convert|change|put|express|give me|that'?s|"
    rf"is|are)?\b[^.?!]{{0,40}}?{_NUMBER}\s*(?P<from>{_UNIT_RE})\b(?P<mid>[^.?!]{{0,60}}?)"
    rf"\b(?:in|into|to|as|in terms of)\s+(?P<to>{_UNIT_RE})\b", re.I)
_THE_OTHER_WAY = re.compile(
    rf"\bhow (?:much|many)\s+(?P<to>{_UNIT_RE})\b[^.?!]{{0,30}}?\b(?:is|are|in|would be|does)\b[^.?!]{{0,30}}?"
    rf"{_NUMBER}\s*(?P<from>{_UNIT_RE})\b", re.I)
# Temperature, which has no common base unit: "what's 65 degrees Celsius in Fahrenheit?"
_DEGREES = r"(?:(?:degrees?|°)\s*)?(?P<c{n}>c(?:elsius|entigrade)?)|(?:(?:degrees?|°)\s*)?(?P<f{n}>f(?:ahrenheit)?)|(?P<k{n}>k(?:elvin)?)"
_TEMPERATURE = re.compile(
    rf"{_NUMBER}\s*(?:{_DEGREES.format(n=1)})\b[^.?!]{{0,30}}?\b(?:in|into|to|as|is (?:how (?:much|many)|what)(?: in)?)\s+(?:{_DEGREES.format(n=2)})\b", re.I)
_TEMPERATURE_BACK = re.compile(
    rf"\bhow (?:much|many|hot|cold|warm)\s+(?:is\s+)?(?:{_DEGREES.format(n=2)})\b[^.?!]{{0,20}}?"
    rf"{_NUMBER}\s*(?:{_DEGREES.format(n=1)})\b", re.I)

# "What's minus 80 in Fahrenheit?": a freezer's, and no scale said. Only with the other one written out.
_TEMPERATURE_BEHIND = re.compile(rf"{_NUMBER}\s*(?:{_DEGREES.format(n=1)})\b[\s,]+(?:so )?(?:how (?:much|many|hot|cold|warm)|what)(?: is (?:that|it))?(?: in)? (?:{_DEGREES.format(n=2)})(?: (?:is|are) (?:that|it))?[\s?.!]*$", re.I)
_WITHOUT_ITS_SCALE = re.compile(
    rf"\b(?:what(?:'?s| is| are| would)|how (?:much|cold|hot|warm|many) (?:is|are)|convert|and|so) {_NUMBER}\s*(?:degrees?|°)?\s*"
    r"(?:in|into|to|as) (?:degrees? )?(?:(?P<c2>celsius|centigrade)|(?P<f2>fahrenheit)|(?P<k2>kelvin))\b", re.I)
# As it is said. Without this, minus 20 degrees Celsius were 68 degrees Fahrenheit, and the freezer's minus 80 were 176 (2027-01-01).
_BELOW_ZERO = (
    (re.compile(r"(?:\b(?:minus|negative) |[−–])(?=\d)", re.I), "-"),
    (re.compile(r"(?<![\w.-])(\d+(?:\.\d+)?(?: ?°| degrees?)?(?: ?(?:c(?:elsius|entigrade)?|f(?:ahrenheit)?)\b)?) below(?: (?:zero|0))?(?= (?:in|into|to|as|c|f|celsius|centigrade|fahrenheit)\b)", re.I), r"-\1"))
_ABSOLUTE_ZERO = -273.15
_A_STEP = re.compile(r"\b(?:warm|cold|hott?|cool|high|low)er\b|\b(?:difference|rise|drop|increase|decrease|change|more|less|by)\b", re.I)

# Only an amount that stands there by itself is put in other units. Of "12 times 25 milliliters", "half of 3 liters", "2 hours and
# 15 minutes" the last part was: 0.025 liters, 3,000 milliliters and 120 minutes (2027-01-01).
_A_NUMBER_BY_ITSELF = re.compile(r"(?<![\w.,-])-?\d+(?:\.\d+)?(?![\w.]*\d)(?!-?(?:fold|mer|well)\b|x\b)")
_IN_A_NAME = re.compile(r"\b(?:tween|triton(?: x)?|peg|brij|np|nonidet p|span|ph)[ -]?\d+(?:\.\d+)?", re.I)
_MAKES_IT_ANOTHER = re.compile(
    r"\b(?:half|halves|thirds?|quarters?|fifths?|sixths?|eighths?|tenths?|hundredths?|twice|double[ds]?|triple[ds]?|both|dozens?|(?<!base )pairs?|couple|times|"
    r"plus|minus|divided|multiplied|split|squared|cubed|sum|difference|left|remaining|remains|altogether|(?:in|a|the) total|average)\b|[+*×÷/]\s*\d", re.I)

# It really is a question about units, and not about how much to weigh or how to dilute: those have
# calculators of their own, and a sentence that names a solution to make is theirs.
# (Puck asks the calculators first, so this is a belt and not the rule: a bare "stock" is not on it, because "what's
# 5 ppm in mg/L for my stock solution?" is a conversion like any other.)
_FOR_A_CALCULATOR = re.compile(
    r"\b(?:dilut\w+|from (?:a |my |the )?\d*\s*x?\s*stock|stock (?:solution )?(?:of|at|concentration)|"
    r"how much .{0,20}(?:do i|should i|to) (?:weigh|add|use|make|dissolve)|weigh out|make up|top up|"
    r"bring (?:it )?up to|ligation|insert|vector|backbone|primer|melting temp\w*|\btm\b)\b", re.I)
# A molar mass given in the question itself ("the molar mass is 182.17", "at 221 grams per mole"). The number has to
# follow the words with nothing but a verb between them: with twenty characters of anything allowed, "I don't know the
# molecular weight, what's 2 mg/mL in millimolar" was answered "1,000 millimolar, at 2 grams per mole", and "at the
# molecular weight of 2,4-D" took the 2 out of the name (found in review, 2026-12-25). Said they haven't got it, Puck
# must ask for it, not take a number from somewhere else in the sentence.
_MOLAR_MASS = re.compile(r"(?:molar mass|molecular (?:mass|weight)|formula weight|\bmw\b|\bfw\b)"
                         r"(?:\s*(?:is|was|=|:|of it is|comes to|reads))?[\s,:=]{1,3}"
                         r"(?P<mw>\d+(?:\.\d+)?)(?![\d,.-]*[a-z])|"
                         r"(?P<mw2>\d+(?:\.\d+)?)\s*(?:grams? per mole|g/mol)", re.I)
# ...and never where they have just said they don't have one.
_HASNT_GOT_ONE = re.compile(r"\b(?:don'?t|do not|didn'?t|doesn'?t|cannot|can'?t|without|forget|forgot|no)\b"
                            r"[^.?!]{0,30}?\b(?:molar mass|molecular (?:mass|weight)|formula weight|mw|fw)\b", re.I)
ASK_FOR_MOLAR_MASS = "I need the molar mass for that. What is it?"
LONGEST = 400   # characters of a question; past that it is not one of these. These patterns are linear but not
                # cheap: 400 characters of digits take 53 ms, 1,500 take 419, and a recognizer does write digits.


def _unit_at(m: re.Match, group: str, said: str) -> tuple[str, float, str] | None:
    """Which unit a match's `group` is, as (kind, worth, how it is said). None where a short spelling
    could be two kinds and the sentence doesn't say which."""
    text = (m.group(group) or "").strip().lower()
    hits = [(kind, worth, how) for kind, spelling, worth, how in _UNITS
            if re.fullmatch(spelling, text, re.I)]
    if not hits:
        return None
    if len({(k, w) for k, w, _ in hits}) == 1:
        return hits[0]
    kinds = _AMBIGUOUS.get(text.replace("µ", "u").replace("μ", "u"))
    if kinds is None:
        return None
    want = kinds[1] if _A_DISTANCE.search(said) and kinds[1] else kinds[0]
    for kind, worth, how in hits:
        if kind == want:
            return kind, worth, how
    return None


def _as_molar_mass(text: str, from_kind: str, to_kind: str) -> float | str | None:
    """The molar mass to go between molar and mass per volume: the one they gave, or the table's for a
    reagent named in the question. A question to ask back where the reagent is known but its form is not
    ("Which magnesium chloride is it: hexahydrate or anhydrous?"), and None where there is nothing to ask about."""
    if {from_kind, to_kind} != {"molar", "per volume"}:
        return None
    if (m := _MOLAR_MASS.search(text)) is not None and not _HASNT_GOT_ONE.search(text) \
            and not _inside_a_name(text, m.start("mw") if m["mw"] else m.start("mw2")):
        return float(m["mw"] or m["mw2"])
    # A reagent the chemistry table knows, and only where its form is beyond doubt: a hydrate weighs twice what the
    # anhydrous salt does, so Puck asks which is on the bottle rather than pick one.
    known = molar_masses.lookup(text)
    if known is None:
        return None
    return known.mw if known.mw else molar_masses.form_question(known)


def _inside_a_name(text: str, at: int) -> bool:
    """Is the number at `at` part of a reagent's own name ("2,4-D", "GA3", "MgCl2")?"""
    return any(a <= at < b for a, b in molar_masses.name_spans(text))


def _said(value: float, how: str) -> str:
    """"5 milligrams per liter", "1 microliter", said as the voice reads it: of one there is one, not one of them."""
    number = sums.spoken(value)
    if value == 1 and how.startswith("parts per "):   # ("1 parts per million")
        return f"1 part per {how.split()[-1]}"
    if abs(value - 1.0) > 1e-9 or how == "percent":   # (2.54 cm / 2.54 is 1.0000000000000002, and said "1 inches")
        return f"{number} {how}"
    first, _, rest = how.partition(" per ")   # ("milligrams per liter": only the first word is counted)
    one = _ONE_OF.get(first) or (first[:-2] if first.endswith(("ches", "shes", "xes", "sses")) else
                                 first[:-1] if first.endswith("s") and not first.endswith("ss") else first)
    return f"{number} {one} per {rest}" if rest else f"{number} {one}"


def _note(from_said: str, to_said: str, text: str) -> str | None:
    """What has to be said with this conversion for it to be true, or None where it cannot be made true.

    Parts per million are milligrams in a litre only for something dilute in water, and a percentage is weight in
    volume only by the lab's own convention: each is said once, and only where the two sides really are of those two
    kinds. Parts per million to parts per billion needs neither, and said one it named a unit nobody had asked about
    (found in review, 2026-12-25)."""
    pair = {from_said, to_said}
    if not (pair & _IN_WATER) or pair <= {"parts per million", "parts per billion"}:
        return ""
    if _NOT_WATER.search(text):
        return None
    return _WATER_PCT if "percent" in pair else _WATER_PPM


def _answer(value: float, from_unit: tuple[str, float, str], to_unit: tuple[str, float, str],
            text: str, mw: float | None) -> str:
    from_kind, from_worth, from_said = from_unit
    to_kind, to_worth, to_said = to_unit
    if from_kind == to_kind:
        out = value * from_worth / to_worth
        note = _note(from_said, to_said, text)
        if note is None:
            return ""   # (not water: the number would be wrong, and Puck doesn't guess the density)
        return f"{_said(value, from_said)} is {_said(out, to_said)}.{note}"
    if mw is None:
        return ""
    # Molar and mass per volume, with a molar mass: 1 M of 182.17 g/mol is 182.17 g/L.
    if from_kind == "molar":
        out = value * from_worth * mw / to_worth
    else:
        out = value * from_worth / mw / to_worth
    note = _note(from_said, to_said, text)
    if note is None:
        return ""
    return f"{_said(value, from_said)} is {_said(out, to_said)}, at {molar_masses.as_said(mw)} grams per mole.{note}"


def _by_itself(text: str, m: re.Match) -> bool:
    """Is the amount of this match all there is to work out in its sentence? (Not "12 times 25 milliliters".)"""
    begins = max((p.end() for p in re.finditer(r"[.?!](?!\d)", text[:m.start("n")])), default=0)
    ends = next((m.end() + p.start() for p in re.finditer(r"[.?!](?!\d)", text[m.end():])), len(text))
    asked = text[begins:ends]
    names = [*molar_masses.name_spans(text), *(hit.span() for named in (_IN_A_NAME, _MOLAR_MASS) for hit in named.finditer(text)), m.span("n")]
    others = [hit for hit in _A_NUMBER_BY_ITSELF.finditer(text, begins, ends) if not any(a <= hit.start() < b for a, b in names)]
    return not others and _MAKES_IT_ANOTHER.search(asked) is None


def _temperature(text: str) -> str:
    for below, sign in _BELOW_ZERO:
        text = below.sub(sign, text)
    for pattern in (_TEMPERATURE, _TEMPERATURE_BACK, _TEMPERATURE_BEHIND, _WITHOUT_ITS_SCALE):
        if (m := pattern.search(text)) is None:
            continue
        if not _by_itself(text, m) or _A_STEP.search(text):   # ("5 degrees Celsius warmer" are 9 in Fahrenheit, and not 41)
            return ""
        value = float(m["n"])
        want = "C" if m["c2"] else "F" if m["f2"] else "K"
        was = ("F" if want == "C" else "C") if pattern is _WITHOUT_ITS_SCALE else "C" if m["c1"] else "F" if m["f1"] else "K"
        if was == want:
            return ""
        celsius = value if was == "C" else (value - 32) / 1.8 if was == "F" else value - 273.15
        if celsius < _ABSOLUTE_ZERO - 1e-6:
            return "Nothing is that cold: it ends at -273.15 degrees Celsius."
        out = celsius if want == "C" else celsius * 1.8 + 32 if want == "F" else celsius + 273.15
        name = {"C": "degrees Celsius", "F": "degrees Fahrenheit", "K": "kelvin"}
        # To the hundredth, not to four figures: 37 degrees Celsius is 310.15 kelvin exactly, and "310.1" loses
        # the definition's own last digit.
        return f"{molar_masses.as_said(value)} {name[was]} is {molar_masses.as_said(out)} {name[want]}."
    return ""


# "And in micromolar?", "what about in milligrams per litre, for 2,4-D?": the same amount again, in another unit.
# Only a sentence that is nothing else, so "and in the morning" or "what about in the hood" are not this.
_AGAIN = re.compile(
    rf"^\W*(?:and|so|ok(?:ay)?|but|then)?\s*(?:what(?:'?s| is| about)|how (?:much|many)|give (?:me|it to me)|put (?:it|that))?"
    rf"\s*(?:is|was|would (?:that|it) be)?\s*(?:that|it|the same)?\s*(?:in|into|to|as)\s+(?P<to>{_UNIT_RE})\b"
    rf"(?P<rest>(?:\s+(?:for|of)\s+[^.?!]{{1,40}})?)\s*[?.!]*$", re.I)
# ...and the same asked the other way round: "How many micromolar is that, for BAP?"
_AGAIN_BACK = re.compile(
    rf"^\W*(?:and|so|ok(?:ay)?|but|then)?\s*how (?:much|many)\s+(?P<to>{_UNIT_RE})\s+(?:is|are|would)"
    rf"\s*(?:that|it|this|the same)\b(?P<rest>(?:[\s,]+(?:for|of)\s+[^.?!]{{1,40}})?)\s*[?.!]*$", re.I)


def again(text: str, value: float, unit_said: str) -> str:
    """The amount just converted, in the unit this sentence asks for ('' when it asks no such thing).

    "What's 5 ppm in milligrams per litre?" -- "And in micromolar for 2,4-D?" was answered with a calculator's
    question about a mass and a volume (a trial on the box, 2026-12-25)."""
    said = normalize(text)
    if len(text) > 120 or (m := _AGAIN.match(said) or _AGAIN_BACK.match(said)) is None:
        return ""
    # Their words again, with the amount in front: the reagent, or a molar mass, is read from them as ever.
    return answer(f"{sums.spoken(value)} {unit_said} in {m['to']}{m['rest']}")


def amount_of(said: str) -> tuple[float, str] | None:
    """What a conversion of Puck's came to: (value, how the unit is said), for `again`. None for anything else.

    The answer's side, not the question's, so that one follow-up can lead to the next: 5 ppm is 22.62 micromolar for
    2,4-D, and "what about in millimolar?" is 0.02262 without needing the molar mass again."""
    m = re.match(r"^[\d,.]+ [a-z ]+? is (?P<n>[\d,.]+) (?P<unit>[a-z ]+?)(?=[.,]| at )", said)
    if m is None:
        return None
    unit = m["unit"].strip()
    for _, _, _, how in _UNITS:
        if unit in (how, how[:-1], how.replace("parts", "part")):
            return float(m["n"].replace(",", "")), how
    return None


# "Is 3000 psi 20.7 megapascals?" (To one like it the model said no, and ten times as much, two times out of three, 2027-01-01.)
_IS_IT = re.compile(
    rf"^\W*(?:(?:so|and|ok(?:ay)?|hey|puck|wait|um+|uh+)[\s,]+)*(?:is|are|isn'?t|aren'?t|does|do)\s+(?:an? |about |around )?{_NUMBER}\s*(?P<from>{_UNIT_RE})"
    rf"\s+(?:(?:really|about|around|roughly|the same as|as much as|equal(?: to)?|equals?|make)\s+)*(?P<n2>\d+(?:\.\d+)?)\s*(?P<to>{_UNIT_RE})\s*(?:then|right)?[\s?.!]*$", re.I)


_IS_IT_AS_WARM = re.compile(rf"^\W*(?:(?:so|and|ok(?:ay)?|hey|puck)[\s,]+)*(?:is|are|does)\s+{_NUMBER}\s*(?:{_DEGREES.format(n=1)})\s+(?:(?:about|around|equal(?: to)?|the same as)\s+)*"
                            rf"(?P<n2>-?\d+(?:\.\d+)?)\s*(?:{_DEGREES.format(n=2)})[\s?.!]*$", re.I)
# "The filter is 0.2 microns, how many nanometers?"
_ASKED_BEHIND = re.compile(rf"{_NUMBER}\s*(?P<from>{_UNIT_RE})\b[\s,]+(?:so )?(?:how (?:much|many)|what) (?P<to>{_UNIT_RE})(?: (?:is|are) (?:that|it|this|they)| would that be)?[\s?.!]*$", re.I)


def is_it(text: str) -> str:
    """"Yes, 3,000 psi is 20.68 megapascals.": for somebody who asks if the one is the other; "" for anything else."""
    said = normalize(text)
    for below, sign in _BELOW_ZERO:
        said = below.sub(sign, said)
    if len(text) <= 120 and (warm := _IS_IT_AS_WARM.match(said)) is not None:
        its = _temperature(f"{warm['n']} {'c' if warm['c1'] else 'f' if warm['f1'] else 'k'} in {'celsius' if warm['c2'] else 'fahrenheit' if warm['f2'] else 'kelvin'}")
        found = re.search(r" is (-?[\d,]+(?:\.\d+)?) ", its)
        return f"{'Yes' if abs(float(found[1].replace(',', '')) - float(warm['n2'])) <= 0.5 else 'No'}, {its}" if found else ""
    if len(text) > 120 or (m := _IS_IT.match(said)) is None:
        return ""
    one, other = _unit_at(m, "from", said), _unit_at(m, "to", said)
    if one is None or other is None or one[0] != other[0] or one[2] == other[2]:
        return ""
    worth, theirs = float(m["n"]) * one[1] / other[1], float(m["n2"])
    out = _answer(float(m["n"]), one, other, said, None)
    if not out or not worth:
        return ""
    last = 10.0 ** -len(m["n2"].partition(".")[2])   # (what they say is that, rounded where it ends: 20.7 of 20.68)
    near = abs(worth - theirs) <= max(0.5 * last if last < theirs else 0, 1e-9 * worth)
    return f"{'Yes' if near else 'Nearly' if abs(worth - theirs) <= 0.02 * worth else 'No'}, {out[0].lower() if not out[0].isdigit() else out[0]}{out[1:]}"


def answer(text: str) -> str:
    """The same amount in the units they asked for, or '' where this is not that question.

    Never the answer to a question a calculator owns (how much to weigh, how to dilute), and never a
    molar mass of its own: with none to be had it asks for it.
    """
    if len(text) > LONGEST:   # (a question, not a dictated entry: this runs on the thread that carries the voice)
        return ""
    said = normalize(text)
    if _FOR_A_CALCULATOR.search(said):
        return ""
    if (hot := _temperature(said) or is_it(text)):
        return hot
    for pattern in (_THE_OTHER_WAY, _INTO, _ASKED_BEHIND):
        if (m := pattern.search(said)) is None:
            continue
        from_unit, to_unit = _unit_at(m, "from", said), _unit_at(m, "to", said)
        if not _by_itself(said, m):
            return ""
        # Parts per million and milligrams per litre are worth the same, and that is the answer worth
        # having: only the very same unit twice is no question.
        if from_unit is None or to_unit is None or from_unit[2] == to_unit[2]:
            continue
        if {from_unit[0], to_unit[0]} not in ({from_unit[0]}, {"molar", "per volume"}):
            continue   # (grams in litres: not a conversion at all)
        mw = _as_molar_mass(said, from_unit[0], to_unit[0])
        if isinstance(mw, str):   # the reagent is known, its form isn't: that is the question to ask
            log.info("a conversion that needs the form on the bottle: asking which it is")
            return mw
        if from_unit[0] != to_unit[0] and mw is None:
            log.info("a conversion between molar and mass per volume, with no molar mass: asking for it")
            return ASK_FOR_MOLAR_MASS
        out = _answer(float(m["n"]), from_unit, to_unit, said, mw)
        if out:
            log.info("worked out %r: %s", text[:60], out)
        return out
    return ""
