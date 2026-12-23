"""What to weigh out when the question is spread over several reagents or several turns.

quickparse.parse_mass reads one reagent, one strength and one volume out of one sentence. At the bench
it went like this (2026-12-17): "wasn't there one that said 0.2 molar mannitol and 0.2 molar sorbitol?",
"how much of each to add to get 0.2 molar of each one?", "half a liter". Nobody read that, so the model
did the sum, and the guard held its right answer back. Here the missing pieces come from their own last
words, the sum is labcalc's, and the answer names every reagent and molar mass it used, so a wrong
guess about "each" is heard at once.
"""

import itertools
import re
from typing import NamedTuple

from . import labcalc, molar_masses, quickparse
from .quickparse import Qty

VOLUME_ASK = "What volume do you want to make?"
MW_ASK = "What's the molecular weight? It's on the bottle."
BACK = 4     # of their own questions: how far back "each" or "it" may point
MOST = 4     # reagents in one answer

_HOW_MUCH = re.compile(r"\bhow much\b|\bhow many (?:grams|milligrams|micrograms|mg|g)\b|\bweigh\w*\b")
_EACH = re.compile(r"\b(?:each|both|respectively|of them|of those|of these)\b")
_IT = re.compile(r"\b(?:it|that|this)\b")
_EACH_ONE = re.compile(r"\beach (?:and every )?one\b|\beach of (?:them|those|these)\b|\bboth of (?:them|those|these)\b", re.I)
# "0.2 mole solution" is how molar is said; "0.2 moles in half a liter" can be either, and the two differ.
_MOLE = r"(?<![\w.,])(\d+(?:\.\d+)?)\s*-?\s*(milli|micro|nano)?mol(?:es?)?"
_MOLE_SOLUTION = re.compile(_MOLE + r"(?= (?:solutions?|concentrations?)\b| per lit(?:er|re)\b)")
_MOLES_IN = re.compile(_MOLE + r"(?= (?:of [a-z -]{2,30} )?(?:in|for|into) (?:\d|the same))")
# "The molar mass for mannitol is 182.17.": off their bottle, and before the table's
_WEIGHT_SAID = re.compile(r"\b(?:molar mass|molecular weight|formula weight|mw|fw)\b((?: (?:of|for) [a-z -]{2,30}?)?(?: is| was|'s|:|,| =)? )"
                          r"(\d+(?:\.\d+)?)(?: ?(?:g/mol|grams? per mole?|daltons?|da\b))?")
_A_VOLUME = re.compile(r"(?<!half )(?<!quarter )(?<!of )\b(?:a|an)(?= (?:(?:milli|micro)?lit(?:er|re)|ml|mil)\b)", re.I)
# Not weighed: poured, or no single substance.
_POURED = re.compile(r"\b(?:water|buffer|medium|media|ethanol|methanol|isopropanol|dmso|acid|hcl|ammonia|peroxide|"
                     r"mercaptoethanol|formaldehyde|glycerol|enzyme|primers?|dna|rna|oligos?|stock)\b")


class _Ask(NamedTuple):
    text: str                               # normalized, lowercase
    concs: list[Qty]
    volume: Qty | None
    named: list[molar_masses.Named]
    weight: float | None = None             # g/mol, when they said it themselves
    moles: bool = False                     # "0.2 moles in half a liter": molar, or that many in all?


def _norm(text: str) -> str:
    text = _EACH_ONE.sub(lambda m: m[0].split()[0], quickparse.sane(text))
    return quickparse.without_times_and_sizes(_A_VOLUME.sub("1", text)).lower()


def _read(text: str) -> _Ask | None:
    """A "how much to weigh" with a molar strength, and nothing in it that belongs to another question."""
    if len(text) > quickparse.LONGEST_QUESTION:
        return None
    t = _norm(text)
    weights = _WEIGHT_SAID.findall(t)
    if len(weights) > 1:
        return None
    t = _WEIGHT_SAID.sub(r"\1", t)
    t = _MOLE_SOLUTION.sub(lambda m: f"{m[1]} {m[2] or ''}molar", t)
    t = re.sub(r"molar per lit(?:er|re)\b", "molar", t)
    t, moles = _MOLES_IN.subn(lambda m: f"{m[1]} {m[2] or ''}molar", t)
    if quickparse._unreadable(t) or quickparse._of_their_stock(t) or \
            quickparse._HAVE_IT.search(t) or quickparse._MW.search(t) or quickparse._DILUTE.search(t) or \
            quickparse.weighs_a_liquid(t) or not weights and quickparse._asks_else(t):
        return None
    qs = quickparse._quantities(t)
    concs, vols = [q for q in qs if q.family == "conc"], [q for q in qs if q.family == "vol"]
    if not concs or len(vols) > 1 or len(concs) + len(vols) != len(qs) or \
            quickparse._stray(t, [(q.start, q.end) for q in qs]):
        return None
    # A recipe is asked for in other words, too: "how do I make 500 mL of 50 mM Tris and 150 mM NaCl" (one reagent asked
    # for like that is quickparse's).
    if not _HOW_MUCH.search(t) and (len(concs) < 2 or not quickparse._MAKE_CUE.search(t) or re.search(r"\bor\b", t)):
        return None
    return _Ask(t, concs, vols[0] if vols else None, molar_masses.every(t),
                float(weights[0][1]) if weights else None, bool(moles))


