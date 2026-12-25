"""Molar masses (g/mol) of common bench reagents, so lab maths never takes one from the model.

Where a reagent is sold in more than one form (hydrates and salts: magnesium chloride
hexahydrate is 2.1x the anhydrous weight), nothing is assumed: Puck asks which form is on the
bottle, and saying it next to the name ("anhydrous magnesium chloride", "ampicillin trihydrate")
picks it. A form that isn't in the table is never swapped for one that is: Puck asks for the
molecular weight instead. When a sentence names several reagents Puck asks which one it's about
(one named as a pH adjuster, "pH 8 with NaOH", doesn't count). Answers always say the molar mass
they used. Values: formula weights as printed on the usual suppliers' bottles.
"""

import re
from typing import NamedTuple


class Reagent(NamedTuple):
    name: str                # as spoken in the answer ("" when several reagents were named)
    mw: float | None         # g/mol; None when Puck has to ask something first (form_question)
    form: str = ""           # "hexahydrate"..., or a label like "sodium salt"
    forms: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()   # several reagents named: which one is it about?
    unknown_form: str = ""          # a form they said that isn't in the table


class _Entry(NamedTuple):
    name: str
    aliases: dict[str, str | None]  # alias -> the form it names (None: none; "?": always ask)
    forms: dict[str, float]         # form -> g/mol; "" when there is only one, unnamed
    default: str | None = None      # the form meant when nothing says which ("tris" is Tris base)
    labels: bool = False            # forms named in full when asking ("Tris base or Tris ...")


def _e(name: str, aliases, forms: dict[str, float], default: str | None = None,
       labels: bool = False) -> _Entry:
    if not isinstance(aliases, dict):
        aliases = dict.fromkeys(aliases)
    return _Entry(name, aliases, forms, default, labels)


