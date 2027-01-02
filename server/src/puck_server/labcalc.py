"""Exact bench calculators the brain calls as tools, so a small model never does the arithmetic.

Every function returns a dict with the numbers plus `say`: a sentence-ready phrase with units in
words, which the model can repeat as is.
"""

import inspect
import logging

from Bio.SeqUtils import MeltingTemp
from Bio.SeqUtils import gc_fraction

log = logging.getLogger(__name__)

_MOLAR = {"M": 1.0, "mM": 1e-3, "uM": 1e-6, "nM": 1e-9, "pM": 1e-12}
_MASS_PER_VOLUME = {"g/L": 1.0, "mg/mL": 1.0, "ug/uL": 1.0, "mg/L": 1e-3, "ug/mL": 1e-3, "ng/uL": 1e-3,
                    "ng/mL": 1e-6}
_FOLD = {"X": 1.0}
_PERCENT = {"%": 1.0}
_VOLUME = {"L": 1.0, "mL": 1e-3, "uL": 1e-6, "nL": 1e-9}
_MASS = {"g": 1.0, "mg": 1e-3, "ug": 1e-6, "ng": 1e-9}
_VOLUME_WORDS = {"L": "liter", "mL": "milliliter", "uL": "microliter", "nL": "nanoliter"}
_ALIASES = {"µM": "uM", "μM": "uM", "µL": "uL", "μL": "uL", "ul": "uL", "ml": "mL", "l": "L",
            "x": "X", "µg/mL": "ug/mL", "ng/µL": "ng/uL", "µg/µL": "ug/uL", "nm": "nM", "um": "uM",
            "mm": "mM", "m": "M", "percent": "%"}
# Spoken names, so an error message never reads a unit code aloud ("you em").
UNIT_WORDS = {"M": "molar", "mM": "millimolar", "uM": "micromolar", "nM": "nanomolar",
              "pM": "picomolar", "g/L": "grams per liter", "mg/mL": "milligrams per milliliter",
              "ug/uL": "micrograms per microliter", "mg/L": "milligrams per liter",
              "ug/mL": "micrograms per milliliter", "ng/uL": "nanograms per microliter",
              "ng/mL": "nanograms per milliliter",
              "X": "X", "%": "percent", "L": "liters", "mL": "milliliters", "uL": "microliters",
              "nL": "nanoliters"}

CONCENTRATION_UNITS = sorted(_MOLAR) + sorted(_MASS_PER_VOLUME) + ["X", "%"]
VOLUME_UNITS = list(_VOLUME)


class CalcError(ValueError):
    """Bad input; the message is safe to read back to the user."""


def _unit(u: str) -> str:
    return _ALIASES.get(u.strip(), u.strip())


def _family(u: str) -> tuple[str, float]:
    for name, table in (("molar", _MOLAR), ("mass", _MASS_PER_VOLUME), ("fold", _FOLD),
                        ("percent", _PERCENT)):
        if u in table:
            return name, table[u]
    raise CalcError("I didn't catch the concentration units. Could you say them again?")


def _word(u: str) -> str:
    return UNIT_WORDS.get(u, "those units")


def fmt(x: float) -> str:
    """Bench-friendly number: three significant figures, no scientific notation."""
    if x == 0:
        return "0"
    r = float(f"{x:.3g}")  # three significant figures (999.9996 -> 1000, not "1e+03")
    if abs(r) >= 1000:
        return f"{r:,.0f}"
    return f"{r:.12f}".rstrip("0").rstrip(".")


def _volume_phrase(x: float, unit: str) -> str:
    """A volume in the unit that keeps the number pipettable: 1 microliter, not 0.001 milliliters;
    100 milliliters, not 0.1 liters."""
    liters = float(f"{x * _VOLUME[unit]:.3g}")  # round first, so 0.999999 L is "1 liter"
    for u in ("L", "mL", "uL"):
        if liters >= _VOLUME[u] * (0.1 if u == "uL" else 1):
            break
    else:
        u = "nL"
    amount = liters / _VOLUME[u]
    return f"{fmt(amount)} {_VOLUME_WORDS[u]}" + ("" if fmt(amount) == "1" else "s")


_TINY_STOCK = ("that needs less than a nanoliter of stock, too little to pipette: make an intermediate "
               "dilution of the stock first, then ask me again with its concentration")


def _liters(x: float, unit: str) -> float:
    return x * _VOLUME[unit]


def _finish(say: str, stock_liters: float) -> str:
    """Never read out an unpipettable volume; warn about a small one."""
    if stock_liters < 1e-9:
        return _TINY_STOCK
    if stock_liters < 0.5e-6:
        say += ". That's under half a microliter of stock, so an intermediate dilution would pipette more accurately"
    return say


