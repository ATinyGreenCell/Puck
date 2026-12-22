"""Finding what was meant when the words differ: "which antibiotics was I comparing?" -> "Compares kanamycin and hygromycin".

A small model (EmbeddingGemma 300M, on this machine's processor, ~15 ms a question) turns a text into
768 numbers; texts about the same thing get similar ones. On 30 lab questions that mostly share no word
with the memory that answers them it put the right one first 23 times, words alone 5
(bench/20261216-memory-meaning).

It only ever adds to the word match. Without its files (models/embeddinggemma-300m), or if it breaks,
everything here says "no idea" (0.0) and Puck finds things by words, as before.

The numbers are kept in data/memory/meaning.db, under a hash of the text: made once, also by the nightly
run, and thrown out there once the text is gone (tidy_up).
"""

import atexit
import functools
import hashlib
import logging
import os
import queue
import sqlite3
import threading
import time
from pathlib import Path

import numpy as np

from .config import DATA_DIR, MODELS_DIR

log = logging.getLogger(__name__)

FOLDER = MODELS_DIR / "embeddinggemma-300m"
FILE = DATA_DIR / "memory" / "meaning.db"
BAR = 0.27            # a question and a memory about the same thing; 18 of 20 unrelated questions stay under it
LOW_BAR = 0.20        # where they asked for what it remembers, and the model can say that none of it fits
THREADS = 4
MAX_TOKENS = 256      # an exchange is ~60
WAIT_S = 0.6          # for texts not seen before, while someone waits for an answer
_ASKED, _KEPT = "task: search result | query: ", "title: none | text: "   # as the model was trained

_lock = threading.Lock()        # the model's loading, and the kept numbers
_model = None
_broken = False
_kept: dict[str, np.ndarray] | None = None
_later: "queue.SimpleQueue[str | None]" = queue.SimpleQueue()   # None: that was all
_worker: threading.Thread | None = None
_forbidden: set[str] = set()     # keys of what was deleted for good (forget.py): never kept again by this process
_closing = threading.Event()
_starting = threading.Lock()


