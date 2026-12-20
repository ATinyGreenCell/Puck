"""Instant, model-free extraction of calculator inputs from a transcribed question.

Returns arguments only when the question is unambiguous; anything else returns None and the brain
falls back to model extraction (whose numbers are then checked against the question) or asks.
A wrong-but-confident parse is the worst outcome here: a researcher may pipette the answer, so
every rule below prefers declining to guessing. In particular every number in the question has to
be used by the calculation: a dilution ratio, a count of tubes or reactions, "2 x 50 mL"...
anything the answer would silently ignore makes it decline (pH values, temperatures, x g and rpm
are fine).
"""

import re
from bisect import bisect_right
from typing import NamedTuple

from . import molar_masses

# What Puck asks when a molarity question can't be read: never let the model work it out (it did,
# and was off in the third digit). The next answer is read together with the question.
MOLARITY_ASK = ("I can work that out exactly if you tell me the mass, the volume, and what it is "
                "or its molecular weight.")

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
    (r"milliliters?|millilitres?|mls?(?=\b)|mils?(?=\b)", ("vol", "mL")),
    (r"nanoliters?|nanolitres?|nl(?=\b)", ("vol", "nL")),
    (r"liters?|litres?|l(?=\b)", ("vol", "L")),
    (r"nanograms?|ng(?=\b)", ("mass", "ng")),
    (r"base pairs?|bp(?=\b)|bases", ("len", "bp")),
    (r"kilobases?|kb(?=\b)|kbp(?=\b)", ("len", "kb")),
]
_UNIT_RE = "|".join(f"(?P<u{i}>{p})" for i, (p, _) in enumerate(_UNITS))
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
    text = re.sub(r"\d{25,}", lambda m: m[0][:25], re.sub(r"\s{3,}", "  ", text))
    return _SAME_WORD.sub(r"\1", _SAME_MARK.sub(r"\1", text))


_VOLUME_WORD = r"(?:milli|micro)?lit(?:er|re)s?\b"


def normalize(text: str) -> str:
    """Spoken and written number styles -> plain digits: '1,500' -> '1500', '.5' -> '0.5',
    'two hundred and fifty' -> '250', '2 hundred' -> '200', 'tenfold' -> '10-fold'. Anything
    unclear is left alone ('a few hundred', '0,5')."""
    t = re.sub(r"[^\S\n]{2,}", " ", text)   # (a long run of blanks after a number took seconds below)
    t = re.sub(r"\n[\s]{2,}", "\n", t)
    t = re.sub(r"\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b", lambda m: m.group(0).replace(",", ""), t)
    t = re.sub(r"\bper cent\b", "percent", t, flags=re.I)
    t = re.sub(r"(?<![\w.,])\.(\d)", r"0.\1", t)
    t = _FOLD_WORD.sub(lambda m: f"{_FOLD_VALUE[m.group(1).lower()]}-fold", t)

    def phrase(m: re.Match) -> str:
        value = _phrase_value(m.group(0))
        return m.group(0) if value is None else value

    # digits with a scale word first ("2 hundred"), or "hundred" alone would become "100"
    t = re.sub(r"\b(\d+(?:\.\d+)?)\s+(hundred|thousand)\b",
               lambda m: _plain(float(m.group(1)) * (100 if m.group(2).lower() == "hundred" else 1000)),
               t, flags=re.I)
    t = _NUMBER_PHRASE.sub(phrase, t)
    # "a liter", "half a liter", "a liter and a half", "1 and a half liters"
    t = re.sub(rf"\bhalf (?:of )?an? (?={_VOLUME_WORD})", "0.5 ", t, flags=re.I)
    t = re.sub(rf"\b(?:an?|one|1) ({_VOLUME_WORD}) and a half\b", r"1.5 \1", t, flags=re.I)
    t = re.sub(rf"\b(\d+) and a half (?={_VOLUME_WORD})", r"\1.5 ", t, flags=re.I)
    return re.sub(rf"(?<!\bper )\b(?:a|one) (?={_VOLUME_WORD})", "1 ", t, flags=re.I)


words_to_digits = normalize  # older name


