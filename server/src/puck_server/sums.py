"""Sums the model sets up and Puck works out.

The model is good at saying which numbers go together and bad at the arithmetic, and when the answer wasn't in a
lab unit nothing checked it: "The CDC recommends one gallon per person per day, so for a crew of 3 over 90 days
that's about 810 gallons" (2026-12-17; it is 270), and asked about 2 litres a day, "540 gallons" (540 litres,
about 143 gallons). The lab calculators (labcalc, weighing, density) only cover lab maths.

So the model writes the sum and this works it out: "[= 1 * 3 * 90] gallons" is said "270 gallons". What can't be
worked out is never said: the sentence carries FAILED, and the brain drops it.

**This does arithmetic and nothing else: it never changes units.** It did, for one night, and an audit found that
"[= 50 ng to ug]" was said as fifty million micrograms -- the regex read "50 n" as the sum and "g" as the unit --
and that "[= 100 C to F] degrees Celsius" was said as "212 degrees Celsius". A unit written beside a number is
the one thing a bench assistant must never get wrong, and a pattern over the model's free text is no way to be
sure of it. A sum whose text asks for other units is refused, so the sentence is dropped rather than guessed at.
Puck says "540 litres" and stops there; what it is in gallons comes from a page or not at all.
"""

import ast
import logging
import math
import operator
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

log = logging.getLogger(__name__)

# A sum as the model writes it, and the start of one still on its way (the stream comes in pieces).
MARK = re.compile(r"\[=\s*([^\[\]\n]{0,200}?)\s*\]")
_OPEN = re.compile(r"\[(?:=[^\[\]\n]*)?$")
MOST = 200                      # characters of a sum; past this it is not one
FAILED = "\ue001"               # put where a sum was that couldn't be worked out: the sentence isn't said

# A sum is arithmetic and nothing else. "to", "into", "as" or "in" between words is the model asking for other
# units ("50 ng to ug", "100 nL to mL", "37 C as K"), which is refused outright -- no table of unit names to be
# incomplete, and no pattern that can read "50 n" as the sum and "g" as the unit. None of the sums the box really
# writes contains one of these words ("1 * 3 * 90", "2 liters per day * 3 * 90", "ceil(500 / 96)").
_ASKS_FOR_UNITS = re.compile(r"\b(?:to|into|as|in)\b", re.I)

# How much of its kind's base unit each is worth. Used ONLY to check a conversion the model made in its own prose
# -- never to make one. Cutting the sums' conversions sent the box back to doing them in words: "...is 540 liters.
# That's 47.55 gallons" (2026-12-18; it is 142.7). A sentence that says one amount is another, in units of the same
# kind, is checked against this, and dropped if it disagrees. Exact where there is a definition.
_GALLON = 3.785411784
_WORTH: dict[str, float] = {}


def _worth(factor: float, *names: str) -> None:
    for name in names:
        _WORTH[name] = factor