_TABLE: list[_Entry] = [
    _e("sodium chloride", ("sodium chloride", "nacl"), {"": 58.44}),
    _e("potassium chloride", ("potassium chloride", "kcl"), {"": 74.55}),
    _e("magnesium chloride", ("magnesium chloride", "mgcl2", "mg cl2"),
       {"hexahydrate": 203.30, "anhydrous": 95.21}),
    _e("magnesium sulfate", ("magnesium sulfate", "magnesium sulphate", "mgso4"),
       {"heptahydrate": 246.47, "anhydrous": 120.37}),
    _e("calcium chloride", ("calcium chloride", "cacl2"), {"dihydrate": 147.01, "anhydrous": 110.98}),
    _e("sodium hydroxide", ("sodium hydroxide", "naoh"), {"": 40.00}),
    _e("potassium hydroxide", ("potassium hydroxide", "koh"), {"": 56.11}),
    # "Tris-HCl" names a buffer made from Tris base as often as the hydrochloride salt: ask.
    _e("Tris", {"tris": None, "tris base": "base", "trizma base": "base", "trizma": None,
                "tris hydrochloride": "hydrochloride", "trizma hydrochloride": "hydrochloride",
                "tris hcl": "?", "tris-hcl": "?"},
       {"base": 121.14, "hydrochloride": 157.60}, default="base", labels=True),
    # Weighed as Tris base until 2026-12-22, for the name inside theirs (see _MORE_BEFORE)
    _e("Bis-Tris", ("bis-tris", "bis tris", "bistris"), {"": 209.24}),
    _e("Bis-Tris propane", ("bis-tris propane", "bis-tris-propane", "bis tris propane", "bistris propane"),
       {"": 282.33}),
    _e("EDTA", {"disodium edta": "disodium dihydrate", "edta disodium": "disodium dihydrate",
                "na2edta": "disodium dihydrate", "edta": None},
       {"disodium dihydrate": 372.24, "free acid": 292.24}),
    _e("glucose", ("glucose", "dextrose"), {"anhydrous": 180.16, "monohydrate": 198.17}),
    _e("sucrose", ("sucrose",), {"": 342.30}),
    _e("glycerol", ("glycerol",), {"": 92.09}),
    _e("glycine", ("glycine",), {"": 75.07}),
    _e("HEPES", ("hepes",), {"free acid": 238.30, "sodium salt": 260.29}),
    _e("MOPS", ("mops",), {"": 209.26}),
    _e("MES", ("mes",), {"monohydrate": 213.25, "anhydrous": 195.24}),
    _e("PIPES", ("pipes",), {"": 302.37}),
    _e("IPTG", ("iptg",), {"": 238.30}),
    _e("DTT", ("dtt", "dithiothreitol"), {"": 154.25}),
    _e("SDS", ("sds", "sodium dodecyl sulfate"), {"": 288.38}),
    _e("imidazole", ("imidazole",), {"": 68.08}),
    _e("acetosyringone", ("acetosyringone",), {"": 196.20}),
    _e("ampicillin", ("ampicillin",), {"sodium salt": 371.39, "trihydrate": 403.45}),
    _e("carbenicillin", ("carbenicillin",), {"disodium salt": 422.36}),
    _e("kanamycin", ("kanamycin",), {"sulfate": 582.58}),
    _e("chloramphenicol", ("chloramphenicol",), {"": 323.13}),
    _e("spectinomycin", ("spectinomycin",), {"dihydrochloride pentahydrate": 495.35}),
    _e("meropenem", ("meropenem",), {"trihydrate": 437.52, "anhydrous": 383.46}),
    _e("tetracycline", ("tetracycline",), {"hydrochloride": 480.90}),
    _e("rifampicin", ("rifampicin", "rifampin"), {"": 822.94}),
    _e("hygromycin B", ("hygromycin",), {"": 527.52}),
    _e("cycloheximide", ("cycloheximide",), {"": 281.35}),
    _e("X-gal", ("x-gal", "x gal", "xgal"), {"": 408.63}),
    _e("arabinose", ("arabinose",), {"": 150.13}),
    _e("urea", ("urea",), {"": 60.06}),
    _e("sodium acetate", ("sodium acetate",), {"trihydrate": 136.08, "anhydrous": 82.03}),
    _e("potassium acetate", ("potassium acetate",), {"": 98.14}),
    _e("ammonium sulfate", ("ammonium sulfate", "ammonium sulphate"), {"": 132.14}),
    _e("sodium bicarbonate", ("sodium bicarbonate",), {"": 84.01}),
    _e("lithium chloride", ("lithium chloride", "licl"), {"": 42.39}),
    _e("guanidine hydrochloride", ("guanidine hydrochloride", "guanidine hcl"), {"": 95.53}),
    _e("PMSF", ("pmsf",), {"": 174.19}),
    _e("sodium phosphate monobasic", ("sodium phosphate monobasic", "monobasic sodium phosphate", "nah2po4"),
       {"monohydrate": 137.99, "anhydrous": 119.98}),
    _e("sodium phosphate dibasic", ("sodium phosphate dibasic", "dibasic sodium phosphate", "na2hpo4"),
       {"anhydrous": 141.96, "heptahydrate": 268.07}),
    _e("potassium phosphate monobasic", ("potassium phosphate monobasic", "monobasic potassium phosphate",
                                         "kh2po4"), {"": 136.09}),
    _e("potassium phosphate dibasic", ("potassium phosphate dibasic", "dibasic potassium phosphate", "k2hpo4"),
       {"anhydrous": 174.18, "trihydrate": 228.22}),
    _e("trisodium citrate", ("sodium citrate", "trisodium citrate"), {"dihydrate": 294.10}),
    _e("L-glutamine", ("glutamine",), {"": 146.14}),
    _e("zinc chloride", ("zinc chloride", "zncl2"), {"": 136.29}),
    _e("copper sulfate", ("copper sulfate", "copper sulphate", "cuso4"),
       {"pentahydrate": 249.69, "anhydrous": 159.61}),
    _e("sodium azide", ("sodium azide",), {"": 65.01}),
    # Sugars, osmotica and salts of plant tissue culture. (2026-12-17: 0.2 molar mannitol and
    # sorbitol weren't here, so the model did the sum, and its right answer was held back as unproven.)
    _e("mannitol", ("mannitol", "d-mannitol"), {"": 182.17}),
    _e("sorbitol", ("sorbitol", "d-sorbitol"), {"": 182.17}),
    _e("myo-inositol", ("myo-inositol", "myo inositol", "inositol"), {"": 180.16}),
    _e("fructose", ("fructose",), {"": 180.16}),
    _e("galactose", ("galactose",), {"": 180.16}),
    _e("xylose", ("xylose",), {"": 150.13}),
    _e("maltose", ("maltose",), {"monohydrate": 360.31, "anhydrous": 342.30}),
    _e("trehalose", ("trehalose",), {"dihydrate": 378.33, "anhydrous": 342.30}),
    _e("betaine", ("betaine",), {"anhydrous": 117.15, "monohydrate": 135.16, "hydrochloride": 153.61}),
    _e("proline", ("proline", "l-proline"), {"": 115.13}),
    _e("spermidine", ("spermidine",), {"free base": 145.25, "trihydrochloride": 254.63}),
    _e("potassium nitrate", ("potassium nitrate", "kno3"), {"": 101.10}),
    _e("ammonium nitrate", ("ammonium nitrate", "nh4no3"), {"": 80.04}),
    _e("ammonium chloride", ("ammonium chloride", "nh4cl"), {"": 53.49}),
    _e("calcium nitrate", ("calcium nitrate",), {"tetrahydrate": 236.15, "anhydrous": 164.09}),
    _e("potassium sulfate", ("potassium sulfate", "potassium sulphate", "k2so4"), {"": 174.26}),
    _e("silver nitrate", ("silver nitrate", "agno3"), {"": 169.87}),
    # The auxins, cytokinins and the rest of the growth regulators a tissue-culture bench lives on. None of them
    # was here until 2026-12-25, so a question about 5 parts per million of 2,4-D had no molar mass to work from:
    # the model offered one out of its memory, the guard withheld the answer, and Puck said it wasn't sure of the
    # number. Each value is the formula weight the suppliers print; the formula beside it is what elements.py
    # weighs it as, and the two agree to a hundredth (for the chlorinated three, where chlorine's own weight is
    # rounded differently, the bottle's figure is the one here).
    # ("2 4 d" and "ga 3" are not aliases: they swallow "incubate for 2.4 d" and "ga 3 mg", whose digits then stop
    # being numbers of theirs -- found in review, 2026-12-25.)
    _e("2,4-D", ("2 4-d", "2-4-d", "24-d", "24d", "two four d", "2 4-dichlorophenoxyacetic acid",
                 "dichlorophenoxyacetic acid"), {"": 221.04}),                      # C8H6Cl2O3
    _e("dicamba", ("dicamba",), {"": 221.04}),                                      # C8H6Cl2O3
    _e("picloram", ("picloram",), {"": 241.46}),                                    # C6H3Cl3N2O2
    _e("NAA", ("naa", "naphthaleneacetic acid", "1-naphthaleneacetic acid", "alpha-naphthaleneacetic acid",
               "napthaleneacetic acid"), {"": 186.21}),                             # C12H10O2
    _e("IAA", ("iaa", "indole-3-acetic acid", "indole 3-acetic acid", "indoleacetic acid",
               "indole acetic acid"), {"": 175.18}),                                # C10H9NO2
    _e("IBA", ("iba", "indole-3-butyric acid", "indole 3-butyric acid", "indolebutyric acid",
               "indole butyric acid"), {"": 203.24}),                               # C12H13NO2
    _e("BAP", ("bap", "6-bap", "benzylaminopurine", "6-benzylaminopurine", "benzyl aminopurine",
               "benzyladenine", "6-benzyladenine"), {"": 225.25}),                  # C12H11N5
    _e("kinetin", ("kinetin",), {"": 215.21}),                                      # C10H9N5O
    _e("thidiazuron", ("thidiazuron", "tdz"), {"": 220.25}),                        # C9H8N4OS
    _e("zeatin", ("zeatin", "trans-zeatin", "trans zeatin"), {"": 219.24}),         # C10H13N5O
    _e("zeatin riboside", ("zeatin riboside", "trans-zeatin riboside"), {"": 351.36}),   # C15H21N5O5
    _e("2iP", ("2ip", "2-ip", "isopentenyladenine", "n6-2-isopentenyl adenine"), {"": 203.24}),   # C10H13N5
    _e("gibberellic acid", ("gibberellic acid", "ga3", "ga-3", "gibberellin a3"), {"": 346.37}),   # C19H22O6
    _e("abscisic acid", ("abscisic acid", "aba", "s-abscisic acid"), {"": 264.32}),  # C15H20O4
    _e("putrescine", ("putrescine",), {"dihydrochloride": 161.07, "free base": 88.15}),
    # What keeps the Agrobacterium down, and what selects against it: both weighed as their usual salt.
    _e("cefotaxime", ("cefotaxime",), {"sodium salt": 477.45}),                     # C16H16N5NaO7S2
    _e("glufosinate", ("glufosinate", "glufosinate-ammonium", "basta", "ppt",
                       "phosphinothricin"), {"ammonium salt": 198.16}),             # C5H15N2O4P
    _e("boric acid", ("boric acid",), {"": 61.83}),
    _e("ascorbic acid", ("ascorbic acid",), {"": 176.12}),
    _e("citric acid", ("citric acid",), {"monohydrate": 210.14, "anhydrous": 192.12}),
]
_BY_NAME = {e.name: e for e in _TABLE}