def dilution(stock: float, stock_unit: str, final: float, final_unit: str,
             volume: float, volume_unit: str, volume_is: str = "final", assumed: str = "", acid: bool = False) -> dict:
    """C1·V1 = C2·V2. `volume_is` "final": how much stock and diluent make `volume` at the final
    concentration. "stock": they have `volume` of stock; how much diluent brings it to final.
    "diluent": `volume` of diluent is in the tube; how much stock to add to it. `assumed` is said
    first when the question left something to assume ("taking the final as 1X")."""
    su, fu, vu = _unit(stock_unit), _unit(final_unit), _unit(volume_unit)
    s_fam, s_scale = _family(su)
    f_fam, f_scale = _family(fu)
    if s_fam != f_fam:
        need = "a molecular weight"
        if "fold" in (s_fam, f_fam):
            need = "knowing what 1 X is"
        elif {s_fam, f_fam} == {"percent", "mass"}:
            need = "knowing whether that's percent by weight"
        raise CalcError(f"I can't turn {_word(su)} into {_word(fu)} without {need}.")
    if vu not in _VOLUME:
        raise CalcError("I didn't catch the volume units. Could you say them again?")
    if stock <= 0 or final <= 0 or volume <= 0:
        raise CalcError("The concentrations and the volume need to be more than zero.")
    ratio = (final * f_scale) / (stock * s_scale)
    if abs(ratio - 1) < 1e-9:
        ratio = 1.0
    if ratio > 1:
        raise CalcError("The final concentration is higher than the stock, so it can't be made by diluting.")
    if ratio == 1:
        raise CalcError("That's the same concentration as the stock, so there's nothing to dilute.")
    stock_volume, diluent, total, say = _split(volume, vu, ratio, volume_is, acid)
    say = _finish(say, _liters(stock_volume, vu))
    if assumed:
        say = f"{assumed}, {say}"
    return {"stock_volume": stock_volume, "diluent_volume": diluent, "total_volume": total, "unit": vu,
            "dilution_factor": 1 / ratio, "say": say}


def _split(volume: float, vu: str, ratio: float, volume_is: str, acid: bool = False) -> tuple[float, float, float, str]:
    """(stock, diluent, total, what to do) for a dilution to `ratio` (final / stock). acid: a strong one is never poured on (safety.py)."""
    if volume_is == "stock":
        stock_volume, total = volume, volume / ratio
        diluent = total - volume
        say = (f"add your {_volume_phrase(volume, vu)} of stock, slowly, to {_volume_phrase(diluent, vu)} of diluent" if acid else
               f"add {_volume_phrase(diluent, vu)} of diluent to your {_volume_phrase(volume, vu)} of stock") + f", for {_volume_phrase(total, vu)} in total"
    elif volume_is == "diluent":
        diluent, total = volume, volume / (1 - ratio)
        stock_volume = total - volume
        say = (f"add {_volume_phrase(stock_volume, vu)} of stock to your {_volume_phrase(volume, vu)}"
               f" of diluent, for {_volume_phrase(total, vu)} in total")
    elif volume_is == "final":
        stock_volume, total = volume * ratio, volume
        diluent = volume - stock_volume
        say = f"use {_volume_phrase(stock_volume, vu)} of stock, plus {_volume_phrase(diluent, vu)} of diluent"
    else:
        raise CalcError("Is that volume the total you want to make, or the stock you have?")
    return stock_volume, diluent, total, say


def fold_dilution(factor: float, volume: float, volume_unit: str, volume_is: str = "final",
                  ratio_said: str = "", acid: bool = False) -> dict:
    """A dilution by a factor ("10-fold", "1 in 10"): no concentrations needed. `ratio_said` is a
    ratio read as that factor ("1 to 10"), said in the answer so they can check the reading."""
    vu = _unit(volume_unit)
    if vu not in _VOLUME:
        raise CalcError("I didn't catch the volume units. Could you say them again?")
    if volume <= 0:
        raise CalcError("The volume needs to be more than zero.")
    if factor <= 1:
        raise CalcError("A dilution factor needs to be more than 1.")
    stock_volume, diluent, total, say = _split(volume, vu, 1 / factor, volume_is, acid)
    lead = f"taking {ratio_said} as a {fmt(factor)}-fold dilution" if ratio_said else \
        f"for a {fmt(factor)}-fold dilution"
    say = _finish(say, _liters(stock_volume, vu))
    return {"stock_volume": stock_volume, "diluent_volume": diluent, "total_volume": total, "unit": vu,
            "dilution_factor": factor, "say": f"{lead}, {say}"}


