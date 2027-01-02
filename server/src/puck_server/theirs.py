"""Whether an amount that the model worked out follows from what they said, and from nothing else.

The guard (tiiny_brain.Given) lets a number through that is made of numbers somebody gave. It knew "450 / 10", and not the 3 of "in triplicate", the 1,300 of
"a liter and 300 mils" or the strength that 25 micrograms have in 1.5 microliters. So of 90 questions with a known answer that Puck leaves to the model, half of
those it got right ended as "I can't work that one out exactly, so I won't guess." (the real model, 2027-01-01).

Here its sum is worked out again with what they gave in grams, liters, moles and seconds, whatever unit it had them in. Where that comes to the amount it
says, in the unit it says it in, and each of their numbers is somewhere in the working, the sum is right as far as units and numbers go: what it means is the
model's to know. Where the units are right and it is a thousand times too much, a conversion went wrong: "0.25 µL × 0.3 mg/mL = 0.25 × 0.0003 µg", 75 picograms for 75 nanograms.
"""

from __future__ import annotations

import itertools
import math
import re
from typing import NamedTuple

from . import figures, quickparse, sums

MASS, VOL, AMOUNT, TIME = 2.0, 3.0, 5.0, 7.0   # by how much each grows: an amount in the answer has to grow as its unit does
_GROWS = {"mass": MASS, "vol": VOL, "amount": AMOUNT, "conc": AMOUNT / VOL, "conc_mass": MASS / VOL, "conc_ppm": MASS / VOL, "gmol": MASS / AMOUNT}
_SECONDS = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0}
_THOUSANDS = tuple(1000.0 ** k for k in range(-4, 5))
_OF_TIME = (60.0, 24.0, 7.0, 3600.0, 1440.0, 168.0, 10080.0, 86400.0)


class Atom(NamedTuple):
    """A number of theirs: as they said it, what that is in grams, liters, moles and seconds, and how it grows with those."""
    n: float
    base: float
    grows: float
    plain: bool = True   # with the unit they gave it (and not one that it may have)
    whole: bool = False   # what two of theirs are together


_UNIT = r"(?:(?:nano|micro|milli|kilo|pico|femto)?(?:grams?|lit(?:er|re)s?|moles?)|kilos?|mikes?|mils?|[munµμpk]?g|[munµμ]?l|[munµμpf]?mol)"
_N = r"\d+(?:\.\d+)?"
_RATE = re.compile(rf"(?<![\w.,])(?P<n>{_N}) ?(?P<unit>{_UNIT}) ?(?:/|\b(?:an?|per|every|each|1)\b) ?(?P<time>seconds?|secs?|s|minutes?|mins?|hours?|hrs?|h|days?|weeks?)\b", re.I)
_SO_LONG = re.compile(r"(?<![\w.,])(?P<n>\d+(?:\.\d+)?|an?) ?-?(?P<time>seconds?|secs?|minutes?|mins?|hours?|hrs?|h|days?|weeks?)\b", re.I)
_DOSE = re.compile(r"(?<![\w.,])(?P<n>\d+(?:\.\d+)?) ?(?P<unit>[mnµμu]?g|(?:milli|micro|nano)?grams?) ?(?:/|\b(?:per|for each|for every|a|1)\b) ?(?:1 )?(?:kg|kilos?|kilograms?)\b", re.I)
_PER_VOLUME = re.compile(r"(?<![\w.,])(?P<n>\d+(?:\.\d+)?)(?: (?P<what>(?!\w*(?:grams?|mol\w*|lit(?:er|re)s?|mikes?|mils?|kilos?)\b|[kmunµμpf]?(?:g|l|mol)\b)[a-z]{2,}))? ?(?:per|an?|/|1|in (?:each|every|an?|1)) ?(?P<vol>[munµμ]?l|(?:milli|micro)?lit(?:er|re)|mike|mil)\b", re.I)
_SO_MANY_THINGS = re.compile(rf"(?<![\w.,:/-])(?<!\bod )(?<!\bat )(\d+) (?!{_UNIT}\b|(?:times|cells|units|colonies|seconds|minutes|hours|days|weeks|base|percent)\b)(?:(?!{_UNIT}\b)[a-z-]+ ){{0,2}}?(?!{_UNIT}\b|(?:is|was|has|this|its|as|us|plus|minus|times|cells|units|colonies|seconds|minutes|hours|days|weeks)\b)[a-z-]{{2,}}s\b")
_SHARED_OUT = re.compile(r"\b(?:how much (?:\w+ ){0,4}?(?:each|apiece|per|for (?:one|each|every)|in (?:one|each|every)|a (?:plate|tube|well|flask|bottle))\b|how much (?:\w+ ){0,2}goes in|(?:split|divid|aliquot|distribut|shar|spread)\w*|(?:between|among|across|into) \d+)", re.I)
_MILLIONS = re.compile(r"(?<![\w.,])(\d+(?:\.\d+)?) (thousand|million|billion)\b", re.I)
_TEN_TO_THE = re.compile(r"(?<![\w.,])(?:(\d+(?:\.\d+)?) ?(?:times|x|×|\*) ?)?10 ?(?:to the|\^) ?(?:power of )?(\d{1,2})(?:th)?\b", re.I)
# What is a number in words, and the numbers it may be in the working.
_IN_WORDS = ((re.compile(r"\b(?:both|(?:a )?(?:couple|pair)|twice|double[ds]?|duplicates?|as (?:much|many)|same (?:amount|volume|mass|weight)|equal (?:volumes?|amounts?|parts?))\b(?![ -]?(?:strand|digest|distil|deioni))", re.I), 2.0),
             (re.compile(r"\b(?:tripl(?:e[ds]?|icates?)|thrice)\b", re.I), 3.0), (re.compile(r"\bquadrupl(?:e[ds]?|icates?)\b", re.I), 4.0), (re.compile(r"\bdozen\b", re.I), 12.0), (re.compile(r"\bhal(?:f|ves|ved)\b", re.I), 2.0))
