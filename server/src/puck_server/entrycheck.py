"""A lab entry looks itself over once it is dictated (asked for on 2026-12-24; the day before, a slip in the strength of a salt
had gone into the notebook with the weight that belied it right beside it, and nobody noticed for a day):

- do its amounts fit together? What was weighed against the strength and the volume, what was diluted against the stock
  (doubts). The model only copies the amounts out of the entry; the sums are done here, and only with amounts that do
  stand in the entry. Asked to hunt for contradictions itself, it found four in seven real entries, one of them real.
- what do they say they will do later, and when: Puck offers a reminder (later). Again the model only quotes, and the day
  is read by rule (times.py).
- a short version of it, for the top of the entry (short). Never instead of their words, which stay as they were spoken.

Tried on the box's model on 2026-12-24 with 48 entries made up for it (tests/entries-listed.jsonl), 20 of them with a wrong
number. It is not quite the same twice: at worst one of the 20 was missed, for the model had left out a volume (_amounts and
_complete take it from elsewhere in its list since, where they can). None of the 28 right ones was questioned; nor was any
of the notebook's own that fit.

What Puck asks and when is session.py's; what the notebook looks like after it is notebook.py's (parted).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import NamedTuple

from . import labcalc, notebook, quickparse, times, which

log = logging.getLogger(__name__)

WEIGHED_OFF = 0.05     # what was weighed differs by more than this from what strength and volume come to: asked about
DILUTED_OFF = 0.15     # ("1 mL into 50 mL" may be 51 in all)
FITS = 0.02            # a number that would make it fit does so within this...
JUST_SO = 0.005        # ...and one with two digits swapped within this
A_SLIP = 12            # more times too much than this, and not a decimal point or a unit: these don't belong together
MOST_QUESTIONS = 2     # about the amounts of one entry; what else doesn't fit is only written down
MOST_REMINDERS = 3     # offered from one entry
SHORT_FROM_WORDS = 40  # an entry of fewer words is short enough
_ROUND_VOLUMES = (0.01, 0.02, 0.025, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.8, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0)   # liters


# ---- the amounts, as they stand in the entry --------------------------------------------------

_KIND = {"conc_mass": ("strength", 1.0), "%": ("strength", 10.0), "conc_pct": ("strength", 10.0), "conc_molar": ("molar", 1.0),
         "conc_x": ("times", 1.0), "vol": ("volume", 1.0), "mass": ("mass", 1.0)}


class Amount(NamedTuple):
    value: float
    code: str      # "g/L", "mL", "%"
    kind: str      # strength (in g/L; 1 percent is 10) | molar | times | volume (in L) | mass (in g)
    size: float

    def aloud(self) -> str:
        return say(self.value, self.code)


def _kind(code: str) -> tuple[str, float]:
    family, size = quickparse.measure(code)
    if code == "%":
        return "strength", 10.0
    if code == "X":
        return "times", 1.0
    if code in ("M", "mM", "uM", "nM", "pM"):
        return "molar", size
    if family == "vol" or family == "mass":
        return ("volume" if family == "vol" else "mass"), size
    return ("strength", size) if "/" in code else ("", size)


def amount(value: float, code: str) -> Amount | None:
    kind, size = _kind(code)
    return Amount(value, code, kind, value * size) if kind and value > 0 else None


def _exactly(value: float) -> str:
    """As it was said: 4.265, 1000, 0.8."""
    return f"{value:.9f}".rstrip("0").rstrip(".") if value < 1e6 else f"{value:.0f}"


def say(value: float, code: str) -> str:
    number = _exactly(value)
    if code == "X":
        return f"{number}x"
    words = labcalc.UNIT_WORDS.get(code) or {"kg": "kilograms", "g": "grams", "mg": "milligrams", "ug": "micrograms", "ng": "nanograms", "pg": "picograms"}.get(code, code)
    return f"{number} {re.sub(r's(?= per |$)', '', words, count=1) if number == '1' else words}"


_FIGURES = r"(?<![\w.,])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
_NUMBER = re.compile(rf"{_FIGURES}|{quickparse._NUMBER_PHRASE.pattern}|\b(?:an?|half an?) (?=(?:milli|micro)?(?:lit(?:er|re)|gram)s?\b)", re.I)
_WINDOW = 64


class Place(NamedTuple):
    start: int
    number_ends: int
    end: int
    amount: Amount


def _first(text: str) -> tuple[float, str] | None:
    """The quantity this text begins with."""
    read = quickparse.normalize(quickparse.as_units(text)).lower()
    return next(((v, c) for v, c, at in quickparse._located(read) if at == 0), None)


def places(text: str) -> list[Place]:
    """Every amount in their own words, and where it stands there ("three point two six grams per liter" too)."""
    found, at = [], 0
    for m in _NUMBER.finditer(text):
        if m.start() < at:
            continue
        got = _first(text[m.start():m.end() + _WINDOW])
        a = got and amount(*got)
        if not a:
            continue
        # (the fewest of their words that say it: "5 grams" isn't "5 grams per liter")
        ends = [w.end() + m.end() for w in re.finditer(r"[\w%/µμ.]+(?<!\.)", text[m.end():m.end() + _WINDOW])]
        end = next((e for e in ends if _first(text[m.start():e]) == got), None)
        if end is None:
            continue
        found.append(Place(m.start(), m.end(), end, a))
        at = end
    return found


def same(a: Amount, b: Amount) -> bool:
    return a.kind == b.kind and abs(a.size - b.size) <= 1e-6 * max(a.size, b.size)


# ---- what is asked of the model ---------------------------------------------------------------

_TEXT = {"type": "string"}


def _list_of(**fields) -> dict:
    return {"type": "array", "items": {"type": "object", "properties": fields, "required": [*fields]}}


AMOUNTS = (
    "A scientist dictated this lab entry. List the amounts in it, each copied word for word from the entry with its unit "
    "(\"5 grams per liter\", \"500 mL\"), and \"\" for what they don't say.\n"
    "weighed: every solid they weighed or dissolved for a solution or a gel: what it is, the strength they say it should "
    "have, the volume it was made up to, and the weight they took.\n"
    "diluted: every stock they diluted: what it is, the strength of the stock, the volume of stock they added, the total "
    "volume it went into, and the strength it should have then.\n"
    "Never work anything out, and never fill in what they do not say.")
AMOUNTS_SCHEMA = {"type": "object", "required": ["weighed", "diluted"], "properties": {
    "weighed": _list_of(what=_TEXT, strength=_TEXT, volume=_TEXT, weighed=_TEXT),
    "diluted": _list_of(what=_TEXT, stock=_TEXT, added=_TEXT, volume=_TEXT, final=_TEXT)}}
AMOUNTS_MOST = 400


_STRENGTHS = ("strength", "molar", "times")
_PARTS = {"weighed": {"strength": ("strength",), "volume": ("volume",), "weighed": ("mass",)},
          "diluted": {"stock": _STRENGTHS, "added": ("volume",), "volume": ("volume",), "final": _STRENGTHS}}

# Asked for the amounts, the model leaves one out sooner than it makes one up: of eight lists of one entry, seven said what
# the agarose weighed, and not for which gel, though both stand there (2026-12-24). So it is asked once more about just
# those, and it can only choose among what does stand in the entry.
LEFT_OUT = ("A scientist dictated this lab entry:\n\n{entry}\n\nAnswer by what the entry says about that very thing, and with "
            "\"none\" where it doesn't say. An amount that belongs to something else is no answer.")
_WHICH = {("weighed", "strength"): "how strong was it to be?", ("weighed", "volume"): "which volume of liquid did it go into?",
          ("weighed", "weighed"): "how much of it did they weigh?", ("diluted", "stock"): "how strong is its stock?",
          ("diluted", "added"): "how much of the stock did they add?", ("diluted", "volume"): "which volume did they add it to?",
          ("diluted", "final"): "how strong was it to be after that?"}
_NONE = "none"
MOST_LEFT_OUT = 8      # parts asked for at once
LEFT_OUT_MOST = 200


class LeftOut(NamedTuple):
    question: str
    schema: dict
    of: list[tuple[str, int, str]]   # which list, which row of it, which part


def _amounts(listed: dict | None, there: list[Place]) -> dict[str, list[tuple[str, dict[str, Amount | None]]]]:
    """Of what and how much, line by line of both lists, as far as it stands in the entry."""
    out = {kind: [(_name(row.get("what")), {k: _one(row.get(k), kinds, there) for k, kinds in parts.items()}) for row in _rows(listed, kind)]
           for kind, parts in _PARTS.items()}
    # What a stock went into stands in the other list now and then, beside the same thing at the same strength.
    for what, a in out["diluted"]:
        if a["volume"] is None and a["final"] is not None:
            into = [b["volume"] for of, b in out["weighed"] if b["volume"] and b["strength"] and same(b["strength"], a["final"]) and
                    which.words(of) - {"stock"} == which.words(what) - {"stock"} and not (a["added"] and same(a["added"], b["volume"]))]
            a["volume"] = into[0] if len(into) == 1 else None
    return out


def left_out(text: str, listed: dict | None) -> LeftOut | None:
    """What the model is asked once more: the parts it left out where the entry has an amount that could be meant."""
    there, asks, of, choices = places(text), [], [], {}
    rows = _amounts(listed, there)
    for name, parts in _PARTS.items():
        for i, (called, has) in enumerate(rows[name]):
            missing = [k for k, a in has.items() if a is None]
            known = [k for k in has if k not in missing]
            if not missing or len(known) < (1 if name == "weighed" else 2) or len(of) + len(missing) > MOST_LEFT_OUT:
                continue
            could = {k: _could_be(text, there, k, parts[k], has) for k in missing}
            if not all(could.values()):   # (it can't be worked out in any case)
                continue
            what = called or "that"
            knew = ", ".join(f"{_KNOWN[name, k]} {has[k].aloud()}" for k in known)
            for k in missing:
                of.append((name, i, k))
                asks.append(f"{len(of)}. {what} ({knew}): {_WHICH[name, k]}")
                choices[str(len(of))] = {"type": "string", "enum": [*could[k], _NONE]}
    if not of:
        return None
    return LeftOut("\n".join(asks), {"type": "object", "properties": choices, "required": [*choices]}, of)


_KNOWN = {("weighed", "strength"): "to be", ("weighed", "volume"): "it went into", ("weighed", "weighed"): "they weighed",
          ("diluted", "stock"): "the stock is", ("diluted", "added"): "they added", ("diluted", "volume"): "it went into",
          ("diluted", "final"): "to be"}


def _could_be(text: str, there: list[Place], part: str, kinds: tuple[str, ...], has: dict[str, Amount | None]) -> list[str]:
    """The amounts of the entry that could stand there, in their words, each once."""
    other = {"stock": "final", "final": "stock", "added": "volume", "volume": "added"}.get(part)
    beside = has.get(other) if other else None
    out: dict[tuple, str] = {}
    for p in there:
        a = p.amount
        if a.kind not in kinds or beside is not None and (same(a, beside) or a.kind != beside.kind):
            continue
        out.setdefault((a.kind, round(a.size, 12)), re.sub(r"\s+", " ", text[p.start:p.end]))
    return [*out.values()][:10]


def put_in(listed: dict, asked: LeftOut, got: dict | None) -> dict:
    """The list with what the second look found."""
    if not isinstance(got, dict):
        return listed
    out = {name: [dict(row) for row in _rows(listed, name)] for name in _PARTS}
    for n, (name, i, part) in enumerate(asked.of, 1):
        said = got.get(str(n))
        if isinstance(said, str) and said != _NONE:
            out[name][i][part] = said
    return out


def _rows(listed: dict | None, name: str) -> list[dict]:
    got = listed.get(name) if isinstance(listed, dict) else None
    return [r for r in got if isinstance(r, dict)][:20] if isinstance(got, list) else []


# ---- what the model says it copied, against what the entry says -------------------------------
# (The amounts above are held to the entry by `places`, which reads them out of their own words. Everything else a
# model is asked to copy -- a name, a medium, a sentence about how something looks -- is held to it by these, which
# cultures.py and recipes.py are built on: a register of things that were never said would be worse than no register.)

# The micro sign and the Greek mu, as the "u" a model writes in their place. Without this they were thrown away with
# the punctuation, so "50 µL of nystatin" read the same as "50 L of nystatin" -- a quote a millionfold out was taken
# for one of theirs -- while the "50 uL" the model really does write matched nothing at all (2026-12-25).
_MICRO = str.maketrans({"\u00b5": "u", "\u03bc": "u"})


def flat(text: str) -> str:
    """Words and numbers only, so what the model writes back can be compared with what they said whatever it does to
    the spacing, the case, the punctuation and the micro sign."""
    return re.sub(r"[^a-z0-9]+", " ", quickparse.normalize(text).lower().translate(_MICRO)).strip()


def _haystacks(words: str) -> tuple[str, str]:
    """The entry as it was dictated, and as it reads without its "um"s: a model told to copy leaves those out."""
    return flat(words), flat(notebook.aloud(words))


def _laid_flat(text: str) -> tuple[str, list[int]]:
    """Flattened as flat() does, and where each character of the flat form stands in `text`. quickparse.normalize is
    left out on purpose: it rewrites numbers ("1,500" -> "1500"), and a rewritten run cannot be pointed back at."""
    out, at, space = [], [], True
    for i, raw in enumerate(text):
        ch = raw.lower()
        ch = raw if len(ch) != 1 else ch          # (a letter whose small form is longer is none of ours)
        ch = "u" if ch in ("\u00b5", "\u03bc") else ch
        if ch.isascii() and (ch.isalpha() or ch.isdigit()):
            out.append(ch)
            at.append(i)
            space = False
        elif not space:
            out.append(" ")
            at.append(i)
            space = True
    while out and out[-1] == " ":
        out.pop()
        at.pop()
    return "".join(out), at


def _as_they_wrote_it(words: str, said: str) -> str:
    """The run in the entry itself that the model is copying, in their characters -- so what goes into a register is
    what they wrote, not the model's rendering of it.

    The comparison that keeps a quote ignores case and the micro sign, which is right: a model varies both freely.
    But then storing *its* spelling put "5 mm" in the register where they had written 5 mM, and "50 uL" where they had
    written 50 µL. The run is looked for again here, and used only where the entry holds it exactly once -- two runs
    that flatten alike may be written differently, and there would be no telling which was meant. "" to keep the
    model's words, which is what happens for a run whose numbers quickparse rewrote (2026-12-25)."""
    want, _ = _laid_flat(said)
    if not want:
        return ""
    for hay in (words, notebook.aloud(words)):
        flattened, at = _laid_flat(hay)
        if flattened.count(want) != 1:
            continue
        i = flattened.index(want)
        return _as_it_sits(hay[at[i]:at[i + len(want) - 1] + 1], said)
    return ""