_worth(1.0, "l", "liter", "liters", "litre", "litres")
_worth(1e-3, "ml", "milliliter", "milliliters", "millilitre", "millilitres")
_worth(1e-6, "ul", "µl", "μl", "microliter", "microliters", "microlitre", "microlitres")
_worth(1e-9, "nl", "nanoliter", "nanoliters", "nanolitre", "nanolitres")
_worth(_GALLON, "gal", "gallon", "gallons")
_worth(_GALLON / 4, "qt", "quart", "quarts")
_worth(_GALLON / 8, "pt", "pint", "pints")
_worth(_GALLON / 16, "cup", "cups")
_worth(_GALLON / 128, "fl oz", "fluid ounce", "fluid ounces")
_worth(1000.0, "kg", "kilogram", "kilograms")
_worth(1.0, "g", "gram", "grams")
_worth(1e-3, "mg", "milligram", "milligrams")
_worth(1e-6, "ug", "µg", "μg", "microgram", "micrograms")
_worth(1e-9, "ng", "nanogram", "nanograms")
_worth(1e-12, "pg", "picogram", "picograms")
_worth(453.59237, "lb", "lbs", "pound", "pounds")
_worth(453.59237 / 16, "oz", "ounce", "ounces")
_worth(1000.0, "km", "kilometer", "kilometers", "kilometre", "kilometres")
_worth(1.0, "m", "meter", "meters", "metre", "metres")
_worth(0.01, "cm", "centimeter", "centimeters", "centimetre", "centimetres")
_worth(1e-3, "mm", "millimeter", "millimeters", "millimetre", "millimetres")
_worth(1e-6, "um", "µm", "μm", "micrometer", "micrometers", "micron", "microns")
_worth(1e-9, "nm", "nanometer", "nanometers", "nanometre", "nanometres")
_worth(1609.344, "mi", "mile", "miles")
_worth(0.9144, "yd", "yard", "yards")
_worth(0.3048, "ft", "foot", "feet")
_worth(0.0254, "inch", "inches")
_worth(1.0, "s", "sec", "secs", "second", "seconds")
_worth(60.0, "min", "mins", "minute", "minutes")
_worth(3600.0, "h", "hr", "hrs", "hour", "hours")
_worth(86400.0, "day", "days")
_worth(604800.0, "week", "weeks")
# "...is 540 liters. That's 47.55 gallons": one amount given again in other units. Only these joins, never a bare
# "or" or a bare comma: "use 200 milliliters of stock, or 1.8 liters of diluent" is two different amounts.
_AN_AMOUNT = r"-?\d[\d,]*(?:\.\d+)?"
_A_UNIT_SAID = r"[a-zµμ]+(?: ounces?)?"
_PER_IT = rf"(?:\s*(?:/|per\b)\s*(?:{_AN_AMOUNT}\s*)?[a-zµμ]+)?"   # what it is per: compared below (_PER_WHAT)
_ROUGHLY = r"(?:about|roughly|around|approximately|nearly|almost|just (?:over|under))"
_AGAIN_AS = (
    re.compile(rf"(?<![\d,.])(?P<a>{_AN_AMOUNT})\s*(?P<ua>{_A_UNIT_SAID})\b[^.!?]{{0,30}}?"
               r"(?:,?\s*(?:which is|that is|that'?s|i\.e\.,?|equals?|=)\s*|\.\s+(?:that'?s|which is|i\.e\.,?)\s*)"
               rf"(?:{_ROUGHLY} )?(?P<b>{_AN_AMOUNT})\s*(?P<ub>{_A_UNIT_SAID})\b", re.I),
    # "540 liters, roughly 47.55 gallons", "540 liters, so about...", "540 liters so about...": the same amount
    # again only where it follows the unit at once. "200 mL of stock, about 1.8 L of diluent" is two amounts.
    re.compile(rf"(?<![\d,.])(?P<a>{_AN_AMOUNT})\s*(?P<ua>{_A_UNIT_SAID})\b{_PER_IT}(?:,\s*(?:so\s+)?|\s+so\s+)"
               rf"{_ROUGHLY}\s+(?P<b>{_AN_AMOUNT})\s*(?P<ub>{_A_UNIT_SAID})\b", re.I),
    # "A 25 kilogram sack is about 25 pounds" (it is 55): two words at most between the amount and the "is".
    re.compile(rf"(?<![\d,.])(?P<a>{_AN_AMOUNT})\s*(?P<ua>{_A_UNIT_SAID})\b(?:\s+[a-z]+){{0,2}}\s+is\s+{_ROUGHLY}\s+"
               rf"(?P<b>{_AN_AMOUNT})\s*(?P<ub>{_A_UNIT_SAID})\b", re.I),
    # "540 liters (about 47.55 gallons)": brackets that hold the amount and nothing else. "1 L (500 mL per
    # flask)" is a share of it, not the same amount, and is left alone.
    re.compile(rf"(?<![\d,.])(?P<a>{_AN_AMOUNT})\s*(?P<ua>{_A_UNIT_SAID}){_PER_IT}\s*\(\s*(?:~\s*|{_ROUGHLY}\s+|or\s+)?"
               rf"(?P<b>{_AN_AMOUNT})\s*(?P<ub>{_A_UNIT_SAID}){_PER_IT}\s*\)", re.I),
)
CONVERSION_IS_WRONG = "\ue002"   # put where one was: the sentence is not said


