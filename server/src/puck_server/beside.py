"""The words that stood beside a number.

A number Puck speaks has to be *in* what the model was shown (`tiiny_brain.a_number_nobody_gave`).
That check is about presence, and presence turns out not to be enough. On 2026-12-18, asked to
summarise a lab entry that read

    "my water reads 1.005 grams in 1 milliliter, and then the older wet ethanol is 0.819 grams in
     1 milliliter, and the freshly cracked one is 0.807 grams per 1 milliliter"

Puck said:

    "Water content read 1.005 grams per milliliter in the older sample and 0.807 in the freshly
     cracked one."

Every number it spoke was in the note. One of them had been moved onto the wrong sample -- 1.005 was
the water reference -- and the middle reading, 0.819, was dropped. In a lab record that is a wrong
result, not a clumsy sentence, and the presence check could never have caught it.

So: **a quantity may only be spoken beside the words that stood beside it.** Checked the narrow way,
because a pattern over the model's free text is exactly what has gone wrong twice (the unit reader in
sums.py and a "found nothing" matcher, both built and reverted on 2026-12-18). A sentence is refused
only when a word standing with the number belongs, in the source, to a **different** reading and not
to this one. So:

* an ordinary paraphrase is left alone -- "the older sample" for "older wet ethanol" shares "older"
  with the right reading;
* words the source never used are left alone -- the model is allowed to find its own way to say it;
* only *moving* a number onto another reading's words is caught.

The source is whatever the model was shown, which is the same basis the presence check uses: the
messages in front of it, the pages of a lookup, their own notes. The failure above happened on a
plain model turn with the dictated note in the conversation, not on a lookup, so this cannot be
scoped to searches.
"""

import logging
import re
from bisect import bisect_left, bisect_right
from collections.abc import Container, Iterable
from math import inf
from typing import NamedTuple

from . import quickparse

log = logging.getLogger(__name__)

BESIDE_WORDS = 8     # how far either side of a number counts as standing beside it, in the source
# How much of their own words is read. Reading it is the cost: 137,000 characters took 450 ms, and this
# runs on the event loop that carries the microphone, the voice and a ringing timer. A conversation
# window is a few thousand characters and a dictated entry a couple of thousand, so 40,000 covers a long
# day of talking with room to spare, at about 50 ms -- paid once an answer, and only when a sentence has
# a number in it at all (tiiny_brain builds this lazily). Past it the oldest material is dropped, which
# is the part a sentence being spoken now is least likely to be about.
LONGEST = 40_000
# ...and how many readings the index is built from. The cost is per reading, not per character: 800 of
# them in 23,000 characters took 289 ms, where 40,000 characters of ordinary talk take 49 ms. A lab
# notebook does not hold 800 numbers in one conversation window, so this is a bound and not a tuning --
# past it the newest are kept, which is what a sentence being spoken now is most likely to be about.
# (Some of that 289 ms was quickparse._located's own overlap check, which was quadratic in the number of
# quantities; it is a lookup since 2026-12-19. The bound stays: the index built from the readings is
# still per reading.)
MOST_READINGS = 200

