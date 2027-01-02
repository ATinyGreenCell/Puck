"""Instant, model-free extraction of calculator inputs from a transcribed question.

Returns arguments only when the question is unambiguous; anything else returns None and the brain
falls back to model extraction (whose numbers are then checked against the question) or asks.
A wrong-but-confident parse is the worst outcome here: a researcher may pipette the answer, so
every rule below prefers declining to guessing. In particular every number in the question has to
be used by the calculation: a dilution ratio, a count of tubes or reactions, "2 x 50 mL"...
anything the answer would silently ignore makes it decline (pH values, temperatures, x g and rpm
are fine).
"""

import itertools
import math
import re
from bisect import bisect_right
from decimal import Decimal
from typing import NamedTuple

from . import molar_masses

# What Puck asks when a molarity question can't be read: never let the model work it out (it did,
# and was off in the third digit). The next answer is read together with the question.
MOLARITY_ASK = ("I can work that out exactly if you tell me the mass, the volume, and what it is "
                "or its molecular weight.")
# ...and when the mass and the volume were said: only what is missing (2026-12-22)
WEIGHT_ASK = "I can work that out exactly if you tell me the molecular weight."

_SMALL = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
          "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
          "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
          "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
          "seventy": 70, "eighty": 80, "ninety": 90}
_DIGIT_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]


def _kind(word: str) -> str:
    v = _SMALL.get(word)
    if word in ("hundred", "thousand"):
        return word
    if v == 0:
        return "zero"
    if v < 10:
        return "unit"
    if v < 20:
        return "teen"
    return "tens"


# unit phrase -> (family, code). Longest phrases first so "milligrams per milliliter" wins.
# No "millimoles" etc.: an amount in moles is not a molar concentration. "fold" and "times" are
# dilution factors, not concentrations (see _FACTORS); "x" is 10X buffer, unless a number follows
# ("2 x 50 mL" is multiplication) or it's "x g" or "a 10x dilution".
_PER = r"\s*(?:/|per)\s*"
_ML = r"(?:milliliters?|millilitres?|ml)"
_UL = r"(?:microliters?|microlitres?|[uµμ]l)"
_LITER = r"(?:liters?|litres?|l)"
_UNITS = [
    (rf"(?:micrograms?|[uµμ]g){_PER}{_ML}\b", ("conc_mass", "ug/mL")),
    (rf"(?:milligrams?|mg){_PER}{_ML}\b", ("conc_mass", "mg/mL")),
    (rf"(?:nanograms?|ng){_PER}{_UL}\b", ("conc_mass", "ng/uL")),
    (rf"(?:nanograms?|ng){_PER}{_ML}\b", ("conc_mass", "ng/mL")),
    (rf"(?:micrograms?|[uµμ]g){_PER}{_UL}\b", ("conc_mass", "ug/uL")),
    (rf"(?:milligrams?|mg){_PER}{_LITER}\b", ("conc_mass", "mg/L")),
    (rf"(?:grams?|g){_PER}{_LITER}\b", ("conc_mass", "g/L")),
    (r"millimolar|mm(?=\b)", ("conc", "mM")),
    (r"micromolar|[uµμ]m(?=\b)", ("conc", "uM")),
    (r"nanomolar|nm(?=\b)", ("conc", "nM")),
    (r"picomolar|pm(?=\b)", ("conc", "pM")),
    (r"molar|m(?=\b)", ("conc", "M")),
    # How much water is left in a dried solvent, and trace amounts. Puck told them "about 18 parts per
    # million" for ethanol over sieves: 18 and its 6 hours came from two different acetone rows of a
    # table, and neither number was checked, because ppm was no unit here (2026-12-17).
    (r"parts per million|ppmv?(?=\b)|ppmw(?=\b)", ("conc_ppm", "ppm")),
    (r"parts per billion|ppb(?=\b)", ("conc_ppm", "ppb")),
    (r"x(?=\b)(?!\s*g\b)(?!\s*\.?\d)(?!\s*dilution)", ("conc_fold", "X")),
    (r"%|percent", ("conc_pct", "%")),
    (r"microliters?|microlitres?|[uµμ]l(?=\b)", ("vol", "uL")),
    (r"milliliters?|millilitres?|mls?(?=\b)|mils?(?=\b)(?! (?:cells?|spec)\b)(?!(?<=l) (?!of\b)\w+ cells\b)", ("vol", "mL")),
    (r"nanoliters?|nanolitres?|nl(?=\b)", ("vol", "nL")),
    (r"liters?|litres?|l(?=\b)", ("vol", "L")),
    (r"nanograms?|ng(?=\b)", ("mass", "ng")),
    (r"base pairs?|bp(?=\b)|bases", ("len", "bp")),
    (r"kilobases?|kb(?=\b)|kbp(?=\b)", ("len", "kb")),
]
_UNIT_RE = "|".join(f"(?P<u{i}>{p})" for i, (p, _) in enumerate(_UNITS))
_OF_STRENGTH = "|".join(p for p, (family, _) in _UNITS if family.startswith("conc"))
_QTY = re.compile(r"(?<![\w.,])(?P<num>\d+(?:\.\d+)?)\s*-?\s*(?:" + _UNIT_RE + r")")
_FAMILY_SCALE = {"uM": 1e-6, "mM": 1e-3, "nM": 1e-9, "pM": 1e-12, "M": 1.0,
                 "mg/mL": 1.0, "ug/mL": 1e-3, "ng/uL": 1e-3, "ng/mL": 1e-6, "ug/uL": 1.0,
                 "g/L": 1.0, "mg/L": 1e-3, "X": 1.0, "%": 1.0, "ppm": 1.0, "ppb": 1e-3}


class Qty(NamedTuple):
    value: float
    family: str
    code: str
    start: int
    end: int


# ---- numbers ---------------------------------------------------------------------------------

_NUM_WORD = "|".join(sorted([*_SMALL, "hundred", "thousand"], key=len, reverse=True))
_DIGIT = "|".join([*_DIGIT_WORDS, "oh", "o"])
_NUMBER_PHRASE = re.compile(
    rf"\b(?:(?:(?:an?\s+(?=hundred|thousand))?(?:{_NUM_WORD})(?:(?:[\s-]+|\s+and\s+)(?:{_NUM_WORD}))*)"
    rf"(?:\s+point(?:\s+(?:{_DIGIT}))+)?|point(?:\s+(?:{_DIGIT}))+)\b",
    re.I,
)
# What may follow each kind of number word ("twenty five" yes, "two fifty" no: that's 250 to a
# person but reads as 2 then 50, so it is declined rather than guessed).
_FOLLOWS = {
    None: {"unit", "teen", "tens", "hundred", "thousand", "zero"},
    "unit": {"hundred", "thousand"},
    "teen": {"hundred", "thousand"},
    "tens": {"unit", "hundred", "thousand"},
    "tens+unit": {"hundred", "thousand"},
    "hundred": {"unit", "teen", "tens", "thousand"},
    "thousand": {"unit", "teen", "tens", "hundred"},
    "zero": set(),
}
_FOLD_WORD = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten|twenty|fifty|hundred|thousand)fold\b",
                        re.I)
_FOLD_VALUE = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
               "ten": 10, "twenty": 20, "fifty": 50, "hundred": 100, "thousand": 1000}


def _phrase_value(phrase: str) -> str | None:
    """'two hundred and fifty' -> '250', 'point two five' -> '0.25'; None if it isn't a clean
    number (then the words stay as they are and nothing downstream reads a number there)."""
    words = [w for w in re.split(r"[\s-]+", phrase.lower()) if w]
    decimal = ""
    if "point" in words:
        k = words.index("point")
        digits = words[k + 1:]
        if not digits or any(d not in (*_DIGIT_WORDS, "oh", "o") for d in digits):
            return None
        decimal = "." + "".join(str(_SMALL.get(d, 0)) for d in digits)
        words = words[:k]
    if not words:
        return "0" + decimal
    if words[0] in ("hundred", "thousand"):
        return None  # "a few hundred", "several thousand": not a number anyone can pipette
    total = current = 0
    last = None
    for w in words:
        if w == "and":
            if last not in ("hundred", "thousand"):
                return None
            continue
        if w in ("a", "an"):
            current, last = 1, "unit"
            continue
        kind = _kind(w)
        if kind not in _FOLLOWS[last]:
            return None
        if kind == "hundred":
            current = (current or 1) * 100
        elif kind == "thousand":
            total += (current or 1) * 1000
            current = 0
        else:
            current += _SMALL[w]
        last = "tens+unit" if (kind == "unit" and last == "tens") else kind
    return f"{total + current}{decimal}"


def _plain(x: float) -> str:
    """Digits only, never scientific notation: 1500000, not 1.5e+06 (which reads as 06)."""
    if x == int(x):
        return str(int(x))
    return f"{x:.9f}".rstrip("0").rstrip(".")


_SAME_WORD = re.compile(r"\b([^\W\d]+)\b(?:\W+\1\b){4,}", re.I)
_SAME_MARK = re.compile(r"([,.;:!?-])(?:\s*\1){2,}")


def sane(text: str) -> str:
    """What a recognizer makes of noise ("Puck, Puck, Puck, Puck...", ", , , ,", a hundred digits) cut down
    to one of each: the patterns below are for sentences, and some took seconds over those, on the loop that
    also carries the sound and the alarms."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u02bc", "'")  # smart/transcribed apostrophes -> straight
    text = re.sub(r"\d{25,}", lambda m: m[0][:25], re.sub(r"\s{3,}", "  ", text))
    return _SAME_WORD.sub(r"\1", _SAME_MARK.sub(r"\1", text))


# How a number may begin: "-80", ".5", "-.5".
NUMBER_AHEAD = r"[-\u2212]?\.?\d"
_NUMBER_AHEAD = re.compile(NUMBER_AHEAD)


def trimmed(text: str, marks: str) -> str:
    """The text without these marks around it -- but for the minus sign or the decimal point of a number it begins with:
    "-80 is where my cells live" was written down as "80 is where ...", and ".5 microliters was enough" as "5
    microliters ...", with a "Noted." and nothing to hear it by (2026-12-22)."""
    text, i = text.rstrip(marks), 0
    while i < len(text) and text[i] in marks and not _NUMBER_AHEAD.match(text, i):
        i += 1
    return text[i:]


_VOLUME_WORD = r"(?:(?:milli|micro)?lit(?:er|re)s?|mils?(?! cells\b)|mls)\b"   # ("two and a half mils" was 2, until 2027-01-01)
_AMOUNT_WORD = r"(?:(?:(?:milli|micro|nano|pico)?(?:grams?|moles?|molar)|percent)\b)"
# What the units are called at a bench: "50 mils", "10 milligrams per mil", "300 nanograms per mike", "a 50 mg a mil stock". ("50 milligrams
# per mil" was fifty milligrams, and the calculators left such a question alone, until 2027-01-01.) Not "3 mil cells", and not Mike, nor a mic.
# A mil is a thousandth of an inch as well, and a mike a thousandth of a millimeter: not of a sheet, and not of a bead.
_THICK = r"(?! (?:thick\w*|poly\w*|plastic|sheet\w*|film|bags?|tape|foil|vinyl|mylar|tarps?|gauge|traces?)\b)"
_WIDE = r"(?! (?:(?:(?:glass|silica|latex|polystyrene|steel|gold|silver) )?(?:particles?|beads?|spheres?)|(?:thick )?(?:sections?|slices?)|thick\w*|filters?|pores?|mesh|membranes?|wide|long|across|syringe filters?|scale|diameter)\b)"
_BENCH_UNIT = re.compile(rf"\bmil(?P<mils>s?)\b(?! (?:cells?|spec)\b)(?!(?<=l) (?!of\b)\w+ cells\b){_THICK}|(?P<before>(?:\d|\b(?:per|how many|(?:an?|one|three|3) (?:half|quarters?|thirds?|tenths?)|(?:half|quarters?|thirds?|tenths?)(?: of)? an?|an?(?= mikes? and an? (?:half|quarter)\b)|{_NUM_WORD})) ?)(?:mike(?P<mikes>s?)\b{_WIDE}|(?P<migs>migs?|mgs)\b|ugs\b)", re.I)
_A_VOLUME_OF_IT = re.compile(r"(?<![a-z])((?:milli|micro|nano)?grams?|mg|[uµμ]g|ng) an? (?=(?:(?:milli|micro)?lit(?:er|re)|ml|[uµμ]l)\b(?! at a time))", re.I)


# "30 units a mil", "60 nanograms a mike": that is per, too
_PER_A_MIKE = re.compile(r"(?<![a-z])((?:(?:milli|micro|nano)?grams?|mg|[uµμ]g|ng|units?|cells|protoplasts|spores|phages?|particles|[cp]fus?)) an? (?=(?:(?:milli|micro)?lit(?:er|re)|ml|[uµμ]l|mike|mil)\b(?! at a time))", re.I)


def _at_the_bench(m: re.Match) -> str:
    if m["mils"] is not None:
        return f"milliliter{m['mils']}"
    return m["before"] + (f"microliter{m['mikes']}" if m["mikes"] is not None else "milligrams" if m["migs"] else "micrograms")


def in_full(text: str) -> str:
    """What they said, with the bench's short words for units in full: "how many mikes are 0.035 mils" was taken for micrometers by the model, and
    250 mikes a minute for 30 mils took seven seconds (2027-01-01)."""
    return _BENCH_UNIT.sub(_at_the_bench, text)


_PARTS = {"half": 2, "halve": 2, "third": 3, "quarter": 4, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
          "twentieth": 20, "fiftieth": 50, "hundredth": 100, "thousandth": 1000}
_SO_MANY_NTHS = r"(?P<k>an?|one|two|three|four|five|seven|nine|[1-9])[ -](?P<nth>" + "|".join(_PARTS) + r")s?"
_MEASURED = r"(?P<unit>(?:milli|micro)?(?:lit(?:er|re)|gram)s?\b)"
_NUM_WORDS = rf"(?:{_NUM_WORD})(?:(?:[\s-]+|\s+and\s+)(?:{_NUM_WORD}))*"   # (all of it: "twenty-two and a half milligrams" was 20 and 2.5, and the right "four hundred twelve and a half" held back, 2027-01-01)
_WITH_A_PART = (   # "two and a quarter liters", "a milliliter and three quarters", "a tenth of a milliliter": those were 0.25, 1 and 1
    re.compile(rf"\b(?P<n>\d+|{_NUM_WORDS}) and {_SO_MANY_NTHS} (?:of an? )?{_MEASURED}", re.I),
    re.compile(rf"\b(?P<n>\d+|an?|{_NUM_WORDS}) {_MEASURED} and (?P<k>an?|one|three|3)[ -](?P<nth>half|quarter)s?\b(?! (?:of (?:it|that|the|my)|(?:milli|micro)?(?:lit|gram)))", re.I),
    re.compile(rf"(?<!and )\b{_SO_MANY_NTHS} (?:of )?(?:an?|one|1) {_MEASURED}", re.I))


# ...and so many and a half of anything else. ("Two and a half ml" typed, "an eight and a half centimeter rotor", "a two and a quarter percent gel" and "two and a
# half million cells" were 2, 8, 2 and 2, until 2027-01-01.) But lengths of time and times of day, which are read elsewhere ("two and a half hours").
_AND_A_PART = re.compile(rf"(?<![\w.,])(?P<n>\d+|{_NUM_WORDS})[ -]and[ -](?P<k>an?|one|1|three|3)[ -](?P<nth>half|quarter)s?\b"
                         r"(?![ -](?:(?:an? )?(?:hours?|hrs?|h|minutes?|mins?|seconds?|secs?|days?|weeks?|months?|years?)|past|to|till|until|before|after|o'?clock)\b)", re.I)
_A_PART_OF_A_MILLION = re.compile(r"(?<!\band )(?<!\band a )(?<!\band one )(?<![\w.,-])(?:(?P<k>an?|one|1|three|3) )?(?P<nth>half|quarter)s?(?: of)?(?: an?)? (?=(?:hundred|thousand|million|billion)\b)", re.I)


def _and_a_part(m: re.Match) -> str:
    value = (_how_many(m["n"]) if "n" in m.re.groupindex else 0.0) + _how_many(m["k"] or "a") / _PARTS[m["nth"].lower()]
    return m[0] if value != value else f"{value:.12g}" + " " * m[0].endswith(" ")


def _how_many(word: str) -> float:
    return 1.0 if word.lower() in ("a", "an") else float(word if word.isdigit() else _phrase_value(word) or "nan")


def _with_a_part(m: re.Match) -> str:
    n = _how_many(m["n"]) if "n" in m.re.groupindex else 0.0
    value = n + _how_many(m["k"]) / _PARTS[m["nth"].lower()]
    return m[0] if value != value else f"{value:.6g} {m['unit']}"


def normalize(text: str) -> str:
    """Spoken and written number styles -> plain digits: '1,500' -> '1500', '.5' -> '0.5',
    'two hundred and fifty' -> '250', '2 hundred' -> '200', 'tenfold' -> '10-fold'. Anything
    unclear is left alone ('a few hundred', '0,5')."""
    t = re.sub(r"[^\S\n]{2,}", " ", text)   # (a long run of blanks after a number took seconds below)
    t = re.sub(r"\n[\s]{2,}", "\n", t)
    t = re.sub(r"\b\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d_]|,\d)", lambda m: m.group(0).replace(",", ""), t)
    t = re.sub(r"\bper cent\b", "percent", t, flags=re.I)
    t = _A_VOLUME_OF_IT.sub(r"\1 per ", _BENCH_UNIT.sub(_at_the_bench, _PER_A_MIKE.sub(r"\1 per ", t)))
    t = re.sub(r"(?<![\w.,])\.(\d)", r"0.\1", t)
    t = _FOLD_WORD.sub(lambda m: f"{_FOLD_VALUE[m.group(1).lower()]}-fold", t)
    for some in _WITH_A_PART:
        t = some.sub(_with_a_part, t)
    t = _A_PART_OF_A_MILLION.sub(_and_a_part, _AND_A_PART.sub(_and_a_part, t))

    def phrase(m: re.Match) -> str:
        value = _phrase_value(m.group(0))
        return m.group(0) if value is None else value

    # digits with a scale word first ("2 hundred"), or "hundred" alone would become "100"
    t = re.sub(r"\b(\d+(?:\.\d+)?)\s+(hundred|thousand)\b",
               lambda m: _plain(float(m.group(1)) * (100 if m.group(2).lower() == "hundred" else 1000)),
               t, flags=re.I)
    t = _NUMBER_PHRASE.sub(phrase, t)
    # "a liter", "half a liter", "a quarter liter", "a liter and a half", "1 and a half liters"
    t = re.sub(rf"(?<!\band )(?<!\band a )\b(?:(?:an?|one|1) )?half (?:of )?(?:an? )?(?={_VOLUME_WORD})", "0.5 ", t, flags=re.I)
    t = re.sub(r"\b(\d+) and a half (?=percent\b|%)", r"\1.5 ", t, flags=re.I)   # "bleach at half a percent" was no strength
    t = re.sub(r"(?<!\band )(?<!\band a )\b(half|an? quarter|3 quarters|an? tenth)(?: of)?(?: (?:an?|one|1))? (?=percent\b|%)",
               lambda m: {"half": "0.5 ", "rter": "0.25 ", "ters": "0.75 ", "enth": "0.1 "}[m[1][-4:].lower()], t, flags=re.I)
    t = re.sub(r"(?<!\band )(?<!\band [a1] )\b(?:(3) quarters|(?:an? |1 )?quarter) (?:of )?(?:an? )?"
               rf"(?={_VOLUME_WORD})", lambda m: "0.75 " if m[1] else "0.25 ", t, flags=re.I)
    t = re.sub(rf"\b(?:an?|one|1) ({_VOLUME_WORD}) and a half\b", r"1.5 \1", t, flags=re.I)
    t = re.sub(rf"\b(\d+) and a half (?={_VOLUME_WORD}|{_AMOUNT_WORD})", r"\1.5 ", t, flags=re.I)
    t = _parts_of_one(t)
    return re.sub(rf"(?<!\bper )\b(?:a|one) (?={_VOLUME_WORD})", "1 ", t, flags=re.I)


