"""The periodic table, and the molar mass of anything you can write a formula for.

A catalogue of every known compound isn't a thing anyone can keep on a bench: the CAS registry is
hundreds of millions of substances and is licensed, not published. A formula is better anyway. Give this
the formula and it weighs it exactly, from the standard atomic weights: MgSO4.7H2O is 246.47 grams per
mole whether or not anybody has written that down before.

Every weight here is the abridged standard atomic weight published by IUPAC's Commission on Isotopic
Abundances and Atomic Weights, "Abridged Standard Atomic Weights 2024" (ciaaw.org/abridged-atomic-weights.htm).
Not one of them is typed from anybody's memory: both that table and PubChem's periodic table
(pubchem.ncbi.nlm.nih.gov/rest/pug/periodictable/CSV, which is the NIH's) were read, and they agree on all
84 elements that have a standard atomic weight, each to the coarser of the two precisions. Element names are
PubChem's. tests/test_elements.py holds both sources, word for word, and fails if this table ever drifts from
them; it also weighs 95 reagents out of molar_masses.py from their formulas and checks each against the
weight on the bottle, which is a third check, by chemistry rather than by transcription.

The 34 elements with no stable isotope have no standard atomic weight at all. What is kept for them is
PubChem's mass for the most stable isotope, marked unstable: Puck says there isn't one rather than reading
it out as a weight, and weigh() refuses a formula that contains one.
"""

import logging
import re
from typing import NamedTuple

log = logging.getLogger(__name__)


class Element(NamedTuple):
    number: int
    symbol: str
    name: str
    weight: float
    stable: bool = True   # False: no stable isotope, so `weight` is a mass number, not an atomic weight


def _e(number, symbol, name, weight, stable=True):
    return Element(number, symbol, name, weight, stable)


