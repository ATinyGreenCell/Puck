"""How much ethanol a weighed millilitre holds: a density read back as a strength, at 20 °C.

They weighed their ethanol at the 1 mL mark, got 0.818 g, and asked how much ethanol that was. Nothing
here could answer it, so the model did the arithmetic, and the guard on numbers withheld what it worked
out (2026-12-17). It matters at the bench: 0.818 is 90 percent by weight, not the anhydrous ethanol some
preps call for, and the molecular sieves to dry a litre of it weigh hundreds of grams.

The table is density in grams per millilitre at 20 °C for each whole percent of ethanol by weight,
Perry's Chemical Engineers' Handbook (7th edition) as printed at handymath.com/calcshtml/etohtable2.html.
Percent by volume is worked out from it and the density of pure ethanol, which is what "alcohol by
volume" means: the ethanol in it, measured as pure liquid at 20 °C, against the volume of the mixture.
"""

import logging
import re

from . import labcalc, quickparse

log = logging.getLogger(__name__)

AT_C = 20
# By weight, 0 to 100 percent. [0] is water and [100] is pure ethanol.
BY_WEIGHT = (
    0.99823, 0.99636, 0.99453, 0.99275, 0.99103, 0.98938, 0.98780, 0.98627, 0.98478, 0.98331,
    0.98187, 0.98047, 0.97910, 0.97775, 0.97643, 0.97514, 0.97387, 0.97259, 0.97129, 0.96997,
    0.96864, 0.96729, 0.96592, 0.96453, 0.96312, 0.96168, 0.96020, 0.95867, 0.95710, 0.95548,
    0.95382, 0.95212, 0.95038, 0.94860, 0.94679, 0.94494, 0.94306, 0.94114, 0.93919, 0.93720,
    0.93518, 0.93314, 0.93107, 0.92897, 0.92685, 0.92472, 0.92257, 0.92041, 0.91823, 0.91604,
    0.91384, 0.91160, 0.90936, 0.90711, 0.90485, 0.90258, 0.90031, 0.89803, 0.89574, 0.89344,
    0.89113, 0.88882, 0.88650, 0.88417, 0.88183, 0.87948, 0.87713, 0.87477, 0.87241, 0.87004,
    0.86766, 0.86527, 0.86287, 0.86047, 0.85806, 0.85564, 0.85322, 0.85079, 0.84835, 0.84590,
    0.84344, 0.84096, 0.83848, 0.83599, 0.83348, 0.83095, 0.82840, 0.82583, 0.82323, 0.82062,
    0.81797, 0.81529, 0.81257, 0.80983, 0.80705, 0.80424, 0.80138, 0.79846, 0.79547, 0.79243,
    0.78934,
)
WATER, PURE = BY_WEIGHT[0], BY_WEIGHT[100]
HEAVIER_THAN_WATER = "That's heavier than water, so it isn't ethanol and water."
LIGHTER_THAN_ETHANOL = "That's lighter than pure ethanol, so I can't read it as a strength."


def strength(density: float) -> tuple[float, float] | None:
    """(percent by weight, percent by volume) of an ethanol and water mixture of this density at 20 °C,
    or None where no mixture has it."""
    if not PURE <= density <= WATER:
        return None
    for percent in range(100):
        high, low = BY_WEIGHT[percent], BY_WEIGHT[percent + 1]   # falls as the ethanol rises
        if low <= density <= high:
            by_weight = percent + (high - density) / (high - low) if high > low else float(percent)
            return by_weight, 100.0 * density * by_weight / 100.0 / PURE
    return 100.0, 100.0


def density_of(by_weight: float) -> float | None:
    """What that much ethanol by weight weighs, grams per millilitre at 20 °C."""
    if not 0.0 <= by_weight <= 100.0:
        return None
    whole = int(by_weight)
    if whole >= 100:
        return PURE
    return BY_WEIGHT[whole] + (by_weight - whole) * (BY_WEIGHT[whole + 1] - BY_WEIGHT[whole])


# ---- what they said -----------------------------------------------------------------------------