_AS_MUCH_AGAIN = re.compile(r"\b(?:as much|same (?:amount|volume)|equal (?:volumes?|amounts?)|double[ds]?|twice)\b", re.I)
# ...and what is none, and changes what they have all the same: then nothing can be told.
_UNCLEAR = re.compile(r"\b(?:several|(?:a )?few|dozens|some of|most of|evaporat\w*|spill\w*|pour(?:ed)? (?:\w+ )?(?:off|out)|top(?:ped|ping)? (?:it |that )?(?:up|off)|lost)\b", re.I)


def _read(text: str) -> str:
    """Their words with every number in figures: a microgram is 1 microgram, ten million 10000000."""
    t = figures.with_ones(re.sub(r"\s+", " ", quickparse.normalize(quickparse.as_units(text)).lower()))
    t = re.sub(r"(?<=grams )an? mike\b", "per microliter", t)
    t = re.sub(r"\ban? (?=(?:hundred|thousand|million|billion)\b)", "1 ", t)
    t = _TEN_TO_THE.sub(lambda m: f"{float(m[1] or 1) * 10.0 ** int(m[2]):.0f}", t)
    return _MILLIONS.sub(lambda m: f"{float(m[1]) * {'t': 1e3, 'm': 1e6, 'b': 1e9}[m[2][0].lower()]:.10g}" if float(m[1]) < 1e6 else m[0], t)


def _size(unit: str) -> tuple[str, float]:
    u = unit.lower().replace("μ", "µ")
    if u.startswith("kilo") and "gram" not in u and "lit" not in u and "mol" not in u:
        return "mass", 1000.0
    if u.startswith("mike"):
        return "vol", 1e-6
    if re.fullmatch(r"mils?", u):
        return "vol", 1e-3
    kind = "mass" if re.search(r"g$|gram", u) else "amount" if "mol" in u else "vol"
    size = next((s for front, s in (("nano", 1e-9), ("micro", 1e-6), ("milli", 1e-3), ("kilo", 1e3), ("pico", 1e-12), ("femto", 1e-15)) if u.startswith(front)), None)
    if size is None:
        size = {"n": 1e-9, "µ": 1e-6, "u": 1e-6, "m": 1e-3, "k": 1e3, "p": 1e-12, "f": 1e-15}.get(u[0], 1.0) if len(u) > 1 and re.fullmatch(r"[munµpfk](?:g|l|mol)", u) else 1.0
    return kind, size