def numbers_in(text: str) -> set[float]:
    """Every number in the text (after normalization), for checking a model's extraction."""
    return {float(n) for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", normalize(text))}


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


def _stray(t: str, used: list[tuple[int, int]]) -> bool:
    """A number the calculation wouldn't use: then it isn't the calculation they asked for."""
    if re.search(r"\b(?:half|quarter|double|twice|triple|dozen|couple|(?<!base )pair|several)\b|[\u00bc-\u00be\u2150-\u215e]", t):
        return True
    spans = list(used)
    for pattern in _ALLOWED_NUMBERS:
        spans += [m.span(1) for m in pattern.finditer(t)]
    return any(not any(a <= m.start() < b for a, b in spans) for m in _NUM.finditer(t))


def _unreadable(t: str) -> bool:
    """Number styles that can't be read safely: '0,5' (a decimal comma?), '1 point 5'."""
    return bool(re.search(r"\d,\d|\d\s+point\b|\bpoint\s+(?:oh?\s+)*\d", t))


def _sentence_before(t: str, i: int) -> str:
    """The text of the current sentence up to position i."""
    head = t[max(0, i - 90):i]
    cut = max((m.end() for m in re.finditer(r"[?!;]|\.(?!\d)", head)), default=0)
    return head[cut:]


# ---- dilutions -------------------------------------------------------------------------------

_ART = r"(?:(?:a|an|the|my|our|this|that|some|your)\s+)?"
_PREP = r"(?:to|into|in|down|with|from|for|at|of|by|until|and)"
_WORD = rf"(?:(?!{_PREP}\b)[a-z-]+\s+)"
_STOCK_BEFORE = re.compile(
    rf"\b(?:from|dilute|diluting|have|got|how much(?: of)?|stock (?:of|at|is))\s+{_ART}{_WORD}?$")
_STOCK_AFTER = re.compile(r"^\s*(?:[a-z-]+\s+){0,2}stock\b")  # words only: never past a number
_FINAL_BEFORE_STRONG = re.compile(
    rf"\b(?:to|into|get|reach|down to|final(?: concentration)?(?: of| is)?|"
    rf"(?:make|bring|get|take|dilute) (?:it|this|that|them)(?: to)?)\s+{_ART}$")
_FINAL_AFTER = re.compile(r"^\s*(?:[a-z-]+\s+)?(?:final|working)\b")
_FINAL_BEFORE_WEAK = re.compile(rf"\b(?:(?<!much )of|at|make|making|need|want|prepare)\s+{_ART}$")


def _cues(t: str, q: Qty) -> tuple[bool, bool, bool]:
    before, after = _sentence_before(t, q.start), t[q.end:q.end + 40]
    stock = bool(_STOCK_BEFORE.search(before) or _STOCK_AFTER.search(after))
    final = bool(_FINAL_BEFORE_STRONG.search(before) or _FINAL_AFTER.search(after))
    weak_final = bool(_FINAL_BEFORE_WEAK.search(before))
    return stock, final, weak_final


def _stock_and_final(t: str, a: Qty, b: Qty) -> tuple[Qty, Qty] | None:
    """Which concentration is the stock, from the wording; None when the wording doesn't say."""
    (sa, fa, wa), (sb, fb, wb) = _cues(t, a), _cues(t, b)
    if sa != sb:
        return (a, b) if sa else (b, a)
    if fa != fb:
        return (b, a) if fa else (a, b)
    if wa != wb:
        return (b, a) if wa else (a, b)
    return None


# What the one volume in a dilution question is: the total to make ("final"), the stock they
# have ("stock"), or what the stock goes into ("diluent": "add 10X buffer to 45 µL of water").
_VOL_STOCK_BEFORE = re.compile(
    rf"\b(?:have|got|dilute|diluting|take|taking|there's|there is|i've|we've)\s+{_ART}"
    r"(?:(?:only|just|about|around)\s+)?$")
_VOL_FINAL_BEFORE = re.compile(
    rf"\b(?:make|making|need|want|for|into|total(?: of)?|final(?: volume)?(?: of| is)?|prepare|up to)\s+{_ART}$")
_VOL_FINAL_AFTER = re.compile(r"^\s*(?:in )?(?:total|final)\b")
_VOL_STOCK_AFTER = re.compile(
    r"^\s*(?:of\s+(?:it|that|this|them|(?:the |my |our )?stock)\b|(?:left|remaining|leftover)\b)")
_VOL_UNCLEAR_BEFORE = re.compile(rf"\b(?:with|using|plus|and|or|bring|spike|poured|pour)\s+{_ART}(?:(?:only|just|about)\s+)?$")
_VOL_DILUENT_AFTER = re.compile(
    r"^\s*of\s+(?:(?:the|my|your|our|some|sterile|nuclease-free|distilled|deionized|deionised|fresh)\s+)*"
    r"(?:water|h2o|dh2o|ddh2o|diluent|solvent)\b")
_MEDIUM_AFTER = re.compile(r"^\s*(?:bottles? |flasks? |tubes? )?of\s+(?:(?:the|my|our|some|fresh|sterile|molten|liquid)\s+)*(?:lb|ms|media|medium|agar|agarose|broth|cultures?|water|soc|tb|yeb|yep)\b")
_ADD_TO = re.compile(rf"\badd(?:ing|ed|s)?\b(?:[^.?!;]|(?<=\d)\.(?=\d)){{0,40}}?\bto\s+{_ART}$")
_IN_BEFORE = re.compile(rf"\bin\s+{_ART}$")
_MAKE_VERB = re.compile(r"\b(?:make|making|prepare|preparing|need|want|dilution)\b")
_POSSESS = re.compile(r"\b(?:have|got|i've|we've|there's|there is|my|our)\b")


def _of_bound(t: str, vol: Qty, q: Qty | None) -> bool:
    """'50 µL of 1X (TAE)': the volume belongs to that concentration."""
    return q is not None and vol.end <= q.start and \
        re.fullmatch(rf"\s*of\s+{_ART}{_WORD}{{0,2}}", t[vol.end:q.start]) is not None


def _in_role(t: str, vol: Qty, concs: list[Qty], final: Qty | None) -> str | None:
    """'... in 20 µL': 'final' ('dilute it to 10 µM in 50 µL'), 'stock' ('I have 100 µM primer
    in 20 µL'), 'unclear', or None when the volume doesn't follow 'in'."""
    before = _sentence_before(t, vol.start)
    m = _IN_BEFORE.search(before)
    if not m:
        return None
    in_at = vol.start - (len(before) - m.start())
    prior = [q for q in concs if q.end <= in_at]
    if not prior:
        return "final"
    q = max(prior, key=lambda q: q.end)
    if q is final or not re.fullmatch(r"\s*(?:[a-z0-9-]+\s+){0,3}", t[q.end:in_at]):
        return "final"
    lead = _sentence_before(t, q.start)
    if _MAKE_VERB.search(lead) or re.search(rf"\bfrom\s+{_ART}$", lead):
        return "final"
    if _POSSESS.search(lead):
        return "stock"
    return "unclear"


def _volume_role(t: str, vol: Qty, concs: list[Qty], stock: Qty | None = None,
                 final: Qty | None = None) -> str | None:
    """'final', 'stock', 'diluent', or None when the wording points two ways or nowhere clear."""
    before, after = _sentence_before(t, vol.start), t[vol.end:vol.end + 40]
    stock_bound = bool(_VOL_STOCK_AFTER.match(after)) or _of_bound(t, vol, stock)
    final_bound = _of_bound(t, vol, final)
    if _ADD_TO.search(before):  # "add ... to 45 µL (of water)": what's in the tube already
        if final_bound:
            return None
        return "stock" if stock_bound else "diluent"
    if _VOL_STOCK_BEFORE.search(before) and _MEDIUM_AFTER.match(after) and not final_bound:
        return "diluent"
    if _VOL_UNCLEAR_BEFORE.search(before) or _VOL_DILUENT_AFTER.match(after):
        return None  # "with 20 µL of water": the total, or what goes in?
    cues = set()
    if stock_bound or _VOL_STOCK_BEFORE.search(before):
        cues.add("stock")
    if final_bound or _VOL_FINAL_BEFORE.search(before) or _VOL_FINAL_AFTER.match(after):
        cues.add("final")
    in_role = _in_role(t, vol, concs, final)
    if in_role == "unclear":
        return None
    if in_role:
        cues.add(in_role)
    if len(cues) > 1:
        return None
    return cues.pop() if cues else "final"  # a bare "50 µL" in a dilution is the volume to make


def volume_role(text: str, vol: Qty, stock: Qty | None = None, final: Qty | None = None) -> str | None:
    """_volume_role for quantities found in normalize(text).lower() (checks a model's volume_is)."""
    t = normalize(text).lower()
    return _volume_role(t, vol, [q for q in (stock, final) if q is not None], stock, final)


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
    (re.compile(r"(?<![\w.,])1\s+in\s+(\d+(?:\.\d+)?)(?![\w.])"), False),
    (re.compile(r"(?<![\w.,])1\s*(?::|to)\s*(\d+(?:\.\d+)?)(?![\w.:])"), True),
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
    role = _volume_role(t, vol, concs)
    if role is None:
        return None
    args = {"factor": factor.value, "volume": vol.value, "volume_unit": vol.code}
    if role != "final":
        args["volume_is"] = role
    if factor.said:
        args["ratio_said"] = factor.said
    return args


def _implied_one_x(t: str, q: Qty, vol: Qty, concs: list[Qty]) -> dict | None:
    """'How much 1000X ampicillin do I add to 500 mL of LB?': a stock in X, used at 1X."""
    if q.code != "X" or q.value <= 1:
        return None
    stock_cue, final_cue, weak_final = _cues(t, q)
    if not stock_cue or final_cue or weak_final:  # "I need 50 mL of 10X TAE": the 10X is the product
        return None
    if not re.search(r"\badd\w*\b|\bfor\b", t):
        return None
    role = _volume_role(t, vol, concs, stock=q)
    if role is None:
        return None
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
    roles = _stock_and_final(t, a, b)
    if roles is None:  # no wording either way: diluting means the stronger one is the stock
        roles = (a, b) if va > vb else (b, a)
    stock, final = roles  # a weaker "stock" is kept: the calculator then says it can't be done
    role = _volume_role(t, vol, concs, stock, final)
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


def _molecular_weight(t: str, reagent: molar_masses.Reagent | None = None,
                      mw: float | None = None) -> tuple[float, tuple[int, int] | None, str] | None:
    """(g/mol, span of the spoken value or None, reagent phrase) from what was said or the table
    (or given: the answer to Puck's question about the form or the molecular weight)."""
    if mw is not None:
        return mw, None, ""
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


def parse_mass(text: str, *, reagent: molar_masses.Reagent | None = None, mw: float | None = None) -> dict | None:
    t = normalize(text).lower()
    if _unreadable(t) or _of_their_stock(t) or _HAVE_IT.search(t):
        return None
    found = _molecular_weight(t, reagent, mw)
    if found is None:
        return None
    mw_value, span, said_as = found
    if span is None and reagent is None and mw is None and not _MAKE_CUE.search(t):
        return None
    span = span or (-1, -1)
    qs = [q for q in _quantities(t) if not (span[0] <= q.start < span[1])]
    concs = [q for q in qs if q.family == "conc"]
    vols = [q for q in qs if q.family == "vol"]
    if len(concs) != 1 or len(vols) != 1 or len(qs) != 2:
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
    r"\bwhat(?:'s| is) (?:the |its |that )?concentration\b|\bconcentration in (?:molar|millimolar|micromolar)\b|"
    r"\bin (?:molar|millimolar|micromolar|nanomolar)\b|\bhow concentrated\b|\bhow many moles per\b")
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
    the molecular weight of a form that isn't in the table. Only when the rest could be read."""
    t = normalize(text).lower()
    if not ((_MOLARITY_CUE.search(t) or _MAKE_CUE.search(t)) and re.search(r"(?<![a-z])\d", t)) or _MW.search(t):
        return None
    r = molar_masses.lookup(t)
    if r is None or r.mw is not None:
        return None
    stand_in = molar_masses.Reagent("it", 100.0)
    if detect(text, reagent=stand_in, tools=("molarity", "mass_for_solution")) is None:
        return None
    return molar_masses.form_question(r)