# What an amount is per, right behind it: "50 micrograms per milliliter", "30 g per 500 mL".
_PER_WHAT = re.compile(rf"\s*(?:/|per\b)\s*(?P<n>{_AN_AMOUNT})?\s*(?P<u>[a-zµμ]+)", re.I)


def conversion_checks_out(text: str) -> bool:
    """False when the text says an amount is another amount, in units of the same kind, and the two do not agree."""
    for m in (m for pattern in _AGAIN_AS for m in pattern.finditer(text)):
        ua, ub = m["ua"].lower(), m["ub"].lower()
        if ua not in _WORTH or ub not in _WORTH:
            continue
        if _UNIT_KIND.get(ua) and _UNIT_KIND.get(ua) != _UNIT_KIND.get(ub):
            continue
        size_a, size_b = _WORTH[ua], _WORTH[ub]
        per_a, per_b = _PER_WHAT.match(text, m.end("ua")), _PER_WHAT.match(text, m.end("ub"))
        if bool(per_a) != bool(per_b):
            continue   # a strength and an amount: "15 g per liter, which is 7.5 grams for your bottle"
        if per_a:   # "50 micrograms per milliliter, which is 50 milligrams per liter": the same strength
            xa, xb = per_a["u"].lower(), per_b["u"].lower()
            if xa != xb and (xa not in _WORTH or xb not in _WORTH or _UNIT_KIND.get(xa) != _UNIT_KIND.get(xb)):
                continue
            each_a = float((per_a["n"] or "1").replace(",", "")) * _WORTH.get(xa, 1.0)
            each_b = float((per_b["n"] or "1").replace(",", "")) * _WORTH.get(xb, 1.0)
            if ua == ub and each_a == each_b:
                # Both sides in the same unit, per the same amount: nothing was converted, so the second is another
                # strength -- the other antibiotic, half of it, the middle of a range -- and no claim about the
                # first. "50 mg/L, twice the usual, which is 25 mg/L" was dropped as a wrong conversion (an audit).
                continue
            size_a /= each_a or math.inf
            size_b /= each_b or math.inf
        elif ua == ub:
            continue   # the same unit and nothing it is per: one amount written again as itself says nothing
        a = float(m["a"].replace(",", "")) * size_a
        b = float(m["b"].replace(",", "")) * size_b
        if abs(a - b) > 0.01 * max(abs(a), abs(b)):
            log.warning("the model's own conversion is wrong (%s %s is not %s %s, it is %s): not spoken",
                        m["a"], ua, m["b"], ub, spoken(a / size_b) if size_b else "?")
            return False
    return True


# Units of one kind in one sum, which it would add as bare numbers: "2 liters + 500 ml" is 2.5 litres, not 502.
_PREFIXES = ("", "k", "m", "u", "µ", "μ", "n", "p", "c", "d", "h", "da", "kilo", "milli", "micro", "nano", "pico",
             "centi", "deci", "hecto", "deca")
_BASES = {"volume": ("l", "liter", "liters", "litre", "litres"), "mass": ("g", "gram", "grams"),
          "length": ("m", "meter", "meters", "metre", "metres"), "amount": ("mol", "mole", "moles"),
          "time": ("s", "sec", "secs", "second", "seconds")}
_UNIT_KIND: dict[str, str] = {}
for _kind_name, _bases in _BASES.items():
    for _base in _bases:
        for _prefix in _PREFIXES:
            _UNIT_KIND.setdefault(f"{_prefix}{_base}", _kind_name)