def _as_it_sits(span: str, said: str) -> str:
    """A capital a run has only for standing at the start of one of their sentences is not part of the words: a
    component list would read "Sodium citrate at 4 grams per liter" under one entry and "sodium citrate" under the
    next, by where in the sentence it fell. Puck stores it small and puts the capital back when it speaks
    (cultures.capital). Only ever lowered, and only where an ordinary word begins it -- "MS salts" and "pH 5.6" keep
    what they have, whatever the model made of them."""
    if said[:1].islower() and span[:1].isupper() and span[1:2].islower():
        return span[:1].lower() + span[1:]
    return span


def quoted(words: str, wrote: object, most: int = 400, least: int = 3, sentences: int = 1) -> str:
    """What the model says it copied out of this entry, where that run of words really does stand there; "" where it
    wrote them itself, and "" for the very short strings that would stand in anything.

    `sentences`: how many of theirs the run may cross. One by default, because a run of their words can be a true run
    and still be nonsense as an answer: "on MS with BAP now. The fennel plate is on MS with gelrite" stands word for
    word in an entry that moves on from one culture to the next, and read back as one culture's medium it is a
    statement about two (2026-12-25). `least`: a name may be shorter than a sentence of theirs -- a plate called B2
    is a name an entry can use, and three characters refused every one of them.
    """
    said = quickparse.trimmed(" ".join(str(wrote or "").split())[:most], " .,;:!?-\"'")
    want = flat(said)
    if len(want) < least:
        return ""
    if len(re.findall(r"[.!?](?:\s|$)", said)) >= sentences:
        return ""
    if not any(want in hay for hay in _haystacks(words)):
        return ""
    return _as_they_wrote_it(words, said) or said