words_to_digits = normalize  # older name

# A size isn't a strength: in small letters a "0.22 µm" filter is 0.22 µM and "5 mm" beads are 5 mM, so salt to be made
# up and filtered was "higher than the stock" (2026-12-22). A short unit is a size only beside something that has one: a
# "100 mM filter-sterilized" stock hasn't, nor has 100 nM membrane protein, but a "0.22 µm filter-sterilized" one has.
_SIEVES = r"(?:(?:syringe|sterile|vacuum|bottle[ -]top|pes|pvdf|ptfe|nylon|nitrocellulose|cellulose|acetate) ){0,3}" \
          r"(?:filter|membrane|mesh|sieve|strainer|pore)s?\b(?!-| (?:steril|prot|prep|frac|extr|vesic|lipid|dye|stain))"
_SIZED = r"(?:(?:glass|silica|zirconia|steel|agarose|gold|magnetic|petri|culture|agar) ){0,2}" \
         r"(?:(?:particle|bead|plate|dish|tube|well|disc|disk)|(?:gold|silica)\b(?! chlor| gel| column))"
_A_SIZE = re.compile(
    r"(?<![\w.,])\d+(?:\.\d+)?[ -]?"
    r"(?:(?:microns?|(?:micro|milli|nano|centi)met(?:er|re)s?|cm)\b|"
    rf"[uµμmn]m(?= {_SIEVES})|(?-i:[uµμmn]m)(?= {_SIZED}))|\bthrough (?:an? )?\d+(?:\.\d+)?[ -]?[uµμ]m\b|"
    r"(?<![\w.,])0\.(?:1|2|22|45)[ -]?[uµμ]m(?=[ -](?:sterile[ -])?filter)", re.I)


# "Dilute 20 µL of lysate by 1:30." is no 30-fold dilution (2026-12-22); "by 1:10 in 10 mL" is a 10-fold one.
_BY_THE_CLOCK = re.compile(
    r"\b(?:by|before|until|till|after|at (?:about|around)|(?<!of )around) (?:[01]?\d|2[0-3]):[0-5]\d\b"
    r"(?!:|\.\d| ?(?:in(?! the (?:morning|afternoon|evening)\b)|into|with|to|using|from|for (?=\d))\b)", re.I)


def without_times_and_sizes(text: str) -> str:
    """normalize(text) without its clock times and sizes: in small letters 3 PM is 3 pM, too."""
    return re.sub(r" {2,}", " ", _A_SIZE.sub(" ", _BY_THE_CLOCK.sub(" ", _A_CLOCK.sub(" ", normalize(text)))))