def wants_molarity(text: str) -> bool:
    """A molarity question, whether or not it could be read (then Puck asks, never the model).
    Not when a molar concentration is in it: that's a different question."""
    t = normalize(text).lower()
    if not (_MOLARITY_CUE.search(t) and re.search(r"(?<![a-z])\d", t)):
        return False
    return not any(q.family == "conc" for q in _quantities(t))


def parse_molarity(text: str, *, reagent: molar_masses.Reagent | None = None,
                   mw: float | None = None) -> dict | None:
    t = normalize(text).lower()
    if _unreadable(t) or not _MOLARITY_CUE.search(t) or _DILUTE.search(t) or _of_their_stock(t):
        return None  # "...diluted 1:1000": the molarity of something else
    found = _molecular_weight(t, reagent, mw)
    if found is None:
        return None
    mw_value, span, said_as = found
    span = span or (-1, -1)
    qs = [q for q in _quantities(t) if not (span[0] <= q.start < span[1])]
    concs = [q for q in qs if q.family.startswith("conc")]
    vols = [q for q in qs if q.family == "vol"]
    if any(q.family not in ("vol", "mass") and not q.family.startswith("conc") for q in qs):
        return None
    used = [span]
    if concs:  # a weight per volume ("10 mg/mL"); a molar value means another question
        if len(concs) != 1 or concs[0].family != "conc_mass" or vols or len(qs) != 1:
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
    args = {"mass": mass, "mass_unit": mass_unit, "volume": volume, "volume_unit": volume_unit,
            "molecular_weight": mw_value}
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
    if _unreadable(t) or not _WEIGH_CUE.search(t) or _MW.search(t) or _of_their_stock(t):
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
_RATIO = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?)\s*(?:to|:)\s*(\d+(?:\.\d+)?)(?![\w.])")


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
    if re.search(rf"\b(?:{_INSERT})\b[^.?!\d]{{0,15}}$", t[max(0, mass.start - 30):mass.start]):
        return None  # "insert, 30 ng"
    ratios = [m for m in _RATIO.finditer(t) if not any(q.start < m.end() and m.start() < q.end for q in qs)]
    if len(ratios) > 1 or (ratios and float(ratios[0].group(2)) != 1):
        return None  # "1 to 5", "1:3": which way round is ambiguous
    if _stray(t, [(q.start, q.end) for q in qs] + [m.span() for m in ratios]):
        return None
    return {"vector_ng": mass.value, "vector_bp": sizes["vector"], "insert_bp": sizes["insert"],
            "ratio": float(ratios[0].group(1)) if ratios else 3.0}