def has_sums(text: str) -> bool:
    """Is there enough in it to hold against each other? Most entries have not, and the model isn't asked."""
    kinds = [p.amount.kind for p in places(text)]
    strengths = max((kinds.count(k) for k in ("strength", "molar", "times")), default=0)
    return "mass" in kinds and "strength" in kinds and "volume" in kinds or strengths >= 2 and kinds.count("volume") >= 2


# ---- what doesn't fit -------------------------------------------------------------------------

@dataclass(frozen=True)
class Doubt:
    """Amounts of one entry that don't fit together. Their names: strength, volume, weighed -- stock, added, volume, final
    -- or ph."""
    kind: str                                 # weighed | diluted | ph | usual (it is another strength than ever before)
    what: str                                 # "MS salts"
    amounts: dict[str, Amount] = field(hash=False)
    is_off: str = ""                          # the one that is likely wrong, "" when it could be any of them...
    rather: Amount | None = None              # ...and what it would have to be
    because: str = ""                         # "as usual", "like last time": that is what they made it before (usual.py)

    def states(self, past: bool = False) -> str:
        a = self.amounts
        if self.kind == "ph":
            return f"a pH of {_exactly(a['ph'].value)} can't be"
        if self.kind == "usual":
            return f"{a['strength'].aloud()} of {self.what}" + (
                f", where it is usually {_number_or_all(self.rather, a['strength'])}" if self.rather is not None else "")
        if self.kind == "weighed":
            comes_to = _like(a["strength"].size * a["volume"].size, a["weighed"])
            return (f"{a['strength'].aloud()} in {a['volume'].aloud()} is {comes_to.aloud()}, but "
                    f"{a['weighed'].aloud() + ' were weighed' if past else 'you weighed ' + _number_or_all(a['weighed'], comes_to)}")
        makes = _like(a["stock"].size * a["added"].size / a["volume"].size, a["final"])
        stock = re.sub(r"s(?= per )", "", a["stock"].aloud(), count=1)   # ("a 50 milligram per milliliter stock")
        return (f"{a['added'].aloud()} of a {stock} stock in {a['volume'].aloud()} makes {makes.aloud()}, "
                f"not {_number_or_all(a['final'], makes)}")

    def question(self) -> str:
        """"3.26 grams per liter in 1000 milliliters is 3.26 grams, but you weighed 4.265. Did you mean 4.26 grams per
        liter?" """
        if self.kind == "usual":
            a = self.amounts["strength"]
            return f"You said {a.aloud()} of {self.what}, and usually it's {_number_or_all(self.rather, a)}. Did you mean {self.rather.aloud()}?"
        said = self.states()
        ask = "Which number is off?" if self.rather is None else \
            f"Did you mean {_exactly(self.rather.value) if self.kind == 'ph' else self.rather.aloud()}{f', {self.because}' if self.because else ''}?"
        return f"{said[0].upper()}{said[1:]}. {ask}"

    def to_check(self) -> str:
        said = self.states(past=True)
        return f"{said[0].upper()}{said[1:]}."

    def off(self) -> float:
        """What it is, for what it should be: 1 where it fits, 2 for twice too much."""
        return self.came_to().size / self.said_strength().size

    def said_strength(self) -> Amount:
        return self.amounts["strength" if self.kind != "diluted" else "final"]

    def makes(self) -> list[tuple[str, Amount]]:
        """What this says of how strong they make things: [("kanamycin", 50 ug/mL), ("kanamycin stock", 50 mg/mL)]."""
        if self.kind == "ph" or not self.what:
            return []
        if self.kind == "diluted":
            return [(self.what, self.amounts["final"]), (stock_of(self.what), self.amounts["stock"])]
        return [(self.what, self.amounts["strength"])]

    def came_to(self) -> Amount:
        """How strong it is by its other amounts, in the unit it was said in."""
        a = self.amounts
        if self.kind == "weighed":
            return _like(a["weighed"].size / a["volume"].size, a["strength"])
        return _like(a["stock"].size * a["added"].size / a["volume"].size, a["final"])

    def fits(self) -> bool:
        if self.kind == "ph":
            return self.amounts["ph"].value <= 14
        if self.kind == "usual":
            return self.rather is None or same(self.amounts["strength"], self.rather)
        return abs(self.off() - 1) <= (WEIGHED_OFF if self.kind == "weighed" else DILUTED_OFF)

    def belongs(self) -> bool:
        """Can these be amounts of one thing at all? A slip is a digit, a decimal point or a unit. Held against the yield of
        its DNA, 100 milligrams of leaf were 17,000 times too many, and Puck would have asked which number is off."""
        if self.kind in ("ph", "usual") or 1 / A_SLIP <= self.off() <= A_SLIP:
            return True
        return any(abs(self.off() / ten - 1) <= WEIGHED_OFF for ten in (100, 1000, 0.01, 0.001))