def _added(ask: _Ask) -> tuple[molar_masses.Reagent, Qty] | None:
    """"How much NaCl do I add to 1 liter of 50 mM Tris for 150 mM?": the NaCl, and its 150 mM. The Tris is in there
    already, and was weighed in a second time (an audit, 2026-12-22). None for a recipe, which has both."""
    wanted = molar_masses.lookup(quickparse._asked_for(ask.text))
    if len(ask.concs) != 2 or ask.volume is None or wanted is None or not wanted.name:
        return None
    wanted = next((n.reagent for n in ask.named if n.reagent.name == wanted.name), wanted)      # with its "6H2O"
    others = [r is not None and r.name not in ("", wanted.name)
              for r in (molar_masses.lookup(quickparse._name(ask.text, q)) for q in ask.concs)]
    if sum(others) != 1:
        return None
    there, its = ask.concs if others[0] else reversed(ask.concs)
    (has, word), (wants, _) = (quickparse._had(ask.text, q, ask.volume) for q in (there, its))
    return (wanted, its) if has > wants and wants < 0 and word not in quickparse._BESIDE and word != "," else None


def _pairs(ask: _Ask, before: list[str]) -> list[tuple[molar_masses.Reagent, Qty]] | None:
    """Each reagent with its strength, or None when that isn't certain."""
    named = ask.named
    if (added := _added(ask)) is not None:
        return [added]
    if len(ask.concs) > 1:   # "0.2 molar mannitol and 0.1 molar sorbitol": each strength right before its own
        if len(named) != len(ask.concs):
            return None
        out = []
        for q in ask.concs:
            own = [n for n in named for s in n.starts if re.fullmatch(r"\s+(?:of\s+)?", ask.text[q.end:s] or "-")]
            if len(own) != 1:
                return None
            out.append((own[0].reagent, q))
        return out if len({r.name for r, _ in out}) == len(out) else None
    each = bool(_EACH.search(ask.text))
    if not named and (each or _IT.search(ask.text)):
        # The last of their own words that name any: Puck's could be a page's, about somebody else's recipe.
        named = next((n for said in itertools.islice(reversed(before), BACK) if (n := molar_masses.every(_norm(said)))), [])
        if each and len(named) < 2 or not each and len(named) != 1:
            return None
    if not named or len(named) > MOST or (len(named) > 1 and not each):
        return None
    return [(n.reagent, ask.concs[0]) for n in named]


def _say(pairs: list[tuple[molar_masses.Reagent, Qty]], volume: Qty) -> str | None:
    """"Weigh out 18.2 grams of mannitol and 18.2 grams of sorbitol, using 182.17 grams per mole for both."
    A reagent sold in two forms gets an amount for each: the bottle says which."""
    amounts: list[tuple[str, float]] = []
    for r, q in pairs:
        if r.unknown_form:
            return None
        forms = [(r.form, r.mw)] if r.mw is not None else list(molar_masses._BY_NAME[r.name].forms.items())
        for form, mw in forms:
            result = labcalc.run_tool("mass_for_solution", {
                "molecular_weight": mw, "concentration": q.value, "concentration_unit": q.code,
                "volume": volume.value, "volume_unit": volume.code})
            if "error" in result or not result["say"].startswith("weigh out "):
                return None
            what = f" of {r.name} {form}".rstrip() if r.name else ""
            amounts.append((result["say"].removeprefix("weigh out ") + what, mw))
    said, i = [], 0
    for r, _ in pairs:
        n = 1 if r.mw is not None else len(molar_masses._BY_NAME[r.name].forms)
        said.append(" or ".join(a for a, _ in amounts[i:i + n]))
        i += n
    weights = [molar_masses._num(mw) for _, mw in amounts]
    if len(set(weights)) == 1:
        using = f"{weights[0]} grams per mole" + (" for both" if len(weights) == 2 else " for each" if len(weights) > 2 else "")
    else:
        using = f"{', '.join(weights[:-1])} and {weights[-1]} grams per mole"
    listed = said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]
    return f"Weigh out {listed}, using {using}."