# ---- primer Tm -------------------------------------------------------------------------------

TM_CUE = re.compile(r"\b(tm|t\.m\.|melting temp\w*|anneal\w*)\b", re.I)
_LETTERS = re.compile(r"[A-Za-z]+")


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
    same_length = [m.span(1) for m in re.finditer(r"(\d+)\s*-?\s*(?:mer|bases?|nt|nucleotides?|base pairs?|bp)\b", t)
                   if int(m.group(1)) == len(seq)]
    if _stray(t, same_length):
        return None
    return {"sequence": seq}


PARSERS = {"primer_tm": parse_tm, "ligation_insert": parse_ligation, "molarity": parse_molarity,
           "mass_for_solution": parse_mass, "weigh_for": parse_weigh, "fold_dilution": parse_fold_dilution,
           "dilution": parse_dilution}
_TAKES_REAGENT = ("molarity", "mass_for_solution")


def quick_args(tool: str, text: str) -> dict | None:
    parser = PARSERS.get(tool)
    return parser(text) if parser else None


LONGEST_QUESTION = 1500   # characters


def detect(text: str, *, reagent: molar_masses.Reagent | None = None, mw: float | None = None,
           tools: tuple[str, ...] | None = None) -> tuple[str, dict] | None:
    """The calculator and its inputs, if exactly what's needed is in the question. `reagent` or
    `mw` stand in for the molar mass (the answer to Puck's question); `tools` limits which."""
    text = sane(text)
    if len(text) > LONGEST_QUESTION:
        return None
    for tool, parser in PARSERS.items():
        if tools is not None and tool not in tools:
            continue
        args = parser(text, reagent=reagent, mw=mw) if tool in _TAKES_REAGENT else parser(text)
        if args is not None:
            return tool, args
    return None