def _like(size: float, other: Amount) -> Amount:
    """An amount worked out, in the unit of the one it is held against, to the three figures that are heard."""
    per = other.size / other.value
    return Amount(float(f"{size / per:.3g}"), other.code, other.kind, size)


def _number_or_all(a: Amount, beside: Amount) -> str:
    return _exactly(a.value) if a.code == beside.code else a.aloud()


def _one(said, kinds: tuple[str, ...], there: list[Place]) -> Amount | None:
    """The one amount in what the model copied out, if it does stand in the entry: judged by the amount, for "1,000 mL"
    comes back as "1000 mL", and a line break is no part of it."""
    got = {(v, c) for v, c in quickparse.written_quantities(str(said or "")[:200])}
    found = [a for a in (amount(*q) for q in got) if a is not None and a.kind in kinds]
    if len(found) != 1 or not any(same(found[0], p.amount) for p in there):
        return None
    return found[0]


_PH = re.compile(r"\bp\.?h\b\.?(?:\s+(?:of|is|was|to|at|about|around|came to|reads?|says|should be|adjusted to|now|it's))*\s+(?P<n>\d+(?:\.\d+)?)(?![\d.]*\s*(?:%|percent|m[lL]\b|mg|g\b))", re.I)


def _ph(text: str) -> list[Doubt]:
    out = []
    for m in _PH.finditer(text):
        n = m["n"]
        if float(n) <= 14 or "." not in n and len(n) > 3:   # ("the pH 1450" is a meter)
            continue
        rather = float(f"{n[0]}.{n[1:]}") if "." not in n else 0   # ("pH 74", the point not heard)
        out.append(Doubt("ph", "pH", {"ph": Amount(float(n), "pH", "ph", float(n))}, *(
            ("ph", Amount(rather, "pH", "ph", rather)) if rather else ())))
    return out


def _complete(listed: dict | None, there: list[Place]) -> list[Doubt]:
    """Everything in it that has all its amounts, whether they fit or not."""
    out, without_volume = [], []
    for kind, rows in _amounts(listed, there).items():
        for what, a in rows:
            if kind == "weighed" and a["strength"] and a["weighed"] and a["volume"] is None:
                without_volume.append((what, a))
            if not all(a.values()) or kind == "diluted" and (a["stock"].kind != a["final"].kind or same(a["added"], a["volume"])):
                continue
            if (d := Doubt(kind, what, a)).belongs():
                out.append(d)
    # "1 liter, sucrose 20 grams per liter, weighed 20.02 grams. Agar 8 grams per liter, and I weighed 6.0 grams.": into the
    # same liter, where only one volume was made up in all of the entry
    volumes = [d.amounts["volume"] for d in out if d.kind == "weighed"]
    if volumes and all(same(v, volumes[0]) for v in volumes) and any(d.kind == "weighed" and d.fits() for d in out):
        out += [d for what, a in without_volume if (d := Doubt("weighed", what, {**a, "volume": volumes[0]})).belongs()]
    return out


def made(text: str, listed: dict | None) -> list[tuple[str, Amount]]:
    """What they made how strong, and from how strong a stock, where the amounts bear it out: what Puck learns from an entry."""
    return [x for d in _complete(listed, places(text)) if d.fits() for x in d.makes()]


def stock_of(what: str) -> str:
    return what if re.search(r"\bstock\b", what, re.I) else f"{what} stock"


def doubts(text: str, listed: dict | None, known=None) -> list[Doubt]:
    """What in this entry doesn't fit together, by the amounts the model found in it (AMOUNTS_SCHEMA); and what is a slip away
    from what they have always made (known: usual.Known)."""
    there, out = places(text), _ph(text)
    rows = _complete(listed, there)
    fine = [d for d in rows if d.fits()]
    for d in rows:
        if d in fine or known is not None and known.is_right(d.what, d.said_strength(), d.came_to().size):
            continue
        out.append(_likely(d, there, any(same(d.amounts["volume"], o.amounts["volume"]) for o in fine if o.kind == "weighed"), known)
                   if d.kind == "weighed" else _likely_diluted(d, known))
    if known is not None:
        out += _not_as_usual(text, there, rows, known)
    seen, once = set(), []
    for d in out:   # (listed twice, asked once)
        key = (d.kind, *sorted((k, round(v.size, 12)) for k, v in d.amounts.items()))
        if key not in seen:
            seen.add(key)
            once.append(d)
    return once


