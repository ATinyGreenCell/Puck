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


class _Hit(NamedTuple):
    start: int
    end: int
    entry: _Entry
    alias: str


_MORE_AFTER = re.compile(r"[ -](?:\d?-?(?:mono|di|tri)?phosphate|oxidase|synth(?:et)?ase|kinase|phosphatase|dehydrogenase|isomerase|"
                         r"transferase|protein|permease|transporter|esterase|peptidase|lyase)\b")
_MORE_BEFORE = re.compile(r"\b(?:ferrous|ferric|iron|zinc|poly) $")


def _matches(text: str) -> tuple[str, str, list[_Hit]]:
    """(lowercase text, the same with punctuation blanked, every reagent name in it): the
    longest name wins where two overlap ("tris hcl" over "tris")."""
    low = text.lower()
    clean = re.sub(r"[^a-z0-9 -]", " ", low)
    hits = [_Hit(m.start(), m.end(), entry, alias)
            for entry in _TABLE for alias in entry.aliases
            for m in re.finditer(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", clean)]
    # "Ferrous ammonium sulfate", "glycerol phosphate", "glucose oxidase": something else altogether
    hits = [h for h in hits if not _MORE_AFTER.match(low[h.end:]) and not _MORE_BEFORE.search(low[:h.start])]
    hits.sort(key=lambda h: (h.start - h.end, h.start))
    chosen: list[_Hit] = []
    for h in hits:
        if all(h.end <= c.start or h.start >= c.end for c in chosen):
            chosen.append(h)
    return low, clean, sorted(chosen, key=lambda h: h.start)


def _adjuster(low: str, h: _Hit) -> bool:
    return bool(_ADJUST_BEFORE.search(low[max(0, h.start - 60):h.start]) or
                _ADJUST_AFTER.search(low[h.end:h.end + 50]))


def _phrases(text: str) -> set[str]:
    return {_SYNONYM.get(m.group(0), m.group(0)) for m in _FORM_PHRASE.finditer(text)}


_SENTENCE_END = re.compile(r"[?!;]|\.(?!\d)")


def _near(low: str, clean: str, h: _Hit, hits: list[_Hit]) -> set[str]:
    """Form words within three words of a reagent's name (same sentence, not part of a name)."""
    words = [m for m in re.finditer(r"[a-z0-9]+(?:-[a-z0-9]+)*", clean)
             if not any(o.start <= m.start() < o.end for o in hits)]
    before, after = [], []
    for m in reversed([w for w in words if w.end() <= h.start]):
        if len(before) == 3 or _SENTENCE_END.search(low[m.end():h.start]):
            break
        before.insert(0, m.group(0))
    for m in [w for w in words if w.start() >= h.end]:
        if len(after) == 3 or _SENTENCE_END.search(low[h.end:m.start()]):
            break
        after.append(m.group(0))
    return _phrases(" ".join(before)) | _phrases(" ".join(after))


def _fits(phrase: str, form: str) -> bool:
    form_words = form.split()
    if not form_words:  # the only form, unnamed: "anhydrous" at most
        return phrase == "anhydrous"
    return all(any(w == f or (w in _SUFFIXES and f.endswith(w)) for f in form_words) for w in phrase.split())


def _resolve(entry: _Entry, said: set[str], implied: set[str | None]) -> Reagent:
    forms = tuple(entry.forms)
    # "Monobasic" said again of the reagent that is monobasic by name ("the monobasic monohydrate") is its name, not
    # another salt.
    said = {p for p in said if not (_ANOTHER_SALT.fullmatch(p) and p in entry.name)}
    ask = "?" in implied
    named = {f for f in implied if f not in (None, "?")}

    def done(form: str) -> Reagent:
        return Reagent(entry.name, entry.forms[form], form, forms)

    which = Reagent(entry.name, None, "", forms)
    if said:
        if any(not any(_fits(p, f) for f in forms) for p in said):
            return Reagent(entry.name, None, "", forms, unknown_form=" ".join(sorted(said)))
        fit = [f for f in forms if all(_fits(p, f) for p in said)]
        if named:
            fit = [f for f in fit if f in named]
        return done(fit[0]) if len(fit) == 1 else which
    if len(named) == 1:
        return done(named.pop())
    if named or ask:
        return which
    if entry.default:
        return done(entry.default)
    return done(forms[0]) if len(forms) == 1 else which


def _main_hits(low: str, hits: list[_Hit]) -> list[_Hit]:
    """The reagents a sentence is about: not the ones it adjusts the pH with (unless that's all)."""
    return [h for h in hits if not _adjuster(low, h)] or hits


def _entries(hits: list[_Hit]) -> list[_Entry]:
    """The distinct reagents named, in order."""
    return list({h.entry.name: h.entry for h in hits}.values())


def _resolve_in(low: str, clean: str, hits: list[_Hit], entry: _Entry,
                extra: set[str] = frozenset()) -> Reagent:
    mine = [h for h in hits if h.entry is entry]
    said = set(extra)
    for h in mine:
        said |= _near(low, clean, h, hits)
    return _resolve(entry, said, {entry.aliases[h.alias] for h in mine})


def lookup(text: str) -> Reagent | None:
    """The reagent named in `text`, with its molar mass when the form is clear. mw is None when
    Puck must ask first: which reagent (several named), which form, or the molecular weight of
    a form it doesn't have."""
    low, clean, hits = _matches(text)
    if not hits:
        return None
    main = _main_hits(low, hits)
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


def _answer_phrases(answer: str) -> tuple[list[_Hit], set[str]]:
    """Reagent names and form words in a short answer ("Glucose monohydrate", "Tris HCl")."""
    low, clean, hits = _matches(answer)
    outside = list(clean)
    for h in hits:
        if h.entry.aliases[h.alias] != "?":  # "tris hcl" in an answer means the hydrochloride
            outside[h.start:h.end] = " " * (h.end - h.start)
    return hits, _phrases("".join(outside))


def choose(question: str, answer: str) -> Reagent | None:
    """The answer to "Which reagent is it?": one of the reagents the question named, with any
    form said in either. None when the answer doesn't name exactly one of them."""
    q_low, q_clean, q_hits = _matches(question)
    names = _entries(_main_hits(q_low, q_hits))
    a_hits, said = _answer_phrases(answer)
    picked = _entries(a_hits)
    if len(picked) != 1 or picked[0].name not in {e.name for e in names}:
        return None
    entry = picked[0]
    implied = {entry.aliases[h.alias] for h in a_hits}
    if said or (implied - {None, "?"}):
        return _resolve(entry, said, implied)
    return _resolve_in(q_low, q_clean, q_hits, entry)


def with_form(name: str, answer: str) -> Reagent | None:
    """The answer to "Which <name> is it: A or B?". None when it names no form, or names
    another reagent (then it's a new question)."""
    entry = _BY_NAME.get(name)
    if entry is None:
        return None
    hits, said = _answer_phrases(answer)
    if any(h.entry is not entry for h in hits):
        return None
    implied = {entry.aliases[h.alias] for h in hits} - {"?"}
    if not said and not (implied - {None}):
        return None
    return _resolve(entry, said, implied)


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


def _num(mw: float) -> str:
    return f"{mw:.2f}".rstrip("0").rstrip(".")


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
    if not _ASKS_MOLAR_MASS.search(low) or re.search(r"(?<![a-z])\d", low):
        return None  # with numbers it's a calculation (digits in "MgCl2" are part of the name)
    low, clean, hits = _matches(text)
    entries = _entries(hits)
    if not entries or len(entries) > 3:
        return None
    return " ".join(_describe_one(_resolve_in(low, clean, hits, e)) for e in entries)