def has_ingredients(tool: str, text: str) -> bool:
    """Enough numbers with units for the model to fill in `tool` (else don't spend a round trip:
    'spin at 13,000 x g' or 'insert 2 tips' are not calculations)."""
    t = normalize(text).lower()
    qs = _quantities(t)
    fam = [q.family for q in qs]
    concs = sum(f.startswith("conc") for f in fam)
    if tool == "dilution":
        return concs >= 2 or (concs >= 1 and "vol" in fam and re.search(r"dilut|stock", t) is not None)
    if tool == "mass_for_solution":
        return fam.count("conc") >= 1 and "vol" in fam
    if tool == "ligation_insert":
        return "len" in fam
    return False  # primer Tm: the sequence is parsed here or not at all (never copied by a model)


# ---- follow-ups: the answer to a question Puck asked ------------------------------------------

def ask_kind(ask: str) -> str | None:
    """Which of Puck's calculation questions `ask` is: 'molarity', 'mw', 'form', 'reagent'."""
    if ask == MOLARITY_ASK:
        return "molarity"
    if ask.startswith("Which reagent is it: "):
        return "reagent"
    if ask.endswith("It's on the bottle."):
        if "molecular weight" in ask.lower():
            return "mw"
        if re.match(r"Which .+ is it: .+\? It's on the bottle\.$", ask):
            return "form"
    return None