def _not_as_usual(text: str, there: list[Place], rows: list[Doubt], known) -> list[Doubt]:
    """"MS salts at 3.26 grams per liter", and no weight to hold it against, where it has always been 4.26. A slip of one
    digit in a number of three or more: 20 and 30 grams per liter of sugar are two recipes. By rule, without the model: that
    very thing is named in the same sentence, and its usual strength isn't."""
    out = []
    for p in there:
        a = p.amount
        if a.kind not in _STRENGTHS or len(_exactly(a.value).replace(".", "").strip("0")) < 3 \
                or any(same(a, x) for d in rows for x in d.amounts.values()):   # (it stands in a sum of its own)
            continue
        sentence = _sentence(text, p.start)
        named, around = which.words(sentence), [q.amount for q in places(sentence)]
        near = [(what, b) for what, b in known.usually() if which.words(what) <= named and b.code == a.code
                and any(same(b, x) for x in _one_digit_off(a)) and not any(same(b, x) for x in around)
                and not any(same(a, x) for x, _ in known.of(what))]
        if len({b.size for _, b in near}) == 1:
            what, b = max(near, key=lambda n: len(which.words(n[0])))   # ("MS salts with vitamins", of the two)
            out.append(Doubt("usual", what, {"strength": a}, "strength", b))
    return out


_BEFORE = {True: "as usual", False: "like last time"}


def _likely_diluted(d: Doubt, known) -> Doubt:
    """Which one is wrong, by how strong they make it and its stock otherwise."""
    if known is None:
        return d
    before = {"stock": known.of(stock_of(d.what)), "final": known.of(d.what)}
    as_ever = {k for k, was in before.items() if any(same(d.amounts[k], a) for a, _ in was)}
    would = [(k, a, usual) for k, was in before.items() if k not in as_ever for a, usual in was
             if a.kind == d.amounts[k].kind and with_amount(d, k, a).fits()]
    if len(would) == 1:
        return replace(d, is_off=would[0][0], rather=would[0][1], because=_BEFORE[would[0][2]])
    if as_ever == {"stock", "final"}:   # (then it is what they added)
        a = d.amounts
        return replace(d, is_off="added", rather=_like(a["final"].size * a["volume"].size / a["stock"].size, a["added"]))
    return d


def _name(said) -> str:
    return re.sub(r"\s+", " ", str(said or "")).strip(" .,")[:60]


def _one_digit_off(a: Amount) -> list[Amount]:
    """The numbers that differ from this one in a single digit: heard wrong, or said wrong."""
    said = _exactly(a.value)
    out = []
    for i, ch in enumerate(said):
        for d in "0123456789" if ch.isdigit() else "":
            other = f"{said[:i]}{d}{said[i + 1:]}"
            if d != ch and not (i == 0 and d == "0" and said[1:2] != ".") and float(other) > 0:
                out.append(Amount(float(other), a.code, a.kind, float(other) * a.size / a.value))
    return out


def _swapped(a: Amount) -> list[Amount]:
    """The number with two neighbouring digits the other way round: 5.6 for 6.5."""
    said, out = _exactly(a.value), []
    digits = [i for i, ch in enumerate(said) if ch.isdigit()]
    for i, j in zip(digits, digits[1:]):
        other = f"{said[:i]}{said[j]}{said[i + 1:j]}{said[i]}{said[j + 1:]}"
        if said[i] != said[j] and not re.match(r"0\d", other):
            out.append(Amount(float(other), a.code, a.kind, float(other) * a.size / a.value))
    return out


def _round(size: float) -> bool:
    """Is this a number somebody makes up to, or a recipe asks for: 0.5, 25, 300?"""
    return float(f"{size:.1g}") == float(f"{size:.4g}") or f"{size:.2e}"[:4] in ("1.20", "1.50", "2.50", "7.50")


def _likely(d: Doubt, there: list[Place], its_volume_fits: bool = False, known=None) -> Doubt:
    """Which of its numbers is wrong, where the others say so. The balance showed the weight, and a strength is said from
    memory: so a strength that is one digit away from fitting, or that stands elsewhere in the entry, is the likely slip;
    unless two digits of the weight the other way round fit better ("6.5 grams", where it takes 5.6: 8 grams per liter for 7
    would do as well, but only nearly). Else a volume that people do make up to, where the strength it would take instead is nobody's recipe, and nothing else
    in the entry goes by that volume. Nobody can tell? Then Puck asks which."""
    a = d.amounts
    want = a["weighed"].size / a["volume"].size   # g/L
    for x, usual in known.of(d.what) if known is not None else ():
        if x.kind == "strength" and abs(x.size / want - 1) <= FITS:
            return replace(d, is_off="strength", rather=x, because=_BEFORE[usual])
    near = [x for x in (*[p.amount for p in there if p.amount.kind == "strength"], *_one_digit_off(a["strength"]), *_swapped(a["strength"]))
            if abs(x.size / want - 1) <= FITS and not same(x, a["strength"])]
    off = min((abs(x.size / want - 1) for x in near), default=1.0)
    for x in _swapped(a["weighed"]):
        if abs(x.size / (a["strength"].size * a["volume"].size) - 1) <= JUST_SO < off:
            return replace(d, is_off="weighed", rather=x)
    if near:
        return replace(d, is_off="strength", rather=min(near, key=lambda x: abs(x.size / want - 1)))
    liters = a["weighed"].size / a["strength"].size
    volume = min(_ROUND_VOLUMES, key=lambda v: abs(liters / v - 1))
    if abs(liters / volume - 1) <= 0.015 and not its_volume_fits and not _round(want / (a["strength"].size / a["strength"].value)):
        rather = Amount(volume * 1000, "mL", "volume", volume) if volume < 1 or a["volume"].code == "mL" else Amount(volume, "L", "volume", volume)
        return replace(d, is_off="volume", rather=rather)
    return d


# ---- their answer to it -----------------------------------------------------------------------

_AS_IT_IS = re.compile(
    r"\W*(?:(?:no|nope|nah|yes|yeah|oh|well|actually|um+|uh+|sorry|puck|it's okay|it's fine)\W+)*(?:"
    r"(?:that'?s|that is|it'?s|it is|they'?re|they are|(?:all of )?(?:it|them|that)(?:'?s| is| are)|(?:the )?numbers? (?:is|are)) (?:all )?"
    r"(?:right|correct|fine|okay|ok|good|true|what i (?:said|meant|did|weighed)|on purpose|intended|as (?:it is|intended))|"
    r"leave (?:it|that|them)(?: (?:as it is|alone|be|like that))?|(?:none|neither)(?: of (?:them|those))?|nothing(?:'?s| is)?(?: (?:off|wrong))?|"
    r"(?:they|it)(?:'?re| are|'s| is) (?:all )?(?:right|correct)|i (?:meant|did) that|on purpose|don'?t change (?:it|that|anything)|keep it|don'?t|"
    r"never ?mind(?: (?:it|that))?|forget (?:it|about it|that)|skip (?:it|that)|drop it|it (?:doesn'?t|does not) matter|no matter|whatever)"
    r"(?:\W+(?:thanks|thank you|puck|please|as it is))*\W*", re.I)