# Words that say nothing about which reading is meant, so they can stand next to any of them. Units
# are in here too: "grams", "milliliter" sit beside every density in the note and distinguish none.
_SAYS_NOTHING = {
    "a", "an", "and", "are", "as", "at", "about", "be", "been", "but", "by", "for", "from", "give",
    "gives", "had", "has", "have", "in", "into", "is", "it", "its", "just", "made", "make", "more",
    "my", "of", "on", "one", "only", "or", "our", "out", "over", "per", "read", "reads", "really",
    "said", "say", "says", "so", "some", "that", "the", "their", "then", "there", "these", "this",
    "those", "to", "up", "use", "used", "using", "was", "were", "what", "when", "which", "with",
    "you", "your", "i", "we", "they", "am", "around", "approximately", "roughly", "under", "below",
    "above", "each", "every", "also", "about", "got", "get", "went", "put", "took", "take",
    # what a quantity is made of, which never tells two quantities apart
    "gram", "grams", "g", "milligram", "milligrams", "mg", "microgram", "micrograms", "ug", "kg",
    "liter", "liters", "litre", "litres", "l", "milliliter", "milliliters", "millilitre",
    "millilitres", "ml", "microliter", "microliters", "ul", "mil", "mils", "percent", "molar",
    "millimolar", "micromolar", "nanomolar", "degrees", "celsius", "fahrenheit", "psi", "rpm", "od",
    "minutes", "minute", "hours", "hour", "seconds", "second", "days", "day", "weeks", "week",
    "number", "amount", "value", "reading", "readings", "measured", "measure", "measurement",
    # What a dictated note is full of. "the, uh, older wet ethanol" put "uh" beside a reading as
    # though it told one from another (test_beside, 2026-12-18).
    "uh", "um", "er", "erm", "ah", "hmm", "mhm", "yeah", "yep", "okay", "ok", "well", "actually",
    "basically", "literally", "anyway", "like", "sort", "kind", "guess", "mean", "know", "think",
}
# Where one thing said ends and the next begins. A reading and its subject sit in the same clause;
# two readings in one sentence sit in two ("...is 0.819, and the fresh one is 0.807").
# A full stop only when it is not inside a number: splitting on every dot cut "0.819" into "0" and
# "819", and then nothing had a number in it at all.
#
# Not on a bare comma. A lab note is written terse -- "short column, 1100 psi" -- and splitting
# there left the reading in a clause of its own with no words beside it, so nothing could be checked.
# The joins that really separate two readings are "and", "then", a semicolon, a full stop and a line
# break, and in prose those do the work anyway ("...1 milliliter, and then the older wet ethanol
# is 0.819..."). BESIDE_WORDS is the backstop for a long comma-spliced clause. A list with a name and
# a reading of its own between the commas is told by that (_items).
#
# Nor on a colon with the reading behind it: "Selection plates: 25 ug/mL" is what the 25 is of (_headings).
_A_READING_NEXT = r"\s*(?:about |around |roughly |~ ?|[<>] ?)?\d"
_CLAUSE = re.compile(rf"(?<!\d)\.(?!\d)|(?:[;?!\n]|:(?!{_A_READING_NEXT}))+|\band\b|\bbut\b|\bthen\b|\bwhile\b|"
                     r"\bwhereas\b|\bversus\b|\bvs\b", re.I)
_WORD = re.compile(r"[a-z][a-z'-]{1,}")
# "QR17", "plate 3": without its number the name was one word for two samples, and "QR17 was 95 ng/µL" was said where
# the 95 was QR18's (2026-12-22). "qr 17" and "qr-17" are one name.
_NUMBERED = re.compile(r"\b([a-z][a-z'-]*?)[ -]?(\d{1,5}[a-z]?)\b(?![.,:/]\d)")
_THE_SECOND = re.compile(r"\b(?:the|my|our|your) second\b")   # (a word that says nothing, as in "30 second")
# (what comes with something else is another thing, where both have a number: "5 mL of Tris with 45 mL water")
_COMMA = re.compile(r",(?!\d)|\bwith\b")
# How much there is to make, not a reading of what goes into it: "4.5 grams of agar for 300 milliliters". Their agar
# stood beside 15 grams per liter, so the 300 was taken for a number moved there, and the amount they had asked for came
# out as "I didn't catch that" (an audit, 2026-12-22). Only beside a word that has no volume (or weight) of its own.
_FOR_A_BATCH = re.compile(
    r"\b(?:for|to|in|into|per|makes?|making)(?: (?:a|about|all|each|every|the|these|those|your))*\s*$")
_ONTO = re.compile(r"\b(?:to|into|onto|before|after|next to|on top of)\b")
_BATCH_TAKES = re.compile(r"[\d.,]+\s*[a-zµμ]+(?: of(?: [\w-]+){1,3})? (?:will )?(?:takes?|needs?|requires?|gets?)\b")


def _names(read: str, begin: int, end: int, places: Container[int]) -> set[str]:
    """The names with a number in a piece of text. places: where the readings are ("Gel 5 µL" is no gel 5)."""
    named = {m[1] + m[2] for m in _NUMBERED.finditer(read, begin, end)
             if m[1] not in _SAYS_NOTHING and not m[1].endswith("ed") and m.start(2) not in places}
    return named | {"2nd"} if _THE_SECOND.search(read, begin, end) else named


def _words(read: str, places: Container[int] = (), begin: int = 0, end: int | None = None) -> set[str]:
    """The words of a piece of text that could tell one reading from another."""
    end = len(read) if end is None else end
    return {w for w in _WORD.findall(read, begin, end) if w not in _SAYS_NOTHING} | _names(read, begin, end, places)


def _as_read(text: str) -> str:
    """The text as the number guard reads it: spoken units turned into codes, numbers into digits.
    Positions below are into this, so both must be made the same way (quickparse.lab_quantities)."""
    return quickparse.normalize(quickparse.as_units(text)).lower()