ELEMENTS: tuple[Element, ...] = (
    _e(1, "H", "hydrogen", 1.0080), _e(2, "He", "helium", 4.0026), _e(3, "Li", "lithium", 6.94),
    _e(4, "Be", "beryllium", 9.0122), _e(5, "B", "boron", 10.81), _e(6, "C", "carbon", 12.011),
    _e(7, "N", "nitrogen", 14.007), _e(8, "O", "oxygen", 15.999), _e(9, "F", "fluorine", 18.998),
    _e(10, "Ne", "neon", 20.180), _e(11, "Na", "sodium", 22.990), _e(12, "Mg", "magnesium", 24.305),
    _e(13, "Al", "aluminum", 26.982), _e(14, "Si", "silicon", 28.085), _e(15, "P", "phosphorus", 30.974),
    _e(16, "S", "sulfur", 32.06), _e(17, "Cl", "chlorine", 35.45), _e(18, "Ar", "argon", 39.95),
    _e(19, "K", "potassium", 39.098), _e(20, "Ca", "calcium", 40.078), _e(21, "Sc", "scandium", 44.956),
    _e(22, "Ti", "titanium", 47.867), _e(23, "V", "vanadium", 50.942), _e(24, "Cr", "chromium", 51.996),
    _e(25, "Mn", "manganese", 54.938), _e(26, "Fe", "iron", 55.845), _e(27, "Co", "cobalt", 58.933),
    _e(28, "Ni", "nickel", 58.693), _e(29, "Cu", "copper", 63.546), _e(30, "Zn", "zinc", 65.38),
    _e(31, "Ga", "gallium", 69.723), _e(32, "Ge", "germanium", 72.630), _e(33, "As", "arsenic", 74.922),
    _e(34, "Se", "selenium", 78.971), _e(35, "Br", "bromine", 79.904), _e(36, "Kr", "krypton", 83.798),
    _e(37, "Rb", "rubidium", 85.468), _e(38, "Sr", "strontium", 87.62), _e(39, "Y", "yttrium", 88.906),
    _e(40, "Zr", "zirconium", 91.222), _e(41, "Nb", "niobium", 92.906), _e(42, "Mo", "molybdenum", 95.95),
    _e(43, "Tc", "technetium", 96.90636, False), _e(44, "Ru", "ruthenium", 101.07), _e(45, "Rh", "rhodium", 102.91),
    _e(46, "Pd", "palladium", 106.42), _e(47, "Ag", "silver", 107.87), _e(48, "Cd", "cadmium", 112.41),
    _e(49, "In", "indium", 114.82), _e(50, "Sn", "tin", 118.71), _e(51, "Sb", "antimony", 121.76),
    _e(52, "Te", "tellurium", 127.60), _e(53, "I", "iodine", 126.90), _e(54, "Xe", "xenon", 131.29),
    _e(55, "Cs", "cesium", 132.91), _e(56, "Ba", "barium", 137.33), _e(57, "La", "lanthanum", 138.91),
    _e(58, "Ce", "cerium", 140.12), _e(59, "Pr", "praseodymium", 140.91), _e(60, "Nd", "neodymium", 144.24),
    _e(61, "Pm", "promethium", 144.91276, False), _e(62, "Sm", "samarium", 150.36), _e(63, "Eu", "europium", 151.96),
    _e(64, "Gd", "gadolinium", 157.25), _e(65, "Tb", "terbium", 158.93), _e(66, "Dy", "dysprosium", 162.50),
    _e(67, "Ho", "holmium", 164.93), _e(68, "Er", "erbium", 167.26), _e(69, "Tm", "thulium", 168.93),
    _e(70, "Yb", "ytterbium", 173.05), _e(71, "Lu", "lutetium", 174.97), _e(72, "Hf", "hafnium", 178.49),
    _e(73, "Ta", "tantalum", 180.95), _e(74, "W", "tungsten", 183.84), _e(75, "Re", "rhenium", 186.21),
    _e(76, "Os", "osmium", 190.23), _e(77, "Ir", "iridium", 192.22), _e(78, "Pt", "platinum", 195.08),
    _e(79, "Au", "gold", 196.97), _e(80, "Hg", "mercury", 200.59), _e(81, "Tl", "thallium", 204.38),
    _e(82, "Pb", "lead", 207.2), _e(83, "Bi", "bismuth", 208.98), _e(84, "Po", "polonium", 208.98243, False),
    _e(85, "At", "astatine", 209.98715, False), _e(86, "Rn", "radon", 222.01758, False),
    _e(87, "Fr", "francium", 223.01973, False), _e(88, "Ra", "radium", 226.02541, False),
    _e(89, "Ac", "actinium", 227.02775, False), _e(90, "Th", "thorium", 232.04),
    _e(91, "Pa", "protactinium", 231.04), _e(92, "U", "uranium", 238.03),
    _e(93, "Np", "neptunium", 237.048172, False), _e(94, "Pu", "plutonium", 244.06420, False),
    _e(95, "Am", "americium", 243.061380, False), _e(96, "Cm", "curium", 247.07035, False),
    _e(97, "Bk", "berkelium", 247.07031, False), _e(98, "Cf", "californium", 251.07959, False),
    _e(99, "Es", "einsteinium", 252.0830, False), _e(100, "Fm", "fermium", 257.09511, False),
    _e(101, "Md", "mendelevium", 258.09843, False), _e(102, "No", "nobelium", 259.10100, False),
    _e(103, "Lr", "lawrencium", 266.120, False), _e(104, "Rf", "rutherfordium", 267.122, False),
    _e(105, "Db", "dubnium", 268.126, False), _e(106, "Sg", "seaborgium", 269.128, False),
    _e(107, "Bh", "bohrium", 270.133, False), _e(108, "Hs", "hassium", 269.1336, False),
    _e(109, "Mt", "meitnerium", 277.154, False), _e(110, "Ds", "darmstadtium", 282.166, False),
    _e(111, "Rg", "roentgenium", 282.169, False), _e(112, "Cn", "copernicium", 286.179, False),
    _e(113, "Nh", "nihonium", 286.182, False), _e(114, "Fl", "flerovium", 290.192, False),
    _e(115, "Mc", "moscovium", 290.196, False), _e(116, "Lv", "livermorium", 293.205, False),
    _e(117, "Ts", "tennessine", 294.211, False), _e(118, "Og", "oganesson", 295.216, False),
)
BY_SYMBOL = {e.symbol: e for e in ELEMENTS}
BY_NAME = {e.name: e for e in ELEMENTS}
# The names above are PubChem's, which are the American spellings. The others a bench or a recognizer uses:
BY_NAME |= {"aluminium": BY_SYMBOL["Al"], "caesium": BY_SYMBOL["Cs"], "sulphur": BY_SYMBOL["S"],
            "wolfram": BY_SYMBOL["W"], "natrium": BY_SYMBOL["Na"], "kalium": BY_SYMBOL["K"]}