def mass_for_solution(molecular_weight: float, concentration: float, concentration_unit: str,
                      volume: float, volume_unit: str, reagent: str = "") -> dict:
    """Grams of a solid (molecular weight in g/mol) for `volume` of a molar solution."""
    cu, vu = _unit(concentration_unit), _unit(volume_unit)
    if cu not in _MOLAR:
        raise CalcError("I need the concentration in a molar unit, such as millimolar.")
    if vu not in _VOLUME:
        raise CalcError("I didn't catch the volume units. Could you say them again?")
    if molecular_weight <= 0 or concentration <= 0 or volume <= 0:
        raise CalcError("The molecular weight, concentration and volume need to be more than zero.")
    grams = concentration * _MOLAR[cu] * volume * _VOLUME[vu] * molecular_weight
    shown = float(f"{grams:.3g}")  # round first: 0.99996 g is "1 gram", not "1,000 milligrams"
    for unit, scale, word in (("g", 1, "gram"), ("mg", 1e-3, "milligram"), ("ug", 1e-6, "microgram")):
        if shown >= scale or unit == "ug":
            amount = grams / scale
            break
    say = _weigh_phrase(grams)
    if reagent and shown >= 1e-6:  # a molar mass from the table: say which, to check the bottle
        say += f", using {reagent}"
    return {"grams": grams, "amount": amount, "unit": unit, "say": say}


def molarity(mass: float, mass_unit: str, volume: float, volume_unit: str, molecular_weight: float | None = None,
             reagent: str = "") -> dict:
    """Molar concentration of `mass` of a solid (molecular weight in g/mol) in `volume`; without a molecular weight,
    its weight per volume."""
    mu = {"µg": "ug", "μg": "ug"}.get(mass_unit.strip(), mass_unit.strip())
    vu = _unit(volume_unit)
    if mu not in _MASS:
        raise CalcError("I didn't catch the mass units. Could you say them again?")
    if vu not in _VOLUME:
        raise CalcError("I didn't catch the volume units. Could you say them again?")
    if mass <= 0 or volume <= 0 or molecular_weight is not None and molecular_weight <= 0:
        raise CalcError("The mass, the volume and the molecular weight need to be more than zero.")
    if molecular_weight is None:
        per_liter = mass * _MASS[mu] / (volume * _VOLUME[vu])   # g/L, the same number as mg/mL
        unit = "ng/uL" if vu == "uL" and mu in ("ug", "ng") else \
            "mg/mL" if per_liter >= 0.1 else "ug/mL" if per_liter >= 1e-4 else "ng/mL"
        value = per_liter / _MASS_PER_VOLUME[unit]
        words = UNIT_WORDS[unit].replace("s ", " ", 1) if fmt(value) == "1" else UNIT_WORDS[unit]
        return {"value": value, "unit": unit, "say": f"that's {fmt(value)} {words}"}
    molar = mass * _MASS[mu] / molecular_weight / (volume * _VOLUME[vu])
    shown = float(f"{molar:.3g}")  # round first: 0.99966 M is "1 molar", not "1,000 millimolar"
    for unit, scale in (("M", 1.0), ("mM", 1e-3), ("uM", 1e-6), ("nM", 1e-9), ("pM", 1e-12)):
        if shown >= scale or unit == "pM":
            value = molar / scale
            break
    say = f"that's {fmt(value)} {UNIT_WORDS[unit]}"
    if reagent:
        say += f", using {reagent}"
    return {"molar": molar, "value": value, "unit": unit, "say": say}


def _weigh_phrase(grams: float) -> str:
    shown = float(f"{grams:.3g}")
    if shown < 1e-6:
        return ("that's under a microgram, too little to weigh: make a more concentrated stock and "
                "dilute it instead")
    for scale, word in ((1, "gram"), (1e-3, "milligram"), (1e-6, "microgram")):
        if shown >= scale or word == "microgram":
            amount = shown / scale
            return f"weigh out {fmt(amount)} {word}{'' if fmt(amount) == '1' else 's'}"