# An OD has no unit, and is no lab quantity to quickparse. Of two strains infiltrated at two ODs either could get the
# other's, though, like any two readings.
_OD = re.compile(r"\bo\.?d\.?(?:[ _]?600(?: ?nm)?)?(?: (?:of|at|was|is|to|around|about|reads?|=|:))*[ =:]*"
                 r"(\d{1,2}(?:\.\d+)?)(?![\w.,]*\d)")


def _quantities(read: str) -> list[tuple[float, str, int]]:
    """(value, unit code, where it starts) for every lab quantity in text already put through
    `_as_read`, and every OD. But for these it is the very list the presence check is built on, so the two agree. A
    strength worked out of a mass in a volume stands where its mass does."""
    found = quickparse._located(read)
    made = [(*m.strength, m.start) for m in quickparse.mixed(read)] if any(at < 0 for _, _, at in found) else []
    return [q for q in found if q[2] >= 0] + made + [(float(m[1]), "OD", m.start(1)) for m in _OD.finditer(read)]


def has_a_reading(text: str) -> bool:
    """Is there a number in it that could have been put on the wrong thing?"""
    return bool(_quantities(_as_read(text)))


def _bounds(read: str) -> list[tuple[int, int]]:
    """Where each clause of the text begins and ends. A reading and the thing it is a reading *of*
    sit in one clause; the next reading sits in the next one. Without this the eight words after
    "1.005" reached into "the older wet ethanol is 0.819" and took "older" for its own, which is
    the very word the check needs to find on the other side."""
    cuts, at = [], 0
    for m in _CLAUSE.finditer(read):
        cuts.append((at, m.start()))
        at = m.end()
    cuts.append((at, len(read)))
    return [(a, b) for a, b in cuts if read[a:b].strip()]


def _beside(read: str, bounds: list[tuple[int, int]], start: int,
            places: Container[int] = ()) -> set[str]:
    """The words standing beside one number: its own clause, and at most BESIDE_WORDS either side
    within it. A strength worked out of a mass in a volume stands nowhere (start -1), so it has no
    neighbours and can neither claim a word nor lose one."""
    if start < 0:
        return set()
    # Found by bisecting, not by scanning: `bounds` is in order, and walking all of it for every
    # reading made a source of 800 readings quadratic -- 298 ms for 23,000 characters (2026-12-18).
    i = bisect_right(bounds, (start, len(read))) - 1
    if i < 0 or not bounds[i][0] <= start < bounds[i][1]:
        return set()
    here = bounds[i]
    left = list(_WORD.finditer(read, here[0], start))[-BESIDE_WORDS:]
    right = list(_WORD.finditer(read, start, here[1]))[:BESIDE_WORDS]
    begin = here[0] if len(left) < BESIDE_WORDS else left[0].start()
    end = here[1] if len(right) < BESIDE_WORDS else right[-1].end()
    return {m[0] for m in left + right if m[0] not in _SAYS_NOTHING} | _names(read, begin, end, places)


_HEADING = re.compile(r":(?!(?<=\d:)\d)")   # (not the colon of 14:05, or of 1:50)
_READING_NEXT = re.compile(_A_READING_NEXT)
_NEW_PART = re.compile(r"\n\s*\n|(?:\n|(?<!\d)[.;] )(?=[^\n:.;]{1,60}:(?!\d))")
_LONGEST_NAME = 200   # characters


class _Heading(NamedTuple):
    at: int             # where it ends
    until: int          # how far it goes
    words: set[str]
    alone: bool         # a reading comes right behind it: "Selection plates: 25 ug/mL"


def _headings(read: str, bounds: list[tuple[int, int]]) -> list[_Heading]:
    """Each "Selection plates:". It is a heading for all that comes, to the next one, an empty line or a line with a
    name of its own: in "LB agar: 10 g tryptone, 5 g yeast extract; 15 g agar" the last is of LB agar as well. Cut at
    the colon, 25 ug/mL stood beside nothing, and an answer that had it right was dropped for a 50 somewhere else in
    their notes; in "short column: 1100 psi, long column: 1500 psi" the 1100 stood beside the long one (2026-12-22)."""
    marks = [m.start() for m in _HEADING.finditer(read)]
    out = []
    for at, until in zip(marks, [*marks[1:], len(read)]):
        i = bisect_right(bounds, (at, len(read))) - 1
        begins = max(bounds[i][0], at - _LONGEST_NAME)
        if words := _words(read, (), max(begins, read.rfind(",", begins, at) + 1), at) if i >= 0 else ():
            part = _NEW_PART.search(read, at, until)
            out.append(_Heading(at, part.start() if part else until, words, bool(_READING_NEXT.match(read, at + 1))))
    return out