class Formula(NamedTuple):
    counts: dict[str, float]   # symbol -> how many atoms
    mass: float                # g/mol


class FormulaError(ValueError):
    """Not a formula, or not one this can weigh."""


# A formula as it is written on a bottle: Ca(NO3)2, CuSO4·5H2O, MgSO4.7H2O, Na2HPO4*2H2O.
_DOT = re.compile(r"[·⋅∙•.*]")
_PART = re.compile(r"([A-Z][a-z]?)(\d+(?:\.\d+)?)?|(\()|(\))(\d+(?:\.\d+)?)?")
_LOOKS_LIKE = re.compile(r"^\d*[A-Z(][A-Za-z0-9()]*$")   # a digit only to lead a hydrate's water: "7H2O"
# PBS, SOC, BHI, CFU, PFU: a buffer, a medium, a count. 1,003 words of the dictionary parse as formulas
# when they are upper-cased, and Puck gave every one of them a molar mass. A formula writes its elements
# as a capital and a small letter, so all capitals and no digit is an abbreviation, not a compound.
_AN_ABBREVIATION = re.compile(r"^[A-Z()]+$")
# "SO4 2-" with the minus lost: the charge becomes a subscript, and sulfate weighs 704 instead of 96.
_LOOSE_DIGITS = re.compile(r"\d\s+\d")
MOST_ATOMS = 10000


def _piece(text: str) -> dict[str, float]:
    """One formula without any dot: Ca(NO3)2 -> {Ca: 1, N: 2, O: 6}."""
    counts: dict[str, float] = {}
    stack: list[dict[str, float]] = [counts]
    at = 0
    for m in _PART.finditer(text):
        if m.start() != at:
            raise FormulaError(f"I can't read {text!r}")
        at = m.end()
        symbol, number, opened, closed, after = m.groups()
        if opened:
            stack.append({})
        elif closed:
            if len(stack) == 1:
                raise FormulaError(f"a bracket closes nothing in {text!r}")
            inner, times = stack.pop(), float(after or 1)
            if times == 0:
                raise FormulaError(f"none of a group is not a formula ({text!r})")
            for s, n in inner.items():
                stack[-1][s] = stack[-1].get(s, 0) + n * times
        else:
            if symbol not in BY_SYMBOL:
                raise FormulaError(f"{symbol} isn't an element")
            if number is not None and float(number) == 0:
                raise FormulaError(f"none of an element is not a formula ({text!r})")
            stack[-1][symbol] = stack[-1].get(symbol, 0) + float(number or 1)
    if at != len(text):
        raise FormulaError(f"I can't read {text!r}")
    if len(stack) != 1:
        raise FormulaError(f"a bracket is left open in {text!r}")
    return counts