def _answer_mw(answer: str) -> float | None:
    """'It's 58.44', '66.5 kDa', 'the molecular weight is 120': one weight and nothing else."""
    a = normalize(answer).lower()
    if _unreadable(a) or _quantities(a) or len(_NUM.findall(a)) != 1:
        return None
    found = list(_MW.finditer(a))
    if len(found) > 1:
        return None
    if found:
        m = found[0]
        value, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        return float(value) * (1000 if unit and unit.lower().startswith(("kda", "kilo")) else 1)
    return float(_NUM.search(a).group(0))


def followup(question: str, steps: list[tuple[str, str]]) -> tuple[str, dict] | str | None:
    """The calculation `question` asked for, now that `steps` [(Puck's question, their answer)...]
    supplied what was missing: (tool, args), the next thing to ask (str), or None when an answer
    is more than the missing piece (then it's a new question). Only the same calculation: a form
    word or a molecular weight, the reagent asked about, or (after MOLARITY_ASK) the quantities."""
    q = normalize(question).lower()
    if not steps or not (_quantities(q) or _MASS_Q.search(q)):
        return None
    merged, tools = question, ("molarity", "mass_for_solution")
    reagent: molar_masses.Reagent | None = None
    mw: float | None = None
    for ask, answer in steps:
        kind = ask_kind(ask)
        if kind is None:
            return None
        if kind == "molarity":
            merged, tools = f"{merged} {answer}", ("molarity",)
            continue
        if kind == "mw":
            mw = _answer_mw(answer)
            if mw is None:
                return None
            continue
        if _quantities(normalize(answer).lower()) or re.search(r"(?<![a-z])\d", answer.lower()):
            return None  # "hexahydrate, but make it 2 molar": a new question ("the X one" is fine)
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
    found = detect(merged, reagent=None if mw is not None else reagent, mw=mw, tools=tools)
    if found is not None:
        return found
    return form_question(merged) if tools == ("molarity",) else None


# ---- what was said, for checking a model's inputs and its chat answers ------------------------

class Said(NamedTuple):
    text: str                                  # normalized, lowercase
    quantities: list[Qty]                      # concentrations, volumes, ng, bp/kb
    masses: list[tuple[float, str]]            # (5.0, "g"), (10.0, "mg")...
    weights: list[tuple[float, bool]]          # molecular weights said: (value, said in kDa)
    ratios: list[float]                        # "3 to 1" -> 3.0
    numbers: set[float]


def said(text: str) -> Said:
    t = normalize(text).lower()
    qs = _quantities(t)
    masses = [(float(m.group(1)), _MASS_UNITS[m.group(2)]) for m in _MASS_Q.finditer(t)]
    weights = []
    for m in _MW.finditer(t):
        value, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        kda = bool(unit and unit.lower().startswith(("kda", "kilo")))
        weights.append((float(value), kda))
    ratios = [float(m.group(1)) for m in _RATIO.finditer(t) if float(m.group(2)) == 1]
    return Said(t, qs, masses, weights, ratios, numbers_in(text))


# Numbers with lab units a calculation would produce (amounts, weights, factors...): a chat
# answer may only repeat these if they were said.
_EXTRA_UNITS = re.compile(
    r"(?<![\w.,])(\d+(?:\.\d+)?)\s*-?\s*(?:(?P<kDa>kda|kilodaltons?)\b|(?P<gmol>g/mol|grams? per mole?)\b|"
    r"(?P<fold>fold)\b|(?P<kg>kilograms?|kg)\b|(?P<mg>milligrams?|mg)\b|(?P<ug>micrograms?|[uµμ]g)\b|"
    r"(?P<g>grams?|g)\b|(?P<mmol>millimoles?|mmol)\b|(?P<umol>micromoles?|[uµμ]mol)\b|"
    r"(?P<nmol>nanomoles?|nmol)\b|(?P<pmol>picomoles?|pmol)\b|(?P<mol>moles?|mol)\b|"
    # An instrument's own dials: a regulator set in psi, a vacuum chamber in inches of mercury.
    # Wrong by a step is a wasted run, so they are numbers Puck has to have been told.
    r"(?P<psi>psi|pounds? per square inch)\b|(?P<inHg>in(?:ches)? ?hg|inches of mercury)\b)")