def _headed(headings: list[_Heading], at: int) -> _Heading | None:
    """The heading that a reading is under."""
    i = bisect_right(headings, at, key=lambda h: h.at) - 1
    return headings[i] if i >= 0 and at < headings[i].until else None


# What has a place or a verb of its own behind it is no second item of what came before the "and": "Gave the old plate
# 5 µL IPTG and 10 µL IPTG to the new one".
_OF_ITS_OWN = re.compile(
    r"\b(?:for|in|on|to|from|by|into|after|before|when|is|was|are|were|be|has|have|had|goes|went|gives?|gave|takes?|"
    r"took|gets?|got|makes?|made|ran|came|stayed)\b")
_VERB = re.compile(
    r"\b(?:(?!(?:seed|speed|feed|weed|need|indeed)\b)[a-z]{3,}ed|used|ran|spun|took|gave|made|put|got|grew|cut|froze|"
    r"set|sent|left|kept|went|came|did|had|has|have|was|were|is|are|gets?|goes|takes?|gives?|reads?|found|shook|"
    r"spread|split|fed)\b")


def _carried(read: str, pieces: list[tuple[int, int]], places: list[int]) -> dict[int, set[str]]:
    """What the first of a row says of those behind it as well, by where these stand. "Loaded 5 µL ladder and 10 µL
    sample on the gel": both were loaded. "To selection with 100 mg/L kanamycin and 300 mg/L timentin": both are in the
    selection. Cut at the "and", the second stood with its own word alone, and "The selection plates have 300 mg/L
    timentin." was held back as mixed up (a rehearsal with the real model, 2026-12-22)."""
    out: dict[int, set[str]] = {}
    verb, lead, topic, end = "", set(), set(), 0   # (topic: "leaves with GV3101 at OD 0.5 and EHA105 at OD 0.8")
    for a, b in pieces:
        here = places[bisect_left(places, a):bisect_left(places, b)]
        first = _READING_NEXT.match(read, a)
        begins = bool(here and first and first.end() - 1 == here[0])
        gap = read[end:a]
        if not end or "\n" in gap or ":" in gap or not begins and re.search(r"[.;?!]", gap):
            verb, lead, topic = "", set(), set()   # (something else)
        elif told and not re.search(r",|\bwith\b", gap):
            lead = topic = set()   # ("threw out the old plates and 5 mL kanamycin")
        end, told = b, not here
        if verbs := _VERB.findall(read, a, b):
            verb = verbs[-1]
        elif verb and verb not in _SAYS_NOTHING:
            out.update((at, {verb}) for at in here)
        before = {w for w in _WORD.findall(read, a, here[0] if here else b)[-BESIDE_WORDS:] if w not in _SAYS_NOTHING}
        if not here:
            lead = topic = before   # ("selection medium with 100 mg/L kanamycin, ...")
            continue
        if verbs or _OF_ITS_OWN.search(read, here[0], b):
            topic = topic if not verbs else set()
        else:
            out[here[0]] = out.get(here[0], set()) | topic | (lead if begins else set())
        if not (begins and lead):   # ("kan 100 mg/L and 25 mg/L hyg": that is the 100's own word, and not the 25's)
            lead = before if _words(re.sub(r"^\S+\s*\S+", "", read[here[0]:b])) else set()
    return out


def _clauses(sentence: str) -> list[str]:
    return [c for c in _CLAUSE.split(sentence) if c.strip()]


def _parts(read: str, a: int, b: int) -> list[tuple[int, int]]:
    """What stands between the commas (and the "with") of a clause."""
    cuts = [a, *(at for m in _COMMA.finditer(read, a, b) for at in m.span()), b]
    return [(x, y) for x, y in zip(cuts[::2], cuts[1::2]) if read[x:y].strip()]


def _items(read: str, bounds: list[tuple[int, int]], places: list[int]) -> list[tuple[int, int]]:
    """The items of the lists in a text: "spectinomycin 25 mg/L, kanamycin 50 mg/L" is one clause, and each of its two
    readings is of its own word. Only where two parts or more between the commas have both a reading and a word:
    "shortest column, 1100 psi" and "1100 psi, shortest column" are no lists, and nothing says which comma ends what.
    places: where the readings are, in order."""
    items = []
    for a, b in bounds:
        if bisect_right(places, b) - bisect_right(places, a - 1) < 2:
            continue
        both = [(x, y) for x, y in _parts(read, a, b)
                if bisect_right(places, y - 1) > bisect_right(places, x - 1) and _words(read, places, x, y)]
        items += both if len(both) > 1 else []
    return items