def weigh(formula: str) -> Formula:
    """The molar mass of a written formula, raising FormulaError when it isn't one."""
    if _LOOSE_DIGITS.search(formula):
        raise FormulaError(f"a number stands on its own in {formula!r}")   # a charge with its sign lost
    text = formula.strip().replace(" ", "")
    if not text:
        raise FormulaError("nothing to weigh")
    counts: dict[str, float] = {}
    for at_part, part in enumerate(_DOT.split(text)):
        if not part:
            raise FormulaError(f"I can't read {formula!r}")
        times = 1.0
        # "7H2O", the water of a hydrate. Only after the dot: "15NH4Cl" is nitrogen-15 ammonium chloride,
        # a real bottle, and reading the 15 as a multiplier made it weigh 802 instead of 53.5.
        if (lead := re.match(r"^(\d+)(?=[A-Z(])", part)) and at_part:
            times, part = float(lead[1]), part[lead.end():]
        for symbol, n in _piece(part).items():
            counts[symbol] = counts.get(symbol, 0) + n * times
    if not counts:
        raise FormulaError(f"I can't read {formula!r}")
    if sum(counts.values()) > MOST_ATOMS:
        raise FormulaError("that formula is too big to be a reagent")
    unstable = [s for s in counts if not BY_SYMBOL[s].stable]
    if unstable:
        raise FormulaError(f"{BY_SYMBOL[unstable[0]].name} has no standard atomic weight")
    return Formula(counts, sum(BY_SYMBOL[s].weight * n for s, n in counts.items()))


# Nobody says brackets or dots: Ca(OH)2 arrives as "CaOH2", which weighed 58.09 as it stood, and CuSO4.5H2O as
# "CuSO45H2O", with 46 oxygen in it (2026-12-22). What comes in twos and threes in a formula, in brackets:
_SINGLY_CHARGED = r"CH3COO|C2H3O2|H2PO4|HCO3|HSO4|NO3|ClO4"
_LOST_BRACKETS = re.compile(rf"({_SINGLY_CHARGED}|HPO4|PO4|SO4|CO3|NH[234]|OH|(?<=Fe)CN)(\d+)")
_LOST_DOT = re.compile(r"(?:(?<=[A-Za-z)])(?:[2-9]|\d{2,}?)|(?<=COO)|(?<=COONa)|(?<=COOK))([2-9]|1\d)H2O$")
_WATER_APART = re.compile(r"(?<=[A-Za-z\d)]) ([1-9]|1\d) ?H2O$")     # "CH3COONa 3H2O": not three sodium
# "NaH2PO42H2O" has one phosphate and two water, "CaH2PO42H2O" two of the one and one of the other
_TWO_OF_THEM = re.compile(rf"^(?!(?:Li|Na|K|NH4)(?![a-z])).*(?:{_SINGLY_CHARGED})$")


def _put_back(formula: str) -> tuple[str, list[str]]:
    """The formula with the brackets and the dot it had lost, and what it then has: "two OH groups", "five water"
    (nothing, when it had lost none). FormulaError when the number after a group can't be how many there are."""
    text, groups, water = formula.replace(" ", ""), [], []
    for salt, m in ((formula, _WATER_APART.search(formula)), (text, _LOST_DOT.search(text))):
        if m and not _DOT.search(text) and not _TWO_OF_THEM.match(salt := salt[:m.start(1)].replace(" ", "")):
            text, water = f"{salt}.{m[1]}H2O", [f"{_HOW_MANY.get(int(m[1]), m[1])} water"]

    def bracket(m: re.Match) -> str:
        if m.start() == 0 and m[1] == "OH":
            return m[0]                  # water, the other way round
        if m.start() == 0 and m[1] != "NH4" or m[2] not in ("2", "3", "4", "6"):
            raise FormulaError(f"{m[2]} of {m[1]} in {formula!r}")      # "SO42": a charge with its sign lost
        groups.append(f"{_HOW_MANY[int(m[2])]} {m[1]} groups")
        return f"({m[1]}){m[2]}"
    text = _LOST_BRACKETS.sub(bracket, text)
    return text, groups + water


def looks_like_formula(text: str) -> bool:
    """Whether this could be a formula at all, before trying to weigh it: "NaCl" and "(NH4)2SO4" yes,
    "PBS" no (all capitals and no digit is an abbreviation)."""
    text = text.strip().replace(" ", "")
    if not text or not _DOT.split(text)[0] or _AN_ABBREVIATION.match(text):
        return False
    return all(bool(part) and bool(_LOOKS_LIKE.match(part)) for part in _DOT.split(text))


