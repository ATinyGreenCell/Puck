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
from bisect import bisect_right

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
    "millimolar", "micromolar", "nanomolar", "degrees", "celsius", "fahrenheit", "psi", "rpm",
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
# is 0.819..."). BESIDE_WORDS is the backstop for a long comma-spliced clause.
_CLAUSE = re.compile(r"(?<!\d)\.(?!\d)|[;:?!\n]+|\band\b|\bbut\b|\bthen\b|\bwhile\b|"
                     r"\bwhereas\b|\bversus\b|\bvs\b", re.I)
_WORD = re.compile(r"[a-z][a-z'-]{1,}")


def _words(text: str) -> set[str]:
    """The words of a piece of text that could tell one reading from another."""
    return {w for w in _WORD.findall(text.lower()) if w not in _SAYS_NOTHING}


def _as_read(text: str) -> str:
    """The text as the number guard reads it: spoken units turned into codes, numbers into digits.
    Positions below are into this, so both must be made the same way (quickparse.lab_quantities)."""
    return quickparse.normalize(quickparse.as_units(text)).lower()


def _quantities(read: str) -> list[tuple[float, str, int]]:
    """(value, unit code, where it starts) for every lab quantity in text already put through
    `_as_read`. This is the very list the presence check is built on, so the two agree."""
    return quickparse._located(read)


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


def _beside(read: str, bounds: list[tuple[int, int]], start: int) -> set[str]:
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
    left = _WORD.findall(read[here[0]:start])[-BESIDE_WORDS:]
    right = _WORD.findall(read[start:here[1]])[:BESIDE_WORDS]
    return {w for w in left + right if w not in _SAYS_NOTHING}


def _clauses(sentence: str) -> list[str]:
    return [c for c in _CLAUSE.split(sentence) if c.strip()]


class Reading:
    """One source, read once, for every sentence of one answer to be checked against.

    Reading the source is the whole cost here: normalizing it, finding its quantities, and bounding
    their clauses. Done per sentence that was **455 ms a sentence** over 137,000 characters of their
    own talk -- 1.8 s of an ordinary four-sentence answer, spent on the event loop that carries the
    microphone, the voice and a ringing timer (measured 2026-12-18). The source does not change while
    an answer is being spoken, so it is read once and each sentence then costs only its own
    normalizing and some set arithmetic.
    """

    __slots__ = ("stands_with", "readings", "worth_checking")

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
        if self.worth_checking:
            for v, c, at in found:
                for word in _beside(read, bounds, at):
                    self.stands_with.setdefault(word, set()).add((v, c))

    def moved(self, sentence: str) -> str:
        """Has `sentence` put a number beside another reading's words? The reason, for the log, or ""."""
        if not self.worth_checking or not sentence.strip():
            return ""
        return _moved(sentence, self.stands_with, self.readings)


def moved_a_number(sentence: str, source: str) -> str:
    """`Reading(source).moved(sentence)`: one sentence against one source, reading it afresh."""
    return Reading(source).moved(sentence)


def _moved(sentence: str, stands_with: dict[str, set[tuple[float, str]]],
           readings: set[tuple[float, str]]) -> str:
    """Only a word that belongs to a different reading in the source and not to this one counts, so a
    sentence is never refused for wording something its own way."""
    for clause in _clauses(_as_read(sentence)):
        here = _quantities(clause)
        if not here:
            continue
        said = _words(clause)
        for value, code, _ in here:
            if (value, code) not in readings:
                continue   # not a reading from the source: the presence check owns that
            took = sorted(w for w in said
                          if (owners := stands_with.get(w)) and (value, code) not in owners)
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


def says_it_of_the_wrong_thing(sentence: str, source: "str | Reading") -> bool:
    """moved_a_number, as a guard, with the reason logged. Hand it a Reading wherever more than one
    sentence is checked against the same source, which is every answer."""
    read = source if isinstance(source, Reading) else Reading(source)
    if (why := read.moved(sentence)):
        log.warning("the model %s; not spoken", why)
        return True
    return False