# Words that name a form, said next to a reagent's name. No bare "acid" ("nucleic acid") or
# "salt": only "free acid", "sodium salt"...
_FORM_PHRASE = re.compile(
    r"\b(?:free acid|free base|(?:di|tri|tetra|hemi)?sodium salt|potassium salt|"
    r"(?:mono|di|tri|tetra|penta|hexa|hepta|octa|nona|deca|dodeca|sesqui)?hydrate|anhydrous|"
    r"(?:di|tri|tetra)?hydrochloride|hcl|(?:mono)?sulfate|sulphate|(?:di|tri|tetra|hemi)?sodium|base|"
    # "Sodium citrate monobasic" is another salt (214.11), not trisodium citrate dihydrate (294.10), which is what
    # it was weighed as (audit, 2026-12-19). Said beside a name, it is a form the table doesn't have: Puck asks.
    r"(?:mono|di)basic)\b")
_ANOTHER_SALT = re.compile(r"\b(?:mono|di)basic\b")
_SYNONYM = {"hcl": "hydrochloride", "sulphate": "sulfate", "monosulfate": "sulfate"}
# Endings a said word may stand for: "sodium" for "disodium salt", "hydrate" for any hydrate.
_SUFFIXES = ("sodium", "hydrate", "hydrochloride", "sulfate")

