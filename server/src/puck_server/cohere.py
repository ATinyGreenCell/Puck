"""What Puck hears with: Cohere Transcribe 2 on the graphics card, with Parakeet beside it.

Both hear every request, at the same time. Cohere understands far more of them (bench/20261215-stt: 114
of 126 disputed requests with Parakeet's help, where Parakeet alone had 70), and hears no lab words in
background talk. Parakeet knows Puck's list of lab words, which Cohere can't be given: a word from the list
is taken from it where both heard something that sounds alike in the same place (labwords.py).

Cohere is never needed: without a graphics card, while it loads, when it fails or takes too long, what
Parakeet heard is the answer, and Cohere is started again in the background."""

import logging
import re
import struct
import unicodedata
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from pathlib import Path

import numpy as np

from . import privlog
from .card import PYTHON, Failed, Kept, Worker
from .config import MODELS_DIR
from .labwords import flat, with_lab_words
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
        self.lab = {flat(w) for w in lab_words()} - {"puck"}
        self._beside = ThreadPoolExecutor(1, thread_name_prefix="parakeet")   # (one at a time: one recognizer)
        self._start()

    def up(self, worker: Worker, took_s: float) -> None:
        log.info("speech recognition (Cohere Transcribe 2 on %s, with Parakeet) ready in %.1fs", worker.name, took_s)

    def _checked(self, audio: np.ndarray, beside: Future) -> Future:
        """What Parakeet heard, where it is the answer by itself: its lab words are only its own then, so it checks them
        (ParakeetSTT.checked). Behind `beside` in the queue, so that is done when this begins."""
        return self._beside.submit(privlog.carried(lambda: self.parakeet.checked(audio, beside.result())))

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
        beside = self._beside.submit(self.parakeet.listening, audio)
        try:
            message = wait()
            if not isinstance(message.get("text"), str):
                raise Failed(str(message.get("error", "nonsense instead of an answer"))[:300])
            heard = fix_lab_terms(message["text"])
        except Failed as e:
            self._lost(worker, e)
            return _filtered(self._checked(audio, beside).result(), keep_all)
        self._failures = 0
        if drifted(heard):
            log.warning("Cohere left English (%.120r): hearing with Parakeet alone", heard)
            try:
                return _filtered(self._checked(audio, beside).result(DRIFT_WAIT_S), keep_all)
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
        if not text and keep_all and parakeet:   # (Parakeet's is the answer again)
            text = self._checked(audio, beside).result()
        return _filtered(text, keep_all)
