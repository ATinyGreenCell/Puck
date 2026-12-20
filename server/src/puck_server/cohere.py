"""What Puck hears with: Cohere Transcribe 2 on the graphics card, with Parakeet beside it.

Both hear every request, at the same time. Cohere understands far more of them (bench/20261215-stt: 114
of 126 disputed requests with Parakeet's help, where Parakeet alone had 70), and hears no lab words in
background talk. Parakeet knows Puck's list of lab words, which Cohere can't be given: a word from the list
is taken from it where both heard something that sounds alike in the same place (with_lab_words).

Cohere is never needed: without a graphics card, while it loads, when it fails or takes too long, what
Parakeet heard is the answer, and Cohere is started again in the background."""

import logging
import re
import unicodedata
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from .card import PYTHON, Failed, Kept, Worker
from .commands import strip_wake
from .config import MODELS_DIR
from .speech import ParakeetSTT, _filtered, fix_lab_terms, lab_words

log = logging.getLogger(__name__)

MODEL_DIR = MODELS_DIR / "asr" / "cohere-transcribe-2.0"
WORKER = Path(__file__).with_name("cohere_worker.py")
LATE_S, LATE_PER_S = 1.0, 0.1   # it takes 0.1 to 0.3 s; nobody should wait much longer for it
LAB_WORDS_WAIT_S = 1.0         # for Parakeet, once Cohere has answered
# Cohere is asked for English. On 68 s of plain English about chemicals it wrote Romanian, then a line of
# Cyrillic, then 400 invalid characters, and nothing of it was true; Parakeet had the first sentence right
# (2026-12-17). Greek letters and the Latin-1 of "25 °C", "50 µg" and "café" belong to English here; another
# alphabet does not. Parakeet, which knows only English, is then the answer rather than its lab words.
# Only letters count, and only after the text is put in its ordinary form: a bench writes Å, −20 °C,
# 37℃, mg L⁻¹, 100 Ω and Falcon™, and every one of those was thrown away as "not English" by a check
# that looked at every character instead of the alphabet (2026-12-17 audit).
_GREEK = "αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩςάέήίόύώ"
_ANOTHER_ALPHABET = re.compile(rf"[^\x00-\xff{_GREEK}]")
DRIFT_LETTERS = 2              # this many letters of one, or a single invalid character
DRIFT_WAIT_S = 6.0
ALIKE = 0.8                     # 0.5 to 0.8 did about equally well on the recordings


# ---- the lab words --------------------------------------------------------------------------

def _flat(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


_SOUNDS = (("ph", "f"), ("th", "t"), ("ch", "k"), ("ck", "k"), ("qu", "kw"), ("x", "ks"), ("c", "k"), ("q", "k"),
           ("z", "s"), ("y", "i"), ("v", "b"), ("g", "j"))


def _sound(s: str) -> str:
    """Roughly how it sounds, whatever the spelling: "carbenacillin" and "carbenicillin" are the same."""
    s = _flat(s)
    for a, b in _SOUNDS:
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"(?<=.)[aeiou]", "a", s))


def _is_lab(word: str, lab: set[str]) -> bool:
    """A lab word, its plural ("lysogens", "holins"), a longer form of one of six letters or more
    ("lysogeny"), or one with something hyphened to it ("EcoRI-HF", "HEPES-buffered").

    Not any word that merely begins like a short one. With "calli" on the list every word beginning
    with it was a lab word, "calling" among them, so where the second recognizer wrote "calling the
    seedlings" beside the first one's "culling the seedlings" it would have been believed (found in
    review, 2026-12-19, before the word went out)."""
    w = _flat(word)
    if w in lab:
        return True
    for known in lab:
        if len(known) > 4 and w.startswith(known) and (len(known) > 5 or w[len(known):] in ("s", "es")):
            return True
    return "-" in word and any(_flat(piece) in lab for piece in word.split("-"))


_NUMBER_WORDS = {"zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                 "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
                 "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million",
                 "billion", "point", "half", "quarter", "dozen"}


def _a_number(word: str) -> bool:
    return any(c.isdigit() for c in word) or _flat(word) in _NUMBER_WORDS


def _lab_words_into(mine: list[str], theirs: list[str], lab: set[str]) -> list[str]:
    """Cohere's words, with each lab word of Parakeet's put in place of the one to three of Cohere's that sound
    most like it. Only the lab words: the rest of what Parakeet heard there, a number above all, is the weaker
    recognizer's. "Pour fifty kanomycin plates" beside "Pour fifteen kanamycin plates" came out as fifteen, and
    "1000X kanomycin" beside "100X kanamycin" as a stock ten times too weak (audit, 2026-12-19)."""
    taken = [False] * len(mine)
    swaps: list[tuple[int, int, str]] = []
    for word in theirs:
        if not _is_lab(word, lab):
            continue
        best: tuple[float, int, int] | None = None
        for i in range(len(mine)):
            for j in range(i + 1, min(len(mine), i + 3) + 1):
                span = mine[i:j]
                if any(taken[i:j]) or any(_flat(w) in lab or _a_number(w) for w in span):
                    continue
                likeness = SequenceMatcher(None, _sound(" ".join(span)), _sound(word), autojunk=False).ratio()
                if likeness >= ALIKE and (best is None or likeness > best[0]):
                    best = (likeness, i, j)
        if best is not None:
            _, i, j = best
            taken[i:j] = [True] * (j - i)
            swaps.append((i, j, word))
    out = list(mine)
    for i, j, word in sorted(swaps, reverse=True):
        out[i:j] = [word]
    return out