# A reagent named as what the pH is adjusted with: "pH 8 with NaOH", "titrated with KOH".
_DECIMAL_OK = r"(?:[^.?!;]|(?<=\d)\.(?=\d))"
_ADJUST_BEFORE = re.compile(rf"(?:\bph\b|\badjust\w*|\btitrat\w*|\bneutrali[sz]\w*){_DECIMAL_OK}{{0,30}}?"
                            r"\bwith\s+(?:[\w.]+\s+){0,2}$")
_ADJUST_AFTER = re.compile(r"^\s*(?:[\w.]+\s+){0,2}?(?:to|for)\s+(?:adjust|titrate|set|bring|correct)\w*\b"
                           rf"{_DECIMAL_OK}{{0,20}}\bph\b")
# What something is dissolved in is not what is being weighed: a hormone stock goes into a drop of sodium hydroxide
# or into ethanol, and "How much kinetin do I need for 10 mL of 10 mM in NaOH?" was answered "Which reagent is it:
# kinetin or sodium hydroxide?" (2026-12-25). Only a name with no amount of its own: "1 M Tris in 10 mM EDTA" names
# two solutions, and neither is a solvent for the other.
_DISSOLVED_IN = re.compile(r"(?:dissolv\w*|suspend\w*|resuspend\w*|made up|make it up|diluted?|taken? up|"
                           r"solubili[sz]\w*)?\s*\b(?:in|into|with|using)\s+"
                           r"(?:a |an |one |the |some )?(?:drop|drops|few drops|little|bit|minimum|min|small volume)?"
                           r"\s*(?:of\s+)?(?:warm |hot |cold |sterile |absolute |dilute |concentrated |1 n |0\.1 n |"
                           r"1 m |a little )*$")


# "Not the anhydrous", "Tris HCl, not Tris base", "NaCl instead of KCl": the one they rule out was the one it weighed
# (2026-12-22). It gets a mark right before it, in place of these words; "it doesn't say anhydrous" another one: that
# rules nothing out and names nothing either.
_RULED_OUT = re.compile(
    r"(?<!why )(?<!or )\b(?:(?:not|[a-z]{2,6}n t)(?: (?:have|got|use|using|want|mean|think it s|(?P<unsaid>say)))?|"
    r"neither|nor|rather than|(?:instead|(?:i m|we re|am|are|run|ran) out) of) +(?:(?:the|a|an|any|my|our|in) +){0,2}")
_NOT, _UNSAID = "not-", "may-"


def _mark(text: str, at: int) -> str:
    """The mark on the name or the form at `at` ("" when there is none)."""
    mark = text[max(0, at - 4):at]
    return mark if mark in (_NOT, _UNSAID) else ""


class _Hit(NamedTuple):
    start: int
    end: int
    entry: _Entry
    alias: str
    mark: str       # _NOT: they rule it out