for _kind_name, _names in (
        ("volume", "gal gallon gallons qt quart quarts pt pint pints cup cups tbsp tablespoon tablespoons tsp "
                   "teaspoon teaspoons"),
        ("mass", "lb lbs pound pounds oz ounce ounces tonne tonnes ton tons"),
        ("length", "mi mile miles yd yard yards ft foot feet inch inches"),
        ("time", "min mins minute minutes h hr hrs hour hours day days week weeks month months year years"),
        ("temperature", "celsius fahrenheit kelvin kelvins degree degrees")):
    for _name in _names.split():
        _UNIT_KIND[_name] = _kind_name
_A_UNIT = re.compile(r"(?<![\w])(" + "|".join(re.escape(u) for u in sorted(_UNIT_KIND, key=len, reverse=True))
                     + r")(?![\w])", re.I)


def _mixed_units(text: str) -> bool:
    """Two different units of one kind in a sum: it would add them as bare numbers."""
    seen: dict[str, set[str]] = {}
    for m in _A_UNIT.finditer(text):
        unit = m[1].lower()
        seen.setdefault(_UNIT_KIND[unit], set()).add(unit)
    return any(len(units) > 1 for units in seen.values())


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}


def _round(x: float, n: float = 0) -> float:
    """Half up, as it is done by hand: Python's round() makes 2.5 into 2 and 0.125 into 0.12 (audit, 2026-12-19)."""
    places = int(n)
    if not -15 <= places <= 15:
        raise ValueError("too many places")
    try:
        return float(Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
    except InvalidOperation as e:   # (a number too long for that many places)
        raise ValueError("can't round that") from e


_FUNCTIONS = {"round": _round, "ceil": math.ceil, "floor": math.floor, "sqrt": math.sqrt, "abs": abs,
              "min": min, "max": max, "log10": math.log10, "ln": math.log, "log": math.log10, "exp": math.exp,
              "pct": lambda share: share / 100}      # what "10%" is read as
# A sum with a number said in words is refused, not read: the words between the numbers are dropped as what they
# count ("3 people * 90 days"), and that dropped "million" from "[= 1.5 million / 3]" (said as 0.5 cells), "half"
# from "[= half of 250] milliliters" (said as 250) and "squared" from "[= pi * 4.5 squared]" (audit, 2026-12-19).
_SAID_IN_WORDS = re.compile(
    r"\b(?:half|halves|quarters?|thirds?|twice|thrice|double|triple|dozens?|hundreds?|thousands?|millions?|billions?|"
    r"trillions?|squared|cubed|point|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b",
    re.I)
_CONSTANTS = {"pi": math.pi}
_WORDS = [(re.compile(p, re.I), r) for p, r in (
    (r"(?<=\d),(?=\d{3}\b)", ""),            # 1,000
    (r"[×✕✖·∙⋅]", "*"), (r"÷", "/"), (r"[−–—]", "-"), (r"\^", "**"),
    (r"\bdivided by\b", "/"), (r"\bmultiplied by\b", "*"), (r"\btimes\b", "*"), (r"\bplus\b", "+"),
    (r"\bminus\b", "-"), (r"\bover\b", "/"), (r"(?<=\d)\s*x\s*(?=[\d(])", " * "),
    (r"(\d+(?:\.\d+)?)\s*(?:%|percent\b)", r"pct(\1)"), (r"(?<=\))\s*of\b", " *"),
    (r"\bper\s+[a-z]+\b", ""),                # "2 liters per day * 3 * 90": the rate's "per day" is the sum's business
)]


def _is_share(node: ast.AST) -> bool:
    """"10%", or "5% + 10%"."""
    if isinstance(node, ast.UnaryOp):
        return _is_share(node.operand)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
        return _is_share(node.left) and _is_share(node.right)
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "pct"


def _value(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _value(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in _CONSTANTS:
        return _CONSTANTS[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _value(node.operand)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _value(node.left), _value(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 64 or abs(a) > 1e6):
            raise ValueError("too big a power")
        if isinstance(node.op, (ast.Add, ast.Sub)) and _is_share(node.left) != _is_share(node.right):
            # "480 + 10%" is a tenth of the 480 on top, as on any calculator: it came to 480.1 (2026-12-22)
            if _is_share(node.left):
                raise ValueError("a share of what?")
            b *= a
        return float(_OPS[type(node.op)](a, b))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS \
            and not node.keywords and 1 <= len(node.args) <= 4:
        return float(_FUNCTIONS[node.func.id](*(_value(a) for a in node.args)))
    raise ValueError(f"not arithmetic: {ast.dump(node)[:60]}")


def _prepared(text: str) -> str | None:
    """The sum as Python reads it ('15% of 240' as '(15/100) * 240'), or None when it is no sum this may work out."""
    if _SAID_IN_WORDS.search(text):
        return None
    s = text.strip()
    for pattern, repl in _WORDS:
        s = pattern.sub(repl, s)
    # Words left between the numbers are what they count ("3 people * 90 days"); the numbers and the signs are the sum.
    s = re.sub(r"\b(?!(?:" + "|".join([*_FUNCTIONS, *_CONSTANTS]) + r")\b)[a-z][a-z'µμ°]*\b", " ", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    if not s or len(s) > MOST or not re.search(r"\d", s) or re.search(r"[^\d\s.+\-*/%()a-z,]", s, re.I):
        return None
    return s


def evaluate(text: str) -> float | None:
    """The value of a sum of numbers ('3 * 90', '15% of 240' as '0.15 * 240'), or None."""
    s = _prepared(text)
    if s is None:
        return None
    try:
        value = _value(ast.parse(s, mode="eval"))
    except (SyntaxError, ValueError, TypeError, ArithmeticError, RecursionError):
        return None
    if not math.isfinite(value) or abs(value) > 1e15:
        return None
    return value


def _small_whole(node: ast.AST) -> bool:
    while isinstance(node, ast.UnaryOp):
        node = node.operand
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool) \
        and float(node.value).is_integer() and abs(node.value) <= 15


def made_of(text: str) -> list[float] | None:
    """The numbers a sum is made of: what had to come from somewhere. Not an exponent ("10^9", "4.5^2") and not the
    places round() keeps, which are how it is written rather than what it is about. None for no sum."""
    read = _numbers_of(text)
    return None if read is None else [float(place.value) for place in read[1]]


def with_numbers(text: str, numbers: list[float]) -> float | None:
    """What the same sum comes to with other numbers in it, in the order made_of gives them; None if it can't be."""
    read = _numbers_of(text)
    if read is None or len(read[1]) != len(numbers):
        return None
    for place, n in zip(read[1], numbers):
        place.value = n
    try:
        return _value(read[0])
    except (ValueError, TypeError, ArithmeticError, RecursionError):
        return None


def _numbers_of(text: str) -> tuple[ast.Expression, list[ast.Constant]] | None:
    s = _prepared(text)
    if s is None:
        return None
    try:
        tree = ast.parse(s, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        return None
    found: list[ast.Constant] = []

    def walk(node: ast.AST) -> None:
        if isinstance(node, ast.Expression):
            walk(node.body)
        elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            found.append(node)
        elif isinstance(node, ast.UnaryOp):
            walk(node.operand)
        elif isinstance(node, ast.BinOp):
            walk(node.left)
            if not (isinstance(node.op, ast.Pow) and _small_whole(node.right)):
                walk(node.right)
        elif isinstance(node, ast.Call):
            for i, arg in enumerate(node.args):
                if not (isinstance(node.func, ast.Name) and node.func.id == "round" and i == 1):
                    walk(arg)

    try:
        walk(tree)
    except RecursionError:
        return None
    return tree, found


# Numbers a sum may use without anyone having said them: a minute, an hour, a day. Powers of ten are allowed too,
# and so is any number they gave in another unit's size (250 mL is 0.25 in litres, 10 mM is 0.010 molar).
_ALWAYS_GIVEN = (60.0, 24.0, 3600.0)


def _ten_to_the(x: float) -> bool:
    k = round(math.log10(x))
    return abs(k) <= 15 and abs(x - 10.0 ** k) <= 1e-9 * 10.0 ** k


def is_given(x: float, given: set[float]) -> bool:
    """Was `x` given, as it is or scaled by a power of ten? (The lab-maths rule in tiiny_brain: a sum made of a
    number nobody gave -- a molar mass from the model's own memory -- vouches for nothing.)"""
    x = abs(x)
    if x == 0 or not math.isfinite(x) or _ten_to_the(x) or any(abs(x - n) <= 1e-9 * n for n in _ALWAYS_GIVEN):
        return True
    for g in given:
        g = abs(g)
        if g == 0 or not math.isfinite(g):
            continue
        ratio = x / g
        if not math.isfinite(ratio) or ratio <= 0:
            continue
        k = round(math.log10(ratio))
        if abs(k) <= 15 and abs(ratio - 10.0 ** k) <= 1e-6 * 10.0 ** k:
            return True
    return False


def spoken(value: float) -> str:
    """A worked-out number as it is said: whole numbers whole, others to four figures (142.65 -> 142.7, 2.715,
    0.3333), no exponents. Thousands are grouped, because the voice reads 604,800 as a number and 604800 as
    something to spell; the guards read both the same (quickparse.lab_quantities)."""
    if value == 0:
        return "0"
    # Below a half, "whole" would mean zero, and a nanolitre is not none: an audit had "[= 1 / 10000000000]
    # liters" said as "0 liters" (2026-12-18).
    if abs(value) >= 0.5 and abs(value - round(value)) <= 1e-9 * abs(value):
        return f"{int(round(value)):,}"
    if abs(value) >= 1000:
        return f"{int(round(value)):,}"
    decimals = max(0, 3 - math.floor(math.log10(abs(value))))
    out = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
    return out if out not in ("", "-", "-0") else "0"


_NUMBER_WORD = (r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
                r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
                r"thousand|million|billion|point|half)")
_SAID_NUMBER = rf"(?:-?\d[\d,]*(?:\.\d+)?|{_NUMBER_WORD}(?:[\s-]+(?:and[\s-]+)?(?:a[\s-]+)?{_NUMBER_WORD})*)"
# The model saying the result itself as well, right after the sum: "[= 17 * 23] three hundred ninety-one", "[= 5.43 / 2]
# which is 2.715" (both seen on the box, 2026-12-18). With nothing but a space between, only a number written in WORDS
# counts as a restatement: "[= 100 / 50] 2 mL tubes" is two 2 mL tubes, and taking the 2 away left "2 mL tubes", which
# is a tube size standing in for a count (an audit found that, 2026-12-18).
# ("is" too: "[= 0.15 * 240] is 36." was said "36 is 36.", 2026-12-19. Only the same number goes, as with every join.)
_SAID_AGAIN = re.compile(rf"^(?:(?P<join>\s*(?:[,—–:(]\s*|\s-\s|\s+(?:which is|that is|that's|is|or|i\.e\.,?|=|equals|so)\s+))"
                         rf"(?:about |roughly |around |approximately |exactly )?(?P<n>{_SAID_NUMBER})"
                         rf"|\s+(?P<words>{_NUMBER_WORD}(?:[\s-]+(?:and[\s-]+)?(?:a[\s-]+)?{_NUMBER_WORD})*)"
                         # ...or in digits, as the last thing in the sentence: "That's [= 0.15 * 240] 36." was said "36
                         # 36" (2026-12-19). Not when anything follows: "[= 100 / 50] 2 mL tubes" is two 2 mL tubes.
                         # (A full stop with a digit after it is a decimal point: backed off to "37", the ".5" of
                         # "37.5" passed for the end, and "[= 0.15 * 250] 37.5 µL" was said "37.5.5". An audit.)
                         r"|\s+(?P<digits>-?\d[\d,]*(?:\.\d+)?)(?=\s*(?:[.!?;](?!\d)|$)))\b", re.I)
_SAID_BEFORE = re.compile(rf"(?P<n>{_SAID_NUMBER})\s*(?:,|which is|i\.e\.,?|or|=)?\s*$", re.I)


def _as_number(said: str) -> float | None:
    from .quickparse import normalize   # (number words to digits; quickparse is big, and this is rarely needed)
    t = said.replace(",", "") if re.match(r"-?\d", said) else normalize(said)
    t = re.sub(r"(\d+) and a half", lambda m: str(int(m[1]) + 0.5), t)
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*", t)
    return float(m[1]) if m else None


def _same(said: str | None, value: float) -> bool:
    """Is `said` the same number as `value`, allowing only for how the model wrote it ("142.7" for 142.65)? A one
    percent tolerance deleted a number they had really said: "Use 815, or [= 3 * 270] in total" became "Use 810 in
    total" (2026-12-18)."""
    if not said:
        return False
    said = said.strip().rstrip(",")
    n = _as_number(said)
    if n is None:
        return False
    decimals = len(said.split(".")[1]) if re.fullmatch(r"-?[\d,]+\.\d+", said) else 0
    return abs(n - value) <= max(abs(value) * 1e-9, 0.5 * 10 ** -decimals)


def work_out(inside: str) -> str | None:
    """What '[= inside]' is said as, or None when it isn't arithmetic this may do."""
    text = inside.strip()
    if _ASKS_FOR_UNITS.search(text):
        return None      # a change of units: never done here (see the note at the top)
    if _mixed_units(text):
        return None      # "2 liters + 500 ml" would be added as bare numbers: 502, not 2.5
    value = evaluate(text)
    return None if value is None else spoken(value)


def work_out_in(sentence: str, worked: list[float] | None = None, inputs: list[str] | None = None) -> str:
    """A sentence with every sum in it worked out; FAILED in it if one couldn't be, or one was left unfinished.
    `worked` gets the values, so a number the guard sees can be told apart from one the model made up, and
    `inputs` each sum as it was written (made_of), in the same order."""
    out, pos = "", 0
    for m in MARK.finditer(sentence):
        if m.start() < pos:
            continue
        before, after = sentence[pos:m.start()], sentence[m.end():]
        said = work_out(m[1])
        if said is None:
            log.warning("a sum the model wrote can't be worked out: %r", m[0][:80])
            return out + before + FAILED
        value = _as_number(said)
        log.info("worked out %s = %s", m[0][:80], said)
        pos = m.end()
        if value is not None:
            if worked is not None:
                worked.append(value)
            if inputs is not None:
                inputs.append(m[1])
            if (again := _SAID_AGAIN.match(after)) and _same(again["n"] or again["words"] or again["digits"], value):
                pos = m.end() + again.end()          # its own copy of the result goes, ours stays
            if (again := _SAID_BEFORE.search(before)) and _same(again["n"], value):
                before = before[:again.start()]
        out += before + said
    out += sentence[pos:]
    if "[=" in out:   # one that never closed: the stream ended or the model forgot the bracket
        log.warning("a sum the model began was never finished: %r", out[out.index("[="):][:80])
        out = out[:out.index("[=")] + FAILED
    return out


def really_worked_out(worked: list[float], inputs: list[str]) -> list[float]:
    """The values that aren't already in their own sum: "[= 1500] psi" is a number the model gave."""
    return [v for v, made_of in zip(worked, inputs)
            if not any(_same(n, v) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", made_of))]


def only_a_number(sentence: str) -> bool:
    """"5.208": a number on its own. After an answer ("You'd need six plates. [= 500 / 96]") it says nothing; as the
    whole of one, it is the answer."""
    return bool(re.fullmatch(r"\W*-?[\d.,]+\W*", sentence))


def has_sum(text: str) -> bool:
    return "[=" in text