def _atoms(t: str) -> list[Atom]:
    found, taken = [], []

    def free(m: re.Match) -> bool:
        return not any(a < m.end("n") and m.start("n") < b for a, b in taken)
    for m in _DOSE.finditer(t):
        found.append(Atom(float(m["n"]), float(m["n"]) * _size(m["unit"])[1] / 1000, 1.0))
        taken.append(m.span("n"))
    for m in _RATE.finditer(t):
        if free(m):
            kind, size = _size(m["unit"])
            found.append(Atom(float(m["n"]), float(m["n"]) * size / _SECONDS[m["time"][0].lower()], _GROWS[kind] / TIME))
            taken.append(m.span())   # ("an hour" of "8 mils an hour" is no time that it takes)
    for m in _PER_VOLUME.finditer(t):
        if free(m) and not (m["what"] or "").endswith(("fold", "x")):
            found.append(Atom(float(m["n"]), float(m["n"]) / _size(m["vol"])[1], 1 / VOL))
            taken.append(m.span("n"))
    amounts: list[Atom] = []
    for m in _SO_LONG.finditer(t):
        if free(m):
            n = 1.0 if m["n"].lower() in ("a", "an") else float(m["n"])
            found.append(Atom(n, n * _SECONDS[m["time"][0].lower()], TIME))
            amounts.append(found[-1])
            taken.append(m.span("n"))
    for value, code, at in quickparse._located(t):
        if at < 0 or any(a <= at < b for a, b in taken):
            continue
        kind, size = quickparse.measure(code)
        if code == "%":
            found += [Atom(value, value, 1.0), Atom(value, value / 100, 1.0), Atom(value, 10 * value, MASS / VOL), Atom(value / 100, value / 100, 1.0), Atom(value / 100, 10 * value, MASS / VOL)]
        elif kind in _GROWS:
            found.append(Atom(value, value * (size if kind != "conc_ppm" else size * 1e-3), _GROWS[kind]))
            amounts += [found[-1]] if kind in ("mass", "vol") else []
        else:
            found.append(Atom(value, value, 1.0, False))
    for m in re.finditer(rf"(?<![\w.,])(?P<n>{_N}) ?kilos?\b", t):
        if free(m):
            found.append(Atom(float(m["n"]), float(m["n"]) * 1000, MASS))
            amounts.append(found[-1])
            taken.append(m.span("n"))
    # (what two of them are together, in the unit of either: a liter and 300 milliliters are 1300)
    for grows in (MASS, VOL, TIME):
        its = [a for a in amounts if a.grows == grows]
        for some in (*itertools.combinations(its, 2), *([its] if 2 < len(its) <= 6 else [])) if len(its) <= 6 else ():
            total = sum(a.base for a in some)
            found += [Atom(total / (a.base / a.n), total, grows, whole=True) for a in some if a.n]
        if grows != TIME and _AS_MUCH_AGAIN.search(t):
            found += [Atom(2 * a.n, 2 * a.base, grows, whole=True) for a in its]
    for n in quickparse.bare_numbers(t) | {n for n in quickparse.numbers_in(t) if n >= 1e4}:
        if any(a.n == n and a.plain for a in found):
            continue
        found.append(Atom(n, n, 1.0))
        found += [Atom(n, n * size, grows, False) for size, grows in {(a.base / a.n, a.grows) for a in amounts if a.n and a.grows != TIME}]   # ("30 mils for each plate, and I have 1185")
    return found