# A name inside a longer one is something else altogether: "glucose 6-phosphate", "Tris maleate", "glycine methyl
# ester", "glucose oxidase" ...
_MORE_AFTER = re.compile(
    r"[ -](?:(?:\d(?:,\d)?[ -])?[a-z]*phosphate|propane|maleate|acetate|borate|succinate|citrate|(?:m?ethyl )?ester|"
    r"aldehyde|oxidase|synth(?:et)?ase|kinase|phosphatase|dehydrogenase|isomerase|transferase|protein|permease|"
    r"transporter|esterase|peptidase|lyase)\b|\W{0,2}(?:2\W)?carboxyethyl")
# ... and "ferrous ammonium sulfate", "Fe-EDTA", "UDP-glucose", "bis-tris", "tetramethyl ammonium chloride", "thio
# urea", "2-deoxy-D-glucose".
_MORE_BEFORE = re.compile(
    r"(?:\b(?:ferrous|ferric|iron|fe|zinc|cupric|copper|nickel|cobalt|manganese|magnesium|calcium|alumini?um|chromium|"
    r"ceric|cerium)[ -](?:(?:di)?sodium |na[ -])?|"
    r"(?:\b(?:bis|poly|[acgtu]dp)|yl|oxy|hydro|thio|amino|nitro|chloro|bromo|fluoro|iodo)[ -](?:[dl]-)?)$")


def _in_a_longer_name(low: str, h: _Hit) -> bool:
    return bool(_MORE_AFTER.match(low[h.end:]) or _MORE_BEFORE.search(low[:h.start]))