class _Model:
    def __init__(self) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = THREADS
        # The file keeps its weights as bytes and unpacks them in the graph, every run: 93 of the 105 ms a
        # question took went into unpacking all 262,144 words of its vocabulary to look up fifteen. This has
        # them unpacked once, here (the same numbers to 2e-7, the same memory, 15 ms a question).
        options.add_session_config_entry("session.disable_quant_qdq", "1")
        self.session = ort.InferenceSession(str(FOLDER / "onnx" / "model_quantized.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.words = Tokenizer.from_file(str(FOLDER / "tokenizer.json"))
        self.words.no_padding()
        self.words.enable_truncation(MAX_TOKENS)

    def __call__(self, text: str) -> np.ndarray:
        ids = np.array([self.words.encode(text).ids], np.int64)
        out = self.session.run(["sentence_embedding"], {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0]
        return (out / np.linalg.norm(out)).astype(np.float32)


def available() -> bool:
    return not _broken and (_model is not None or (FOLDER / "tokenizer.json").exists())


def _loaded():
    """The model, loaded the first time (hold _lock); None without a working one."""
    global _model, _broken
    if _broken:
        return None
    if _model is None:
        try:
            t0 = time.monotonic()
            _model = _Model()
            log.info("finding by meaning (EmbeddingGemma 300M) ready in %.1fs", time.monotonic() - t0)
        except Exception as e:  # noqa: BLE001 -- no files, no library: words alone
            _broken = True
            log.warning("finding by meaning is off, words only: %s: %s", type(e).__name__, str(e)[:200])
            return None
    return _model


def load() -> None:
    """Load the model now, behind the scenes (the server's start), not when someone is waiting on a sentence."""
    if available():
        with _lock:
            _loaded()


def _embed(text: str) -> np.ndarray | None:
    """None without a working model."""
    with _lock:
        model = _loaded()
    if model is None:
        return None
    try:
        return model(text)
    except Exception:  # noqa: BLE001
        log.exception("couldn't take in the meaning of a text")
        return None


@functools.lru_cache(maxsize=64)
def _question(text: str) -> np.ndarray | None:
    return _embed(_ASKED + text)


def _key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _db() -> sqlite3.Connection:
    FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    new = not FILE.exists()
    db = sqlite3.connect(FILE, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS meaning (text TEXT PRIMARY KEY, numbers BLOB NOT NULL)")
    if new:
        os.chmod(FILE, 0o600)
    return db


def _load() -> dict[str, np.ndarray]:
    """Everything kept so far. Called with the lock held."""
    global _kept
    if _kept is None:
        _kept = {}
        try:
            with _db() as db:
                _kept = {k: np.frombuffer(v, np.float16).astype(np.float32) for k, v in db.execute("SELECT text, numbers FROM meaning")}
            db.close()
        except sqlite3.Error as e:
            log.warning("what was worked out before can't be read (%s): doing it again", e)
    return _kept


def _from_file(keys: list[str]) -> dict[str, np.ndarray]:
    found: dict[str, np.ndarray] = {}
    if not FILE.exists():
        return found
    try:
        with _db() as db:
            for i in range(0, len(keys), 500):
                some = keys[i:i + 500]
                found |= {k: np.frombuffer(v, np.float16).astype(np.float32) for k, v in db.execute(
                    f"SELECT text, numbers FROM meaning WHERE text IN ({','.join('?' * len(some))})", some)}
        db.close()
    except sqlite3.Error as e:
        log.warning("couldn't look for what was worked out meanwhile: %s", e)
    return found


def _keep(new: dict[str, np.ndarray]) -> None:
    with _lock:
        # (looked at with the lock held, as forbid() adds to it: looked at before, a text worked out just as it was
        # deleted for good passed, waited for the lock while forget.py deleted it, and was written back after,
        # under a hash its check can't see -- 2026-12-21)
        new = {k: v for k, v in new.items() if k not in _forbidden}
        if not new:
            return
        _load().update(new)
        try:
            with _db() as db:
                db.executemany("INSERT OR REPLACE INTO meaning VALUES (?, ?)",
                               [(k, v.astype(np.float16).tobytes()) for k, v in new.items()])
            db.close()
        except (sqlite3.Error, OSError) as e:   # it still counts until the next restart
            log.warning("couldn't keep the meaning of %d texts: %s", len(new), e)


def learn(texts: list[str], wait_s: float | None = None) -> None:
    """Take these in, so a question can find them. `wait_s`: stop after this long."""
    if not available():
        return
    until = None if wait_s is None else time.monotonic() + wait_s
    with _lock:
        known = _load()
        missing = [t for t in dict.fromkeys(texts) if _key(t) not in known]
        if missing:   # the nightly run may have worked them out meanwhile, in a process of its own
            known.update(_from_file([_key(t) for t in missing]))
            missing = [t for t in missing if _key(t) not in known]
    new: dict[str, np.ndarray] = {}
    for text in missing:
        if until is not None and time.monotonic() > until:
            break
        if (numbers := _embed(_KEPT + text)) is None:
            break
        new[_key(text)] = numbers
        if len(new) >= 50:
            _keep(new)
            new = {}
    _keep(new)


def forbid(keys: set[str]) -> None:
    """Exchanges deleted for good (forget.py): out of what is kept in memory, and never kept again here -- one still
    waiting in later()'s queue would otherwise be worked out, and written down, after it was deleted."""
    with _lock:
        _forbidden.update(keys)
        if _kept is not None:
            for k in keys:
                _kept.pop(k, None)


def later(texts: list[str]) -> None:
    """Take these in behind the scenes: nobody waits for it."""
    global _worker
    if not available():
        return
    for text in texts:
        _later.put(text)
    with _starting:   # (not _lock: that one may wait for the disk, and this is called on the event loop)
        if (_worker is None or not _worker.is_alive()) and not _closing.is_set():   # (one that died: again)
            _worker = threading.Thread(target=_work, name="meaning", daemon=True)
            _worker.start()


RETRY_S = (1.0, 5.0, 30.0, 120.0, 600.0)   # after a text that couldn't be taken in: a wait, longer each time in a row


def _work() -> None:
    """Behind the scenes, one text at a time. A text that can't be taken in -- a damaged row (numpy's ValueError), a
    full disk -- had ended this thread, and nothing was taken in again until Puck restarted (2026-12-21): it is left,
    said without its words, and the rest goes on after a wait."""
    failed = 0
    while (text := _later.get()) is not None and not _closing.is_set():
        try:
            learn([text])
            failed = 0
        except Exception as e:  # noqa: BLE001 -- whatever it was, the texts after it are still taken in
            wait = RETRY_S[min(failed, len(RETRY_S) - 1)]
            failed += 1
            log.error("couldn't take a text in (%s): going on in %.0f s", type(e).__name__, wait, exc_info=True)
            if _closing.wait(wait):
                return


@atexit.register
def _finish() -> None:
    """The one text being taken in now is finished, the rest is left for next time. A process that ends with
    the model still loading or working is brought down by it: "terminate called without an active exception"."""
    _closing.set()
    _later.put(None)
    if _worker is not None:
        _worker.join(10)


def likeness(question: str, texts: list[str], wait_s: float | None = WAIT_S) -> list[float]:
    """How near each text is in meaning to the question, 0 to 1 (see BAR); 0.0 for one it can't tell."""
    if not texts or not available() or (asked := _question(question.strip())) is None:
        return [0.0] * len(texts)
    learn(texts, wait_s)
    with _lock:
        known = _load()
        return [float(asked @ known[k]) if (k := _key(t)) in known else 0.0 for t in texts]


def alike(text: str, others: list[str]) -> float:
    """How near the nearest of the others is, text against text. The same thing said twice: 0.85 and up."""
    if not available():
        return 0.0
    learn([text, *others])
    with _lock:
        known = _load()
        if (mine := known.get(_key(text))) is None:
            return 0.0
        return max((float(mine @ known[k]) for t in others if (k := _key(t)) in known), default=0.0)


def tidy_up(texts: list[str]) -> int:
    """Forget every text but these. Returns how many went."""
    if not available():
        return 0
    keep = {_key(t) for t in texts}
    with _lock:
        gone = [k for k in _load() if k not in keep]
        for k in gone:
            del _kept[k]
        try:
            with _db() as db:
                db.executemany("DELETE FROM meaning WHERE text = ?", [(k,) for k in gone])
            db.execute("VACUUM")
            db.close()
        except (sqlite3.Error, OSError) as e:
            log.warning("couldn't throw out %d old texts: %s", len(gone), e)
    return len(gone)