# To "Did you mean 4.26 grams per liter?", what else is a yes. (With a "no" in front it is what stands there that is right.)
THATS_IT = re.compile(
    r"\W*(?:(?:yes|yeah|yep|yup|oh|ah|um+|uh+|sure|exactly|indeed|puck|sorry|right|correct|my bad|my mistake|please|okay|ok)\W+)*(?:"
    r"(?:(?:that|this|it)(?:'?s| is| was)|you'?re|you are) (?:right|correct|true|it|the one|what i (?:meant|said|mean|wanted(?: to say)?))|"
    r"right|correct|exactly|indeed|i (?:did|do|meant that)|(?:please )?(?:fix|change|correct|update|do) (?:it|that|this))"
    r"(?:\W+(?:puck|thanks|thank you|yes|yeah|please|sorry|then|i did))*\W*", re.I)
# ...and what leaves it open: it is marked in the notebook. ("Let me check." is something else: Puck waits.)
NO_IDEA = re.compile(
    r"\W*(?:(?:um+|uh+|well|hm+|oh|sorry|puck|honestly|actually|no|yeah|okay|ok)\W+)*(?:"
    r"(?:i )?(?:really |honestly )?(?:(?:don'?t|do not|can'?t|cannot|couldn'?t) (?:know|remember|recall|say|tell(?: you)?)|dunno)|no idea|no clue|"
    r"(?:i'?m |i am )?not (?:really |quite |so )?(?:sure|certain)|(?:i(?:'?d|'ll| would| will)? have to|i need to) (?:check|look|see)(?: (?:it|that|this|them))?(?: up)?|"
    r"(?:i'?ll|i will|let me|we'?ll|i(?:'?d|'ll| would| will)? have to|i need to) (?:check|look|see|figure)(?: (?:it|that|this|them))?(?: up| out)? "
    r"(?:later|tomorrow|afterwards|another time|some other time|when i'?m .{2,30})|"
    r"(?:not now|later|another time|some other time|ask me (?:later|again later|another time|tomorrow))|"
    r"(?:just )?(?:mark|flag|note) (?:it|that|this)(?: (?:as something )?to check| down| for later)?)"
    r"(?:\W+(?:right now|now|yet|puck|sorry|thanks|thank you|please|which|which one|which(?: one)? is (?:off|wrong)|anymore|any more))*\W*", re.I)
# Right after a number was put right: as it was, please.
BACK = re.compile(
    r"\W*(?:(?:no|nope|oh|sorry|wait|actually|hm+|um+|uh+|puck|please|okay|ok|and)\W+)*(?:"
    r"undo(?: (?:that|it|this|the (?:last )?(?:change|fix)))?|(?:change|put|turn|set|switch) (?:it|that) back(?: to (?:what it was|how it was|before|the way it was))?|"
    r"take (?:it|that) back|revert(?: (?:it|that))?|(?:it|that|the (?:first|old) (?:one|number)|what i said(?: before)?) was (?:right|correct)(?: (?:before|the first time|originally|after all))?|"
    r"(?:leave|keep) it (?:as|like|the way) it was)(?:\W+(?:please|puck|thanks|thank you|sorry))*\W*", re.I)
_A_NUMBER = re.compile(rf"{_FIGURES}|{quickparse._NUMBER_PHRASE.pattern}", re.I)
_FIELD = (("weighed", r"\b(?:weigh(?:ed|t)?|mass|grams|balance|scale)\b"), ("volume", r"\b(?:volume|total)\b"),
          ("strength", r"\b(?:strength|concentration|recipe|per lit(?:er|re))\b"), ("stock", r"\bstock\b"),
          ("added", r"\b(?:added|put in|took)\b"), ("final", r"\bfinal\b"))


def answered(d: Doubt, text: str, asked: str = "") -> tuple[str, str, Amount | None]:
    """What they say to that question: ("change", which amount, what it is), ("right", "", None) when the entry is right as
    it stands, ("which", an amount's name, None) when they name one without its number, or ("", "", None) for anything
    else. A plain yes or no isn't read here (commands.answer_to_offer). asked: the amount Puck has asked for by its name
    ("What did you weigh?"): that may well be a number that stands elsewhere in it."""
    if _AS_IT_IS.fullmatch(text):
        return "right", "", None
    if len(text.split()) > 24 or text.rstrip().endswith("?"):
        return "", "", None
    known = [d.amounts[asked]] if asked else [*d.amounts.values()]
    new = [p.amount for p in places(text) if not any(same(p.amount, a) for a in known)]
    if asked and len(new) == 1 and new[0].kind == d.amounts[asked].kind:
        return "change", asked, new[0]
    if len(new) == 1:
        fields = [k for k, a in d.amounts.items() if a.kind == new[0].kind]
        if len(fields) > 1:   # ("added" and "volume", "stock" and "final": the one they name, or the one it fits)
            named = [k for k, words in _FIELD if k in fields and re.search(words, text, re.I)]
            fields = named if len(named) == 1 else [k for k in fields if with_amount(d, k, new[0]).fits()] or fields
        return ("change", fields[0], new[0]) if len(fields) == 1 else ("", "", None)
    if new:
        return "", "", None
    numbers = [float(n) for m in _A_NUMBER.finditer(text) if (n := _figure(m[0]))]
    numbers = [n for n in numbers if not any(n == a.value for a in known)]
    around = re.sub(r"[^a-z' ]", " ", _A_NUMBER.sub(" ", text).lower())
    if len(numbers) == 1 and _LITTLE_ELSE.fullmatch(around):
        n = numbers[0]
        if d.kind == "ph":
            return ("change", "ph", Amount(n, "pH", "ph", n)) if 0 < n <= 14 else ("", "", None)
        tried = [(k, Amount(n, a.code, a.kind, n * a.size / a.value)) for k, a in d.amounts.items()]
        if asked:
            return "change", asked, dict(tried)[asked]
        named = [k for k, words in _FIELD if re.search(words, text, re.I)]
        fit = [t for t in tried if t[0] in named] if len(named) == 1 else [t for t in tried if with_amount(d, *t).fits()]
        if len(fit) != 1 and d.is_off:   # (it fits none of them, or more than one: Puck asked about this one)
            fit = [t for t in tried if t[0] == d.is_off]
        return ("change", *fit[0]) if len(fit) == 1 else ("", "", None)
    if not numbers:
        named = [k for k, words in _FIELD if k in d.amounts and re.search(words, text, re.I)]
        if len(named) == 1 and len(around.split()) <= 8:
            return "which", named[0], None
    return "", "", None