def _matches(text: str, longer: bool = False) -> tuple[str, str, list[_Hit]]:
    """(lowercase text, the same with punctuation blanked and what is ruled out marked, every reagent name in it): the
    longest name wins where two overlap ("tris hcl" over "tris"). With `longer`, those inside a longer name too."""
    low = text.lower()
    clean = _RULED_OUT.sub(lambda m: (_UNSAID if m["unsaid"] else _NOT).rjust(len(m[0])),
                           re.sub(r"[^a-z0-9 -]", " ", low))
    hits = [_Hit(m.start(), m.end(), entry, alias, _mark(clean, m.start()))
            for entry in _TABLE for alias in entry.aliases
            for m in re.finditer(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", clean)]
    hits = [h for h in hits if longer or not _in_a_longer_name(low, h)]
    hits.sort(key=lambda h: (h.start - h.end, h.start))
    chosen: list[_Hit] = []
    for h in hits:
        if all(h.end <= c.start or h.start >= c.end for c in chosen):
            chosen.append(h)
    return low, clean, sorted(chosen, key=lambda h: h.start)


def solvent_spans(text: str) -> list[tuple[int, int]]:
    """From "in" to the end of the name, where a reagent is named as what something is dissolved in: a strength
    inside that span is the vehicle's ("in 1 molar potassium hydroxide") and not a stock of theirs. The strength in
    front of the "in" is the one they are making, and must stay (found in review, 2026-12-25)."""
    low, _, hits = _matches(text)
    out = []
    for h in hits:
        if not _adjuster(low, h, hits):
            continue
        before = low[max(0, h.start - 60):h.start]
        m = _DISSOLVED_IN.search(before)
        out.append(((h.start - len(before)) + m.start() if m else h.start, h.end))
    return out


def name_spans(text: str) -> list[tuple[int, int]]:
    """Where in the lowercase text a reagent of the table is named. A digit inside one of these is part of the name
    ("MgCl2", "2,4-D", "GA3") and not a number in the question."""
    return [(h.start, h.end) for h in _matches(text)[2]]


def names_another(text: str) -> bool:
    """Whether `text` names a compound that isn't here by a name that ends or begins with one that is."""
    low, _, hits = _matches(text, longer=True)
    return any(_in_a_longer_name(low, h) for h in hits)


def _adjuster(low: str, h: _Hit, hits: list[_Hit] = ()) -> bool:
    before = low[max(0, h.start - 60):h.start]
    if _ADJUST_BEFORE.search(before) or _ADJUST_AFTER.search(low[h.end:h.end + 50]):
        return True
    # What something is dissolved in comes *after* what is dissolved: "how much kinetin ... in sodium hydroxide".
    # Without that, "How much do I weigh for 500 mL of 10 micromolar with kinetin and 2,4-D?" dropped whichever of
    # the two was named first and weighed the other one -- a confident milligram figure for a reagent they may not
    # have meant (found in review, 2026-12-25). With no solute before it, nothing here is a solvent.
    if not _DISSOLVED_IN.search(before) or not any(o.start < h.start for o in hits):
        return False
    # A strong base or acid named after another reagent is what that reagent is dissolved in, strength and all: a
    # hormone stock goes into a drop of 1 molar potassium hydroxide, and nobody makes a solution of the two at once.
    # Without this, "How much 2,4-D for 500 mL of 5 micromolar in 1 M KOH?" was read as a dilution of a stock they
    # haven't got: "Use 2.5 microliters of stock, plus 500 milliliters of diluent" (found in review, 2026-12-25).
    return h.entry.name in _TO_DISSOLVE_IN or not _its_own_amount(low, h)


_TO_DISSOLVE_IN = frozenset({"sodium hydroxide", "potassium hydroxide"})


def _its_own_amount(low: str, h: _Hit) -> bool:
    """Whether this name has a strength or an amount of its own right in front of it ("in 10 mM EDTA")."""
    return bool(re.search(r"\d\s*[\w%/]*\s*$", low[max(0, h.start - 24):h.start]))


def _phrases(text: str, mark: str = "") -> set[str]:
    return {_SYNONYM.get(m.group(0), m.group(0)) for m in _FORM_PHRASE.finditer(text) if _mark(text, m.start()) == mark}


# "LiCl.H2O", "MgCl2 · 6H2O": the water of a hydrate, as it is on the bottle; "NaCl, H2O to 1 liter" is no hydrate, and
# neither is "NaCl 2 H2O bottles".
_WITH_WATER = re.compile(r"(?: ?[.\u00b7\u2022*x] ?| )(\d{0,2}) ?h2o\b"
                         r"(?! (?:bottle|flask|tube|jar|vial|aliquot|sample|control|wash|rinse|blank)(?:e?s)?\b)")
_WATERS = {"": "mono", "1": "mono", "2": "di", "3": "tri", "4": "tetra", "5": "penta", "6": "hexa", "7": "hepta",
           "8": "octa", "9": "nona", "10": "deca", "12": "dodeca"}
_SENTENCE_END = re.compile(r"[?!;]|\.(?!\d)")


def waters(low: str) -> list[tuple[int, int]]:
    """Where (lowercase) text counts the water of a salt, by its name or its formula: the 6 of "mgcl2 6h2o"."""
    salts = [h.end for h in _matches(low)[2]] + [m.end() for m in re.finditer(r"(?<!\w)[a-z(][a-z()]*\d[\w()]*", low)]
    return [m.span(1) for m in (_WITH_WATER.match(low, end) for end in salts) if m and m[1]]


def _near(low: str, clean: str, h: _Hit, hits: list[_Hit]) -> tuple[set[str], set[str]]:
    """Form words within three words of a reagent's name (same sentence, not part of a name): those said of it, and
    those ruled out."""
    in_names = {i for o in hits for i in range(o.start, o.end)}
    words = [m for m in re.finditer(r"[a-z0-9]+(?:-[a-z0-9]+)*", clean) if m.start() not in in_names]
    before, after = [], []
    for m in reversed([w for w in words if w.end() <= h.start]):
        if len(before) == 3 or _SENTENCE_END.search(low[m.end():h.start]):
            break
        before.insert(0, m.group(0))
    for m in [w for w in words if w.start() >= h.end]:
        if len(after) == 3 or _SENTENCE_END.search(low[h.end:m.start()]):
            break
        after.append(m.group(0))
    said, ruled = (_phrases(" ".join(before), mark) | _phrases(" ".join(after), mark) for mark in ("", _NOT))
    if (m := _WITH_WATER.match(low[h.end:])) and m[1] in _WATERS:
        said.add(f"{_WATERS[m[1]]}hydrate")
    return said, ruled


def _fits(phrase: str, form: str) -> bool:
    form_words = form.split()
    if not form_words:  # the only form, unnamed: "anhydrous" at most
        return phrase == "anhydrous"
    return all(any(w == f or (w in _SUFFIXES and f.endswith(w)) for f in form_words) for w in phrase.split())


def _ruled_out(hits: list[_Hit], entry: _Entry) -> set[str]:
    """The forms of `entry` ruled out by a name of theirs: "not Tris base", "instead of Tris HCl"."""
    named = {entry.aliases[h.alias] for h in hits if h.entry is entry and h.mark == _NOT} - {None}
    return {"hydrochloride" if form == "?" else form for form in named}


def _resolve(entry: _Entry, said: set[str], implied: set[str | None], ruled: set[str] = frozenset()) -> Reagent:
    forms = tuple(f for f in entry.forms if not f or not any(_fits(p, f) for p in ruled))
    if not forms:
        return Reagent(entry.name, None, "", tuple(entry.forms), unknown_form=f"other than {_or(entry.forms)}")
    # "Monobasic" said again of the reagent that is monobasic by name ("the monobasic monohydrate") is its name, not
    # another salt.
    said = {p for p in said if not (_ANOTHER_SALT.fullmatch(p) and p in entry.name)}
    ask = "?" in implied
    named = {f for f in implied if f not in (None, "?")}

    def done(form: str) -> Reagent:
        return Reagent(entry.name, entry.forms[form], form, forms)

    which = Reagent(entry.name, None, "", forms)
    if said:
        if any(not any(_fits(p, f) for f in entry.forms) for p in said):
            return Reagent(entry.name, None, "", forms, unknown_form=" ".join(sorted(said)))
        fit = [f for f in forms if all(_fits(p, f) for p in said)]
        if named:
            fit = [f for f in fit if f in named]
        return done(fit[0]) if len(fit) == 1 else which
    if len(named) == 1:
        return done(named.pop())
    if ruled and len(forms) == 1:
        return done(forms[0])
    if named or ask:
        return which
    if entry.default in forms:
        return done(entry.default)
    return done(forms[0]) if len(forms) == 1 else which


def _main_hits(low: str, hits: list[_Hit]) -> list[_Hit]:
    """The reagents a sentence is about: none it rules out, nor those it adjusts the pH with (unless that's all)."""
    hits = [h for h in hits if not h.mark]
    return [h for h in hits if not _adjuster(low, h, hits)] or hits


def _entries(hits: list[_Hit]) -> list[_Entry]:
    """The distinct reagents named, in order."""
    return list({h.entry.name: h.entry for h in hits}.values())


def _resolve_in(low: str, clean: str, hits: list[_Hit], entry: _Entry,
                extra: set[str] = frozenset()) -> Reagent:
    mine = [h for h in hits if h.entry is entry and not h.mark]
    said, ruled = set(extra), _ruled_out(hits, entry)
    for h in mine:
        near, not_these = _near(low, clean, h, hits)
        said |= near
        ruled |= not_these
    return _resolve(entry, said, {entry.aliases[h.alias] for h in mine}, ruled)


def lookup(text: str) -> Reagent | None:
    """The reagent named in `text`, with its molar mass when the form is clear. mw is None when
    Puck must ask first: which reagent (several named), which form, or the molecular weight of
    a form it doesn't have."""
    low, clean, hits = _matches(text)
    main = _main_hits(low, hits)
    if not main:
        return None
    entries = _entries(main)
    if len(entries) > 1:
        return Reagent("", None, choices=tuple(e.name for e in entries))
    return _resolve_in(low, clean, hits, entries[0])


class Named(NamedTuple):
    reagent: Reagent
    starts: tuple[int, ...]   # where in the lowercase text it is named


def every(text: str) -> list[Named]:
    """Every reagent `text` is about, in the order named: for a question about "each" of them."""
    low, clean, hits = _matches(text)
    main = _main_hits(low, hits)
    return [Named(_resolve_in(low, clean, hits, e), tuple(h.start for h in main if h.entry is e)) for e in _entries(main)]


def _answer_phrases(answer: str) -> tuple[list[_Hit], set[str], set[str]]:
    """Reagent names and form words in a short answer ("Glucose monohydrate", "Tris HCl"), and those it rules out."""
    low, clean, hits = _matches(answer)
    outside = list(clean)
    for h in hits:
        if h.mark or h.entry.aliases[h.alias] != "?":  # "tris hcl" in an answer means the hydrochloride
            outside[h.start:h.end] = " " * (h.end - h.start)
    return hits, _phrases("".join(outside)), _phrases("".join(outside), _NOT)


def choose(question: str, answer: str) -> Reagent | None:
    """The answer to "Which reagent is it?": one of the reagents the question named, with any
    form said in either. None when the answer doesn't name exactly one of them."""
    q_low, q_clean, q_hits = _matches(question)
    names = _entries(_main_hits(q_low, q_hits))
    a_hits, said, ruled = _answer_phrases(answer)
    picked = _entries([h for h in a_hits if not h.mark])
    if not picked and any(h.mark == _NOT for h in a_hits):  # "not the NaCl", of two
        picked = [e for e in names if all(h.entry is not e for h in a_hits)]
    if len(picked) != 1 or picked[0].name not in {e.name for e in names}:
        return None
    entry = picked[0]
    implied = {entry.aliases[h.alias] for h in a_hits if h.entry is entry and not h.mark}
    ruled |= _ruled_out(a_hits, entry)
    if said or ruled or (implied - {None, "?"}):
        return _resolve(entry, said, implied, ruled)
    return _resolve_in(q_low, q_clean, q_hits, entry)


def with_form(name: str, answer: str) -> Reagent | None:
    """The answer to "Which <name> is it: A or B?". None when it names no form, or names
    another reagent (then it's a new question)."""
    entry = _BY_NAME.get(name)
    if entry is None:
        return None
    hits, said, ruled = _answer_phrases(answer)
    if any(h.entry is not entry for h in hits if not h.mark):
        return None
    implied = {entry.aliases[h.alias] for h in hits if h.entry is entry and not h.mark} - {"?"}
    ruled |= _ruled_out(hits, entry)
    if not said and not ruled and not (implied - {None}):
        return None
    return _resolve(entry, said, implied, ruled)


def _or(items) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1]


def _not_had(r: Reagent) -> str:
    """A form the table doesn't have, as it is named. A monobasic or dibasic salt is another salt altogether, so
    it isn't called "trisodium citrate monobasic"."""
    return f"that {r.unknown_form} salt" if _ANOTHER_SALT.search(r.unknown_form) else f"{r.name} {r.unknown_form}"


def form_question(r: Reagent) -> str:
    """What to ask when lookup() couldn't give a molar mass."""
    if r.choices:
        return f"Which reagent is it: {_or(r.choices)}?"
    if r.unknown_form:
        return (f"I don't have the molar mass of {_not_had(r)}. "
                "What's the molecular weight? It's on the bottle.")
    entry = _BY_NAME[r.name]
    labels = [f"{r.name} {f}" if entry.labels else f for f in r.forms]
    return f"Which {r.name} is it: {' or '.join(labels)}? It's on the bottle."


def spoken(r: Reagent) -> str:
    """'58.44 grams per mole for sodium chloride', naming the form when there's a choice."""
    what = f"{r.name} {r.form}".strip() if r.form else r.name
    return f"{_num(r.mw)} grams per mole for {what}"


def as_said(mw: float) -> str:
    """A molar mass as it is spoken: to the hundredth, as the bottle prints it, with no trailing zeros."""
    return f"{mw:.2f}".rstrip("0").rstrip(".")


_num = as_said   # (its old name, used throughout this module)


_ASKS_MOLAR_MASS = re.compile(r"\b(?:molar mass|molecular weight|formula weight|molecular mass|mw)\b")


def _describe_one(r: Reagent) -> str:
    entry = _BY_NAME[r.name]
    if r.mw is not None:
        what = f"{r.name} {r.form}".strip() if r.form else r.name
        return f"{what[0].upper()}{what[1:]} is {_num(r.mw)} grams per mole."
    if r.unknown_form and _ANOTHER_SALT.search(r.unknown_form):
        return f"I don't have the molar mass of {_not_had(r)}. It's on the bottle."   # (not this salt's forms)
    labels = [(f"{r.name} {f}" if entry.labels else f, mw) for f, mw in entry.forms.items()]
    (first, mw1), *rest = labels
    others = ", ".join(f"{label} is {_num(mw)}" for label, mw in rest)
    head = f"{r.name} {first}".strip() if not entry.labels else first
    listing = f"{head[0].upper()}{head[1:]} is {_num(mw1)} grams per mole" + (f", and {others}." if others else ".")
    if r.unknown_form:
        return f"I don't have {r.name} {r.unknown_form}. {listing} Check the bottle for yours."
    return f"{listing} Check which is on your bottle."


def describe(text: str) -> str | None:
    """'What's the molar mass of meropenem?' answered from the table, every common form listed
    (the model said 383.44 for a reagent usually sold as the 437.52 trihydrate)."""
    low = text.lower()
    if not _ASKS_MOLAR_MASS.search(low):
        return None
    low, clean, hits = _matches(text)
    # With numbers in it, it is a calculation and not a question about the table -- but a digit inside the name
    # itself is part of the name ("MgCl2", "2,4-D", "GA3"), and "what's the molar mass of 2,4-D?" was refused for it.
    named = {i for a, b in [(h.start, h.end) for h in hits] for i in range(a, b)}
    outside = "".join(" " if i in named else c for i, c in enumerate(low))
    if re.search(r"(?<![a-z])\d", outside):
        return None
    entries = _entries([h for h in hits if not h.mark])
    if not entries or len(entries) > 3:
        return None
    return " ".join(_describe_one(_resolve_in(low, clean, hits, e)) for e in entries)