def _either(pairs: list[tuple[molar_masses.Reagent, Qty]], volume: Qty) -> str | None:
    """"0.2 moles in half a liter": 18.2 grams if that is the strength, 36.4 if it is the amount."""
    if len(pairs) != 1:
        return None
    (r, q), = pairs
    molar = _say(pairs, volume)
    in_all = _say(pairs, Qty(1.0, "vol", "L", 0, 0))
    if molar is None or in_all is None:
        return None
    amount = in_all.removeprefix("Weigh out ").split(" of " if r.name else ", using ")[0]
    unit = labcalc.UNIT_WORDS[q.code]
    return f"For {labcalc.fmt(q.value)} {unit}: {molar[0].lower()}{molar[1:]} " \
           f"If you mean {labcalc.fmt(q.value)} {unit.replace('molar', 'moles')} in all, {amount}."


def answer(text: str, messages: list[dict]) -> str | None:
    """What to say to `text` after `messages` (the conversation so far): the amounts, the one thing that is
    still missing, or None when this isn't a question about weighing that can be read for certain."""
    before = [m["content"] for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)]
    ask = _read(text)
    if ask is None:
        # "Half a liter.", to "what volume?", whoever worded that
        last = messages[-1].get("content") if messages and messages[-1].get("role") == "assistant" else None
        if not before or not isinstance(last, str) or not re.search(r"\bvolume\b[^?]*\?\s*$", last) or len(text.split()) > 8 \
                or quickparse.another_question(text):
            return None
        t = _norm(text)
        qs = quickparse._quantities(t)
        if len(qs) != 1 or qs[0].family != "vol" or quickparse._stray(t, [(qs[0].start, qs[0].end)]):
            return None
        ask = _read(before[-1])
        if ask is None or ask.volume is not None:
            return None
        ask, before = ask._replace(volume=qs[0]), before[:-1]
    pairs = _pairs(ask, before)
    if ask.weight is not None:   # theirs, for the one reagent it can be about
        name = pairs[0][0].name if pairs and len(pairs) == 1 else "" if not ask.named else None
        if name is None or len(ask.concs) != 1 or not ask.weight:
            return None
        pairs = [(molar_masses.Reagent(name, ask.weight), ask.concs[0])]
    if pairs is None:
        # Something that isn't in the table: its weight is on the bottle, and quickparse.followup takes the answer.
        if not ask.named and ask.volume and len(ask.concs) == 1 and not _EACH.search(ask.text) and not _IT.search(ask.text) \
                and not _POURED.search(ask.text) \
                and quickparse.detect(text, mw=100.0, tools=("mass_for_solution",), several=True):
            return MW_ASK
        return None
    if ask.volume is None:
        return VOLUME_ASK
    if len(pairs) == 1 and pairs[0][0].mw is None and len(ask.concs) == 1:
        return None   # one reagent, form not said: quickparse asks which
    if ask.moles:
        return _either(pairs, ask.volume)
    return _say(pairs, ask.volume)


# "How much would the first one be in 250 milliliters?": of any recipe so far, not only the last.
_ONE_BEFORE = re.compile(r"\b(?:first|second|other|former|earlier|previous|before|(?:big|small|large|strong|weak)\w*)"
                         r"\b")


def worked_out(texts: list[str]) -> set[tuple[float, str]]:
    """Every amount that follows from what they said (their strengths, their volumes, the table's molar
    masses): the model may say these, for they are this server's sums and not its own.

    One recipe at a time: what a question leaves out ("And for 100 milliliters?") is as it was in the one before. Every
    strength went with every volume once: after 0.2 molar in 500 milliliters and 0.1 molar in 100, the strength of the
    one in the volume of the other was let through, half of what was needed (an audit, 2026-12-22)."""
    concs: set[tuple[float, str]] = set()
    vols: set[tuple[float, str]] = set()
    weights: set[float] = set()
    ever: tuple[set, set, set] = (set(), set(), set())
    out: set[tuple[float, str]] = set()
    for text in texts:
        t = _norm(text[:quickparse.LONGEST_QUESTION])
        qs = quickparse._quantities(t)
        new = (*({(q.value, q.code) for q in qs if q.family == family} for family in ("conc", "vol")),
               {n.reagent.mw for n in molar_masses.every(t) if n.reagent.mw is not None})
        for every, some in zip(ever, new):
            every |= some
        if any(new):
            was = ever if _ONE_BEFORE.search(t) else (concs, vols, weights)
            concs, vols, weights = (some or others for some, others in zip(new, was))
        out |= {(mw, "gmol") for mw in weights}
        for (c, cu), (v, vu) in itertools.product(concs, vols):
            moles = c * labcalc._MOLAR[cu] * v * labcalc._VOLUME[vu]
            out.add((moles, "mol"))
            out |= {(moles * mw, "g") for mw in weights}
    return out