class Theirs:
    """What is in their question, read once: `follows` for each amount of the answer."""

    def __init__(self, question: str, before: str = "", molar: frozenset[float] | set[float] = frozenset()) -> None:
        self._t = _read(question[:600])
        self._unclear = _UNCLEAR.search(self._t) is not None
        self._own = _atoms(self._t)
        self._words = [n for word, n in _IN_WORDS if word.search(self._t)]
        others = [a for t in (figures.in_figures(self._t), _read(before[:600]) if before else "") if t for a in _atoms(t)]
        parts = quickparse.parts_in(self._t)
        self._all = [*self._own, *others, *(Atom(n, n, 1.0) for n in (*self._words, *parts, *(1 / n for n in (*self._words, *parts) if n))), *(Atom(m, m, MASS / AMOUNT) for m in molar)]
        self._parts = [n for n in parts if n > 1 and n % 1 == 0]
        self.times = [n for n in dict.fromkeys((*self._words, *(a.n for a in self._own if a.grows == 1 and a.n > 1))) if n % 1 == 0][:4]   # ("a couple of tubes", "three flasks")
        self._once = list(dict.fromkeys((a.base, a.grows) for a in self._own if a.n == 1 and a.grows != 1))[:2]   # ("in a week", "a mil of it": nobody writes that one down)
        self._counts = {float(m[1]) for m in _SO_MANY_THINGS.finditer(figures.in_figures(self._t)) if float(m[1]) > 1}
        self._shared_out = _SHARED_OUT.search(self._t) is not None
        self._timed = any(a.grows in (TIME, MASS / TIME, VOL / TIME, AMOUNT / TIME) for a in self._all)

    def all_of_them(self, working: str) -> bool:
        """Whether each of their numbers is in it, in whatever unit, or what two of them come to."""
        if self._unclear:
            return False
        there = quickparse.numbers_in(_read(working)) | {a.n for a in _atoms(_read(working))}

        def has(n: float) -> bool:
            return any(math.isclose(x, n * k, rel_tol=0.004) for x in there for k in (*_THOUSANDS, 0.01, 100.0))
        together = [a for a in self._all if a.whole and has(a.n)]
        for a in self._own:
            if a.whole or not a.plain or a.n == 1 or has(a.n) or has(1 / a.n if a.n else 0):
                continue
            if not any(b.grows == a.grows and b.base > a.base for b in together) and not self._is_a_part_of(a, has):   # (a liter and 300 milliliters are in it as 1300)
                return False
        words = working.lower()
        return all(has(n) or has(1 / n) or has(2 * n) or n == 2 and together or any(m[0].lower() in words for word, k in _IN_WORDS if k == n for m in word.finditer(self._t)) for n in self._words) and \
            all(has(n) or has(1 / n) or any(has(a.n / n) for a in self._own if a.plain) for n in self._parts[:1])

    def _is_a_part_of(self, a: Atom, has) -> bool:
        """Whether what is in the working is a tenth of it, or half, as they said."""
        return any(has(a.n / n) for n in self._parts)

    def follows(self, said: tuple[float, str], written: str) -> bool | None:
        """Whether `written`, the sum behind an amount, comes to that amount with what they gave. False: the units are right, and it is ten or a thousand
        times as much. None: that can't be told."""
        while (m := re.fullmatch(r"\(?round\((?P<sum>.+), -?\d+\)\)?", written.strip(), re.S)) is not None:
            written = m["sum"]
        read, (kind, size) = sums._numbers_of(written), quickparse.measure(said[1])
        if read is None or not 1 <= len(read[1]) <= 9 or not said[0]:
            return None
        if said[1] == "%":
            if not {MASS, VOL} <= {a.grows for a in self._own}:
                return None   # (in volumes, or of so many: percent.py has those)
            means = [(10 * said[0], MASS / VOL)]
        elif kind in _GROWS:
            means = [(said[0] * size * (1e-3 if kind == "conc_ppm" else 1.0), _GROWS[kind])]
        else:
            return None
        tree, places = read
        choices = []
        for place in places:
            n = float(place.value)
            its = {(a.base, a.grows, a.plain) for a in self._all for k in _THOUSANDS if math.isclose(n, a.n * k, rel_tol=0.003)}
            if any(math.isclose(n, k, rel_tol=1e-9) for k in _THOUSANDS) or n in (100.0, 0.01) or said[1] == "%" and n in (10.0, 0.1):
                its.add((1.0, 1.0, True))   # (from a unit to the next, and nothing else: the 1000 of a stock that is used 1 to 1000 has to be theirs)
            if self._timed and n in _OF_TIME:
                its.add((1.0, 1.0, True))
            its |= {(a.base, TIME, True) for a in self._all if a.grows == TIME for seconds in _SECONDS.values() if math.isclose(n, a.base / seconds, rel_tol=0.003)}   # (two weeks are 14 days)
            if not its:
                return None
            choices.append(sorted(its))
        once = [(1.0, 1.0)] + [(base ** way, grows ** way) for base, grows in self._once for way in (1, -1)]
        ten_times = False
        if any(self._wrong_way(tree, places, i) for i, place in enumerate(places) if float(place.value) in self._counts):
            return None
        for chosen in itertools.islice(itertools.product(*choices), 3000):
            if (a := self._worth(tree, places, [base for base, _, _ in chosen])) is None or (b := self._worth(tree, places, [base * grows for base, grows, _ in chosen])) is None:
                continue
            for base, grows in once:
                for value, as_much in means:
                    if not math.isclose(b / a * grows, as_much, rel_tol=1e-6):
                        continue
                    if math.isclose(a * base, value, rel_tol=0.026):
                        return True
                    tens = math.log10(abs(a * base / value))
                    ten_times = ten_times or abs(tens - round(tens)) < 0.012 and round(tens) != 0 and (said[1] == "%" or round(tens) % 3 == 0) and all(plain for _, _, plain in chosen)
        return False if ten_times else None

    def _wrong_way(self, tree, places, i: int) -> bool:
        """Whether it is made smaller by how many there are, where nothing is shared out, or larger where it is: "each of 4 blots takes 10 micrograms" is 40, and "a
        liter for 4 plates, how much each" a quarter."""
        its = [float(place.value) for place in places]
        once, twice = self._worth(tree, places, its), self._worth(tree, places, [n * (2 if k == i else 1) for k, n in enumerate(its)])
        self._worth(tree, places, its)
        return once is None or twice is None or (twice > once) == self._shared_out

    @staticmethod
    def _worth(tree, places, numbers: list[float]) -> float | None:
        for place, n in zip(places, numbers):
            place.value = n
        try:
            return sums._value(tree) or None
        except (ValueError, TypeError, ArithmeticError, RecursionError):
            return None