_LITTLE_ELSE = re.compile(r"\s*(?:(?:no|nope|yes|yeah|oh|um+|uh+|well|sorry|actually|it|it's|its|was|is|should|be|have|been|said|i|meant|mean|say|make|that|that's|"
                          r"the|a|of|weighed|weight|volume|strength|concentration|stock|final|added|put|in|to|rather|not|but|puck|please|thanks|and|ph|point|correct|"
                          r"right|number|one|supposed|took|balance|total|sure|okay|ok|with)\s*)*", re.I)


def _figure(said: str) -> float | None:
    try:
        return float(quickparse.normalize(said).replace(",", ""))
    except ValueError:
        return None


def with_amount(d: Doubt, name: str, a: Amount) -> Doubt:
    return replace(d, amounts={**d.amounts, name: a}, is_off="", rather=None, because="")


def an_amount(value: float, code: str) -> Amount | None:
    return Amount(value, "pH", "ph", value) if code == "pH" and value > 0 else amount(value, code)


def still_in_doubt(others: list[Doubt], old: Amount, new: Amount) -> list[Doubt]:
    """What else didn't fit, now that this amount is another one: it may be in there too (one volume for two salts)."""
    out = []
    for d in others:
        for k, a in d.amounts.items():
            if same(a, old):
                d = with_amount(d, k, new)
        if not d.fits():
            out.append(d)
    return out


_ASKED_NAME = {"strength": "What strength should it be?", "volume": "What was the volume?", "weighed": "What did you weigh?",
               "stock": "How strong was the stock?", "added": "How much of it did you add?", "final": "What should it come to?",
               "ph": "What was the pH?"}


def ask_for(name: str) -> str:
    return _ASKED_NAME.get(name, "What should it be?")


# ---- put right in their words -----------------------------------------------------------------