# unit code -> (what it measures, its size in that family's base unit): 200 mg/L is 200 µg/mL
_SIZES = {code: (family, _FAMILY_SCALE.get(code, 1.0)) for _, (family, code) in _UNITS if family.startswith("conc")}
_SIZES |= {"L": ("vol", 1.0), "mL": ("vol", 1e-3), "uL": ("vol", 1e-6), "nL": ("vol", 1e-9),
           "kg": ("mass", 1e3), "g": ("mass", 1.0), "mg": ("mass", 1e-3), "ug": ("mass", 1e-6), "ng": ("mass", 1e-9),
           "bp": ("len", 1.0), "kb": ("len", 1e3), "kDa": ("gmol", 1e3), "gmol": ("gmol", 1.0),
           "mol": ("amount", 1.0), "mmol": ("amount", 1e-3), "umol": ("amount", 1e-6), "nmol": ("amount", 1e-9),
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
_A_CLOCK = re.compile(r"\b(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s?(?:[AP]\.?M\b\.?|[ap]\.m\.)|\b(?:at|by|until|till|from|before|after|around) "
                      r"(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s?[ap]m\b|\b(?:1[0-2]|0?[1-9]):[0-5]\d\s?[ap]m\b")
_PER_POWER = re.compile(r"(?<=[A-Za-zµμ])\s?[·.⋅∙*]?\s?\b([mµμu]?[Ll])\s?(?:\^?\s?[-−–⁻]\s?[1¹])(?!\d)")
_A_MASS = r"(?:(?:milli|micro|nano|kilo)?grams?|mg|µg|μg|ug|ng|g)"
_A_VOLUME = r"(?:(?:milli|micro)?lit(?:er|re)s?|[mµμu]?[Ll])"
_OF_X_PER = re.compile(rf"(?P<n>\d)\s*(?P<mass>{_A_MASS}) of (?P<x>(?:[\w'-]+ ){{1,4}}?)(?:per|in (?:a|one|each|every)) (?P<vol>{_A_VOLUME})\b", re.I)
_MASS_IN = re.compile(r"(?<![\w.,])(?P<n>\d+(?:\.\d+)?)\s*(?P<m>milligrams?|mg|micrograms?|[uµμ]g|nanograms?|ng|grams?|g)(?: of (?:[\w'-]+ ){1,4}?| )"
                      r"(?:in|into|to|per) (?P<v>\d+(?:\.\d+)?)\s*(?P<u>milliliters?|millilitres?|ml|microliters?|microlitres?|[uµμ]l|liters?|litres?|l)\b")


def as_units(text: str) -> str:
    """"30 g of sugar per liter", "mg L-1", "**50** mg/mL", "half a milligram per mL" -> as the units are read
    here; and nine in the evening is not nine picomolar."""
    t = _A_CLOCK.sub(" ", text.replace("**", "").replace("__", ""))
    t = re.sub(r"\bmcg\b", "µg", t)
    t = _PER_POWER.sub(r"/\1", t)
    t = re.sub(rf"\bhalf an? (?={_A_MASS}\b|(?:milli|micro|nano)molar\b)", "0.5 ", t, flags=re.I)
    return _OF_X_PER.sub(r"\g<n> \g<mass> per \g<vol> \g<x>", t)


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
    for m in _MASS_IN.finditer(t):
        mass = {"g": 1e3, "mi": 1.0}.get("mi" if m["m"].startswith(("mil", "mg")) else m["m"][0]) or \
            (1e-6 if m["m"].startswith(("nano", "ng")) else 1e-3)
        ml = 1e3 if m["u"].startswith("l") else 1e-3 if m["u"].startswith(("mic", "u", "µ", "μ")) else 1.0
        if float(m["v"]) > 0:
            found.append((round(float(m["n"]) * mass / (float(m["v"]) * ml), 9), "mg/mL", -1))
    return found


def lab_quantities(text: str) -> set[tuple[float, str]]:
    """{(value, unit code)} for every number with a lab unit (concentration, volume, mass,
    amount, length, weight, fold): what a chat answer must not invent."""
    return {(value, code) for value, code, _ in _located(normalize(as_units(text)).lower())}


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