# Only ethanol. A bare "alcohol" used to count, so isopropanol at 0.818 was called "90 percent ethanol";
# it is about 73 percent isopropanol. Anything else named in the sentence means it isn't ethanol and
# water either, and a third thing in the flask moves the density (2026-12-17 audit).
_ETHANOL = re.compile(r"\b(?:ethanol|etoh|ethyl alcohol|grain alcohol|absolute alcohol)\b", re.I)
_SOMETHING_ELSE = re.compile(
    r"\b(?:iso[- ]?propyl|isopropanol|ipa|propanol|methanol|methylated|butanol|acetone|chloroform|phenol|"
    r"glycerol|glycerine|glycerin|dmso|formamide|sucrose|sorbitol|mannitol|glucose|salt|sodium|edta|tris|"
    r"buffer|medium|media|agar|gelrite|sieves?)\b", re.I)
# A reading of something already in the flask, not a weighing of the liquid itself.
_DISSOLVING = re.compile(r"\b(?:dissolv\w+|dilut\w+|add\w*|mix\w*|made? up to|top(?:ped)? up|into)\b", re.I)
_ASKS = re.compile(r"\bhow (?:much|strong|pure)\b|\bwhat (?:percent|percentage|strength|concentration|proof)\b|"
                   r"\bhow many percent\b|\bpercent (?:is|are) (?:it|that|this)\b|\bwhat'?s the (?:strength|percentage)\b", re.I)
_ASKS_WEIGHT = re.compile(r"\bwhat (?:should|would|does|do)\b[^?.!]{0,40}\b(?:weigh|weight|density)\b|"
                          r"\b(?:density|weight) (?:of|for)\b|\bhow (?:much|heavy) (?:should|would|does)\b|"
                          r"\bhow heavy is\b", re.I)
_PURE = re.compile(r"\b(?:pure|absolute|anhydrous|200 proof)\b", re.I)
_PROOF = re.compile(r"\bproof\b", re.I)
_BY_VOLUME = re.compile(r"\bby volume\b|\bv\s*/\s*v\b|\bvolume percent\b|\babv\b", re.I)
_BY_WEIGHT = re.compile(r"\bby weight\b|\bby mass\b|\bw\s*/\s*w\b|\bweight percent\b", re.I)
# A temperature they measured at. The table is 20 °C and nothing else: 0.818 read at 4 °C is nearer
# 85 percent than 90, and at 37 °C nearer 95.
_TEMPERATURE = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:°|degrees?\b)\s*(?:c\b|celsius|centigrade)?|"
                          r"\b(?:on ice|in the cold room|in the fridge|ice[- ]cold)\b", re.I)
AT_TABLE_C = 2.0        # a measurement this far from 20 °C is not read off this table

_A_MASS = r"(?:kilograms?|kg|milligrams?|mg|micrograms?|[uµμ]g|grams?|gm|gramme?s?|g)"
_A_VOLUME = r"(?:millilit(?:er|re)s?|mls?|mils?|cubic centimet(?:er|re)s?|ccs?|cm3|microlit(?:er|re)s?|[uµμ]ls?|lit(?:er|re)s?|l)"
_GRAMS = {"kilogram": 1e3, "kilograms": 1e3, "kg": 1e3, "gram": 1.0, "grams": 1.0, "g": 1.0, "gm": 1.0,
          "gramme": 1.0, "grammes": 1.0, "milligram": 1e-3, "milligrams": 1e-3, "mg": 1e-3,
          "microgram": 1e-6, "micrograms": 1e-6, "ug": 1e-6}
_MILLILITRES = {"milliliter": 1.0, "milliliters": 1.0, "millilitre": 1.0, "millilitres": 1.0, "ml": 1.0,
                "mls": 1.0, "mil": 1.0, "mils": 1.0, "cc": 1.0, "ccs": 1.0, "cm3": 1.0,
                "cubic centimeter": 1.0, "cubic centimeters": 1.0, "cubic centimetre": 1.0,
                "cubic centimetres": 1.0, "liter": 1e3, "liters": 1e3, "litre": 1e3, "litres": 1e3, "l": 1e3,
                "microliter": 1e-3, "microliters": 1e-3, "microlitre": 1e-3, "microlitres": 1e-3,
                "ul": 1e-3, "uls": 1e-3}