def weigh_for(concentration: float, concentration_unit: str, volume: float, volume_unit: str) -> dict:
    """Mass of solid for `volume` of a weight-per-volume solution: mg/mL, µg/mL, ng/µL... or
    percent, which is read as w/v (1% = 1 g per 100 mL), as for agarose gels."""
    cu, vu = _unit(concentration_unit), _unit(volume_unit)
    if cu == "%":
        grams_per_liter = concentration * 10
    elif cu in _MASS_PER_VOLUME:
        grams_per_liter = concentration * _MASS_PER_VOLUME[cu]
    else:
        raise CalcError("I need a weight per volume, such as milligrams per milliliter, or a percent.")
    if vu not in _VOLUME:
        raise CalcError("I didn't catch the volume units. Could you say them again?")
    if concentration <= 0 or volume <= 0:
        raise CalcError("The concentration and the volume need to be more than zero.")
    grams = grams_per_liter * volume * _VOLUME[vu]
    say = _weigh_phrase(grams)
    if cu == "%" and float(f"{grams:.3g}") >= 1e-6:
        say += ", taking percent as weight per volume"
    return {"grams": grams, "say": say}


def primer_tm(sequence: str, primer_nM: float = 250, na_mM: float = 50, mg_mM: float = 1.5,
              dntps_mM: float = 0.2) -> dict:
    """Nearest-neighbor Tm (SantaLucia 2004 table, Owczarzy 2008 Mg correction) of a DNA primer."""
    seq = "".join(sequence.split()).upper()
    if not seq or set(seq) - set("ACGT"):
        raise CalcError("The primer sequence should only contain A, C, G and T.")
    if not 8 <= len(seq) <= 80:
        raise CalcError("Primers between 8 and 80 bases only, please.")
    tm = MeltingTemp.Tm_NN(seq, nn_table=MeltingTemp.DNA_NN4, dnac1=primer_nM, dnac2=0,
                           Na=na_mM, Mg=mg_mM, dNTPs=dntps_mM, saltcorr=7)
    gc = gc_fraction(seq) * 100
    say = (f"that gives a Tm of about {tm:.1f} degrees Celsius for this {len(seq)}-base primer, "
           f"{gc:.0f} percent GC")
    return {"tm_c": round(tm, 1), "length": len(seq), "gc_percent": round(gc, 1), "say": say,
            "conditions": f"{primer_nM:g} nM primer, {na_mM:g} mM Na+, {mg_mM:g} mM Mg2+, {dntps_mM:g} mM dNTPs"}


def ligation_insert(vector_ng: float, vector_bp: float, insert_bp: float, ratio: float = 3) -> dict:
    """Insert mass for an insert:vector molar ratio (default 3:1)."""
    if min(vector_ng, vector_bp, insert_bp, ratio) <= 0:
        raise CalcError("The masses, lengths and ratio need to be more than zero.")
    insert_ng = vector_ng * (insert_bp / vector_bp) * ratio
    say = f"use {fmt(insert_ng)} nanograms of insert for {fmt(vector_ng)} nanograms of vector at {fmt(ratio)} to 1"
    return {"insert_ng": insert_ng, "say": say}


TOOLS = {
    "weigh_for": weigh_for,
    "dilution": dilution,
    "fold_dilution": fold_dilution,
    "mass_for_solution": mass_for_solution,
    "molarity": molarity,
    "primer_tm": primer_tm,
    "ligation_insert": ligation_insert,
}