def numbers_in(text: str) -> set[float]:
    """Every number in the text (after normalization), for checking a model's extraction."""
    return {float(n) for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", normalize(_apart(text)))}


_A_PART = re.compile(rf"\b(?:(?P<n>an?|one|two|three|four|five|seven|[1-9])[ -])?(?P<part>{'|'.join(_PARTS)})s?\b"
                     r"(?=$|[.,?!;]| (?:of|the|my|as much|as strong|that|it|this|strength|concentration)\b)", re.I)


_ONE_TO = re.compile(rf"(?<![\w.:,])(?:1|one)(?: part(?: of)?(?: \w+)?)?(?: to |:| : )(?P<n>\d{{1,4}}|{_NUM_WORD})\b(?![:.]\d)", re.I)


def parts_in(text: str) -> set[float]:
    """"A tenth of that", "two thirds of the bottle", "half strength", "one to one with water" (a half, then): what that is divided by, or
    taken times. (Not "the third tube".)"""
    # ("1 to 10" is ten times, and Puck's own calculator has it so: eleven was 1.8 micromolar for 2. In parts, or with something, it is one more)
    found = {1 + n for m in _ONE_TO.finditer(text) if (n := float(m["n"] if m["n"].isdigit() else _phrase_value(m["n"]) or 0))
             and (n <= 4 or re.search(r"\bparts?\b", m[0]) or re.match(r" (?:parts?|with)\b", text[m.end():]))}
    for m in _A_PART.finditer(text):
        n, part = (m["n"] or "").lower(), _PARTS[m["part"].lower()]
        if n or part in (2, 4):   # ("half the volume", "quarter strength"; but "the tenth of May")
            many = 1.0 if n in ("", "a", "an") else float(n if n.isdigit() else _phrase_value(n))
            found |= {many, float(part), many / part} - {1.0}
    return found


# "Three six-well plates", "two ninety-six well plates", "two one-liter bottles": how many, and what each of them is.
_NUMBER_WORDS = rf"(?:{_NUM_WORD})(?:[\s-](?:{_NUM_WORD}))?"
_SO_MANY_OF = re.compile(rf"\b(?P<many>{_NUM_WORD})\s+(?P<each>{_NUMBER_WORDS})(?=[\s-](?:well|liter|litre|milliliter|millilitre|gram|"
                         r"day|hour|minute|slot|place|lane|tube|channel)s?\b)", re.I)


def _apart(text: str) -> str:
    """Two numbers side by side that count and describe, each as a number of its own. Together they are none that normalize
    reads ("three six"), and what was worked out with them counted as made of nothing they had said (2026-12-31)."""
    def both(m: re.Match) -> str:
        many, each = _phrase_value(m["many"]), _phrase_value(m["each"])
        return f"{many} {each}" if many and each and _phrase_value(f"{m['many']} {m['each']}") is None else m[0]
    return _SO_MANY_OF.sub(both, text)


def bare_numbers(text: str) -> set[float]:
    """The numbers in the text that are no amount: the 6 of "6 flasks of 300 milliliters"."""
    read = normalize(as_units(_apart(text))).lower()
    amounts = {start for _, _, start in _located(read)}
    return {float(m[0]) for m in re.finditer(r"(?<![\w.])\d+(?:\.\d+)?", read) if m.start() not in amounts}


def _quantities(text: str) -> list[Qty]:
    """Every number+unit in already-normalized text."""
    found = []
    for m in _QTY.finditer(text.lower()):
        for i, (_, (family, code)) in enumerate(_UNITS):
            if m.group(f"u{i}"):
                found.append(Qty(float(m.group("num")), family, code, m.start(), m.end()))
                break
    return found


# Numbers a calculation may leave alone: "pH 8", "37 °C", "13,000 x g", "4000 rpm".
_NUM = re.compile(r"(?<![\w.,])\d+(?:\.\d+)?")
_ALLOWED_NUMBERS = [
    re.compile(r"\bph\s*(?:(?:of|at|is|to|around|about)\s+|=\s*|~\s*)?(\d+(?:\.\d+)?)"),
    re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*(?:°|º|degrees?\b|deg\b|celsius\b)"),
    re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*(?:x|×|times)\s*g\b"),
    re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*rpm\b"),
]


# How many there are of what one volume was said for: "both 500 mL bottles", "24 reactions of 25 µL", "3 x 50 mL"
_NUMBER_IN_WORDS = re.compile(r"\b(?:half|quarter|double|twice|triple|dozen|couple|(?<!base )pair|several|both|"
                              r"(?:du|tri|quadru)plicates?|as (?:much|many)|same (?:amount|volume|weight|mass)|equal (?:volume|amount|weight)s?|"
                              r"an? (?:kilo(?:gram)?|kg|(?:milli|micro|nano)?gram) and(?= \d))\b|[\u00bc-\u00be\u2150-\u215e]")   # ("and add as much buffer": half as strong)
_THINGS = r"(?:(?!(?:for|of|in|into|at|to|with|and|or|per|from|on|by|well|times?|min(?:ute)?s?|hours?|days?|" \
          r"(?:micro|milli|nano|pico)?(?:lit(?:er|re)|gram|molar)s?|[munp\u00b5\u03bc]?[lgm]|percent|[kb]b|x)\b)" \
          r"[a-z\u00b5\u03bc]+ ){0,2}(?:reactions|rxns|samples|tubes|bottles|flasks|plates|dishes|wells|gels|cultures|" \
          r"strips|vials|jars|aliquots|(?:mini|midi|maxi)?preps|batches|columns|membranes|blots|digests|ligations|pcrs|" \
          r"cuvettes|slides|strains|replicates|repeats|transformations|conditions|washes)\b"
_COUNT = re.compile(rf"(?<![\w.,:-])\d+ (?:(?-i:x|×|times) (?=\d)|(?={_THINGS})|"
                    rf"(?=\d{{1,2}}[ -]?(?:\u00b5|\u03bc|u|m|micro|milli)l(?:iters?|itres?)?[ -]{_THINGS}))|"
                    r"\bboth of (?:them|these|those)\b|\bin (?:du|tri|quadru)plicates?\b|"
                    rf"\b(?:both|several|a few|(?:an? )?(?:dozen|couple|pair))(?: of)?(?: (?:the|my|our|these|those))? "
                    rf"(?=\d|{_THINGS})", re.I)
# In words before one in digits: "three 50 µL reactions" (but "three fifty" may be 350, "twenty 5" 25, and "two 50
# millimolar" 250, if it isn't two of something)
_TO_NINETEEN, _TENS = ("|".join(w for w, n in _SMALL.items() if low < n < high) for low, high in ((1, 20), (19, 100)))
_COUNT_SAID = re.compile(rf"(?<!point )(?<!and )(?<!to )\b(?:{_TO_NINETEEN}|"
                         rf"(?:{_TENS})(?:[ -](?:{_TO_NINETEEN})|(?= \d\d))) (?=\d)"
                         rf"(?!\d+(?:\.\d+)?[ -]?(?:{_OF_STRENGTH})(?! (?:\d[\d.]* ?\w+ )?{_THINGS}))", re.I)


def _for_one(text: str) -> str:
    """`text` without how many of them there are."""
    return _COUNT.sub("", without_times_and_sizes(_COUNT_SAID.sub("", text)))


def _stray(t: str, used: list[tuple[int, int]]) -> bool:
    """A number the calculation wouldn't use: then it isn't the calculation they asked for."""
    if _NUMBER_IN_WORDS.search(t):
        return True
    # A digit inside a reagent's name is part of the name, not a number of theirs: "2,4-D" and "GA3" made every
    # calculation they were in look like one with a stray number in it (2026-12-25). ("MgCl2 6H2O": its waters too.)
    spans = list(used) + molar_masses.name_spans(t) + (molar_masses.waters(t) if "h2o" in t else [])
    for pattern in _ALLOWED_NUMBERS:
        spans += [m.span(1) for m in pattern.finditer(t)]
    return any(not any(a <= m.start() < b for a, b in spans) for m in _NUM.finditer(t))


# "Agar for 12 plates of 25 mL plus 10 percent" is no 10 percent agar: a share on top is no strength.
_ON_TOP = re.compile(
    r"\bplus (?:an? )?(?:extra |additional |another )?\d+(?:\.\d+)? ?(?:%|percent)(?= ?(?:[.,;?!]|$|for |to |in case))|"
    r"\d ?(?:%|percent) (?:extra|more|less|over(?:age)?|excess|spare|on top|to spare|margin|dead volume)\b")


def _unreadable(t: str) -> bool:
    """Numbers that can't be read safely: '0,5' (a decimal comma?), '1 point 5', '10 percent extra'.

    A comma between digits inside a reagent's own name is part of the name: "How much 2,4-D do I weigh for 500 mL of
    5 micromolar?" was refused as unreadable and went to the model, while "two four D" was weighed (2026-12-25)."""
    if re.search(r"\d\s+point\b|\bpoint\s+(?:oh?\s+)*\d", t) or _ON_TOP.search(t):
        return True
    commas = [m for m in re.finditer(r"\d,\d", t)]
    if not commas:
        return False
    names = molar_masses.name_spans(t)
    return any(not any(a <= m.start() and m.end() <= b for a, b in names) for m in commas)


def _sentence_before(t: str, i: int) -> str:
    """The text of the current sentence up to position i."""
    head = t[max(0, i - 90):i]
    cut = max((m.end() for m in re.finditer(r"[?!;]|\.(?!\d)", head)), default=0)
    return head[cut:]


# ---- dilutions -------------------------------------------------------------------------------
#
# Which number plays which part is read for all of them together:
# - a volume and the strength it is said with are one thing: "200 µL of protein at 2 mg/mL", "50 mL of 1X";
# - the nearest word before that thing says whether they have it ("have", "from", "my", "how much 10X") or want it;
# - a dilution has one of each. Two side by side are a recipe or a choice ("50 mM Tris and 150 mM NaCl", "0.5 or
#   1 mM"), and nothing is diluted there.
# Until 2026-12-22 every part had a list of cues of its own, and "of" and "at" counted for what they want: "I have
# 200 µL at 2 mg/mL and I need it at 10 mg/mL" was told how much water to add, "how many microliters of 100 µM" was
# told it can't be done, and a recipe's two ingredients were taken for a stock and its dilution.

_ART = r"(?:(?:a|an|the|my|our|this|that|some|your)\s+)?"
# How surely a word says that they have what comes after it, or (below 0) want it. "To" and "into" outweigh "need": "I
# need the 10X to make 1X" has one of each.
_SAYS = {**dict.fromkeys("have has had got i've we've there my our stock from dilute diluting take taking use using "
                         "start starting add adding put turn concentrate".split(), 2),
         "add to": 1,       # what something is added to is there already
         **dict.fromkeys("want wants need needs like make makes making prepare preparing get gets getting give gives "
                         "be for total containing contains".split(), -1),
         **dict.fromkeys("to into reach final working target".split(), -2)}
_BESIDE = frozenset("and or plus also but not than instead versus vs".split())   # one more, or one or the other
_BESIDE_IF_NAMED = frozenset([",", "with", "in", "containing", "contains"])   # ...if it is of something else
# Two words that say something else than the second does: "to make", "compared to 1 mM", "used at 50 µg/mL"
_TOGETHER = {**dict.fromkeys([("to", w) for w in ("make", "prepare", "get", "give")], "to"),
             **dict.fromkeys([("up", w) for w in ("to", "with", "at")], "final"), ("compared", "to"): "than",
             **dict.fromkeys([(w, "at") for w in ("use", "used", "go", "goes")], "for"), ("also", "has"): "also",
             ("well", "as"): "and",
             ("", "with"): "have", ("start", "with"): "have", ("starting", "with"): "have", ("should", "have"): "be"}
_NEW_CLAUSE = frozenset("is are was says it i'm".split())
_ADDS = ("add", "adds", "added", "adding")
_WORDS = re.compile(r"[a-z0-9µμ][a-z0-9µμ'%/.-]*|,")


def _words(text: str) -> list[str]:
    return _WORDS.findall(text.replace("'s ", " is "))      # "the stock's 50X", "there's 20 µL"


def _lead(t: str, i: int) -> str | None:
    """The nearest word before `i` in its sentence that says something of what stands there (a key of _SAYS, or a word
    that puts it beside another), past "of", "at", "it is" and the names of things. None when nothing does."""
    words = _words(_sentence_before(t, i))
    mine = None
    for k in range(len(words) - 1, max(-1, len(words) - 9), -1):
        w = _TOGETHER.get((words[k - 1] if k else "", words[k]), words[k])
        if w == words[k] == "to" and next((x for x in reversed(words[:k]) if x in _ADDS or x == "to"), "") in _ADDS:
            return "add to"
        if w in ("and", "but") and _NEW_CLAUSE.intersection(words[k + 1:]):
            return mine         # "...and the Tris is 1 M" isn't one more of a list
        if w == "have" and words[k - 1:k] == ["to"]:
            return mine         # "I'd like to have 1X" isn't having it
        if w in ("my", "our"):
            mine = w            # "my primer is 100 µM": theirs, unless a verb says more ("I need my primer at 10 µM")
            if "is" in words[k + 1:]:
                return mine     # "...do I need my primer is 100 µM": that verb is of another clause
        elif w == "it" and words[k + 1:k + 2] == ["is"] or \
                w == "the" and "is" in words[k + 1:] and not {"that", "which"} & set(words[k + 1:]):
            return mine         # "...do I need it's 100 µM", "...do I use the reaction is 50 µL"
        elif w in _SAYS or w in _BESIDE or w in _BESIDE_IF_NAMED:
            return w if mine is None or w in _SAYS and w not in ("for", "be", "total") else mine
        if w[0].isdigit() or w in ("say", "says", "said"):
            return mine         # another quantity: what is said before it is said of that one; "the paper says 1 mM"
    return mine


_ASKED = re.compile(r"\b(?:how much(?: of)?|how many [a-zµμ]+ of|"
                    r"(?:what|which)(?:'?s| is)?(?: the)? (?:volume|amount) of)\s+"
                    rf"{_ART}(?:(?!(?:to|for|in|from|and|with|i|we|it|final)\b)[a-z-]+\s+){{0,3}}$")
_COMES_OUT = re.compile(r"^\s*(?:[a-z-]+\s+){0,3}?(?:(?:can|could|will|would|do|does|did) (?:i|we|you|it|that|this) "
                        r"(?:make|get|give|prepare)\b|(?:can|will|would|does)\s+\d)")
_STOCK_AFTER = re.compile(r"^\s*(?:[a-z-]+\s+){0,2}stock\b")  # words only: never past a number
# "1X final", but not in "10X final 1X", "95%, the final volume is 1 liter", where the word belongs to the next number
_FINAL_AFTER = re.compile(
    r"^\s*(?:[a-z-]+\s+)?(?:final|working)\b(?! (?:volume|total)\b)"
    r"(?!(?: (?:concentration|conc|is|of|at|should|has|needs|to|be))* \d[\d.,]*(?![\d.,])(?! ?(?:\w|micro|milli)?l))")


# Another clause, comma or not: "500 mL if the stock is 50 mg/mL", "in 25 µL how much 10 µM primer". And so with a "my"
# or "the" that no "of" or "at" ties to the volume: "500 mL my stock is 50 mg/mL", but "20 µL of my 100 µM primer".
_BEGINS_ANEW = frozenset("if when once since because while unless given assuming how what where so then do does did "
                         "can should i we they there".split())
_WHOSE = frozenset("the my our your a an this it its".split())
_ITS_OWN = re.compile(r"(?:^|, |\b(?:and|but|if|when|so|that) )(?:the|my|our|this|your) $")


def _said_with(t: str, vol: Qty, q: Qty | None) -> bool:
    """'50 µL of 1X TAE', '100 mL of lysozyme is at 50 mg/mL': the volume of that strength."""
    if q is None or vol.end > q.start or re.search(r"[^a-z' -]", t[vol.end:q.start]):
        return False
    words = _words(t[vol.end:q.start])
    if any(w in _BEGINS_ANEW or w in _WHOSE and before not in ("of", "at", "as", "is")
           for before, w in zip(["", *words], words)):
        return False
    if "is" in words and words[0] != "of" and not {"that", "which"} & set(words) and \
            not _ITS_OWN.search(_sentence_before(t, vol.start)):
        return False            # "in 2 liters stock is 50X"; but "my 500 mL stock is 1 M"
    medium = _CULTURE_AFTER.match(t[vol.end:q.start]) or _MEDIUM_AFTER.match(t[vol.end:q.start])
    if "is" in words and medium and not re.match(r" (?:is|that|which)\b", t[vol.end + medium.end():]):
        return False            # "500 mL of LB IPTG is 1 M"; but "500 mL of LB is 2X"
    return len(words) <= 6 and not any(w in _BESIDE or w in _BESIDE_IF_NAMED or
                                       w in _SAYS and w not in ("my", "our", "stock", "total", "final") for w in words)


def _had(t: str, q: Qty, vol: Qty | None) -> tuple[int, str | None]:
    """How surely they have this strength (above 0) or want it (below 0), and the word that says so."""
    before, after = _sentence_before(t, q.start), t[q.end:q.end + 40]
    if _ASKED.search(before):   # "how much 10X", "how many microliters of 100 µM"; but "how much 1X can I make"
        return (-2, "make") if _COMES_OUT.match(after) else (3, "how much")
    # ("50 µL final concentration 1X" says itself which one that is)
    together = vol is not None and _said_with(t, vol, q) and " final conc" not in t[vol.end:q.start]
    word = _lead(t, vol.start if together else q.start)
    says = _SAYS.get(word, 0)
    if together and word == "into":
        says = -0.5             # "water goes into 20 µL of 100 µM primer for 10 µM", "10X goes into 1 liter of 1X"
    if _FINAL_AFTER.search(after):
        says -= 2
    elif _STOCK_AFTER.search(after) and (says >= 0 or word == "need"):
        says += 2               # (they make "a 10 micromolar stock", but have, use or need "the 10X stock")
    return says, word


_NO_NAME = frozenset("of for in to from into and or with at is as it that this stock solution final working total do "
                     "does can i my the a an better best right mix reaction buffer each both please how what so "
                     "then".split())


def _name(t: str, q: Qty) -> str:
    """What this is a strength of: "50 mM Tris", "Tris at 50 mM"; empty when it isn't said."""
    after = re.match(r"[a-z0-9 -]*", t[q.end:q.end + 40])[0].split()[:2]
    if after and after[0][0].isalpha() and after[0] not in _NO_NAME:
        return " ".join(w for w in after if w not in _NO_NAME)
    words = _words(_sentence_before(t, q.start))
    at = words[-3:-1] if words[-1:] == ["at"] else []
    if not at or at[-1] in _NO_NAME or not at[-1][0].isalpha() or at[0][0].isdigit():   # ("50 mL at": no name)
        return ""
    return " ".join(at)


# What is asked for: the DTT of "how much DTT do I add", "how many milligrams of DTT", "I want to add DTT to 1 mM".
_ASKS_FOR = re.compile(
    r"\b(?:how much|how many [a-zµμ]+|(?:what|which)(?: is)?(?: the)? (?:volume|amount|mass|weight)|add(?:ing)?)"
    rf"(?: of)? {_ART}((?:(?!(?:do|does|did|should|would|can|could|will|must|to|for|in|into|from|and|or|with|goes?|"
    r"going|is|are|was|i|we|you|it|that|this|them|per|if|when|gives?|makes?|needs?|needed|on|at|by|as|than|so|up|of)\b)"
    r"[a-z][\w-]*(?: |\b)){1,4})")
_NOT_A_THING = frozenset("more extra additional further total final volume liquid solution".split())
# What things are diluted with: "how much water do I add to 10 mL of 50 mM Tris", or DMSO to a drug (but 10 percent DMSO
# is a strength of its own)
_DILUENT = re.compile(r"\b(?:water|\w*h2o|diluent|solvent|buffer|medium|media|lb|te|eb|pbs|tbs|saline|broth|liquid)\b")
_SOLVENT = re.compile(r"\b(?:dmso|dmf|ethanol|etoh|methanol|meoh|isopropanol|acetonitrile)\b")


def _asked_for(t: str) -> str:
    """What "how much ... do I add" is about: "dtt", "sterile water"; empty when it isn't named."""
    m = _ASKS_FOR.search(t)
    return " ".join(w for w in m[1].split() if w not in _NOT_A_THING) if m else ""


def _a_diluent(name: str, *strengths: Qty) -> bool:
    return bool(_DILUENT.search(name) or _SOLVENT.search(name) and all(q.family != "conc_pct" for q in strengths))


def _of_another(t: str, stock: Qty, final: Qty, vol: Qty | None) -> bool:
    """'How much DTT do I add to 10 mL of 50 mM Tris for 1 mM?': the 50 mM isn't the DTT's, and no Tris is diluted."""
    asked = _asked_for(t)
    if not asked or _a_diluent(asked, stock):
        return False
    known = molar_masses.lookup(asked)
    for q in (stock, final):
        if not (its := _name(t, q)):
            continue
        if known is not None and known.name and (other := molar_masses.lookup(its)) is not None and other.name:
            if known.name != other.name:
                return True
        elif q is stock and vol is not None and _said_with(t, vol, q) and not set(asked.split()) & set(its.split()):
            return True     # (two names that aren't in the table can be one thing, a primer and an oligo; but not when
                            # the one is added to a volume of the other)
    return False


def _two_of_a_kind(t: str, a: Qty, b: Qty, vol: Qty | None) -> bool:
    """Two parts of a recipe, or two to choose from, `a` said first: "50 mM Tris and 150 mM NaCl", "0.5 or 1 mM"."""
    says, word = _had(t, b, vol)
    if word in _BESIDE and not says:
        return True
    names = _name(t, a), _name(t, b)
    if not all(names):
        return False
    known = [molar_masses.lookup(n) for n in names]
    if None not in known:
        return known[0].name != known[1].name
    return word in _BESIDE_IF_NAMED and not set(names[0].split()) & set(names[1].split())


def _stock_and_final(t: str, a: Qty, b: Qty, vol: Qty | None) -> tuple[Qty, Qty] | None:
    """Which strength they have and which they want, `a` said first; None when that isn't certain."""
    if _two_of_a_kind(t, a, b, vol):
        return None
    has_a, has_b = _had(t, a, vol)[0], _had(t, b, vol)[0]
    if has_a == has_b:
        # No wording either way: diluting means the stronger one is the stock, when that is what they said, or when
        # all they said is the numbers ("10 mM, 1 mM, 100 µL"). Anything else could as well be about making it stronger.
        if has_a or not (_DILUTE.search(t) or len(_words(_QTY.sub(" ", t.replace(",", " ")))) <= 2):
            return None
        has_a += a.value * _FAMILY_SCALE[a.code] > b.value * _FAMILY_SCALE[b.code]
    stock, final = (a, b) if has_a > has_b else (b, a)
    return None if _of_another(t, stock, final, vol) else (stock, final)


# What the one volume in a dilution question is: the total to make ("final"), the stock they
# have ("stock"), or what the stock goes into ("diluent": "add 10X buffer to 45 µL of water").
_VOL_FINAL_AFTER = re.compile(r"^\s*(?:in )?(?:total|final|(?P<reaction>reactions?|pcrs?|digests?|ligations?))\b")
# ...and what each of them is to be: "I have 24 reactions of 25 microliters"
_REACTIONS_OF = re.compile(r"\b(?:reactions?|rxns?|pcrs?|digests?|ligations?)(?: (?:that )?(?:are|is|will be))?"
                           r"(?: (?:of|at|with|in))?(?: an?)?(?: (?:total|final))?(?: volume of)? $")
_VOL_STOCK_AFTER = re.compile(
    r"^\s*(?:of\s+(?:it|that|this|them|(?:the |my |our )?stock)\b|(?:left|remaining|leftover)\b)")
_VOL_DILUENT_AFTER = re.compile(
    r"^\s*of\s+(?:(?:the|my|your|our|some|sterile|nuclease-free|distilled|deionized|deionised|fresh)\s+)*"
    r"(?:water|h2o|dh2o|ddh2o|diluent|solvent)\b")
_MEDIUM_AFTER = re.compile(
    r"^\s*(?:bottles? |flasks? |tubes? )?of\s+(?:(?:the|my|our|some|fresh|sterile|molten|liquid)\s+)*"
    r"(?:lb|ms|media|medium|agar|agarose|broth|cultures?|water|so[bc]|tb|yeb|yep)\b")
_CULTURE_AFTER = re.compile(r"^\s*(?:of\s+)?(?:[a-z]+\s+)?(?:cultures?|cells|bacteria)\b")
_CULTURE_IS = re.compile(r"\b(?:culture|media|medium) (?:is|has) (?:about )?$")
_SAMPLES = r"(?:samples?|[cg]?dna|rna|lysates?|protein|products?|amplicons?|minipreps?|eluates?)\b"
_STOCKS = r"(?:primers?|oligos?|antibod(?:y|ies)|plasmids?|librar(?:y|ies)|extracts?|serum)\b"
_SAMPLE_AFTER = re.compile(     # (and "for 30 µL my DNA is at 200 ng/µL" is no 30 µL of DNA)
    rf"^\s*(?:of\s+(?:(?:the|my|our|each)\s+)?)?(?:(?!(?:the|my|our)\b)[a-z]+\s+)?{_SAMPLES}")
# Dye goes on something that is done, whatever that is called: "6X loading dye for 10 µL of digest"; but "10X buffer
# for 50 µL of reaction" is a part of it.
_DYE = re.compile(r"\b(?:dye|laemmli|(?:loading|sample|stop) (?:buffer|mix|solution))\b")
# "of cDNA", but not "of a 1 to 10 dilution", or of what comes out of one
_OF_SOMETHING = re.compile(r"^\s*of (?!an? \d|(?:the |my |a )?(?:dilut|final|working))[a-z]")
_A_DILUTION_OF = re.compile(r"\bdilution of (?:(?:the|my|our|your|this) )?$")
_A_STOCK = re.compile(rf"^\s*of (?:(?:the|my|our|your|this) )?(?:[a-z]+ )?{_STOCKS}")
# Who asks how much of the stock to take doesn't use all of it: "how much do I take, the stock is 1 M in 1 liter"
_TAKES_SOME = re.compile(r"\bhow much (?:of (?:the|my|our) (?:\w+ )?|(?:stock )?(?:do|should|would|must) (?:i|we) "
                         r"(?:take|use|need)\b(?! to add))")
_ELUTED_IN = re.compile(r"\b(?:eluted|dissolved|suspended|resuspended)\s+(?:[a-z]+\s+){0,3}$")
_MAKE_VERB = re.compile(r"\b(?:make|making|prepare|preparing|need|want|dilution)\b")
_POURED_IN = re.compile(r"\b(?:bring|spike|poured|pour)\s+(?:[a-z]+\s+){0,2}$")
_DILUTE_IT = re.compile(r"\bdilut\w* (?:it|this|that|them)\b")
_PART_OF = re.compile(r"\b(?:in|into|for|per|with)\s+(?:(?:an?|the|my|our|each|every|one)\s+)*$")
# "Dilute it", "that I need to dilute 1 to 10", "my 20 µL PCR has to be diluted"; but not "the enzyme is diluted"
_DILUTED = re.compile(
    r"\bdilut(?:e|ing) (?:it|this|that|them)\b|\bdilute \d|"
    r"(?: \S*l(?:iters?|itres?)?|\b(?:it|this|that|them|reactions?|rxns?|pcrs?|digests?|ligations?))"
    r"(?: (?:and|then|needs?|has|have|should|must|is|gets?|to|be))* dilut(?:ed|ing)\b")


def _asks_for_diluent(t: str, vol: Qty, concs: list[Qty]) -> bool:
    """'How much water do I add to 20 µL of cDNA?', or 'What do I add to 20 µL of cDNA?': they ask for what it gets
    diluted with, so the volume they name is of the other thing."""
    asked, after = _asked_for(t), t[vol.end:vol.end + 40]
    if re.search(r"\b(?:water|\w*h2o|diluent|solvent)\b", asked):
        return True
    if not _OF_SOMETHING.match(after) or _VOL_DILUENT_AFTER.match(after):
        return False            # "how much buffer do I add to 45 mL of water": a buffer can be the stock, too
    if not asked:               # (what goes into medium or a buffer without a name is what they dilute in it)
        return bool(_SAMPLE_AFTER.match(after) or _A_STOCK.match(after)) or \
            bool(_DILUTE_IT.search(t)) and not _DILUENT.search(after) and \
            (not _MEDIUM_AFTER.match(after) or bool(_CULTURE_AFTER.match(after)))
    return _a_diluent(asked, *concs) and not any(q.code == "X" for q in concs)


def _is_diluted(t: str, reaction: Qty, stock: Qty | None) -> bool:
    """A reaction gets diluted itself, not something in it."""
    word = _lead(t, reaction.start)
    if stock is not None:       # (that's of what goes into it, but for "I have a 20 µL PCR, it's at 100 nM")
        between = t[reaction.end:stock.start]
        return word is not None and bool(re.fullmatch(r"[^\d.?!;]*\bit(?:'?s| is)(?: at)? ", between))
    return word in ("dilute", "diluting") or bool(_DILUTED.search(t))


# "20 µL of 100 µM", "of my primer at 100 µM", "PCR at 100 nM"; and "my 500 mL stock is 1 M", but not "500 mL if the
# stock is 1 M", or "I have 500 mL stock is 1 M"
_NAMES = r"(?:(?!(?:is|are|and|with|but|plus|if|when|since|so|then|here|the|my|our|your|it|i|we)\b)[a-z-]+ ){0,3}"
_OF_THE_STOCK = re.compile(rf" (?:(?:bottle |flask |tube |vial |aliquot )?of (?:(?:the|my|our|this|that) )?{_NAMES}"
                           rf"(?:(?:at|from) )?|{_NAMES}at )")
_STOCK_IS = re.compile(rf" {_NAMES}stock is (?:at )?")
# "dilute my 20 µL"; "it's at 100 µM"; "100 µM primer in 20 µL"; "the IPTG is 1 M"
_DILUTES = re.compile(r"\bdilut(?:e|ing)(?: (?:my|the|our|this|that|about|around))* $")
_IT_IS = re.compile(r"\b(?:it|that|this|which|they)(?:'?s| is| are)(?: an?| at| about)* $")
_KEPT_IN = re.compile(r" (?:(?!and\b)[a-z-]+ ){0,4}in (?:an? |the |my )?")
_IS_AT = re.compile(r"([a-z][\w-]*)(?: (?:stock|solution))?(?:'?s| is| are)(?: at| about)* $")
_VESSEL = r"(?:flask|bottle|beaker|carboy|fermenter|jar)s?"
_IN_A_VESSEL = re.compile(rf" (?:in (?:the|my|our|an?|this|that|each) (?:[a-z]+ )?)?{_VESSEL}\b")
_A_VESSEL_HAS = re.compile(rf"\b{_VESSEL} (?:has|have|holds?|contains?|with)(?: about)? $")
_IN_A_TUBE = re.compile(rf"\b(?:{_SAMPLES}|{_STOCKS})")     # what has a strength itself


def _its_own(t: str, vol: Qty, stock: Qty) -> bool | None:
    """Whether the strength they have is that of a volume they have: "200 µL of protein, it's at 2 mg/mL"; or the volume
    is what that goes into: "2 liters of cells, IPTG is 1 M". None when nobody can tell: "I have 500 mL and the stock is
    50 mg/mL"."""
    before, after = _sentence_before(t, vol.start), t[vol.end:vol.end + 40]
    ahead, behind = t[vol.end:stock.start], t[stock.end:vol.start]      # (one of them is empty)
    tied = bool(_OF_THE_STOCK.fullmatch(ahead) or _STOCK_IS.fullmatch(ahead) and _ITS_OWN.search(before))
    if asked := _asked_for(t):      # "how much kan do I add": the kan is the stock, not what it is added to
        return _a_diluent(asked, stock) or (None if tied else False)
    if tied or _IT_IS.search(ahead) or _DILUTES.search(before) or _VOL_STOCK_AFTER.match(after) or \
            _KEPT_IN.fullmatch(behind):
        return True
    m = re.match(rf" of {_ART}([a-z][\w-]*(?: [a-z][\w-]*)?)", after)
    holds = set(m[1].split()) - _NO_NAME if m else set()
    m = _IS_AT.search(_sentence_before(t, stock.start))
    name = set((_name(t, stock) or (m[1] if m else "")).split()) - _NO_NAME - _BEGINS_ANEW - _SAYS.keys()
    if not holds and (_IN_A_VESSEL.match(after) or _A_VESSEL_HAS.search(before)):
        return False            # "my flask has 500 mL, the stock is 50 mg/mL"
    if name and not _IN_A_TUBE.search(" ".join(name)):
        if holds <= name:
            return True if holds else None      # "5 mL of Tris, the Tris is 1 M"; "I have 5 mL, the Tris is 1 M"
        # "2 liters of cells, IPTG is 1 M"; and "50 mL of PBS Tween is 10%" may be of PBS, or of "PBS Tween"
        return None if holds & name else False
    return True if _IN_A_TUBE.search(" ".join(holds or name)) else None


def _volume_role(t: str, vol: Qty, concs: list[Qty], stock: Qty | None = None,
                 final: Qty | None = None) -> str | None:
    """'final', 'stock', 'diluent', or None when the wording points two ways or nowhere clear."""
    before, after = _sentence_before(t, vol.start), t[vol.end:vol.end + 40]
    word = _lead(t, vol.start)
    says = _SAYS.get(word, 0)
    of_stock = bool(_VOL_STOCK_AFTER.match(after)) or _said_with(t, vol, stock)
    of_final = _said_with(t, vol, final)
    asked = stock is not None and _had(t, stock, vol)[1] == "how much"   # then this isn't how much of it they have
    asks_diluent = not asked and _asks_for_diluent(t, vol, concs)
    if word == "add to":    # what's in the tube already
        if asks_diluent and not of_final:
            return "final" if _HOLDS.match(after) else "stock"      # ("to a 1 liter bottle", to fill it)
        return None if of_final and not _MEDIUM_AFTER.match(after) else "stock" if of_stock else "diluent"
    if stock is None and _OF_SOMETHING.match(after) and \
            (_A_DILUTION_OF.search(before) or asks_diluent and (says >= 0 or word == "into")):
        return "stock"          # "a 1 to 10 dilution of 50 µL of lysate", "how much water goes into 20 µL of cDNA"
    if of_final and says < 0:
        return "final"          # "I need 50 mL of it at 1X"
    if of_stock:            # ("it" may be what they want, too: "...needs 2 mg/L, 1 liter of it")
        last = max((q for q in concs if q.end <= vol.start), key=lambda q: q.end, default=None)
        return None if word in ("need", "want", "make", "making", "prepare", "for") or \
            says <= 0 and last is not None and last is final and _VOL_STOCK_AFTER.match(after) else "stock"
    if (m := _VOL_FINAL_AFTER.match(after)) or _REACTIONS_OF.search(before):
        if m is None or m["reaction"]:
            if _DYE.search(t):      # on top of a reaction that is done: "6X loading dye for a 25 µL PCR" is 5 µL
                return "diluent"
            if (says > 0 or word is None) and not _PART_OF.search(before) and (
                    _is_diluted(t, vol, stock) or says > 0 and asks_diluent):
                return "stock"      # "how do I dilute my 20 µL PCR 10-fold", and not "dilute it 1 to 10 in a 20 µL PCR"
        return "final"
    if stock is not None and (_CULTURE_AFTER.match(after) or _CULTURE_IS.search(before)):
        return "diluent"        # it is growing there already
    if (word == "into" or word == "in" and asked) and _VOL_DILUENT_AFTER.match(after) or \
            word == "into" and _MEDIUM_AFTER.match(after) and not any(q.code == "X" and q.value < 100 for q in concs):
        return "diluent"        # "goes into 1 liter of LB"; but 5X M9 "into 1 liter of medium" may be how that is made
    if word == "in":
        if _ELUTED_IN.search(before.rsplit("in", 1)[0]):
            return "stock"
        prior = [q for q in concs if q.end <= vol.start]
        q = max(prior, key=lambda q: q.end) if prior else None
        if q is None or q is final or asked or _TAKES_SOME.search(t) or \
                not re.fullmatch(r"\s*(?:(?!and\b)[a-z0-9-]+\s+){0,4}", t[q.end:vol.start]):
            return "final"
        lead = _lead(t, q.start)
        if _MAKE_VERB.search(_sentence_before(t, q.start)) or lead == "from":
            return "final"      # "a 10-fold dilution of my 2X buffer in 100 µL"
        return "stock" if _SAYS.get(lead, 0) > 0 and lead not in ("dilute", "diluting") else None
    if word in _BESIDE or word in ("with", "using", "turn") or _VOL_DILUENT_AFTER.match(after) \
            or _POURED_IN.search(before):
        return None             # "with 20 µL of water": the total, or what goes in?
    if says > 0:
        if stock is None:       # "dilute 1 mL of culture 10-fold"; "I have 50 mL of LB, how do I dilute my culture"
            return "diluent" if _MEDIUM_AFTER.match(after) and not _CULTURE_AFTER.match(after) and \
                word not in ("dilute", "diluting") and not _DILUTE_IT.search(t) else "stock"
        return "diluent" if asked or _MEDIUM_AFTER.match(after) or _its_own(t, vol, stock) is False else "stock"
    if word in ("for", "into") and (_SAMPLE_AFTER.match(after) or _DYE.search(t) and re.match(r"\s*of\b", after)):
        # "how much 2X loading buffer for 20 µL of sample"; but "how much water for 20 µL of lysate diluted 1 to 5"
        return "stock" if stock is None and asks_diluent else "diluent"
    return "final"              # a bare "50 µL" in a dilution is the volume to make


_NOT_SURE = "not sure"      # no part that labcalc knows: it asks which one it is (VOLUME_ASK)
_IN_LITERS = {"L": 1.0, "mL": 1e-3, "uL": 1e-6, "nL": 1e-9}


def _whose(t: str, vol: Qty, concs: list[Qty], stock: Qty | None = None, final: Qty | None = None,
           times: float = 1.0) -> str | None:
    """_volume_role, but _NOT_SURE of a volume that is taken for the stock they have when they don't plainly say so and
    nobody would do what comes of it: "Add 500 liters of diluent to your 500 milliliters of stock" (an audit,
    2026-12-22). So the next wording that is read wrong is asked about. `times`: how much it is diluted, if the
    strengths don't say."""
    role = _volume_role(t, vol, concs, stock, final)
    if stock and final and stock.family == final.family and final.value:
        times = stock.value * _FAMILY_SCALE[stock.code] / (final.value * _FAMILY_SCALE[final.code])
    liters = vol.value * _IN_LITERS[vol.code]
    # Ten liters, or ten times what they name, where that would do as the total, with something in it to pipette
    if role != "stock" or liters * times <= 10 and (times < 10 or liters / times < 0.5e-6):
        return role
    if stock is not None:
        return role if _its_own(t, vol, stock) else _NOT_SURE
    asked = _asked_for(t)       # "dilute 1 mL 10-fold", "how much water for 20 µL of cDNA": what gets diluted
    plain = _a_diluent(asked) if asked else _SAYS.get(_lead(t, vol.start), 0) > 1 or _DILUTED.search(t) or \
        _OF_SOMETHING.match(t[vol.end:])
    return role if plain else _NOT_SURE


def volume_role(text: str, vol: Qty, stock: Qty | None = None, final: Qty | None = None) -> str | None:
    """_whose for quantities found by said(text) (checks a model's volume_is); None when it has to be asked."""
    t = without_times_and_sizes(text).lower()
    role = _whose(t, vol, [q for q in (stock, final) if q is not None], stock, final)
    return None if role == _NOT_SURE else role


def is_wanted(text: str, q: Qty) -> bool:
    """Whether a strength (found by said(text)) is one they want rather than have: "...at 1X", "in 50 mL of 1X"."""
    t = without_times_and_sizes(text).lower()
    vol = next((v for v in _quantities(t) if v.family == "vol"), None)
    return _had(t, q, vol)[0] < (vol is not None and _said_with(t, vol, q))


def not_a_dilution(text: str, stock: Qty, final: Qty, vol: Qty | None = None) -> bool:
    """Whether the wording speaks against a model's stock and final (found by said(text)): they are two parts of a
    recipe, or of two different things, or the other way round."""
    t = without_times_and_sizes(text).lower()
    a, b = sorted((stock, final), key=lambda q: q.start)
    return _two_of_a_kind(t, a, b, vol) or _of_another(t, stock, final, vol) or \
        _had(t, stock, vol)[0] < _had(t, final, vol)[0]


class Factor(NamedTuple):
    value: float
    start: int
    end: int
    said: str  # "1 to 10" when a ratio is read as a 10-fold dilution (the answer says so)


_DILUTE = re.compile(r"\bdilut\w*")
_FACTORS = [
    (re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*-?\s*fold\b"), False),
    (re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*-?\s*x\s+dilution"), False),
    (re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s+times\b(?!\s*(?:g\b|\.?\d))"), False),
    # (a full stop may follow: "Dilute 5 mL of culture 1 to 100." went to the chat model for it, 2026-12-22)
    (re.compile(r"(?<![\w.,])1\s+in\s+(\d+(?:\.\d+)?)(?!\w|\.\w)"), False),
    (re.compile(r"(?<![\w.,])1\s*(?::|to)\s*(\d+(?:\.\d+)?)(?![\w:]|\.\w)"), True),
]


def _factors(t: str, qs: list[Qty]) -> list[Factor]:
    found: list[Factor] = []
    for pattern, ratio in _FACTORS:
        for m in pattern.finditer(t):
            if any(q.start < m.end() and m.start() < q.end for q in qs) or \
                    any(f.start < m.end() and m.start() < f.end for f in found):
                continue
            found.append(Factor(float(m.group(1)), m.start(), m.end(), f"1 to {m.group(1)}" if ratio else ""))
    return found


def _dilution_parts(text: str) -> tuple[str, list[Qty], Qty, Factor | None] | None:
    """(text, quantities, the one volume, the dilution factor if any): only concentrations and one
    volume, every number accounted for."""
    t = normalize(text).lower()
    if _unreadable(t):
        return None
    qs = _quantities(t)
    if any(not (q.family == "vol" or q.family.startswith("conc")) for q in qs):
        return None
    vols = [q for q in qs if q.family == "vol"]
    if len(vols) != 1:
        return None
    factors = _factors(t, qs) if _DILUTE.search(t) else []
    if len(factors) > 1:
        return None
    factor = factors[0] if factors else None
    used = [(q.start, q.end) for q in qs] + ([(factor.start, factor.end)] if factor else [])
    if _stray(t, used):
        return None
    return t, qs, vols[0], factor


def parse_fold_dilution(text: str) -> dict | None:
    """'Make a 10-fold dilution in 100 µL', 'dilute 1 in 10 to 500 µL': the factor says it all."""
    parts = _dilution_parts(text)
    if parts is None:
        return None
    t, qs, vol, factor = parts
    concs = [q for q in qs if q.family.startswith("conc")]
    if factor is None or len(concs) > 1 or factor.value <= 1:
        return None  # with two concentrations it's a C1V1 dilution (checked against the factor)
    role = _whose(t, vol, concs, times=factor.value)
    if role is None:
        return None
    args = {"factor": factor.value, "volume": vol.value, "volume_unit": vol.code}
    if role != "final":
        args["volume_is"] = role
    if factor.said:
        args["ratio_said"] = factor.said
    return args


# A volume that has the dye in it: "30 µL total", "to make 1 mL", "a 15 µL well"
_DYE_IN_IT = re.compile(r"\b(?:total|final|altogether|make|making|prepare|preparing|dilut\w*|load|wells?|up to)\b")
_GOES_IN = re.compile(r"\bper\b|\bgo(?:es|ing)? in(?:to)?\b|"
                      r"\b(?:put|puts|use|need|needed|take|takes)\b[^.?!]{0,20}\bin(?:to)?\b")


def _implied_one_x(t: str, q: Qty, vol: Qty, concs: list[Qty]) -> dict | None:
    """'How much 1000X ampicillin do I add to 500 mL of LB?': a stock in X, used at 1X."""
    if q.code != "X" or q.value <= 1:
        return None
    if _had(t, q, vol)[0] < 2:  # "I need 50 mL of 10X TAE": the 10X is the product
        return None
    if not re.search(r"\badd\w*\b|\bfor\b", t):
        # (asked how much goes in, it is 1X in a reaction; what a bottle has in it can't be known: "how much 10X TBE is in
        # my 50 mL bottle?")
        m = _VOL_FINAL_AFTER.match(t[vol.end:vol.end + 40])
        if _had(t, q, vol)[1] != "how much" or not (
                _GOES_IN.search(t) or m and m["reaction"] or _REACTIONS_OF.search(_sentence_before(t, vol.start))):
            return None
    role = _whose(t, vol, concs, stock=q, times=q.value)
    if role is None:
        return None
    if role == "final" and _DYE.search(t) and not _DYE_IN_IT.search(t):
        role = "diluent"        # it goes on top, however that is asked: "in 10 µL", "per sample of 30 µL", "for 10 µL"
    args = {"stock": q.value, "stock_unit": "X", "final": 1.0, "final_unit": "X",
            "volume": vol.value, "volume_unit": vol.code, "assumed": "taking the final as 1X"}
    if role != "final":
        args["volume_is"] = role
    return args


def parse_dilution(text: str) -> dict | None:
    parts = _dilution_parts(text)
    if parts is None:
        return None
    t, qs, vol, factor = parts
    # A strength that belongs to what something is dissolved in is not a stock of theirs: "How much 2,4-D for 500 mL
    # of 5 micromolar in 1 M potassium hydroxide?" was answered "Use 2.5 microliters of stock, plus 500 milliliters of
    # diluent", and there is no stock -- they weigh 0.55 mg into a drop of the base (found in review, 2026-12-25).
    if (solvents := molar_masses.solvent_spans(t)):
        qs = [q for q in qs if not any(a <= q.start < b for a, b in solvents)]
    # Not parts per million: labcalc works in molar, mass per volume, fold and percent, and a ppm
    # dilution reached it only to be told the units weren't caught, every time it was said (2026-12-17).
    concs = [q for q in qs if q.family.startswith("conc") and q.family != "conc_ppm"]
    if any(q.family == "conc_ppm" for q in qs):
        return None
    if len(concs) == 1 and factor is None:
        return _implied_one_x(t, concs[0], vol, concs)
    if len(concs) != 2 or concs[0].family != concs[1].family:
        return None
    a, b = concs
    va, vb = a.value * _FAMILY_SCALE[a.code], b.value * _FAMILY_SCALE[b.code]
    if va == vb:
        return None
    if factor is not None:  # "dilute 1 M 1 to 10 to 100 mM": both must say the same
        lo, hi = sorted((va, vb))
        if lo <= 0 or abs(hi / lo - factor.value) > 1e-6 * factor.value:
            return None
    roles = _stock_and_final(t, a, b, vol)
    if roles is None:
        return None
    stock, final = roles  # a weaker "stock" is kept: the calculator then says it can't be done
    role = _whose(t, vol, concs, stock, final)
    if role is None:
        return None
    args = {"stock": stock.value, "stock_unit": stock.code, "final": final.value,
            "final_unit": final.code, "volume": vol.value, "volume_unit": vol.code}
    if role != "final":
        args["volume_is"] = role
    return args


# ---- mass for a solution ---------------------------------------------------------------------

_MW = re.compile(
    r"(?:molecular weight|mol(?:ecular)? wt|formula weight|\bm\.?w\b\.?|\bf\.?w\b\.?)\D{0,15}?"
    r"(\d+(?:\.\d+)?)\s*(kda|kilodaltons?|da\b|daltons?|g/mol|grams? per mole?)?"
    r"|(\d+(?:\.\d+)?)\s*(kda|kilodaltons?|g/mol|grams? per mole?)", re.I)


# With no molecular weight said, a reagent from the table counts, if they're asking to make some.
_MAKE_CUE = re.compile(r"\b(?:weigh\w*|how (?:much|many)|grams|make|prepare|need)\b")


_HAVE_IT = re.compile(r"\bhow (?:much|many \w+)(?: of)?(?: (?:my|the|a|an|our|this))* \d[\d.]*\s*-?\s*(?:milli|micro|nano|pico)?(?:molar|[mun\u00b5\u03bc]?m)\b|"
                      r"\bhow many (?:(?:milli|micro|nano)?lit(?:er|re)s?|m?ls?|[u\u00b5\u03bc]l|(?:milli|micro|nano)?moles?)\b|\bwhat volume\b|"
                      r"\b(?:have|got) (?:a |an |some )?\d[\d.]*\s*-?\s*(?:milli|micro|nano)?(?:molar|[mun\u00b5\u03bc]?m)\b")
def _of_their_stock(t: str) -> bool:
    """'How much of my NaCl stock...': a liquid they already have, not something to weigh."""
    return bool(re.search(r"\bstocks?\b", t)) and \
        not re.search(r"\b(?:make|making|prepare|preparing|weigh\w*)\b[^.?!]{0,40}\bstocks?\b", t)


# A reagent, a strength and a volume, and still another question: "how much HCl do I need to bring 1 liter of 1 M Tris
# to pH 8", "how long do I need to autoclave 500 mL of 1 M NaCl". Both had the salt weighed (2026-12-22).
_OTHER_QUESTION = re.compile(
    r"\bhow (?!(?:much|many|do|does|did|is|are|would|should|can|could|might|to|about|i|we|you)\b)[a-z]+\b|"
    r"\bhow many (?!(?:milli|micro)?grams?\b|m?g\b)[a-z]+\b|"
    r"\b(?:when|why|where) (?:do|does|did|is|are|should|can|could|will|would)\b|"
    r"\bhow much(?: [a-z][\w'-]*){0,8} to (?:bring|adjust|titrate|get|take|set|lower|raise) "
    rf"(?:the ph of|(?:[a-z]+ ){{0,3}}\d{molar_masses._DECIMAL_OK}{{0,80}}? to ph)\b")
_DO_I_NEED = re.compile(r"\b(?:do|did|will|would|should) (?:i|we) (?:(?:really|even|still|also|just) )?(?:need|have)\b")
# What "how much" is said of, up to the verb or the preposition; and the words that can stand for any reagent there
_HOW_MUCH_OF = re.compile(
    r"\b(?:how (?:much|many (?:(?:milli|micro)?grams?|m?g))|what (?:mass|weight|amount))(?: of)?"
    r"((?: (?!(?:do|does|did|should|shall|would|will|can|could|must|may|is|are|was|to|for|in|into|at|per|with|by|from|"
    r"i|we|you|it|goes|go|gets|makes?|weighs?|needed|required|when|if|so|that)\b)[a-z][\w'()+-]*){0,6})")
_ANY_REAGENT = frozenset("the a an my our of this each both them those these more salt salts sugar powder solid solids "
                         "stuff dry reagent chemical compound substance material crystals mass weight total exactly "
                         "roughly approximately about actually then now um uh".split())


def _asks_else(t: str) -> bool:
    """Whether they ask for something else than the weight of the reagent they name."""
    if _OTHER_QUESTION.search(t) or any(not re.search(r"\b(?:how|what|which)\b", _sentence_before(t, m.start()))
                                        for m in _DO_I_NEED.finditer(t)):   # "do I need a filter for ..."
        return True
    named, of = molar_masses.lookup(t), [m[1] for m in _HOW_MUCH_OF.finditer(t)]
    if named is None or not of:
        return False
    if any(molar_masses.names_another(what) for what in of):    # "how much Fe-EDTA and boric acid"
        return True
    known = _ANY_REAGENT.union(named.name.lower().split())     # "how much sodium for ... sodium chloride"
    return all(molar_masses.lookup(what) is None and       # ("HCl" on its own is the acid, not a form of something)
               set(molar_masses._FORM_PHRASE.sub(" ", what.replace("hcl", "acid")).split()) - known for what in of)


def _molecular_weight(t: str, reagent: molar_masses.Reagent | None = None,
                      mw: float | None = None) -> tuple[float, tuple[int, int] | None, str] | None:
    """(g/mol, span of the spoken value or None, reagent phrase) from what was said or the table
    (or given: the answer to Puck's question about the form or the molecular weight)."""
    if mw is not None:      # said a turn ago, or misheard: so it is said back
        return mw, None, f"{molar_masses._num(mw)} grams per mole"
    if reagent is not None:
        return (reagent.mw, None, molar_masses.spoken(reagent)) if reagent.mw else None
    found = list(_MW.finditer(t))
    if len(found) > 1:
        return None
    if found:
        m = found[0]
        value, unit, at = (m.group(1), m.group(2), m.start(1)) if m.group(1) else \
            (m.group(3), m.group(4), m.start(3))
        if any(q.start == at for q in _quantities(t)):
            return None  # "fw ... 100 µM": a concentration, not a weight
        return float(value) * (1000 if unit and unit.lower().startswith(("kda", "kilo")) else 1), m.span(), ""
    r = molar_masses.lookup(t)
    if r is None or r.mw is None:
        return None  # unknown, several, or which form isn't said: asked about, never assumed
    return r.mw, None, molar_masses.spoken(r)


# "What should 1 mL of 95 percent ethanol weigh?" asks for the weight of the liquid, not of what goes into it: that was
# 950 milligrams, where it is 0.804 grams (density.py), and 500 mL of 1 M NaCl "weighed" 29.2 grams (2026-12-22).
_VOLUME_UNIT = rf"(?:{_ML}|{_UL}|{_LITER}|mls|mils?)\b"
_SOME_VOLUME = rf"(?:(?!(?:for|in|i|we|you|one|they)\b)[a-z]+ ){{0,3}}\d+(?:\.\d+)? ?-?{_VOLUME_UNIT}"
_LIQUID_WEIGHS = re.compile(
    rf"\b(?:does|do|did|should|would|will|must) {_SOME_VOLUME}[^.?!]{{0,80}}\bweigh\b|"
    rf"\b(?:(?:weight|mass) of|how heavy (?:is|are|was|would|should)|expect) {_SOME_VOLUME}|"
    rf"\d ?-?{_VOLUME_UNIT}[^.?!]{{0,80}}\b(?:weighs|(?:should|would|will|must|supposed to) weigh)\b")


def weighs_a_liquid(t: str) -> bool:
    """Whether (normalized) text asks what a volume of something weighs."""
    return bool(_LIQUID_WEIGHS.search(t))


def parse_mass(text: str, *, reagent: molar_masses.Reagent | None = None, mw: float | None = None) -> dict | None:
    t = normalize(text).lower()
    if _unreadable(t) or _of_their_stock(t) or _HAVE_IT.search(t) or weighs_a_liquid(t):
        return None
    found = _molecular_weight(t, reagent, mw)
    if found is None:
        return None
    mw_value, span, said_as = found
    if span is None and reagent is None and mw is None and not _MAKE_CUE.search(t):
        return None
    if span is None and mw is None and _asks_else(t):
        return None
    span = span or (-1, -1)
    qs = [q for q in _quantities(t) if not (span[0] <= q.start < span[1])]
    # What they are dissolving it in may carry a strength of its own ("in 1 M potassium hydroxide"), and that is
    # neither the strength they want nor a stray number: it is the vehicle's (molar_masses.solvent_spans).
    theirs = [q for q in qs if not any(a <= q.start < b for a, b in molar_masses.solvent_spans(t))]
    concs = [q for q in theirs if q.family == "conc"]
    vols = [q for q in theirs if q.family == "vol"]
    if len(concs) != 1 or len(vols) != 1 or len(theirs) != 2:
        return None
    if _stray(t, [(q.start, q.end) for q in qs] + [span]):
        return None
    args = {"molecular_weight": mw_value, "concentration": concs[0].value,
            "concentration_unit": concs[0].code, "volume": vols[0].value, "volume_unit": vols[0].code}
    if said_as:
        args["reagent"] = said_as
    return args


# ---- molarity of a solution ------------------------------------------------------------------

_MOLARITY_CUE = re.compile(
    r"\bmolarity\b|\bmolar concentration\b|\bhow (?:many )?(?:molar|millimolar|micromolar|nanomolar)\b|"
    r"\bwhat(?:'?s| is) (?:the |its |that )?concentration\b|\bconcentration in (?:molar|millimolar|micromolar)\b|"
    r"\bin (?:molar|millimolar|micromolar|nanomolar)\b|\bhow concentrated\b|\bhow many moles per\b")
# "I diluted it one to fifty and the A260 is 0.2, what's the concentration": no mass and no volume is missing there (2027-01-01)
_BY_LIGHT = re.compile(r"\b(?:a ?2[368]0|absorb\w*|extinction|optical density|od ?\d*)\b", re.I)
_MASS_UNITS = {"g": "g", "gram": "g", "grams": "g", "mg": "mg", "milligram": "mg", "milligrams": "mg",
               "ug": "ug", "µg": "ug", "μg": "ug", "microgram": "ug", "micrograms": "ug",
               "ng": "ng", "nanogram": "ng", "nanograms": "ng"}
_MASS_Q = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*(grams?|g|milligrams?|mg|micrograms?|[uµμ]g|nanograms?|ng)\b"
                     r"(?!\s*(?:/|per)\s*(?:mol|l\b|liter|litre|ml\b|milli|[uµμ]l\b|micro))")
_PER_VOLUME = re.compile(r"(?:/|\bper\b|\bin (?:a |one |each )?|\bof\b)\s*"
                         r"(liters?|litres?|l|milliliters?|millilitres?|ml|microliters?|[uµμ]l)\b")
_VOLUME_CODES = {"l": "L", "liter": "L", "liters": "L", "litre": "L", "litres": "L",
                 "ml": "mL", "milliliter": "mL", "milliliters": "mL", "millilitre": "mL", "millilitres": "mL",
                 "ul": "uL", "µl": "uL", "μl": "uL", "microliter": "uL", "microliters": "uL"}


def form_question(text: str) -> str | None:
    """What to ask before a calculation that needs a reagent's molar mass Puck can't be sure of:
    'Which magnesium chloride is it: hexahydrate or anhydrous?', which of several reagents, or
    the molecular weight of a form that isn't in the table (for a molarity, of anything that isn't).
    Only when the rest could be read."""
    t = normalize(text).lower()
    if not ((_MOLARITY_CUE.search(t) or _MAKE_CUE.search(t)) and re.search(r"(?<![a-z])\d", t)) or _MW.search(t):
        return None
    r = molar_masses.lookup(t)
    if r is not None and r.mw is not None:
        return None
    stand_in = molar_masses.Reagent("it", 100.0)
    tools = ("molarity", "mass_for_solution") if r is not None else ("molarity",)
    if detect(text, reagent=stand_in, tools=tools, several=True) is None:
        return None
    return molar_masses.form_question(r) if r is not None else WEIGHT_ASK


def wants_molarity(text: str) -> bool:
    """A molarity question, whether or not it could be read (then Puck asks, never the model).
    Not when a molar concentration is in it: that's a different question."""
    t = without_times_and_sizes(text).lower()
    if not (_MOLARITY_CUE.search(t) and re.search(r"(?<![a-z])\d", t)) or _BY_LIGHT.search(t):
        return False
    from . import figures   # (which reads with this)
    if {"mass", "vol"} <= {measure(code)[0] for _, code in lab_quantities(t)} and (figures.words_left(figures.in_figures(t)) or _ONE_TO.search(t) or re.search(r"\d-fold\b|\bpur(?:e|ity)\b", t)) and \
            (not _IN_MOLES.search(t) or (r := molar_masses.lookup(t)) is not None and r.mw is not None):
        return False   # ("30 milligrams of BSA in 3 milliliters, and as much glycerol": the mass and the volume are there, and it asked for them, 2027-01-01)
    return not any(q.family == "conc" for q in _quantities(t))


# "What's the concentration of my stock if I dissolve 5 grams of NaCl in 100 mL?": there the stock is what they are
# making, unless something was in it before.
_CONCENTRATION_OF_A_STOCK = re.compile(
    r"\b(?:(?:molarity|concentration) of|how concentrated (?:is|was|will|would)) (?:[a-z]+ ){0,4}?stocks?\b")
_IN_IT_BEFORE = re.compile(r"\bof (?:it|that|this|them)\b|\b(?:another|more|extra|additional|already|left)\b")
_IN_MOLES = re.compile(r"mol(?:ar|arity|es?)\b")


def parse_molarity(text: str, *, reagent: molar_masses.Reagent | None = None,
                   mw: float | None = None) -> dict | None:
    t = normalize(text).lower()
    rest = _CONCENTRATION_OF_A_STOCK.sub(" ", t)
    if _unreadable(t) or not _MOLARITY_CUE.search(t) or _DILUTE.search(t) or _of_their_stock(rest) or \
            rest != t and _IN_IT_BEFORE.search(rest):
        return None  # "...diluted 1:1000": the molarity of something else
    found = _molecular_weight(t, reagent, mw)
    # "The concentration of 10 mg of BSA in 5 mL" is 2 mg/mL: no need to ask what BSA weighs by the mole (2026-12-22)
    by_weight = found is None and reagent is None and not _IN_MOLES.search(t) and not _MW.search(t) and \
        molar_masses.lookup(t) is None
    if found is None and not by_weight:
        return None
    mw_value, span, said_as = found or (None, None, "")
    span = span or (-1, -1)
    qs = [q for q in _quantities(t) if not (span[0] <= q.start < span[1])]
    concs = [q for q in qs if q.family.startswith("conc")]
    vols = [q for q in qs if q.family == "vol"]
    if any(q.family not in ("vol", "mass") and not q.family.startswith("conc") for q in qs):
        return None
    used = [span]
    if concs:  # a weight per volume ("10 mg/mL"); a molar value means another question
        if len(concs) != 1 or concs[0].family != "conc_mass" or vols or len(qs) != 1 or by_weight:
            return None
        mass_unit, volume_unit = concs[0].code.split("/")
        mass, volume = concs[0].value, 1.0
        used.append((concs[0].start, concs[0].end))
    else:
        masses = [m for m in _MASS_Q.finditer(t) if not (span[0] <= m.start() < span[1])]
        if len(masses) != 1:
            return None
        m = masses[0]
        mass, mass_unit = float(m.group(1)), _MASS_UNITS[m.group(2)]
        used.append(m.span())
        if len(vols) == 1:
            volume, volume_unit = vols[0].value, vols[0].code
            used.append((vols[0].start, vols[0].end))
        elif not vols and (per := _PER_VOLUME.search(t, m.end())):
            volume, volume_unit = 1.0, _VOLUME_CODES[per.group(1)]
        else:
            return None
    if _stray(t, used):
        return None
    args = {"mass": mass, "mass_unit": mass_unit, "volume": volume, "volume_unit": volume_unit}
    if not by_weight:
        args["molecular_weight"] = mw_value
    if said_as:
        args["reagent"] = said_as
    return args


# ---- weighing for a weight-per-volume or percent solution -----------------------------------

_WEIGH_CUE = re.compile(r"\b(?:weigh\w*|how many (?:grams|milligrams|micrograms)|how much \w+ (?:do i )?weigh|"
                        # solids only: "how much ethanol for 50 mL of 70 percent" is poured, not weighed
                        r"how much (?:agarose|agar|sucrose|glucose|mannitol|sorbitol|gelatin|bsa|phytagel|gelrite|peg|"
                        r"milk powder|skim milk|sds|salt|yeast extract|tryptone) (?:do i (?:need|use|add) )?(?:for|to make|in|at))\b")


def parse_weigh(text: str) -> dict | None:
    t = normalize(text).lower()
    if _unreadable(t) or not _WEIGH_CUE.search(t) or _MW.search(t) or _of_their_stock(t) or weighs_a_liquid(t):
        return None
    qs = _quantities(t)
    concs = [q for q in qs if q.family.startswith("conc")]
    vols = [q for q in qs if q.family == "vol"]
    if len(concs) != 1 or len(vols) != 1 or len(qs) != 2 or concs[0].family not in ("conc_mass", "conc_pct"):
        return None
    if _stray(t, [(q.start, q.end) for q in qs]):
        return None
    return {"concentration": concs[0].value, "concentration_unit": concs[0].code,
            "volume": vols[0].value, "volume_unit": vols[0].code}


# ---- ligation --------------------------------------------------------------------------------

_VECTOR = r"vector|backbone|plasmid"
_INSERT = r"insert|fragment|pcr product|amplicon"
_ROLE_AFTER = re.compile(
    rf"^\s*(?:(?:linear(?:ized)?|digested|cut|pcr)\s+)?(?P<role>{_VECTOR}|{_INSERT})\b")
_ROLE_BEFORE = re.compile(
    rf"\b(?P<role>{_VECTOR}|{_INSERT})\s+(?:(?:size\s+)?(?:is|of|at|that's|which is)\s+)?"
    r"(?:(?:about|around|roughly)\s+)?$")
_LEN = r"\d+(?:\.\d+)?\s*-?\s*(?:kilobases?|kb|kbp|base pairs?|bp|bases)"
_AS_MANY_MOLES = re.compile(r"\b(?:equal|same|identical)(?: (?:number|amounts?|numbers) of)? (?:moles|molar|molecules|copies|copy numbers?)\b|\bequimolar\b|\bas many (?:moles|molecules|copies)\b")
_RATIO = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*(?:to|:)\s*(\d+(?:\.\d+)?)(?!\w|\.\w)")


def _role(word: str) -> str:
    return "vector" if re.fullmatch(_VECTOR, word) else "insert"


def parse_ligation(text: str) -> dict | None:
    t = normalize(text).lower()
    if _unreadable(t):
        return None
    if re.search(rf"\b(?:{_VECTOR})\s*(?:to|:|/|-to-|versus|vs\.?)\s*(?:{_INSERT})\b", t):
        return None  # "vector to insert 3 to 1" is 1:3 insert:vector: which way round? ask
    if re.search(rf"\bhow (?:much|many (?:nanograms|ng)(?: of)?) (?:the |my |of )?(?:{_VECTOR})\b", t):
        return None  # they're asking for the vector amount: a different question
    qs = _quantities(t)
    masses = [q for q in qs if q.family == "mass"]
    lengths = [q for q in qs if q.family == "len"]
    if len(masses) != 1 or len(lengths) != 2 or len(qs) != 3:
        return None
    sizes = {}
    for q in lengths:
        after = _ROLE_AFTER.search(t[q.end:q.end + 30])
        before = _ROLE_BEFORE.search(t[max(0, q.start - 40):q.start])
        roles = {_role(m.group("role")) for m in (after, before) if m}
        if len(roles) != 1:
            return None  # no role word bound to this length, or two different ones
        role = roles.pop()
        if role in sizes:
            return None
        sizes[role] = q.value * (1000 if q.code == "kb" else 1)
    mass = masses[0]
    after = t[mass.end:mass.end + 50]
    if re.match(rf"\s*of\s+{_ART}(?:{_INSERT})\b", after):
        return None  # the mass given is the insert's: a different question
    bound = re.match(rf"\s*of\s+{_ART}{_LEN}\s+(?:(?:linear(?:ized)?|digested|cut|pcr)\s+)?"
                     rf"(?P<role>{_VECTOR}|{_INSERT})\b", after)
    if bound and _role(bound.group("role")) == "insert":
        return None  # "30 ng of a 1 kb insert"
    if re.search(rf"\b(?:{_INSERT})\b(?! ?(?:to|:|/|over) ?(?:the |my )?(?:{_VECTOR})\b)[^.?!\d]{{0,15}}$", t[max(0, mass.start - 30):mass.start]):
        return None  # "insert, 30 ng"
    ratios = [m for m in _RATIO.finditer(t) if not any(q.start < m.end() and m.start() < q.end for q in qs)]
    if len(ratios) > 1 or (ratios and float(ratios[0].group(2)) != 1):
        return None  # "1 to 5", "1:3": which way round is ambiguous
    as_many = _AS_MANY_MOLES.search(t) is not None   # (they got three times as much: "equal moles of a 1 kb insert and a 4 kb vector", 2027-01-01)
    if as_many and ratios and float(ratios[0].group(1)) != 1:
        return None
    if _stray(t, [(q.start, q.end) for q in qs] + [m.span() for m in ratios]):
        return None
    return {"vector_ng": mass.value, "vector_bp": sizes["vector"], "insert_bp": sizes["insert"],
            "ratio": float(ratios[0].group(1)) if ratios else 1.0 if as_many else 3.0}


# ---- primer Tm -------------------------------------------------------------------------------

TM_CUE = re.compile(r"\b(tm|t\.m\.|melting temp\w*|anneal\w*)\b", re.I)
_LETTERS = re.compile(r"[A-Za-z]+")
TM_ASK = "What's the primer's sequence, from five prime to three prime? I work the Tm out from that."
ONE_PRIMER_ASK = "Is that one primer of {n} bases?"     # it came in pieces
ONE_AT_A_TIME = "One primer at a time, please. What's the sequence of the first?"


def primer_sequence(text: str) -> str | None:
    """A DNA sequence said or typed in the question ('ATGCGT...' or 'A T G C ...'), if exactly
    one, and only when nothing next to it looks like more of it ('ATG CGTACG...' may be one
    primer the speech recognizer split, or two things): then None, and Puck asks."""
    runs: list[list[re.Match]] = []
    current: list[re.Match] = []
    for m in _LETTERS.finditer(text):
        word = m.group(0)
        seqlike = set(word.upper()) <= set("ACGT") and (word.isupper() or len(word) >= 8)
        if seqlike and current and re.fullmatch(r"[\s,.\-]*", text[current[-1].end():m.start()]):
            current.append(m)
            continue
        if current:
            runs.append(current)
        current = [m] if seqlike else []
    if current:
        runs.append(current)
    seqs = set()
    for run in runs:
        words = [m.group(0) for m in run]
        if len(words) == 1:
            if len(words[0]) >= 8:
                seqs.add(words[0].upper())
        elif all(len(w) == 1 for w in words):
            if len(words) >= 8:
                seqs.add("".join(words).upper())
        else:
            return None
    return seqs.pop() if len(seqs) == 1 else None


def parse_tm(text: str) -> dict | None:
    if not TM_CUE.search(text):
        return None
    seq = primer_sequence(text)
    if not seq or not 8 <= len(seq) <= 80:
        return None
    t = normalize(text).lower()
    # "it's 20 bases" is fine when it is; salt or primer concentrations aren't used: decline
    same_length = [m.span(1) for m in _LENGTH.finditer(t) if int(m.group(1)) == len(seq)]
    if _BACKWARDS.search(text) or _stray(t, same_length + [m.span() for m in _AN_END.finditer(t)]):
        return None
    return {"sequence": seq}


_LENGTH = re.compile(r"(?<!\d)(\d{1,4})\s*-?\s*(?:mer|bases?|nt|nucleotides?|base pairs?|bp)\b")
_AN_END = re.compile(r"(?<![\w.,])[35][ -]?(?:prime\b|['\u2019\u2032])")     # "5'-GTAAAACG-3'"
_BACKWARDS = re.compile(r"(?i:\b(?:3|three)[ -]?(?:prime\b|['\u2019\u2032]))[ ,:.-]{0,3}(?:[ACGT]\b|[ACGTacgt]{3})")
_IN_BASES = re.compile(r"\b(?:[ACGT]+(?:[ ,.-]{1,2}[ACGT]+)*|[acgt]{2,}(?:[ ,.-]{1,2}[acgt]{2,}){2,}|[acgt]{8,})\b")


def _in_bases(text: str) -> dict[str, bool]:
    """What could be a sequence, and whether it came whole or letter by letter: "GTA AAA CG" -> {"GTAAAACG": False}."""
    runs = [_LETTERS.findall(m[0]) for m in _IN_BASES.finditer(text)]
    return {"".join(run).upper(): len(run) == 1 or max(map(len, run)) == 1 for run in runs if sum(map(len, run)) >= 6}


def about_a_tm(text: str) -> tuple[str, dict] | str | None:
    """What a question for the Tm of a sequence gets when `detect` doesn't read it: what to ask, or the calculator, with
    an answer that says which conditions it is for (they may have named others). None: there is no sequence in it."""
    if not TM_CUE.search(text) or len(text) > LONGEST_QUESTION or not (seqs := _in_bases(text)):
        return None
    if len(seqs) > 1:
        return ONE_AT_A_TIME
    (seq, whole), = seqs.items()
    if not whole or any(int(m[1]) != len(seq) for m in _LENGTH.finditer(normalize(text).lower())):
        return ONE_PRIMER_ASK.format(n=len(seq))
    return TM_ASK if _BACKWARDS.search(text) else ("primer_tm", {"sequence": seq, "say_for": True})


def _the_sequence(question: str, ask: str, answer: str) -> tuple[str, dict] | str | None:
    """The answer to one of those questions: a sequence, or a yes or no to "is that one primer of 17 bases?"."""
    if ask not in (TM_ASK, ONE_AT_A_TIME) and (m := _YES_OR_NO.match(answer)):
        if m["yes"]:
            return "primer_tm", {"sequence": next(iter(_in_bases(question)), "")}
        return ONE_AT_A_TIME if re.search(r"\btwo\b|\b2\b", answer, re.I) else TM_ASK
    return detect(f"Tm of {answer}", tools=("primer_tm",)) or about_a_tm(f"Tm of {answer}")


# All that stands around a sequence that is an answer by itself: "It's ATGC...", "And the reverse one is GCTA...", and
# what it is for ("at 100 millimolar salt": the answer then says which conditions it was worked out for)
_AROUND_A_SEQUENCE = frozenset(
    "a an the it its is s this that thats here one sequence primer oligo probe forward reverse fwd rev first second third "
    "other next last and also then now so ok okay yes sure um uh well please my of for from to five three prime mer base "
    "bases long same tm at in with salt sodium magnesium millimolar micromolar mm um mg na nacl buffer pcr".split())


def just_a_sequence(text: str) -> tuple[str, dict] | str | None:
    """The Tm of a sequence, or what to ask about it, where they say one and nothing else: they had asked for the Tm, and
    the model wanted the sequence in words of its own ("What's the sequence?"). Then it gave a Tm out of its memory."""
    rest = _IN_BASES.sub(" ", re.sub(r"\b(?:what|how) about\b", " ", text, flags=re.I))
    if not _in_bases(text) or set(re.findall(r"[a-z]+", rest.lower())) - _AROUND_A_SEQUENCE:
        return None
    return _the_sequence("", TM_ASK, text)


_ASKS_SOMETHING = re.compile(
    r"\?|^\W*(?:(?:so|and|but|okay|ok|well|no|oh|hey|then|now)\b\W*)*(?:what|how|when|where|who|why|which|is|are|am|can|"
    r"could|do|does|did|will|would|should|tell|give|show|find|look|explain|calculate|never|forget|cancel|stop)\b", re.I)


def only_answers(text: str) -> bool:
    """Whether they say something that was asked for ("It's the M13 forward primer."), and ask nothing themselves."""
    return len(text.split()) <= 12 and not _ASKS_SOMETHING.search(text)


_YES_OR_NO = re.compile(r"\W{0,5}(?:(?P<yes>yes|yeah|yep|yup|right|correct|it is|one|sure)|no|nope|two)\b", re.I)
# A primer's Tm or a molecular weight is asked for: what the calculator or the table couldn't give, the model may take
# from a page or from their own words, not from its memory (it said 205.2 for kinetin, which is 215.21; 2026-12-22).
_ASKS_FOR_A_TM = re.compile(
    r"\b(?:what(?:'?s| is| are|s)?|calculate|work out|tell me|give me|find|estimate|need|know)\b.{0,30}"
    r"(?<!with a )(?<!has a )\b(?:tm|t\.m\.|melting temp\w*)\b")
_OF_A_PRIMER = re.compile(r"\b(?:primers?|oligos?|probes?|m13|t7|t3|sp6|\d+[ -]?(?:mers?|bases?|nucleotides?|nt|bp))\b")
_IN_GENERAL = re.compile(r"\b(?:good|ideal|typical|usual\w*|best|recommended|optimal|normal\w*|should|aim|range|"
                         r"difference|max\w*|min\w*|highest|lowest|mean|stand for)\b")
_ASKS_FOR_AN_MW = re.compile(
    r"\b(?:what(?:'?s| is| are|s)?|tell me|give me|find|need|know)\b.{0,20}\b(?:molecular weight|molar mass|"
    r"molecular mass|formula weight|mw|fw)s?\b(?!.{0,3}(?:cut|marker|ladder|standard))")


def asks_for_a_constant(text: str) -> str | None:
    """"tm" for the Tm of a primer, "mw" for a molecular weight, None for anything else ("what's a good Tm?")."""
    t = text.lower()
    if _ASKS_FOR_A_TM.search(t) and _OF_A_PRIMER.search(t) and not _IN_GENERAL.search(t):
        return "tm"
    return "mw" if _ASKS_FOR_AN_MW.search(t) else None


def out_of_memory(kind: str, sentence: str, in_view: str) -> bool:
    """Whether a sentence gives a Tm or a molecular weight that is in nothing the model was shown."""
    least, most = (30, 100) if kind == "tm" else (LIGHTEST, float("inf"))
    return any(least <= n < most for n in numbers_in(sentence) - numbers_in(in_view))


_IN_ALL = re.compile(r"\b(?:total|altogether|in all|overall)\b")
PARSERS = {"primer_tm": parse_tm, "ligation_insert": parse_ligation, "molarity": parse_molarity,
           "mass_for_solution": parse_mass, "weigh_for": parse_weigh, "fold_dilution": parse_fold_dilution,
           "dilution": parse_dilution}
_TAKES_REAGENT = ("molarity", "mass_for_solution")


def quick_args(tool: str, text: str) -> dict | None:
    parser = PARSERS.get(tool)
    return parser(text) if parser else None


LONGEST_QUESTION = 1500   # characters


def detect(text: str, *, reagent: molar_masses.Reagent | None = None, mw: float | None = None,
           tools: tuple[str, ...] | None = None, several: bool = False) -> tuple[str, dict] | None:
    """The calculator and its inputs, if exactly what's needed is in the question. `reagent` or
    `mw` stand in for the molar mass (the answer to Puck's question); `tools` limits which.
    With `several`, "both 500 mL bottles" gets the inputs for one, and "say_for": the answer has to say what for."""
    said = sane(text)
    text = without_times_and_sizes(said)
    if len(text) > LONGEST_QUESTION:
        return None
    if several:   # ("15 plates at 25 mils": what goes into all of them, as it is made in one go)
        from . import everyday   # (which reads with this)
        if (whole := everyday.for_all(said)) and (found := detect(whole[0], reagent=reagent, mw=mw, tools=tools)) and found[0] not in ("molarity", "primer_tm", "ligation_insert"):
            found[1].update(say_for=True, all_of=whole[1])
            return found
    for tool, parser in PARSERS.items():
        if tools is not None and tool not in tools:
            continue
        args = parser(text, reagent=reagent, mw=mw) if tool in _TAKES_REAGENT else parser(text)
        if args is not None:
            return tool, args
    if several and (one := _for_one(said)) != text and not _IN_ALL.search(text) and \
            (found := detect(one, reagent=reagent, mw=mw, tools=tools)) and found[0] not in ("molarity", "primer_tm"):
        found[1]["say_for"] = True      # (5 grams in two bottles: in each, or shared between them?)
        return found
    return None


# "If I take 20 microliters of a 50 millimolar stock into 10 mils, is that one millimolar?": they did that, and ask what it comes to.
_IS_THAT = re.compile(r"\b(?:is|was|isn'?t|would|wouldn'?t|will|won'?t|does|doesn'?t|did|makes?|gives?) (?:that|this|it|i|me)\b"
                      r"(?: (?:then|now|be|give|make|made|come|to|get|got|me|us|at|about|around|roughly|really|still|only|exactly|just|have|"
                      r"equal|work|out|as|end|up|with|being|like|a|an|the same as))* (?=\d)", re.I)
_IS_SO_MUCH = re.compile(r"^(?:(?:so|and|ok|okay|hey|puck|wait|hm+|um+|uh+|then)[, ]+)*(?:is|are|does|do|did|will|would) "
                         r"(?:(?:a|an|my|the|putting|adding|taking|using|diluting) )*\d", re.I)


def asks_if_so(text: str) -> bool:
    """Whether they ask if what they mix has the strength they name: a yes or a no, and nothing to make up. (The calculator's inputs were filled
    in for it, and the answer was "What final concentration do you need?", 2027-01-01.)"""
    t = normalize(text)
    for m in _IS_THAT.finditer(t):   # ("...and i make it up to 50 mils, is that 1 millimolar")
        amounts = _quantities(t[m.end():].lower())
        if amounts and amounts[0].start == 0 and amounts[0].family.startswith("conc"):
            return True
    if _IS_THAT.search(t) is not None:
        return False
    amounts = _quantities(t.lower())
    return _IS_SO_MUCH.match(t) is not None and bool(amounts) and amounts[-1].family.startswith("conc") and (
        len(amounts) > 2 or len(amounts) == 2 and _ONE_TO.search(t) is not None)


def has_ingredients(tool: str, text: str) -> bool:
    """Enough numbers with units for the model to fill in `tool` (else don't spend a round trip:
    'spin at 13,000 x g' or 'insert 2 tips' are not calculations)."""
    t = without_times_and_sizes(text).lower()
    qs = _quantities(t)
    fam = [q.family for q in qs]
    concs = sum(f.startswith("conc") for f in fam)
    if tool == "dilution":
        return concs >= 2 or (concs >= 1 and "vol" in fam and re.search(r"dilut|stock", t) is not None)
    if tool == "mass_for_solution":
        return fam.count("conc") >= 1 and "vol" in fam and not weighs_a_liquid(t)
    if tool == "ligation_insert":
        return "len" in fam
    return False  # primer Tm: the sequence is parsed here or not at all (never copied by a model)


# ---- follow-ups: the answer to a question Puck asked ------------------------------------------

# What Puck asks for when one of a calculator's inputs wasn't said.
ASK = {
    "stock": "What's your stock concentration?",
    "final": "What final concentration do you need?",
    "volume": "What volume do you want to make?",
    "molecular_weight": "What's the molecular weight? It's on the bottle.",
    "concentration": "What concentration do you need?",
    "mass": "How much did you weigh out?",
    "vector_ng": "How many nanograms of vector are you using?",
    "vector_bp": "How long is the vector?",
    "insert_bp": "How long is the insert?",
    "ratio": "What insert to vector ratio do you want?",
}
VOLUME_ASK = "Is that volume the total you want to make, or the stock you have?"
UNITS_ASK = "Which units was the {} in?"


def ask_kind(ask: str) -> str | None:
    """Which of Puck's calculation questions `ask` is: 'molarity', 'mw', 'form', 'reagent', 'sequence', 'units',
    'volume_is', or the input it is for ('stock', 'volume'...)."""
    if ask in (MOLARITY_ASK, WEIGHT_ASK):
        return "molarity"
    if ask == VOLUME_ASK:
        return "volume_is"
    if ask.startswith("Which units was the "):
        return "units"
    if ask in (TM_ASK, ONE_AT_A_TIME) or ask.startswith("Is that one primer of "):
        return "sequence"
    if ask.startswith("Which reagent is it: "):
        return "reagent"
    if ask.endswith("It's on the bottle."):
        if "molecular weight" in ask.lower():
            return "mw"
        if re.match(r"Which .+ is it: .+\? It's on the bottle\.$", ask):
            return "form"
    return next((key for key, words in ASK.items() if words == ask), None)


# A molecular weight is a number that is all there is, or said to be one: "225.25", "the Sigma bottle says 225.25",
# "66.5 kDa". They go and look at the bottle, and "One second." was weighed with 1 gram per mole; so was the 37 of "does
# E. coli grow at 37?" (2026-12-22).
_GIVES_A_WEIGHT = re.compile(
    r"(?:^|[,:=]|'s|\b(?:is|be|of|got|says?|said|reads|weight|mass|mw|m\.w\.|fw|think|about|around|roughly|yes|yeah|"
    r"okay|ok|um|uh))\s*(?P<n>\d+(?:\.\d+)?)(?!\.?\d)\s*(?:(?P<k>kda\b|kilodaltons?\b)|(?:g/mol|grams?(?: per mole?)?|"
    r"g|daltons?|da)\b)?\s*(?:$|[.,;!?]|(?:i think|i guess|on the|for|or so|exactly)\b)")
LIGHTEST = 17       # g/mol, ammonia: less than that is "one second" or "give me 5"
# "One second.", "Let me look at the bottle.": the answer is still to come
_WAIT = re.compile(
    r"(?:(?:ok|okay|sure|um|uh|just|wait|hold on|hang on|give me)\W+)*(?:(?:one|a|1)\W(?:second|sec|moment|minute)|"
    r"wait|hold on|hang on|(?:let me|i'll) (?:go )?(?:check|look|see|find|get|grab)\b.{0,40})[.!, ]*", re.I)


# "Double check that.", "Are you sure?", "Is that right?": asking for the last answer to be gone over again, and
# nothing else. Where that answer came from a calculator or a table, there is nothing to go over: Puck says it again
# and where it is from. The model, asked, said "I made a mistake. Let me redo that properly" and then worked out a
# different question's answer (a replay of 2026-12-17, run 2026-12-25).
_CHECK_IT = re.compile(
    r"^\W*(?:(?:can|could|would|will) you |please |and |so |but |ok(?:ay)? |hey )*"
    r"(?:(?:double|triple)[- ]?check(?: that| this| it| again| your (?:answer|math|maths|work|number))?"
    r"|check (?:that|this|it|your (?:answer|math|maths|work|number))(?: again)?"
    r"|are you (?:really |quite |absolutely )?(?:sure|certain|positive)"
    r"(?: about (?:that|this|it))?(?: that(?:'?s| is| was)? (?:right|correct|true|accurate))?"
    r"|is that (?:really )?(?:right|correct|true|accurate)"
    r"|was that (?:right|correct)"
    r"|you'?re (?:sure|certain)"
    r"|(?:run|work) (?:that|it) (?:out )?again"
    r"|(?:do|work) (?:that|it|the math|the maths) again)"
    r"(?: (?:that|this|it|your )?(?:answer|number|math|maths|sum|figure|result|calculation))?"
    r"(?: (?:is|was) (?:right|correct|accurate|true))?"
    r"[\s,.!?]*(?:for me|please|puck|though|again|right)?[\s,.!?]*$", re.I)


def asks_to_check(text: str) -> bool:
    """Whether they ask for the last answer to be gone over again, and nothing more."""
    return bool(_CHECK_IT.match(sane(text)))


def another_question(answer: str) -> bool:
    """Whether what they say after a question of Puck's asks something itself: "How long do I autoclave 2 liters?" was
    taken for the volume they want to make (an audit, 2026-12-22). "2 liters?" and "What about 2 liters?" answer it."""
    return bool(_ANOTHER_QUESTION.search(answer[:LONGEST_QUESTION].replace("\u2019", "'")))


def still_looking(answer: str) -> bool:
    return bool(_WAIT.fullmatch(answer.strip()[:80]))


def _answer_mw(answer: str) -> float | None:
    a = normalize(answer).lower().strip()
    if _unreadable(a) or _quantities(a) or sum(float(n) >= LIGHTEST for n in _NUM.findall(a)) > 1:
        return None
    found = [float(m["n"]) * (1000 if m["k"] else 1) for m in _GIVES_A_WEIGHT.finditer(a)]
    found = [mw for mw in found if mw >= LIGHTEST]
    return found[0] if len(found) == 1 else None


# What the answer to one of ASK is measured in, how it reads as a part of the question, and the words that make it
# something else: "I need it at 10 micromolar" is no stock.
_STRENGTH = ("conc", "conc_mass", "conc_fold", "conc_pct")
_PIECES = {
    "stock": (_STRENGTH, "The stock is {}.", r"want|needs?|final|working|target"),
    "final": (_STRENGTH, "I need it at {}.", r"stock|from|(?:have|got)(?! to\b)"),
    "concentration": (_STRENGTH, "It should be {}.", r"stock"),
    "volume": (("vol",), "I want to make {}.", r"stock|left|(?:have|got)(?! to\b)"),
    "mass": (("mass",), "I weighed out {}.", r"needs?|want"),
    "vector_ng": (("mass",), "I have {} of vector.", r"insert"),
    "vector_bp": (("len",), "The vector is {}.", r"insert"),
    "insert_bp": (("len",), "The insert is {}.", r"vector"),
}
_WHICH_VOLUME = {
    "final": re.compile(r"\b(?:total|final|to make|making|end up with|what (?:i|we) (?:want|need))\b"),
    "stock": re.compile(r"\bstock\b|\bwhat (?:i|we)(?:'?ve| have)(?: got)?\b(?! to\b)"),
    "diluent": re.compile(r"\b(?:water|diluent|cultures?|medium|media|neither|goes? in(?:to)?|"
                          r"add(?:ed|ing)? (?:it )?to)\b")}
_DENIES = r"\b(?:not|never|forget|cancel|instead|\w+n't)\b"
_ASKS_OR_DENIES = re.compile(
    r"\?|^\W{0,3}(?:(?:and|so|but|ok|okay|um|uh|well)\W{1,3}){0,3}(?:how|what|which|where|when|why|who|can|could|"
    rf"should|would|do (?:i|we|you|they)|does|did|is|are|was|were)\b|{_DENIES}")
_ANOTHER_QUESTION = re.compile(
    r"^\W{0,3}(?:(?:and|so|but|ok|okay|um|uh|well)\W{1,3}){0,3}(?:how(?! about\b)|what(?! (?:about|if)\b)|which|where|when|why|who|"
    r"can|could|should|would|do|does|did|is|are|was|were)\b|\b(?:not|never|forget|cancel|\w+n't)\b", re.I)
# "What does dihydrate mean?", after "Which calcium chloride is it: dihydrate or anhydrous?", was weighed as the dihydrate.
# (By its last sentence: "What does it say? Dihydrate." is the answer. So is "Can I use the anhydrous?": it's what they have.)
_ASKS_OF_THEM = re.compile(
    r"^\W{0,3}(?:(?:and|so|but|ok|okay|um|uh|hmm?|well|wait|sorry)\W{1,3}){0,3}(?:how(?! about\b)|why|where|who|when|"
    r"what (?:do|does|did|is|are|would)|what's (?!on |in )|which (?:one )?(?:do|does|should|would|is|are)|"
    r"(?:does|would) (?:it|that) matter|is (?:one|there)|are they)\b", re.I)
_THAT_ONE = re.compile(r"(?<=\w) one\b(?! (?:and|hundred|thousand|point|to|x|\w*(?:molar|lit(?:er|re)|percent)))", re.I)
_LEAD_IN = re.compile(
    r"^\W{0,3}(?:(?:it|that|they|it's|that's|was|is|were|in|of|about|at|um|uh|oh|ok|okay|sorry)\W{1,3}){0,5}")


def put_in(text: str, args: dict, ask: str, answer: str) -> tuple[str, dict] | None:
    """A question and the inputs for it, with the answer to Puck's question about one of them put in both: "100
    micromolar" is "The stock is 100 uM." None when it says something else than what was asked, or more."""
    kind, s, where = ask_kind(ask), said(_THAT_ONE.sub(" ", answer)), None
    if kind == "volume_is":
        words = re.sub(r"\bnot (?:(?:the|my) )?(?:total|stock|water)\b", " ", s.text)     # "the total, not the stock"
        roles = [role for role, says in _WHICH_VOLUME.items() if says.search(words)]
        return (text, {**args, kind: roles[0]}) \
            if len(roles) == 1 and not s.numbers and not re.search(rf"\?|{_DENIES}", words) else None
    if _ASKS_OR_DENIES.search(s.text):
        return None
    if kind == "mw":
        mw = _answer_mw(answer)
        return mw and (f"The molecular weight is {_plain(mw)}. {text}", {**args, "molecular_weight": mw})
    if kind == "ratio":
        ratios = s.ratios or list(s.unitless)       # "five" is 5 to 1, the way round it was asked
        return (f"At {_plain(ratios[0])} to 1, insert to vector. {text}", {**args, kind: ratios[0]}) \
            if len(ratios) == 1 and s.numbers <= {ratios[0], 1.0} else None
    if kind == "units":         # "Which units was the 150 in?" "Millimolar.": there, where the 150 was said
        n, text = float(ask.split()[4]), normalize(text)
        s = s if s.numbers else said(_LEAD_IN.sub(f"{_plain(n)} ", s.text))
        where = next((m for m in _unitless(text.lower()) if float(m[0]) == n), None)
    things = [q[:3] for q in s.quantities] or [(value, "mass", unit) for value, unit in s.masses]
    if kind == "units":
        kind = next((k for k, (families, *_) in _PIECES.items() if things and things[0][1] in families
                     and (not args or args.get(k) == n)), None)
    if kind not in _PIECES or len(s.numbers) != 1 or \
            not things and not re.fullmatch(r"[\d.]+(?:\W+(?:please|i think|i guess))?\W*", _LEAD_IN.sub("", s.text)):
        return None             # ("one second")
    families, reads, something_else = _PIECES[kind]
    value, family, unit = things[0] if things else (*s.numbers, families[0], "ng" if kind == "vector_ng" else "")
    if family not in families or re.search(rf"\b(?:{something_else})\b", s.text) or \
            s.quantities and _HOLDS.match(re.sub(r"s\b", "", s.text[s.quantities[0].end:])):    # "50 mL tubes"
        return None
    piece = f"{_plain(value)} {unit}".strip()
    text = f"{text[:where.start()]}{piece}{text[where.end():]}" if where else f"{reads.format(piece)} {text}"
    if kind.startswith(("vector", "insert")):
        return text, {**args, kind: value * 1000 if unit == "kb" else value}
    return text, {**args, kind: value, f"{kind}_unit": unit}


def _without_what_is_said_again(question: str, answer: str) -> str:
    """The question without its mass if the answer has one, and without its volume likewise. Asked for "the mass, the
    volume, and what it is", people say all three again: read together, that was two of each, and nobody's sum."""
    t, a = normalize(question).lower(), normalize(answer).lower()
    spans = [m.span() for m in _MASS_Q.finditer(t)] if _MASS_Q.search(a) else []
    if any(q.family == "vol" for q in _quantities(a)):
        spans += [(q.start, q.end) for q in _quantities(t) if q.family == "vol"]
    for start, end in sorted(spans, reverse=True):
        t = f"{t[:start]} {t[end:]}"
    return t


def followup(question: str, steps: list[tuple[str, str]]) -> tuple[str, dict] | str | None:
    """The calculation `question` asked for, now that `steps` [(Puck's question, their answer)...]
    supplied what was missing: (tool, args), the next thing to ask (str), or None when an answer
    is more than the missing piece (then it's a new question). Only the same calculation: a form
    word or a molecular weight, the reagent asked about, one of ASK, or (after MOLARITY_ASK) the
    quantities."""
    if steps and ask_kind(steps[-1][0]) == "sequence":
        return _the_sequence(question, *steps[-1])
    q = normalize(question).lower()
    if not steps or not (_quantities(q) or _MASS_Q.search(q)):
        return None
    merged, tools = question, ("molarity", "mass_for_solution")
    reagent: molar_masses.Reagent | None = None
    mw: float | None = None
    whose: dict = {}        # the part of the volume, when they were asked for it
    for ask, answer in steps:
        kind = ask_kind(ask)
        if kind is None:
            return None
        if kind == "molarity":
            if another_question(answer):
                return None
            tools = ("molarity",)
            if ask == WEIGHT_ASK and (mw := _answer_mw(answer)) is not None:
                continue
            merged = f"{_without_what_is_said_again(merged, answer)} {answer}"
            continue
        if kind == "mw":
            mw = _answer_mw(answer)
            if mw is None:
                return None
            continue
        if kind not in ("reagent", "form"):
            if (put := put_in(merged, {}, ask, answer)) is None:
                return None
            merged, tools = put[0], None
            whose |= {k: v for k, v in put[1].items() if k == "volume_is"}
            continue
        if _quantities(normalize(answer).lower()) or re.search(r"(?<![a-z])\d", answer.lower()):
            return None  # "hexahydrate, but make it 2 molar": a new question ("the X one" is fine)
        if _ASKS_OF_THEM.search(re.split(r"(?<=[.?!])\s+", answer.strip())[-1].replace("\u2019", "'")):
            return None
        if kind == "reagent":
            reagent = molar_masses.choose(merged, answer)
        else:
            base = reagent or molar_masses.lookup(merged)
            if base is None or base.choices or not ask.startswith(f"Which {base.name} is it"):
                return None
            reagent = molar_masses.with_form(base.name, answer)
        if reagent is None:
            return None
    if mw is None and reagent is not None and reagent.mw is None:
        return molar_masses.form_question(reagent)  # e.g. which form of the reagent they picked
    found = detect(merged, reagent=None if mw is not None else reagent, mw=mw, tools=tools, several=True)
    if found is not None and found[0] in ("dilution", "fold_dilution"):
        found[1].update(whose)
    if found is not None or tools != ("molarity",):
        return found
    ask = form_question(merged)
    return ask if ask != steps[-1][0] else None     # (the same again: it was no answer, but something else)


# ---- the last one again, for another amount ---------------------------------------------------

# "And for a liter?", "What about 250 milliliters?", "Same at 100 millimolar", "What's 10 percent more of that?": the last
# calculation with this in the place of its own amount. The chat model did that sum, and what it said was held back as
# numbers that nobody gave, or was looked for online (tried with the real model, 2026-12-22).
_AND_SO = r"^(?:(?:so|ok|okay|now|then|well|um|uh|oh|no|nope|sorry|actually|wait|but|cool|right|great|thanks|hey puck|puck)[ ,.]+){0,4}"
_ONCE_MORE = re.compile(
    _AND_SO + r"(?P<lead>(?:(?:and )?(?:(?:what|how) about|what if (?:i|we) (?:make|made|want|wanted|need|needed|do|did|had|have|use|used)|"
    r"(?:the |do the )?same(?: thing| again| amount)?|what (?:is|would) (?:it|that)(?: be)?|what's (?:it|that)|make (?:it|that))|and) )?"
    r"(?P<how>for|with|at|in|from|to(?: make)?)? ?(?P<amount>\d.{0,40}?)(?: of (?:it|that|them|those))?"
    r"(?: (?:instead|then|now|total|in total|as well|too|please)){0,3}[ .?!]*$")
_TIMES_THAT = re.compile(
    _AND_SO + r"(?:and )?(?:(?:what (?:is|would be)|what's|how much (?:is|would be)|how about|what about|make (?:it|that)|give me) )?"
    r"(?:(?P<percent>\d{1,3}(?:\.\d+)?) ?(?:%|percent) (?P<way>more|extra|over|less)(?: (?:of|than) (?:it|that|them|those|this))?|"
    r"(?P<times>twice|double|triple|half|\d{1,3} times)(?: (?:of )?(?:it|that|them|those|this|as much|the (?:amount|volume|recipe))))"
    r"(?: (?:instead|then|now|please)){0,2}[ .?!]*$")
_ONE_VOLUME = re.compile(r"(?<!half )(?<!quarter )(?<!of )\b(?:a|an|one) (?=(?:(?:milli|micro)?lit(?:er|re)|ml|mil)\b)")


class Another(NamedTuple):
    """What takes the place of the last calculation's own amount: an amount, a number without a unit, or so many times
    it. `word` says whose it is: "what if I have", "use" or "want" it, "make" it that, "with", "for", "at", "in" it."""
    amount: Qty | None = None
    number: float | None = None
    times: float | None = None
    word: str | None = None


def another(text: str) -> Another | None:
    """The other amount a short question asks the last calculation for, or None when it is no such question."""
    if len(text) > 120:
        return None
    t = _ONE_VOLUME.sub("1 ", without_times_and_sizes(sane(text)).lower().strip())
    if m := _TIMES_THAT.match(t):
        by = {"twice": 2.0, "double": 2.0, "triple": 3.0, "half": 0.5}.get(m["times"] or "") or \
            (float(m["times"].split()[0]) if m["times"] else
             1 + float(m["percent"]) / 100 * (-1 if m["way"] == "less" else 1))
        return Another(times=by) if by > 0 else None
    if (m := _ONCE_MORE.match(t)) is None or not (m["lead"] or m["how"]):
        return None
    amount = m["amount"].strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", amount):
        # (not "3 of them"; but "what if I make 100 of it")
        return Another(number=float(amount)) if m["how"] == "for" and " of " not in t or re.search(r"\b(?:make|made|want|need)(?:ed)? [\d.]+ of (?:it|that)\b", t) else None
    found = _quantities(amount)
    whole = len(found) == 1 and (found[0].start, found[0].end) == (0, len(amount)) and found[0].value > 0
    verb = re.search(r"\bwhat if (?:i|we) (\w+)", m["lead"] or "")
    word = {"have": "have", "had": "have", "use": "use", "used": "use"}.get(verb[1], "want") if verb else \
        m["how"] or ("make" if "make" in (m["lead"] or "") else None)
    return Another(amount=found[0], word=word) if whole else None


_LITERS = {"L": 1.0, "mL": 1e-3, "uL": 1e-6}


def _volume_instead(new: Another, value: float, unit: str) -> tuple[float, str] | None:
    """How much, and in which unit: a bare 100 is of the last one's, or, after half a liter, milliliters."""
    if new.times is not None:
        return value * new.times, unit
    if not new.number or not value or unit not in _LITERS:
        return None
    apart = {u: abs(math.log(new.number * size / (value * _LITERS[unit]))) for u, size in _LITERS.items()}
    best = min(apart, key=lambda u: (apart[u] > math.log(20), u != unit, apart[u]))
    return (new.number, best) if apart[best] <= math.log(20) else None


def _nearer_the_stock(new: Qty, args: dict) -> bool:
    """"And 10X?" after 50X was taken to 1X: another stock, or another one to make?"""
    stock, final = (args[k] * _FAMILY_SCALE.get(args[f"{k}_unit"], 0) for k in ("stock", "final"))
    value = new.value * _FAMILY_SCALE[new.code]
    return min(stock, final, value) > 0 and abs(math.log(value / stock)) < abs(math.log(value / final))


def with_another(new: Another, args: dict) -> dict | None:
    """The inputs of the last calculation, with this in the place of its own. The answer is to say what it is for."""
    args = {k: v for k, v in args.items() if k not in ("say_for", "all_of")}
    if new.amount is None:
        if new.times is not None and "mass" in args:
            return None     # twice a molarity isn't the molarity in twice the volume
        if "volume" not in args or (volume := _volume_instead(new, args["volume"], args["volume_unit"])) is None:
            return None
        return {**args, "volume": volume[0], "volume_unit": volume[1], "say_for": True}
    value, family, code = new.amount[:3]
    if family == "vol" and "volume" in args:
        whose = args.get("volume_is", "final")
        if new.word in ("want", "to make") or new.word in ("in", "to") and whose == "stock":
            args.pop("volume_is", None)     # they have 50 µL of stock: "What if I want 100 µL?" is what comes of it
        elif new.word in ("have", "use", "from") and whose == "final" and ("final" in args or "factor" in args) or \
                new.word == "make" and whose == "stock":
            return None                     # "What if I have 10 mL?", of 500 mL to make: of the stock?
        return {**args, "volume": value, "volume_unit": code, "say_for": True}
    if (family, code) == ("mass", "ng") and "vector_ng" in args:
        return {**args, "vector_ng": value, "say_for": True}
    key = next((k for k in ("final", "concentration") if k in args), None)
    if not family.startswith("conc") or key is None:
        return None
    if key == "final" and new.word in ("have", "use", "with", "in", "from", None):
        # "What if I have 10X?" was told how to make a liter of 10X, twice as much as goes in (an audit, 2026-12-22)
        nearer = _nearer_the_stock(new.amount, args)
        if new.word in ("have", "from") or new.word in ("use", "with") and nearer:
            return {**args, "stock": value, "stock_unit": code, "say_for": "stock"}
        if nearer or new.word in ("use", "with"):   # "and 10X?", "with 2X?": another stock, or more to make?
            return None
    return {**args, key: value, f"{key}_unit": code, "say_for": "others"}


def asked_again(new: Another, text: str) -> tuple[str, Qty] | None:
    """The question `text` with this in the place of its own amount, and that amount: for what is worked out from the
    words of the question themselves (weighing.py). None when it has no amount of that kind, or more than one."""
    t = _ONE_VOLUME.sub("1 ", without_times_and_sizes(sane(text)).lower())
    family = new.amount.family if new.amount is not None else "vol"
    own = [q for q in _quantities(t) if q.family == family]
    if len(own) != 1:
        return None
    instead = new.amount and (new.amount.value, new.amount.code) or _volume_instead(new, own[0].value, own[0].code)
    if instead is None:
        return None
    t = f"{t[:own[0].start]}{instead[0]:.10g} {instead[1].replace('%', 'percent')}{t[own[0].end:]}"
    found = [q for q in _quantities(t) if q.start == own[0].start]
    return (t, found[0]) if found else None


# ---- what was said, for checking a model's inputs and its chat answers ------------------------

class Said(NamedTuple):
    text: str                                  # normalized, lowercase
    quantities: list[Qty]                      # concentrations, volumes, ng, bp/kb
    masses: list[tuple[float, str]]            # (5.0, "g"), (10.0, "mg")...
    weights: list[tuple[float, bool]]          # molecular weights said: (value, said in kDa)
    ratios: list[float]                        # "3 to 1" -> 3.0
    numbers: set[float]
    unitless: set[float]                       # the ones of these said without a unit


# "10, 20 or 50 mM" gives all three a unit
_LISTED_ON = re.compile(r"(?: ?(?:,|-|–|/|and|or|to)(?: and| or)? ?\d+(?:\.\d+)?){0,9}")


def _unitless(t: str) -> list[re.Match]:
    known = [(q.start, q.end) for q in _quantities(t)] + \
        [m.span() for p in (_MASS_Q, _MW, _RATIO) for m in p.finditer(t)]
    listed = ((m, _LISTED_ON.match(t, m.end()).end()) for m in _NUM.finditer(t))
    return [m for m, end in listed if not any(a <= m.start() < b or a < end <= b for a, b in known)]


def said(text: str) -> Said:
    t = without_times_and_sizes(text).lower()
    qs = _quantities(t)
    masses = [(float(m.group(1)), _MASS_UNITS[m.group(2)]) for m in _MASS_Q.finditer(t)]
    weights = []
    for m in _MW.finditer(t):
        value, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        kda = bool(unit and unit.lower().startswith(("kda", "kilo")))
        weights.append((float(value), kda))
    ratios = [float(m.group(1)) for m in _RATIO.finditer(t) if float(m.group(2)) == 1]
    return Said(t, qs, masses, weights, ratios, numbers_in(t), {float(m[0]) for m in _unitless(t)})


# Where it goes, not how much of it there is: "in a 1.5 mL tube"
_HOLDS = re.compile(r"[ -](?:[a-z]+ ){0,2}(?:tube|bottle|flask|beaker|cylinder|eppendorf|falcon|vial|jar|cuvette|well|"
                    r"plate|dish|column|syringe|carboy|bag)\b")
_TAKEN_BACK = re.compile(r"[ ,.-]{0,3}(?:(?:um|uh|er|oh)[ ,.]{1,3})?(?:sorry|no|i mean|make (?:that|it)|actually|wait|"
                         r"or rather|scratch that|correction)\b")
_LISTED = re.compile(r" ?(?:,|-|–|/|and|or|to)(?: and| or)? ?")     # "1, 2 and 5 mM", "100 mL or 250 mL"
# "For 20 minutes", "half an hour", "a 96-well plate", "OD 0.6", "Tween 20", "primer 2"
_NO_COUNT = re.compile(
    r"(?<![\w.,])\d+(?:\.\d+)?[ -]?(?:s|secs?|seconds?|mins?|minutes?|h|hrs?|hours?|days?|weeks?|months?|c|well)\b|"
    r"\b(?:half|quarter)(?: of)? an hour|\bhour and a (?:half|quarter)|"
    r"\b(?:od|od600|tween|triton|peg|np|step|lane|number|day|page|primer|sample|tube|protocol|lot)[ -](?:of )?"
    r"\d+(?:\.\d+)?")
_VECTOR_FIRST = re.compile(rf"\b(?:{_VECTOR}) ?(?:to|:|/|-to-) ?(?:{_INSERT})\b")
_INSERT_FIRST = re.compile(rf"\b(?:{_INSERT}) ?(?:to|:|/|-to-) ?(?:{_VECTOR})\b")


def _ratio_in_doubt(t: str, ratios: list[re.Match], used: float) -> bool:
    """Whether `used` (insert to vector) isn't the one ratio they said; a bare "1 to 3" could be either way round."""
    a, b = float(ratios[0][1]), float(ratios[0][2])
    vector_first = _VECTOR_FIRST.search(t)
    if len(ratios) > 1 or b != 1 and not vector_first and not _INSERT_FIRST.search(t):
        return True
    return abs(used * a - b if vector_first else used * b - a) > 1e-6


def left_over(text: str, args: dict, settled: set[str] = frozenset()) -> str | None:
    """What a question says and a model's inputs for it (each of them said) don't use: the input it puts in doubt ("500
    mL, sorry, 250 mL": "volume"; "at 5 to 1": "ratio") unless that is `settled`, "others" for one more strength
    ("...and 150 mM NaCl"), "several" when the answer is only sure for the volume it is for ("24 reactions of 25 µL"),
    or None: a time, the tube it goes in..."""
    t = without_times_and_sizes(text).lower()
    qs = _quantities(t)
    used = {round(float(v), 9) for v in args.values() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    spare = [q for q in qs if "volume" in args and round(q.value, 9) not in used and not _TAKEN_BACK.match(t[q.end:])
             and not (q.family == "vol" and _HOLDS.match(t[q.end:]))]
    ratios = [m for m in _RATIO.finditer(t) if "vector_ng" in args
              and not any(q.start < m.end() and m.start() < q.end for q in qs)]
    if ratios and "ratio" not in settled and _ratio_in_doubt(t, ratios, args.get("ratio", 3.0)):
        return "ratio"
    known = [(q.start, q.end) for q in qs] + [m.span() for m in ratios] + \
        [m.span() for p in (_MW, _MASS_Q, _NO_COUNT, *_ALLOWED_NUMBERS) for m in p.finditer(t)]
    stray = [m.span() for p in (_NUM, _NUMBER_IN_WORDS) for m in p.finditer(t)
             if not any(a <= m.start() < b for a, b in known) and not _TAKEN_BACK.match(t[m.end():])]
    for key in (k for k in ("volume", "final", "concentration") if k not in settled):
        for mine in (q for q in qs if q.value == args.get(key) and (q.family == "vol") == (key == "volume")):
            others = [q for q in spare if q.family == mine.family]
            if any(_LISTED.fullmatch(t[a:b]) for a, b in [(x[1], mine.start) for x in stray] +
                   [(min(q.end, mine.end), max(q.start, mine.start)) for q in others]) or \
                    others and _TAKEN_BACK.match(t[mine.end:]) or \
                    key != "volume" and any(_name(t, q) in ("", _name(t, mine)) for q in others):
                return key      # ("20 mM Tris, 150 mM NaCl": one of something else is no other value for it)
    if "final" not in settled and any(q.family != "vol" for q in spare):
        return "others"
    return "several" if spare or stray else None


# Numbers with lab units a calculation would produce (amounts, weights, factors...): a chat
# answer may only repeat these if they were said.
_EXTRA_UNITS = re.compile(
    r"(?<![\w.,])(\d+(?:\.\d+)?)\s*-?\s*(?:(?P<kDa>kda|kilodaltons?)\b|(?P<MDa>mda|megadaltons?)\b|(?P<gmol>g/mol|grams? per mole?)\b|"
    r"(?P<fold>fold)\b|(?P<kg>kilograms?|kg)\b|(?P<mg>milligrams?|mg)\b|(?P<ug>micrograms?|[uµμ]g)\b|(?P<pg>picograms?|pg)\b|"
    r"(?P<g>grams?|g)\b|(?P<mmol>millimoles?|mmol)\b|(?P<umol>micromoles?|[uµμ]mol)\b|"
    r"(?P<nmol>nanomoles?|nmol)\b|(?P<pmol>picomoles?|pmol)\b|(?P<fmol>femtomoles?|fmol)\b|(?P<mol>moles?|mol)\b|"
    # An instrument's own dials: a regulator set in psi, a vacuum chamber in inches of mercury.
    # Wrong by a step is a wasted run, so they are numbers Puck has to have been told.
    r"(?P<psi>psi|pounds? per square inch)\b|(?P<inHg>in(?:ches)? ?hg|inches of mercury)\b)")


# unit code -> (what it measures, its size in that family's base unit): 200 mg/L is 200 µg/mL
_SIZES = {code: (family, _FAMILY_SCALE.get(code, 1.0)) for _, (family, code) in _UNITS if family.startswith("conc")}
_SIZES |= {"L": ("vol", 1.0), "mL": ("vol", 1e-3), "uL": ("vol", 1e-6), "nL": ("vol", 1e-9),
           "kg": ("mass", 1e3), "g": ("mass", 1.0), "mg": ("mass", 1e-3), "ug": ("mass", 1e-6), "ng": ("mass", 1e-9), "pg": ("mass", 1e-12),
           "bp": ("len", 1.0), "kb": ("len", 1e3), "kDa": ("gmol", 1e3), "MDa": ("gmol", 1e6), "gmol": ("gmol", 1.0),
           "mol": ("amount", 1.0), "mmol": ("amount", 1e-3), "umol": ("amount", 1e-6), "nmol": ("amount", 1e-9),
           "fmol": ("amount", 1e-15),
           "pmol": ("amount", 1e-12), "psi": ("pressure", 1.0), "inHg": ("vacuum", 1.0)}
# "20 to 200 µg/mL" says both ends. Only a dash or "to": with "and" or "or", "since 2019 and
# 100 mg/L" licensed 2019 mg/L.
_RANGE_START = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*(?:-|–|—|−|to)\s*$")
# "20, 30 and 40 g/L": every one of them. "And" only after a comma ("since 2019 and 100 mg/L").
_COMMA_BEFORE = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*,\s*(?:(?:and|or)\s+)?$")
_AND_BEFORE = re.compile(r"(?:\d\s*,\s*(?=\d)|(?<![\w.,])(?=\d+(?:\.\d+)?\s+or\s))(\d+(?:\.\d+)?)\s+(?:and|or)\s+$")
# "Between 5 and 50 µg/mL" says both ends too; the "between" is what makes the "and" a range. Without it, an
# answer's "use between 5 and 50" had only its 50 checked against the page (audit, 2026-12-19).
_BETWEEN = re.compile(r"\bbetween\s+(\d+(?:\.\d+)?)\s+and\s+$")
_MW_WRITTEN = re.compile(r"\b(?:mw|m\.w\.|molecular weight|molar mass|formula weight|fw)\b[^\d\n]{0,25}(\d+(?:\.\d+)?)|(?<![\w.,])(\d+(?:\.\d+)?) ?(?:da|daltons?)\b")
_UNIT_IN_BRACKETS = re.compile(r"[(\[]\s*([^()\[\]]{1,12}?)\s*[)\]]")


_SENTENCES = re.compile(r"(?<=[.!?;:])\s+(?=[A-Za-z0-9(])|\n+|\s+[-\u2013\u2014]\s+")
MOST_MASSES = 6     # in one sentence: more than this is a list of things, not one thing weighed into one volume


def side_by_side(text: str) -> set[tuple[float, str]]:
    """The strengths that a mass and a volume in one sentence of a page come to. "When drying 250 mL of 95% ethanol
    ... try about 65 g of sieves": an answer that said "65 grams per 250 milliliters" was held back, because
    260 mg/mL is nowhere on that page (2026-12-17).

    One volume to the sentence, and no more. With two it is a recipe, and the pairs are then inventions: "4.3 g of
    MS salts, 30 g of sucrose and 8 g of agar ... in 900 mL of water and made up to 1 L" licensed 43 grams per litre
    of MS salts, which is ten times the real figure and exactly the kind of number this guard exists to stop
    (2026-12-17 audit)."""
    found: set[tuple[float, str]] = set()
    # Every run of blanks made one first: split over a long run of spaces, the pattern took seconds (4 s over
    # 40,000 of them, on the loop that carries the voice; audit, 2026-12-19). The sentences come out the same.
    text = re.sub(r"\s*\n\s*", "\n", re.sub(r"[^\S\n]+", " ", text))
    for sentence in _SENTENCES.split(text):
        sizes = [(*_SIZES[code], value) for value, code in written_quantities(sentence) if code in _SIZES and value > 0]
        grams = {value * size for kind, size, value in sizes if kind == "mass"}
        liters = {value * size for kind, size, value in sizes if kind == "vol"}
        if len(liters) != 1 or not 1 <= len(grams) <= MOST_MASSES:
            continue
        volume = next(iter(liters))
        found |= {(round(g / volume, 9), unit) for g in grams for unit in ("g/L", "mg/mL")}
    return found


def measure(code: str) -> tuple[str, float]:
    """What a unit measures and how big it is in that: "mL" is ("vol", 0.001)."""
    return _SIZES.get(code, (code, 1.0))


# In water, a part per million is a milligram per litre: a page that prints one may be answered in the
# other, and the guard must not hold back the same number said the other way (2026-12-17 audit).
_AS_MASS = {"ppm": ("conc_mass", 1e-3), "ppb": ("conc_mass", 1e-6)}


def same_quantity(a: tuple[float, str], b: tuple[float, str]) -> bool:
    """Whether two quantities are equal whatever unit each is in (1000 mL, 1 L), give or take the
    rounding of something said aloud (175.18 -> 175.2)."""
    if (a[1] in _AS_MASS) != (b[1] in _AS_MASS):   # ppm against mg/L: both as milligrams per litre
        as_mass = {**_SIZES, **_AS_MASS}
        (kind_a, size_a), (kind_b, size_b) = as_mass.get(a[1], (a[1], 1.0)), as_mass.get(b[1], (b[1], 1.0))
        return kind_a == kind_b and abs(a[0] * size_a - b[0] * size_b) <= 0.005 * max(abs(a[0] * size_a), abs(b[0] * size_b))
    (kind_a, size_a), (kind_b, size_b) = _SIZES.get(a[1], (a[1], 1.0)), _SIZES.get(b[1], (b[1], 1.0))
    x, y = a[0] * size_a, b[0] * size_b
    return kind_a == kind_b and abs(x - y) <= 0.005 * max(abs(x), abs(y))


# How quantities are written in papers and said in sentences, put the one way the units above are read.
_A_CLOCK = re.compile(r"\b(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s?(?:[AP]\.?M\b\.?|[ap]\.m\.)|\b(?i:at|by|until|till|from|before|after|around|it['’]?s) "   # ("At 1 pm." was one picomolar, and not to be trusted)
                      r"(?:(?:1[0-2]|0?[1-9])(?::[0-5]\d)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s?[ap]m\b|\b(?:1[0-2]|0?[1-9]):[0-5]\d\s?[ap]m\b|"
                      r"^\W*(?:1[0-2]|0?[1-9])\s?[ap]m\b(?=\W*$|[.,;!?]| (?:tonight|today|tomorrow|this|on|at)\b)|"
                      # ("At ten PM.": ten picomolar, and "I couldn't check this, so don't trust it", 2027-01-01)
                      r"\b(?:[Oo]ne|[Tt]wo|[Tt]hree|[Ff]our|[Ff]ive|[Ss]ix|[Ss]even|[Ee]ight|[Nn]ine|[Tt]en|[Ee]leven|[Tt]welve)(?:[ -](?:oh[ -])?[a-z]+(?:[ -][a-z]+)?)?\s(?:[AP]\.?M\b\.?|[ap]\.m\.)")
_PER_POWER = re.compile(r"(?<=[A-Za-zµμ])\s?[·.⋅∙*]?\s?\b([mµμu]?[Ll])\s?(?:\^?\s?[-−–⁻]\s?[1¹])(?!\d)")
_A_MASS = r"(?:(?:milli|micro|nano|kilo)?grams?|mg|µg|μg|ug|ng|g)"
_A_VOLUME = r"(?:(?:milli|micro)?lit(?:er|re)s?|[mµμu]?[Ll])"
_AN_AMOUNT = rf"(?:{_A_MASS}|(?:milli|micro|nano|pico)?moles?|[mnpuµμ]?mol)"
# "50 milligrams of kanamycin per liter", "... for every liter", "... to each liter", "50 milligrams a liter": one
# strength, however it is worded; the last three came out of the model's memory unchecked (an audit, 2026-12-22).
_EACH = r"(?:(?:in|into|to|for|with|per) )?(?:each|every)"
# (What it is a milligram of has no amount of its own in it: "2 micrograms of plasmid at 250 nanograms per microliter" was 2 micrograms per
# microliter, and a right "eight microliters" wasn't said, until 2027-01-01.)
_OF_X_PER = re.compile(rf"(?P<n>\d|\b(?:{_NUM_WORD}))\s*(?P<mass>{_AN_AMOUNT})"
                       rf"(?: of (?P<x>(?:(?!at |(?:\d[\d.,]*|{_NUM_WORD}) ?{_AN_AMOUNT}\b)[\w'-]+ ){{1,4}}?)(?:per|in (?:a|one)|{_EACH})| (?:an?|{_EACH})) "
                       rf"(?P<vol>{_A_VOLUME})\b", re.I)
# The volume first: "For each liter of LB, add 50 milligrams of kanamycin", "To 500 mL of LB, add 25 mg".
_THEN = (r"(?: of (?:[\w'-]+ ){0,3}?[\w'-]+)?,?"
         r"(?: (?:you|we|i|it|then|just|should|would|can)(?:['’](?:d|ll|re))?){0,3}"
         r"(?: (?:add|use|put|dissolve|need|want|take|weigh|mix|stir)(?: (?:out|in|up))?)?"
         r"(?: (?:about|around|roughly|only))? ")
_PER_X = re.compile(rf"\b(?:per|{_EACH}) (?P<vol>{_A_VOLUME})\b(?P<then>{_THEN})(?P<amount>(?:\d+(?:\.\d+)?|"
                    rf"(?:(?:{_NUM_WORD})[ -]){{1,4}})\s*{_AN_AMOUNT})\b(?! ?/| (?:per|an?|each|every) )", re.I)
# (but "10 grams per liter, 5 grams of it" are 10 per liter: seen in a lab entry's sums, 2026-12-24)
_AMOUNT_BEFORE = re.compile(rf"\b{_AN_AMOUNT}\s*$", re.I)
# ...and moles per volume are molar: "0.5 millimoles per liter", "5 nmol/mL".
_MOLES_PER = re.compile(r"(?<=[\d\s])(?P<n>milli|micro|nano|pico|[mnpuµμ])?mol(?:es?)?" + _PER +
                        r"(?P<v>milli|micro|[mµμu])?(?:lit(?:er|re)s?|l)\b", re.I)
_THOUSANDTHS = {"": 0, "m": 1, "u": 2, "µ": 2, "μ": 2, "n": 3, "p": 4, "milli": 1, "micro": 2, "nano": 3, "pico": 4}
_MOLAR = ("molar", "millimolar", "micromolar", "nanomolar", "picomolar")
_MASS = (r"(?P<n>\d+(?:\.\d+)?)\s*(?P<m>milligrams?|mg|micrograms?|[uµμ]g|nanograms?|ng|grams?|g)")
_VOLUME = (r"(?P<v>\d+(?:\.\d+)?)\s*(?P<u>milliliters?|millilitres?|ml|microliters?|microlitres?|[uµμ]l|"
           r"liters?|litres?|l)\b")
_MASS_IN = re.compile(rf"(?<![\w.,]){_MASS}(?: of (?:[\w'-]+ ){{1,4}}?| )(?:in|into|to|for|per)(?: each| every)? "
                      + _VOLUME)
_IN_MASS = re.compile(rf"\b(?:in|into|to|for|per)(?: each| every)? {_VOLUME}{_THEN}{_MASS}\b(?! ?/| per )")


_NTH = "first second third fourth fifth sixth seventh eighth ninth".split()
_TO_NINE = {w: i for words in (_NTH, "one two three four five six seven eight nine".split())
            for i, w in enumerate(words, 1)}
_POWER_OF_TEN = re.compile(
    r"(?<![\w.,^])(?:(?P<n>\d{1,3}(?:\.\d{1,3})?) ?(?:[x×*·]|times) ?)?(?:10|ten)"
    r"(?P<power> ?\^ ?[-−–⁻]?1?\d|⁻?¹?[¹²³⁴⁵⁶⁷⁸⁹]|"
    rf" to the (?:1?\d(?:st|nd|rd|th)|{'|'.join(_NTH)}|(?:minus|negative|power(?: of)?(?: minus| negative)?) "
    rf"(?:1?\d|{'|'.join(_TO_NINE)}))(?:th)?(?: power)?)(?![\w⁰¹²³⁴⁵⁶⁷⁸⁹])", re.I)


# What still stands raised behind a number then is the mark of a footnote: "25^12 mg/L" is 25, and not 12.
_FOOTNOTE = re.compile(r"(?<=\d)\^\d{1,3}(?:[,–-]\d{1,3})*(?![\w.])")


def _power_of_ten(m: re.Match) -> str:
    """"5 x 10^-6 M" is 0.000005 M: it was read as 6 M."""
    said = m["power"].lower().translate(str.maketrans("¹²³⁴⁵⁶⁷⁸⁹", "123456789"))
    power = int(n[0]) if (n := re.search(r"\d+", said)) else next(i for w, i in _TO_NINE.items() if w in said)
    down = re.search(r"[-−–⁻]|minus|negative", said) is not None
    return format(Decimal(m["n"] or 1).scaleb(-power if down else power), "f")


_A_HALF = re.compile(r"(?:(\d) ?| )(?:½|1/2(?= (?:(?:milli|micro|nano)(?:grams?|molar)|[mnuµμ]?[Mg])\b))")


# "Half a gram", "quarter of a gram", "three quarters of a milligram", "a tenth of a gram", "one and a quarter grams", "a gram and a half"
_ONE_OF_IT = rf"(?:{_AN_AMOUNT}|(?:milli|micro|nano)molar)\b"
_PART_OF_ONE = re.compile(
    rf"(?<![\w.,/-])(?:(?P<n>\d{{1,3}}|{_NUM_WORD}) and )?(?:(?:(?P<many>an?|one|two|three|[1-3])[ -])?(?P<half>half|quarters?)(?: of)?|"
    rf"(?P<some>an?|one|two|three|four|[1-9])[ -](?P<part>thirds?|fifths?|tenths?|hundredths?) of)(?: (?:an?|one|1))? (?={_ONE_OF_IT})", re.I)
_ONE_AND_A_PART = re.compile(rf"\b(?:an?|one|1) ({_ONE_OF_IT}) and a (half|quarter)\b(?! (?:of )?(?:an? )?(?:{_ONE_OF_IT}|{_A_VOLUME}\b))", re.I)


def _part_of_one(m: re.Match) -> str:
    many, part = (m["many"] or m["some"] or "a").lower(), (m["half"] or m["part"]).lower()
    share = (1.0 if many in ("a", "an", "one") else float(many if many.isdigit() else _phrase_value(many))) / _PARTS[part.rstrip("s")]
    return f"{float(_phrase_value(m['n']) if m['n'] and not m['n'].isdigit() else m['n'] or 0) + share:.6g} "


def _parts_of_one(t: str) -> str:
    return _ONE_AND_A_PART.sub(lambda m: f"{1.5 if m[2].lower() == 'half' else 1.25} {m[1]}", _PART_OF_ONE.sub(_part_of_one, t))


def as_units(text: str) -> str:
    """"30 g of sugar per liter", "mg L-1", "**50** mg/mL", "half a milligram per mL" -> as the units are read
    here; and nine in the evening is not nine picomolar."""
    t = _A_CLOCK.sub(" ", text.replace("**", "").replace("__", ""))
    t = _BENCH_UNIT.sub(_at_the_bench, t)
    t = _FOOTNOTE.sub("", _POWER_OF_TEN.sub(_power_of_ten, t))
    t = re.sub(r"\bmcg\b", "µg", t)
    t = _PER_POWER.sub(r"/\1", t)
    t = _A_HALF.sub(lambda m: f"{m[1]}.5" if m[1] else " 0.5", t)
    t = _parts_of_one(t)
    t = re.sub(rf"\ban? (?={_AN_AMOUNT} (?:per|an?) {_A_VOLUME}\b)", "1 ", t, flags=re.I)
    t = _OF_X_PER.sub(lambda m: f"{m['n']} {m['mass']} per {m['vol']} {m['x'] or ''}", t)
    t = _PER_X.sub(lambda m: m[0] if _AMOUNT_BEFORE.search(m.string, max(0, m.start() - 24), m.start()) else
                   f"{m['then']}{m['amount']} per {m['vol']}", t)
    return _MOLES_PER.sub(_as_molar, t)


def _as_molar(m: re.Match) -> str:
    size = _THOUSANDTHS[(m["n"] or "").lower()] - _THOUSANDTHS[(m["v"] or "").lower()]
    return _MOLAR[size] if 0 <= size < len(_MOLAR) else m[0]


class Mixed(NamedTuple):
    """A mass in a volume ("25 mg in 500 mL"), each as (value, unit code), and what they come to."""
    mass: tuple[float, str]
    volume: tuple[float, str]
    strength: tuple[float, str]
    start: int    # where the mass stands


def mixed(t: str) -> list[Mixed]:
    """Every mass in a volume, in normalized text."""
    found = []
    for m in (*_MASS_IN.finditer(t), *_IN_MASS.finditer(t)):
        mass = "g" if m["m"][0] == "g" else "mg" if m["m"].startswith(("mil", "mg")) else \
            "ng" if m["m"].startswith("n") else "ug"
        volume = "L" if m["u"].startswith("l") else "uL" if m["u"].startswith(("mic", "u", "µ", "μ")) else "mL"
        n, v = float(m["n"]), float(m["v"])
        if v > 0:
            strength = n * _SIZES[mass][1] / (v * _SIZES[volume][1])   # g/L, which is mg/mL
            found.append(Mixed((round(n, 9), mass), (round(v, 9), volume), (round(strength, 9), "mg/mL"), m.start("n")))
    return found


def _located(t: str) -> list[tuple[float, str, int]]:
    """Every number with a lab unit in normalized text: (value, unit code, where it starts). A mass in a
    volume ("25 mg in 500 mL") is a strength too, worked out and so nowhere (-1)."""
    qs = _quantities(t)
    found = [(round(q.value, 9), q.code, q.start) for q in qs]
    # One of the extra units counts only where no quantity already stands. The quantities come from one
    # pass of one pattern, so they are in order and never overlap: the first that ends after this one
    # begins is the only one that can be in its way. Every one of them used to be asked, for every extra
    # unit: 0.8 s on 150,000 characters of recipe, and four times that for twice as much (2026-12-19; it
    # had been known since the 18th and kept out of reach by a cap on what was read).
    ends = [q.end for q in qs]
    for m in _EXTRA_UNITS.finditer(t):
        i = bisect_right(ends, m.start())
        if i == len(qs) or qs[i].start >= m.end():
            found.append((round(float(m.group(1)), 9), next(k for k, v in m.groupdict().items() if v), m.start()))
    return found + [(*m.strength, -1) for m in mixed(t)]


_NM_BY_CASE = re.compile(r"(?<=\d)[ -]?([nmuµμ])m\b(?! ?/| per )")


def sizes_by_case(text: str) -> str:
    """What the model wrote, with its lengths in words: "260 nm" is a wavelength and "260 nM" a strength. Only the
    case tells, and a transcript has none, so this is for nothing that they said."""
    return _NM_BY_CASE.sub(lambda m: {"n": " nanometers", "m": " millimeters"}.get(m[1], " micrometers"), text)


def lab_quantities(text: str) -> set[tuple[float, str]]:
    """{(value, unit code)} for every number with a lab unit (concentration, volume, mass,
    amount, length, weight, fold): what a chat answer must not invent."""
    return {(value, code) for value, code, _ in _located(normalize(as_units(text)).lower())}


_ALL_OF_IT = re.compile(r"\b(?:up to|(?:total|final)(?: volume)?(?: of| is)?|make (?:it|that) up to|to (?:a )?(?:total|final)(?: volume)? of)(?: (?:the|a|about|exactly))? $")


def is_the_whole(text: str, at: int) -> bool:
    """Is the volume that begins there what everything together is brought up to?"""
    return _ALL_OF_IT.search(text[:at]) is not None


_SO_MANY_OF_SO_MUCH = re.compile(r"(?<![\w.])(\d{1,4}) (?:[a-z]+ )?[a-z]+s (?:of|at|with|each with|get|gets|hold|take|need|,) (\d+(?:\.\d+)? (?:milli|micro|nano)?(?:lit(?:er|re)|gram)s?)\b(?! ?(?:per|/))")


def counted_out(text: str) -> set[tuple[float, str]]:
    """96 milliliters, for "8 flasks of 12 milliliters": what those are together, which the model takes in its head."""
    return {(float(m[1]) * value, code) for m in _SO_MANY_OF_SO_MUCH.finditer(normalize(as_units(text)).lower()) for value, code in lab_quantities(m[2])}


def together(text: str) -> set[float]:
    """What their amounts come to when they are put together, two of a kind or all: ten milliliters of glycerol and ten of water are 20."""
    kinds: dict[str, list[tuple[float, float]]] = {}
    read = normalize(as_units(text)).lower()
    for value, code, at in _located(read):
        kind, size = measure(code)
        if at >= 0 and is_the_whole(read, at):
            continue   # ("bring it up to 50 mL": what they come to already)
        if kind in ("vol", "mass"):
            kinds.setdefault(kind, []).append((value * size, size))
    found = set()
    for all_ in kinds.values():
        if 2 <= len(all_) <= 8:
            for some in (*itertools.combinations(all_, 2), all_):
                found |= {round(sum(v for v, _ in some) / size, 9) for _, size in some}
    return found


def written_quantities(text: str) -> set[tuple[float, str]]:
    """lab_quantities of a web page, where one unit often serves several numbers: both ends of
    "20-200 µg/mL", and the rows of a table with "Conc. (µg/mL)" in its heading."""
    found: set[tuple[float, str]] = set()
    whole = normalize(as_units(text)).lower()  # in one go: "25" may end one line and "mg/L" start the next
    for value, code, start in _located(whole):
        found.add((value, code))
        before = whole[max(0, start - 80):start] if start >= 0 else ""   # (numbers before it have its units, not this one's)
        while (m := next((m for p in (_RANGE_START, _COMMA_BEFORE, _AND_BEFORE, _BETWEEN) if (m := p.search(before))), None)):
            found.add((round(float(m[1]), 9), code))
            before = before[:m.start(1)]
    found |= {(round(float(m[1] or m[2]), 9), "gmol") for m in _MW_WRITTEN.finditer(whole)}
    # A table's heading names the unit of each column ("Stock (mg/mL) | Working (µg/mL)"). Each
    # column's unit covers that column only: taken together they licensed every number in the table
    # in every unit, so a stock strength read as a working one (1000x) counted as "on the page".
    columns: dict[int, str] = {}
    for line in text.splitlines():
        if "|" not in line:
            columns = {}
            continue
        cells = [normalize(cell).lower() for cell in line.split("|")]
        heading = {i: code for i, cell in enumerate(cells)
                   for unit in _UNIT_IN_BRACKETS.findall(cell) for _, code, _ in _located(f"1 {unit}")}
        if heading:
            columns = heading
        else:
            for i, cell in enumerate(cells):
                if (code := columns.get(i)):
                    found |= {(n, code) for n in numbers_in(cell)}
    return found