_MASS = rf"(?P<m>\d+(?:\.\d+)?)\s*(?P<mu>{_A_MASS})\b"
_VOL = rf"(?P<v>\d+(?:\.\d+)?)\s*(?P<vu>{_A_VOLUME})\b"
# "0.818 grams per millilitre"; "the 1 ml mark reads 0.818 grams"; "1 ml weighs 0.818 g"; "0.818 g in 1 ml"
_PER = re.compile(rf"{_MASS}\s*(?:/|per|a|each)\s*(?P<vu2>{_A_VOLUME})\b", re.I)
_MARK = re.compile(rf"{_VOL}\s*(?:mark|line)\b[^.?!]{{0,30}}?\b(?:reads?|read|weighs?|weighed|is|shows?)\s*{_MASS}", re.I)
_WEIGHS = re.compile(rf"{_VOL}\b[^.?!]{{0,30}}?\b(?:weighs?|weighed|reads?|read|comes? to)\s*{_MASS}", re.I)
_IN = re.compile(rf"{_MASS}\s+(?:in|per|to)\s+{_VOL}", re.I)
_PERCENT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:percent|per cent|%)", re.I)
# Any number that could be another reading of the same liquid, said without units: "0.818 grams per ml
# yesterday and 0.805 today". Not one that is a volume ("0.8 ml") or a share ("0.8 percent").
_ANOTHER_READING = re.compile(rf"(?<![\w.])(0\.[7-9]\d*)(?!\s*(?:%|percent|per cent|{_A_VOLUME}\b))", re.I)

ONE_NUMBER_ONLY = "I heard more than one weight there. Say just the volume and what it weighed."
NOT_AT_20 = "That table is at 20 degrees Celsius, so I can't read a measurement taken at {said} off it."


def _grams(value: str, unit: str) -> float | None:
    scale = _GRAMS.get(unit.lower().replace("µ", "u").replace("μ", "u"))
    return float(value) * scale if scale is not None else None


def _millilitres(value: str, unit: str) -> float | None:
    scale = _MILLILITRES.get(unit.lower().replace("µ", "u").replace("μ", "u"))
    return float(value) * scale if scale is not None else None


def densities_said(text: str) -> list[float]:
    """Every grams-per-millilitre in the sentence, however it was put. More than one distinct value and
    Puck asks again rather than picking: "0.9 grams, no wait, 0.818" was answered with the 0.9."""
    found: list[float] = []
    for pattern in (_MARK, _WEIGHS, _IN):
        for m in pattern.finditer(text):
            g, ml = _grams(m["m"], m["mu"]), _millilitres(m["v"], m["vu"])
            if g is not None and ml:
                found.append(g / ml)
    for m in _PER.finditer(text):
        g, ml = _grams(m["m"], m["mu"]), _millilitres("1", m["vu2"])
        if g is not None and ml:
            found.append(g / ml)
    seen: list[float] = []
    for d in found:
        if not any(abs(d - s) <= 1e-9 * max(d, s) for s in seen):
            seen.append(d)
    return seen


def _measured_at(text: str) -> str | None:
    """What they say the temperature was, when it isn't the table's."""
    for m in _TEMPERATURE.finditer(text):
        if m[1] is None:
            return "that temperature"
        if abs(float(m[1]) - AT_C) > AT_TABLE_C:
            return f"{float(m[1]):g} degrees"
    return None