class Reading:
    """One source, read once, for every sentence of one answer to be checked against.

    Reading the source is the whole cost here: normalizing it, finding its quantities, and bounding
    their clauses. Done per sentence that was **455 ms a sentence** over 137,000 characters of their
    own talk -- 1.8 s of an ordinary four-sentence answer, spent on the event loop that carries the
    microphone, the voice and a ringing timer (measured 2026-12-18). The source does not change while
    an answer is being spoken, so it is read once and each sentence then costs only its own
    normalizing and some set arithmetic.
    """

    __slots__ = ("stands_with", "readings", "worth_checking", "listed", "unlisted", "_sizes")

    def __init__(self, source: str) -> None:
        read = _as_read(source[:LONGEST]) if source and source.strip() else ""
        found = _quantities(read) if read else []
        if len(found) > MOST_READINGS:
            # By where they stand, because quickparse returns them grouped by kind and not in order:
            # the last 200 of that list were mostly the strengths worked out of a mass in a volume,
            # which stand nowhere (-1) and so can never be beside a word at all.
            found = sorted(found, key=lambda q: q[2])[-MOST_READINGS:]
            log.info("their own words hold more than %d readings: the latest %d are checked against",
                     MOST_READINGS, MOST_READINGS)
        self.readings = {(v, c) for v, c, _ in found}
        # One reading in the source, or none: there is nothing anything could be confused with.
        self.worth_checking = len(self.readings) >= 2
        bounds = _bounds(read) if self.worth_checking else []
        # word -> the readings it stands beside. Held this way round so that checking a sentence costs
        # its own words and not the source's readings: walking the readings per quantity, and sorting
        # them to name one in the log, was 307 ms over 800 of them (measured 2026-12-18).
        self.stands_with: dict[str, set[tuple[float, str]]] = {}
        # The same for the lists alone, item by item (_items), and for all that is no list (with the headings over it).
        self.listed: dict[str, set[tuple[float, str]]] = {}
        self.unlisted: dict[str, set[tuple[float, str]]] = {}
        if self.worth_checking:
            places = sorted(at for _, _, at in found)
            taken, items = set(places), _items(read, bounds, places)
            carried = _carried(read, [part for a, b in bounds for part in _parts(read, a, b)], places)
            headings = _headings(read, bounds)
            for v, c, at in found:
                heading = _headed(headings, at)
                of_it = heading.words if heading and heading.alone else set()
                of_it |= carried.get(at, set())
                for word in _beside(read, bounds, at, taken) | of_it:
                    self.stands_with.setdefault(word, set()).add((v, c))
                in_item = _in(items, at)
                for word in _beside(read, items if in_item else bounds, at, taken) | of_it:
                    (self.listed if in_item else self.unlisted).setdefault(word, set()).add((v, c))
                # Over something with a word of its own ("Selection plates: spectinomycin 25 mg/L") it says nothing against
                # another number for the plates.
                for word in heading.words if heading and not heading.alone else ():
                    self.unlisted.setdefault(word, set()).add((v, c))
        # What each reading is in whatever unit: 50 mg/L in the note and "50 micrograms per milliliter" in the
        # answer are one, and a number moved in the other unit went unnoticed (an audit, 2026-12-22).
        self._sizes: dict[str, list[tuple[float, tuple[float, str]]]] = {}
        for v, c in self.readings if self.worth_checking else ():
            kind, size = quickparse.measure(c)
            self._sizes.setdefault(kind, []).append((v * size, (v, c)))
        for sizes in self._sizes.values():
            sizes.sort()

    def same(self, value: float, code: str) -> set[tuple[float, str]]:
        """The readings of the source that are this quantity, in any unit; and if none is exactly, those it is with
        the rounding of something said aloud."""
        kind, size = quickparse.measure(code)
        sizes = self._sizes.get(kind, [])
        for give in (1e-9, 0.005):   # (as quickparse.same_quantity)
            x = value * size
            near = sizes[bisect_left(sizes, (x - give * x,)):bisect_right(sizes, (x + give * x, (inf, "")))]
            if near:
                return {reading for _, reading in near}
        return set()

    def moved(self, sentence: str, ours: Iterable[float] = ()) -> str:
        """Has `sentence` put a number beside another reading's words? The reason, for the log, or "". ours: what Puck
        worked out for it just now, which is no reading of theirs even where they have the same number."""
        if not self.worth_checking or not sentence.strip():
            return ""
        return _moved(sentence, self, tuple(ours))


