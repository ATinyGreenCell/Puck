"""The lab words: when one that a recognizer was told to listen for is believed.

Parakeet knows Puck's list of rare lab words (lab_words.txt) and writes them where Cohere, and Parakeet itself without
the list, write something that only sounds like them. But it also writes them where nothing of the kind was said:
"Salmonella." for "Sure.", "Start." and "Skip.". So one of them is only taken over where the hearing without the list
has something that sounds alike in the same place."""

import re
from difflib import SequenceMatcher

from .commands import strip_wake

ALIKE = 0.8                 # 0.5 to 0.8 did about equally well on the recordings, beside Cohere
ALIKE_IN_A_SENTENCE = 0.6   # Parakeet beside itself, in a sentence of four words or more (only_those_said)


def flat(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


_SOUNDS = (("ph", "f"), ("th", "t"), ("ch", "k"), ("ck", "k"), ("qu", "kw"), ("x", "ks"), ("c", "k"), ("q", "k"),
           ("z", "s"), ("y", "i"), ("v", "b"), ("g", "j"))


def sound(s: str) -> str:
    """Roughly how it sounds, whatever the spelling: "electroparation" and "electroporation" are the same."""
    s = flat(s)
    for a, b in _SOUNDS:
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"(?<=.)[aeiou]", "a", s))


def is_lab(word: str, lab: set[str]) -> bool:
    """A lab word, its plural ("lysogens", "holins"), a longer form of one of six letters or more
    ("lysogeny"), or one with something hyphened to it ("EcoRI-HF", "HEPES-buffered").

    Not any word that merely begins like a short one. With "calli" on the list every word beginning
    with it was a lab word, "calling" among them, so where the second recognizer wrote "calling the
    seedlings" beside the first one's "culling the seedlings" it would have been believed (found in
    review, 2026-12-19, before the word went out)."""
    w = flat(word)
    if w in lab:
        return True
    for known in lab:
        if len(known) > 4 and w.startswith(known) and (len(known) > 5 or w[len(known):] in ("s", "es")):
            return True
    return "-" in word and any(flat(piece) in lab for piece in word.split("-"))


_NUMBER_WORDS = {"zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                 "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
                 "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million",
                 "billion", "point", "half", "quarter", "dozen"}


def a_number(word: str) -> bool:
    return any(c.isdigit() for c in word) or flat(word) in _NUMBER_WORDS


def _lab_words_into(mine: list[str], theirs: list[str], lab: set[str], alike: float) -> list[str]:
    """Cohere's words, with each lab word of Parakeet's put in place of the one to three of Cohere's that sound
    most like it. Only the lab words: the rest of what Parakeet heard there, a number above all, is the weaker
    recognizer's. "Pour fifty kanomycin plates" beside "Pour fifteen kanamycin plates" came out as fifteen, and
    "1000X kanomycin" beside "100X kanamycin" as a stock ten times too weak (audit, 2026-12-19)."""
    taken = [False] * len(mine)
    swaps: list[tuple[int, int, str]] = []
    for word in theirs:
        if not is_lab(word, lab):
            continue
        best: tuple[float, int, int] | None = None
        for i in range(len(mine)):
            for j in range(i + 1, min(len(mine), i + 3) + 1):
                span = mine[i:j]
                if any(taken[i:j]) or any(flat(w) in lab or a_number(w) for w in span):
                    continue
                likeness = SequenceMatcher(None, sound(" ".join(span)), sound(word), autojunk=False).ratio()
                if likeness >= alike and (best is None or likeness > best[0]):
                    best = (likeness, i, j)
        if best is not None:
            _, i, j = best
            taken[i:j] = [True] * (j - i)
            swaps.append((i, j, word))
    out = list(mine)
    for i, j, word in sorted(swaps, reverse=True):
        out[i:j] = [word]
    return out


def with_lab_words(heard: str, listening: str, lab: set[str], alike: float = ALIKE) -> str:
    """What was heard without the list (by Cohere, or by Parakeet itself), with the lab words Parakeet heard while it
    listened for them, where the first has something that sounds the same. Not in a bare "Hey Buck": Parakeet once
    made "HEPES" of that."""
    if not heard or not listening or not strip_wake(heard):
        return heard
    a, b, out = heard.split(), listening.split(), []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, [flat(w) for w in a], [flat(w) for w in b],
                                              autojunk=False).get_opcodes():
        mine, theirs = a[i1:i2], b[j1:j2]
        if op == "replace" and any(is_lab(w, lab) for w in theirs) and not any(flat(w) in lab for w in mine) \
                and SequenceMatcher(None, sound(" ".join(mine)), sound(" ".join(theirs)), autojunk=False).ratio() >= alike:
            out += _lab_words_into(mine, theirs, lab, alike)
        else:
            out += mine
    return " ".join(out)


def only_those_said(listening: str, plain: str, lab: set[str]) -> str:
    """What Parakeet heard while it listened for the lab words, if each of them in it sounds like something it hears without
    listening for them (`plain`); if not, that second hearing, with those that do.

    In a whole sentence a lab word is nearly always right, however unlike it looks ("Add riff and piss into the plates" is
    rifampicin), and the wrong ones stand alone: "Salmonella." for "Smaller." is as much alike as that. So one that
    stands alone, or nearly, has to be more alike. Of 588 spoken sentences with a lab word 480 had it right, and still
    have; of 360 very short ones 55 had one that nobody said, and none has now (seven synthetic voices, 2026-12-22)."""
    def there(t: str) -> list[str]:
        return [flat(w) for w in t.split() if is_lab(w, lab)]
    alone = any(len(t.split()) < 4 for t in (plain, *(s for s in re.split(r"[.?!]+(?:\s|$)", listening) if there(s))))
    text = with_lab_words(plain, listening, lab, ALIKE if alone else ALIKE_IN_A_SENTENCE)
    return listening if there(text) == there(listening) else text