def composition(counts: dict[str, float]) -> str:
    """"two hydrogen and one oxygen": said back so that a formula heard wrong is heard wrong out loud.
    H20, which is what "H2O" becomes when the O is typed as a zero, weighs 20 and is twenty hydrogen."""
    said = [f"{_HOW_MANY.get(int(n), f'{n:g}') if float(n).is_integer() else f'{n:g}'} {BY_SYMBOL[s].name}"
            for s, n in counts.items()]
    return _and(said)


_HOW_MANY = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight",
             9: "nine", 10: "ten", 11: "eleven", 12: "twelve"}


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# ---- asked out loud -----------------------------------------------------------------------------

_ATOMIC = re.compile(r"\b(?:atomic|relative atomic|standard atomic)\s+(?:weight|mass)\b|\batomic number\b", re.I)
# Not "how much": "How much for PBS?" and "How much ethanol for 100 mL of H2O?" were answered with a
# molar mass, and the second one is a dilution question that needs the calculator after this one.
_MOLAR = re.compile(r"\b(?:molar mass|molecular weight|formula weight|molecular mass|mw|fw)\b", re.I)
_OF = re.compile(r"\b(?:of|for|is)\s+", re.I)
_AN_ARTICLE = re.compile(r"^(?:the|a|an|my|some|pure)\s+", re.I)
MOST_AFTER = 40          # characters of the sentence taken as the thing asked about
NO_STANDARD_WEIGHT = "{name} has no standard atomic weight: it has no stable isotope."


def find(word: str) -> Element | None:
    """An element by name or by symbol. A symbol of one letter only when it was written as one ("of C"),
    since "in", "as", "no" and "be" are words before they are indium, arsenic, nobelium and beryllium."""
    word = word.strip().strip(".?!,")
    if not word:
        return None
    if (e := BY_NAME.get(word.lower())) is not None:
        return e
    if (e := BY_SYMBOL.get(word)) is not None and (len(word) > 1 or word.isupper()):
        return e
    if len(word) > 1 and (e := BY_SYMBOL.get(word.capitalize())) is not None:
        return e
    return None


def _asked_about(text: str) -> list[str]:
    """What each "of", "for" or "is" in the sentence points at. The matches overlap, so every one is
    taken, and one cut off by the length limit is dropped rather than weighed as a stump: a formula cut
    at 40 characters was read out as a number of its own."""
    out = []
    for m in _OF.finditer(text):
        piece = text[m.end():m.end() + MOST_AFTER]
        if len(piece) == MOST_AFTER and not re.match(r"[\s?,.;:!]", text[m.end() + MOST_AFTER:m.end() + MOST_AFTER + 1] or " "):
            continue   # it runs past the end of what we looked at
        piece = re.split(r"[?,;:]", piece)[0].strip().rstrip("?.!,").strip()
        if piece:
            out.append(piece)
    return out


def answer(text: str) -> str | None:
    """The weight of an element or of a written formula, or None when that isn't what was asked."""
    asked = _asked_about(text)
    if not asked:
        return None
    if _ATOMIC.search(text):
        for what in reversed(asked):
            word = _AN_ARTICLE.sub("", what)
            if len(word.split()) != 1:        # "as much as you can tell me" is not an element
                continue
            element = find(word)
            if element is None:
                continue
            if "atomic number" in text.lower():
                return f"{element.name.capitalize()} is element number {element.number}."
            if not element.stable:
                return NO_STANDARD_WEIGHT.format(name=element.name.capitalize())
            return f"{element.name.capitalize()} is {element.weight:g} grams per mole."
        return None
    if not _MOLAR.search(text):
        return None
    for what in reversed(asked):
        if not looks_like_formula(what):
            continue
        try:
            whole, has = _put_back(what)
            weighed = weigh(whole if has else what)
        except FormulaError as e:
            log.info("not a formula (%r): %s", what[:40], e)
            continue
        if has:
            return f"Is that {whole}, with {_and(has)}? Then it's {weighed.mass:.2f} grams per mole."
        if len(weighed.counts) <= 4:   # said back, so a formula heard wrong is heard wrong out loud
            return f"{what}, {composition(weighed.counts)}, is {weighed.mass:.2f} grams per mole."
        return f"{what} is {weighed.mass:.2f} grams per mole."
    return None