def by_volume_to_by_weight(by_volume: float) -> float | None:
    """The percent by weight that comes to this much by volume (the table runs the other way)."""
    if not 0.0 <= by_volume <= 100.0:
        return None
    low, high = 0.0, 100.0
    for _ in range(60):
        middle = (low + high) / 2
        there = strength(density_of(middle))
        if there is None:
            return None
        if there[1] < by_volume:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def answer(text: str) -> str | None:
    """What to say about the strength of an ethanol and water mixture, or None when this isn't that."""
    if len(text) > quickparse.LONGEST_QUESTION or not _ETHANOL.search(text) or _SOMETHING_ELSE.search(text):
        return None
    said = quickparse.normalize(quickparse.sane(text))
    percents = [float(m[1]) for m in _PERCENT.finditer(said)]
    if _ASKS_WEIGHT.search(said):
        return _what_it_weighs(said, percents)
    densities = densities_said(said)
    if not densities or not _ASKS.search(said) or _DISSOLVING.search(said):
        return None
    # A second weight in the sentence, with or without a volume of its own: "0.9 grams, no wait, 0.818
    # grams" was answered with the 0.9, which is 56 percent instead of 90.
    if len(densities) > 1 or len(re.findall(_MASS, said, re.I)) > 1 \
            or len({m[1] for m in _ANOTHER_READING.finditer(said)}) > 1:
        log.info("density: more than one weight in %r", said[:80])
        return ONE_NUMBER_ONLY
    if (when := _measured_at(said)) is not None:
        return NOT_AT_20.format(said=when)
    return _read_back(densities[0], proof=bool(_PROOF.search(said)))


def _read_back(density: float, proof: bool = False) -> str:
    """A weighed millilitre, as a strength."""
    if PURE - 0.0005 <= density < PURE:       # 0.789 is what every bottle prints for absolute ethanol
        density = PURE
    elif WATER < density <= WATER + 0.0005:
        density = WATER
    if density > WATER:
        return HEAVIER_THAN_WATER
    if density < PURE:
        return LIGHTER_THAN_ETHANOL
    by_weight, by_volume = strength(density)
    by_volume = 100.0 if 100.0 - by_volume < 1e-6 else min(by_volume, 100.0)   # (floating-point dust at the top)
    at = f"At {density:.3f} grams per milliliter, if that's ethanol and water at {AT_C} degrees Celsius"
    if proof:
        return f"{at}, it's about {_said(2 * by_volume)} proof, which is {_said(by_volume)} percent by volume."
    return (f"{at}, it's about {_said(by_weight)} percent ethanol by weight. "
            f"By volume that's about {_said(by_volume)} percent.")


def _what_it_weighs(said: str, percents: list[float]) -> str | None:
    """The other way round: what a given strength weighs, and what a given volume of it weighs."""
    volumes = [_millilitres(m["v"], m["vu"]) for m in re.finditer(_VOL, said, re.I)]
    volumes = [v for v in volumes if v]

    def that_much(density: float) -> str:   # (0.8 for a milliliter checks no pipette)
        return "." if len(volumes) != 1 else f", so {labcalc._volume_phrase(volumes[0], 'mL')} weighs " \
                                             f"{labcalc.fmt(density * volumes[0])} grams."

    if len(percents) == 1:
        by_weight = percents[0]
        if _BY_VOLUME.search(said):
            by_weight = by_volume_to_by_weight(percents[0])
            if by_weight is None:
                return None
        density = density_of(by_weight)
        if density is None:
            return None
        how = "by volume" if _BY_VOLUME.search(said) else "by weight"
        return (f"{_said(percents[0])} percent ethanol {how} weighs {density:.3f} grams per milliliter "
                f"at {AT_C} degrees Celsius{that_much(density)}")
    if not percents and _PURE.search(said):
        return f"Pure ethanol is {PURE:.3f} grams per milliliter at {AT_C} degrees Celsius{that_much(PURE)}"
    return None


def _said(number: float) -> str:
    """Spoken to the precision the reading can carry: the millilitre mark they eyeballed is worth a few
    points either way, so a tenth of a percent would be invented. Never rounded up to a round 100, which
    would call 99.9 percent pure."""
    if number < 100.0 <= round(number):
        return f"{number:.1f}"
    return f"{number:.0f}" if abs(number - round(number)) < 0.5 else f"{number:.1f}"