def put_right(text: str, d: Doubt, name: str, new: Amount) -> str | None:
    """The entry with that amount as it should be: in its place beside the others, and wherever else it is said of the same
    thing. None when it isn't found (then nothing is changed)."""
    old = d.amounts[name]
    if d.kind == "ph":
        was = [m for m in _PH.finditer(text) if float(m["n"]) == old.value]
        for m in reversed(was):
            text = f"{text[:m.start('n')]}{_exactly(new.value)}{text[m.end('n'):]}"
        return text if was else None
    there = places(text)
    spots = [p for p in there if same(p.amount, old)]
    if not spots:
        return None
    beside = [p.start for k, a in d.amounts.items() if k != name for p in there if same(p.amount, a)]
    middle = sorted(beside)[len(beside) // 2] if beside else 0
    nearest = min(spots, key=lambda p: min((abs(p.start - b) for b in beside), default=abs(p.start - middle)))
    whose = which.words(d.what)
    also = [p for p in spots if p is not nearest and whose and whose & which.words(_sentence(text, p.start))]
    return _put_there(text, [nearest, *also], new)


def _put_there(text: str, spots: list[Place], new: Amount) -> str:
    for p in sorted(spots, key=lambda p: -p.start):
        if p.amount.code == new.code:   # (their own word for the unit stays)
            its_unit = text[p.number_ends:p.end]
            text = f"{text[:p.start]}{_exactly(new.value)}{its_unit if its_unit[:1] in ' -' else ' ' + its_unit.strip()}{text[p.end:]}"
        else:
            text = f"{text[:p.start]}{new.aloud()}{text[p.end:]}"
    return text


def put_right_there_too(text: str, old: Amount, new: Amount) -> str | None:
    """The same in something else that was made of the entry (a fact Puck remembers, what the night reads of the day):
    wherever that amount stands in it. None where it doesn't."""
    if old.kind == "ph":
        there = [m for m in _PH.finditer(text) if float(m["n"]) == old.value]
        for m in reversed(there):
            text = f"{text[:m.start('n')]}{_exactly(new.value)}{text[m.end('n'):]}"
        return text if there else None
    spots = [p for p in places(text) if same(p.amount, old)]
    return _put_there(text, spots, new) if spots else None


def _sentence(text: str, at: int) -> str:
    begins = max((m.end() for m in re.finditer(r"[.!?]\s+|\n", text[:at])), default=0)
    ends = re.search(r"[.!?](?:\s|$)|\n", text[at:])
    return text[begins:at + ends.start() if ends else len(text)]


def fixed_aloud(old: Amount, new: Amount) -> str:
    """The sentence that says so. (memory.py reads it too: what was dictated keeps its old number in the record, and what
    is learned from it at night must have the new one.)"""
    if new.kind == "ph":
        return f"Fixed: pH {_exactly(new.value)}, not {_exactly(old.value)}."
    return f"Fixed: {new.aloud()}, not {_number_or_all(old, new)}."


FIXED = re.compile(r"^Fixed: (?P<new>.+?), not (?P<old>.+?)\.(?:\s|$)")


def what_was_fixed(said: str) -> tuple[Amount, Amount] | None:
    """(as it was, as it is), by that sentence."""
    m = FIXED.match(said)
    if m is None:
        return None
    if (ph := re.fullmatch(r"pH (\d+(?:\.\d+)?)", m["new"])) is not None:
        return Amount(float(m["old"]), "pH", "ph", float(m["old"])), Amount(float(ph[1]), "pH", "ph", float(ph[1]))
    new = places(m["new"])
    old = places(m["old"]) or (places(f"{m['old']}{m['new'][new[0].number_ends:]}") if new else [])   # ("not 3.26": of the same unit)
    return (old[0].amount, new[0].amount) if len(old) == 1 and len(new) == 1 else None


# ---- what will be done later ------------------------------------------------------------------

LATER = ("A scientist dictated this lab entry. later: what they say they still have to do or will do later, and when, each "
         "copied from the entry: what (a few words that begin with a verb: \"check the plates\") and when (their own words: "
         "\"on Friday\", \"in three days\"). Only what has a time in the entry. Say nothing that isn't in the entry; an empty list "
         "when there is nothing.")
LATER_SCHEMA = {"type": "object", "required": ["later"], "properties": {"later": _list_of(what=_TEXT, when=_TEXT)}}
LATER_MOST = 200


class Later(NamedTuple):
    what: str          # "check the plates"
    when: str          # "in three days"
    at: datetime


def has_later(text: str, said_at: datetime) -> bool:
    """Is a day or an hour named in it that lies ahead? Else the model isn't asked what comes later."""
    return any(w.at is not None and w.at > said_at for w in _ahead_in(text, said_at))


_WENT_BEFORE = re.compile(r"\b(?:ago|last|since|started|was|were|did|yesterday)\W*$", re.I)


def _ahead_in(text: str, now: datetime) -> list[times.When]:
    return [w for w in times.every(text, now) if not _WENT_BEFORE.search(text[max(0, w.start - 24):w.start])
            and {*w.pieces} & {"day"}]


def later(text: str, listed: dict | None, said_at: datetime) -> list[Later]:
    """What they will do later, with a time that can be told and lies ahead (LATER_SCHEMA)."""
    rows = listed.get("later") if isinstance(listed, dict) else None
    flat, out = _flat(text), []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        what, when = _name(row.get("what")), _name(row.get("when"))
        if not what or not when or _flat(when) not in flat:
            continue
        named = _ahead_in(when, said_at)
        if len(named) != 1 or named[0].at is None or named[0].at <= said_at:
            continue
        what = re.sub(r"^(?:to|i(?:'?ll| will| need to| have to| should)|we(?:'?ll| will| need to| have to)|will|need to|have to|and|then)\s+", "", what, flags=re.I)
        what = _without_its_time(what, said_at)
        words = which.words(what)
        if len(words) < 2 and (len(what.split()) < 2 or not words - _SAYS_LITTLE) or not words <= which.words(text):
            continue   # (nobody would know what it is about; or a word of it was never said)
        if _somebody_elses(text, what):
            continue
        if all(o.what.lower() != what.lower() for o in out):
            out.append(Later(what[:1].lower() + what[1:] if what[1:2].islower() else what, when, named[0].at))
    return sorted(out, key=lambda o: o.at)[:MOST_REMINDERS]


_SAYS_LITTLE = frozenset(which._bare(w) for w in "check do look see get make go come continue finish start try take use put repeat".split())
_THEY_WILL = re.compile(
    r"\b(?:[Hh]e|[Ss]he|(?!(?:The|Then|It|They|This|That|These|Those|We|I|You|Tomorrow|Next|On|In|And|But|So)\b)[A-Z][a-z]+)"
    r"(?:'?ll| will|'s going to| is going to| has to| needs to| wants to| said (?:he|she|they)(?:'?ll| will|'d| would))(?: [\w']+){0,8}? $")


def _somebody_elses(text: str, what: str) -> bool:
    """"Dave said he'll come by on Friday to look at the centrifuge." is no task of theirs. (The plates that have to be moved are.)"""
    said = what.split()
    at = next((i for n in range(len(said), 0, -1) if (i := text.lower().find(" ".join(said[:n]).lower())) >= 0), -1)
    before = re.split(r"[.!?;]\s", text[:max(at, 0)])[-1]
    return (m := _THEY_WILL.search(before)) is not None and not re.search(r"\b(?:I|we)\b", before[m.start():])


def _without_its_time(what: str, now: datetime) -> str:
    named = times.every(what, now)
    if named and not what[named[-1].end:].strip(" .,"):
        return what[:named[-1].start].strip(" .,") or what
    return what


def _flat(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


# ---- the short version ------------------------------------------------------------------------

SHORT = ("A scientist dictated this lab entry. Write it as short, clear lines for a lab notebook, in their words, in the same "
         "order: no filler words, no repeats. Where they correct themselves, only the correction. Keep every number, unit and name "
         "exactly. Add nothing. title: what it is about, in three to eight words.")
SHORT_SCHEMA = {"type": "object", "required": ["title", "lines"], "properties": {
    "title": _TEXT, "lines": {"type": "array", "items": _TEXT}}}
SHORT_MOST = 460


def short(text: str, written: dict | None) -> list[str] | None:
    """The short version as the model wrote it: its title, then its lines. A line with a number that the entry hasn't, or
    with one beside another thing than there, gives way to their own words about it. None when those aren't found, or when
    it isn't any shorter: then the entry stays as it is."""
    from . import beside
    if not isinstance(written, dict) or not isinstance(written.get("lines"), list):
        return None
    lines = [re.sub(r"\s+", " ", str(x)).strip().strip("-*• ").strip() for x in (written.get("title") or "", *written["lines"][:40])]
    title, body = lines[0].rstrip("."), [x for x in lines[1:] if x]
    theirs = _numbers(text)

    def holds(line: str) -> bool:
        said = re.sub(r"^\d+[.)]\s+", "", line)   # (a name in a list, "2. ...", is no number of theirs)
        return _numbers(said) <= theirs and not (beside.has_a_reading(said) and beside.says_it_of_the_wrong_thing(said, text))
    if not holds(title):
        return None
    out: list[str] = []
    for line in body:
        if not holds(line):
            log.info("a line of the short version has a number that isn't there, or beside another thing: their own words instead")
            if (own := _in_their_words(line, text)) is None:
                return None
            line = own
        if line not in out:
            out.append(line)
    return [title, *out] if out and sum(len(x.split()) for x in out) <= 0.95 * len(text.split()) else None


def _numbers(text: str) -> set:
    return quickparse.numbers_in(quickparse.normalize(text)) | quickparse.numbers_in(text)


def _names(text: str) -> set[str]:
    """What it is about: its words without the amounts."""
    for p in reversed(places(text)):
        text = f"{text[:p.start]} ; {text[p.end:]}"
    return {w for w in which.words(text) if not w[0].isdigit()}


_MOST_OF_THEIRS = 6   # sentences


def _in_their_words(line: str, text: str) -> str | None:
    """The part of the entry that a line is about, to the letter: the shortest run of sentences with all of its numbers (but
    for those the entry hasn't) and half of the things it names. (By its units, the line about the gelrite was given the
    sentence about the sucrose.)"""
    parts = [x for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()]
    numbers, names, runs = _numbers(line) & _numbers(text), _names(line), []
    for i in range(len(parts) if names else 0):
        for j in range(i + 1, min(i + _MOST_OF_THEIRS, len(parts)) + 1):
            run = " ".join(parts[i:j])
            if numbers <= _numbers(run) and 2 * len(names & _names(run)) >= len(names):
                runs.append(run)
                break
    return re.sub(r"\s+", " ", notebook.aloud(min(runs, key=len))).strip() if runs else None