def with_lab_words(heard: str, parakeet: str, lab: set[str]) -> str:
    """What Cohere heard, with the lab words Parakeet heard where Cohere has something that sounds the
    same. Not in a bare "Hey Buck": Parakeet once made "HEPES" of that."""
    if not heard or not parakeet or not strip_wake(heard):
        return heard
    a, b, out = heard.split(), parakeet.split(), []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, [_flat(w) for w in a], [_flat(w) for w in b],
                                              autojunk=False).get_opcodes():
        mine, theirs = a[i1:i2], b[j1:j2]
        if op == "replace" and any(_is_lab(w, lab) for w in theirs) and not any(_flat(w) in lab for w in mine) \
                and SequenceMatcher(None, _sound(" ".join(mine)), _sound(" ".join(theirs)), autojunk=False).ratio() >= ALIKE:
            out += _lab_words_into(mine, theirs, lab)
        else:
            out += mine
    return " ".join(out)


def drifted(text: str) -> bool:
    """Whether what came back has left English: then none of it can be trusted, however fluent it reads.
    It can only see another alphabet, not another language: Cohere drifting into Spanish or into Romanian
    without its diacritics reads as English here, and Parakeet is no help there either."""
    if "\ufffd" in text:
        return True
    plain = unicodedata.normalize("NFKC", text)
    letters = [c for c in plain if unicodedata.category(c).startswith("L")]
    return len(_ANOTHER_ALPHABET.findall("".join(letters))) >= DRIFT_LETTERS


# ---- both together ----------------------------------------------------------------------------

class CohereSTT(Kept):
    """Cohere and Parakeet together, with the interface of either."""

    what, otherwise = "Cohere", "hearing with Parakeet alone"

    def __init__(self, parakeet: ParakeetSTT | None = None, command: list[str] | None = None) -> None:
        super().__init__(command or [str(PYTHON), str(WORKER), str(MODEL_DIR)])
        self.parakeet = parakeet or ParakeetSTT()
        self.lab = {_flat(w) for w in lab_words()} - {"puck"}
        self._beside = ThreadPoolExecutor(1, thread_name_prefix="parakeet")   # (one at a time: one recognizer)
        self._start()

    def up(self, worker: Worker, took_s: float) -> None:
        log.info("speech recognition (Cohere Transcribe 2 on %s, with Parakeet) ready in %.1fs", worker.name, took_s)

    def transcribe(self, audio: np.ndarray, keep_all: bool = False) -> str:
        """float32 mono 16 kHz -> text ('' when nothing intelligible was said); keep_all as for
        ParakeetSTT."""
        worker = self.worker
        if worker is None or not len(audio):
            return self._beside.submit(self.parakeet.transcribe, audio, keep_all).result()
        try:
            data = np.ascontiguousarray(audio, dtype="<f4").tobytes()
            wait = worker.exchange(struct.pack("<I", len(audio)) + data, LATE_S + LATE_PER_S * len(audio) / 16000)
        except RuntimeError:   # closed this moment: the server is stopping
            return self._beside.submit(self.parakeet.transcribe, audio, keep_all).result()
        beside = self._beside.submit(self.parakeet.transcribe, audio, True)
        try:
            message = wait()
            if not isinstance(message.get("text"), str):
                raise Failed(str(message.get("error", "nonsense instead of an answer"))[:300])
            heard = fix_lab_terms(message["text"])
        except Failed as e:
            self._lost(worker, e)
            return _filtered(beside.result(), keep_all)
        self._failures = 0
        if drifted(heard):
            log.warning("Cohere left English (%.120r): hearing with Parakeet alone", heard)
            try:
                return _filtered(beside.result(DRIFT_WAIT_S), keep_all)
            except Late:
                log.warning("...and Parakeet wasn't done in %.0f s either: nothing heard", DRIFT_WAIT_S)
                return ""
        try:   # it takes three seconds over a 40 s question, which Cohere has had for two: only for lab words
            parakeet = beside.result(LAB_WORDS_WAIT_S)
        except Late:
            log.info("not waiting for Parakeet's lab words in %.0f s of speech", len(audio) / 16000)
            parakeet = ""
        text = with_lab_words(heard, parakeet, self.lab)
        if text != heard:
            log.info("lab words from Parakeet: %r, where Cohere heard %r", text, heard)
        return _filtered(text or (parakeet if keep_all else ""), keep_all)