# Tool manifest in the OpenAI/Ollama function format. Keep it short: it is prefilled every turn.
SCHEMAS = [
    {"type": "function", "function": {
        "name": "weigh_for",
        "description": "Mass of solid for a weight-per-volume (mg/mL, ug/mL...) or percent w/v solution.",
        "parameters": {"type": "object", "properties": {
            "concentration": {"type": "number"},
            "concentration_unit": {"type": "string", "enum": sorted(_MASS_PER_VOLUME) + ["%"]},
            "volume": {"type": "number"}, "volume_unit": {"type": "string", "enum": VOLUME_UNITS}},
            "required": ["concentration", "concentration_unit", "volume", "volume_unit"]}}},
    {"type": "function", "function": {
        "name": "dilution",
        "description": "C1V1=C2V2 dilution: volumes of stock and diluent to make a final volume.",
        "parameters": {"type": "object", "properties": {
            "stock": {"type": "number"}, "stock_unit": {"type": "string", "enum": CONCENTRATION_UNITS},
            "final": {"type": "number"}, "final_unit": {"type": "string", "enum": CONCENTRATION_UNITS},
            "volume": {"type": "number"}, "volume_unit": {"type": "string", "enum": VOLUME_UNITS},
            "volume_is": {"type": "string", "enum": ["final", "stock", "diluent"],
                          "description": "final: the total volume to make; stock: the volume of stock "
                                         "they have; diluent: the volume the stock is added to"}},
            "required": ["stock", "stock_unit", "final", "final_unit", "volume", "volume_unit"]}}},
    {"type": "function", "function": {
        "name": "fold_dilution",
        "description": "Dilution by a factor (10-fold, 1 in 10): volumes of stock and diluent.",
        "parameters": {"type": "object", "properties": {
            "factor": {"type": "number"},
            "volume": {"type": "number"}, "volume_unit": {"type": "string", "enum": VOLUME_UNITS},
            "volume_is": {"type": "string", "enum": ["final", "stock", "diluent"]}},
            "required": ["factor", "volume", "volume_unit"]}}},
    {"type": "function", "function": {
        "name": "mass_for_solution",
        "description": "Mass of solid to weigh for a molar solution, from its molecular weight in g/mol.",
        "parameters": {"type": "object", "properties": {
            "molecular_weight": {"type": "number"},
            "concentration": {"type": "number"},
            "concentration_unit": {"type": "string", "enum": sorted(_MOLAR)},
            "volume": {"type": "number"}, "volume_unit": {"type": "string", "enum": VOLUME_UNITS}},
            "required": ["molecular_weight", "concentration", "concentration_unit", "volume", "volume_unit"]}}},
    {"type": "function", "function": {
        "name": "molarity",
        "description": "Molar concentration of a mass of solid dissolved in a volume, from its molecular weight.",
        "parameters": {"type": "object", "properties": {
            "mass": {"type": "number"}, "mass_unit": {"type": "string", "enum": sorted(_MASS)},
            "volume": {"type": "number"}, "volume_unit": {"type": "string", "enum": VOLUME_UNITS},
            "molecular_weight": {"type": "number"}},
            "required": ["mass", "mass_unit", "volume", "volume_unit", "molecular_weight"]}}},
    {"type": "function", "function": {
        "name": "primer_tm",
        "description": "Melting temperature of a DNA primer sequence (A/C/G/T).",
        "parameters": {"type": "object", "properties": {
            "sequence": {"type": "string"},
            "primer_nM": {"type": "number", "description": "default 250"},
            "mg_mM": {"type": "number", "description": "default 1.5"}},
            "required": ["sequence"]}}},
    {"type": "function", "function": {
        "name": "ligation_insert",
        "description": "Nanograms of insert for a ligation at an insert:vector molar ratio.",
        "parameters": {"type": "object", "properties": {
            "vector_ng": {"type": "number"}, "vector_bp": {"type": "number"},
            "insert_bp": {"type": "number"}, "ratio": {"type": "number", "description": "default 3"}},
            "required": ["vector_ng", "vector_bp", "insert_bp"]}}},
]


def sentence(tool: str, result: dict) -> str:
    """The spoken answer for a calculator result, built only from the calculator's own `say`."""
    if "error" in result:
        return result["error"]
    say = result["say"]
    return say[0].upper() + say[1:] + "."


def said_for(args: dict, answer: str) -> str:
    """The answer, beginning with what it is for: they said more than went into it ("both 500 mL bottles", "24 reactions
    of 25 µL", a Tm "with 3 mM magnesium"), or asked for another stock."""
    if args.get("all_of"):   # ("For all 15, 375 milliliters")
        return f"{args['all_of']}: {answer[0].lower()}{answer[1:]}"
    if args["say_for"] == "stock":
        return f"From {fmt(args['stock'])} {_word(_unit(args['stock_unit']))}: {answer[0].lower()}{answer[1:]}"
    if "sequence" in args:
        what = "50 millimolar salt, 1.5 millimolar magnesium and nothing else"
    else:
        what = _volume_phrase(args["volume"], _unit(args["volume_unit"])) if "volume" in args else \
            f"{fmt(args['vector_ng'])} nanograms of vector"
        if (key := next((k for k in ("final", "concentration") if k in args), None)) and args["say_for"] == "others":
            what = f"{fmt(args[key])} {_word(_unit(args[f'{key}_unit']))} in {what}"     # ("...and 150 mM NaCl")
    return f"For {what}: {answer[0].lower()}{answer[1:]}"


def run_tool(name: str, arguments: dict) -> dict:
    """Execute a tool call from the model; errors come back as data the model can explain."""
    fn = TOOLS.get(name)
    if fn is None:
        return {"error": "Sorry, I can't do that calculation."}
    params = inspect.signature(fn).parameters
    arguments = {k: v for k, v in arguments.items() if k in params}  # a model may add extras
    try:
        return fn(**arguments)
    except CalcError as e:
        return {"error": str(e)}
    except (TypeError, ValueError, ArithmeticError) as e:  # never read Python errors aloud
        log.warning("calculator %s rejected %s: %s", name, arguments, e)
        return {"error": "I didn't get all the numbers for that. Could you say them again?"}