def moved_a_number(sentence: str, source: str) -> str:
    """`Reading(source).moved(sentence)`: one sentence against one source, reading it afresh."""
    return Reading(source).moved(sentence)


def _in(spans: list[tuple[int, int]], at: int) -> bool:
    """Whether a place is in one of the spans, which are in order."""
    i = bisect_right(spans, (at, inf)) - 1
    return i >= 0 and spans[i][0] <= at < spans[i][1]


def _moved(sentence: str, source: "Reading", ours: tuple[float, ...] = ()) -> str:
    """Only a word that belongs to a different reading in the source and not to this one counts, so a
    sentence is never refused for wording something its own way."""
    none: frozenset = frozenset()
    for clause in _clauses(_as_read(sentence)):
        here = _quantities(clause)
        if not here:
            continue
        places = {at for _, _, at in here}
        said = _words(clause, places)
        items = _items(clause, [(0, len(clause))], sorted(at for _, _, at in here)) if source.listed else []
        for value, code, at in here:
            if not (same := source.same(value, code)) or any(abs(value - v) <= 1e-6 * max(1.0, abs(v)) for v in ours):
                continue   # not a reading from the source: the presence check owns that
            stands_with, kind = source.stands_with, quickparse.measure(code)[0]
            batch = kind in ("vol", "mass") and (_FOR_A_BATCH.search(clause[max(0, at - 60):at])
                                                 or _BATCH_TAKES.match(clause, at))
            if batch and not any(same & owners for owners in stands_with.values()):
                continue   # ("And for a liter?": how much to make, of whatever they were at)
            # A reading of another kind says little against this one: "300 mg/L timentin for the tomato" was held back
            # since their tomato stood beside an OD (a rehearsal with the real model, 2026-12-22). It counts only when
            # nothing in the sentence is this number's own.
            alone = not batch and not any(same & stands_with.get(w, none) for w in said)
            took = sorted(w for w in said if (owners := stands_with.get(w)) and not same & owners
                          and not same & source.unlisted.get(w, none)
                          and (alone or any(quickparse.measure(c)[0] == kind for _, c in owners)))
            if took and (onto := _ONTO.search(clause, at)):   # "18 µL of water to the DNA": the 18 is the water's
                near = _words(clause, places, 0, onto.start())
                if any(owners and owners <= same for w in near
                       if (owners := {r for r in stands_with.get(w, none) if quickparse.measure(r[1])[0] == kind})):
                    took = [w for w in took if w in near]
            if not took and source.listed:
                # In a list the readings are told apart by their commas alone, so only one of the same kind can be
                # another's, and not when a word here has it for its own ("the plates had kanamycin at 50 mg/L").
                # (Not a word of several: "column", of a short one at 1100 psi and a long one at 1500.)
                words = _words(clause, places, *next(((a, b) for a, b in items if a <= at < b), (0, len(clause))))
                stands_with = source.listed
                alike = {w: {(v, c) for v, c in stands_with.get(w, none) if quickparse.measure(c)[0] == kind}
                         for w in words}
                if not any(owners and owners <= same for owners in alike.values()):
                    took = sorted(w for w, owners in alike.items()
                                  if owners and not same & owners and not same & source.unlisted.get(w, none))
            if not took:
                continue
            # The log names a reading in the same unit where there is one, because that is the one a
            # person recognises: "older" stands with 0.819 g and also with the "1 mL" of its clause,
            # and saying the second explains nothing.
            owners = stands_with[took[0]]
            other_v, other_c = min(owners, key=lambda o: (o[1] != code, o[0]))
            return (f"said {value} {code} beside {took}, which in their own words "
                    f"stands with {other_v} {other_c} and not with {value} {code}")
    return ""


def says_it_of_the_wrong_thing(sentence: str, source: "str | Reading", ours: Iterable[float] = ()) -> bool:
    """moved_a_number, as a guard, with the reason logged. Hand it a Reading wherever more than one
    sentence is checked against the same source, which is every answer."""
    read = source if isinstance(source, Reading) else Reading(source)
    if (why := read.moved(sentence, ours)):
        log.warning("the model %s; not spoken", why)
        return True
    return False
