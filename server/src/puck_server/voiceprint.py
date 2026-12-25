"""Whether the voice Puck just heard is the one it knows -- the user's.

They asked on 2026-12-14 whether Puck could be trained to answer only them. It can, within limits
that were measured rather than assumed (`bench/20261216-voice`), and the limits are the whole story:

- On this bench's audio -- a small microphone, across a room, through noise suppression -- a
  voiceprint is a weak signal. Two of the user's own recordings from the same minute are only about
  0.5 alike, and one in ten of their short requests looks as unlike them as another voice would.
  Four models were measured (CAM++ twice, TitaNet, ERes2Net) and all four agreed.
- So it is used only on **long, clear** speech, and only against the clips themselves rather than an
  average of them (averaging many voiceprints drifts towards whatever all speech has in common: it
  scored the user's quiet recordings 0.65 and their loud ones 0.74, which is the wrong way round).
  Judged that way, of 80 recordings of 4 seconds or more, the lowest scored 0.35 and the median
  0.72. Anything shorter or quieter gets no opinion at all, and Puck answers as it always did.
- **What a different person scores here has never been measured, because Puck has never recorded
  one.** Every clip it has is the user or noise. The bar below therefore comes from one side of the
  question only: it is set where the user themselves almost never falls, which makes refusing them
  rare and says nothing about how often a stranger would get through. (An earlier round of this work
  took the loudest recordings for a synthesised test voice and "measured" a floor against them; they
  were the user talking close to the microphone. The number looked excellent and meant nothing.)

Because of that, answering only them is **off until they ask for it**, and Puck says plainly what it
cannot promise when they do. Switched off it still judges long answers in the background and writes
what it found in the log, which is how the missing half of the measurement gets collected: if a voice
Puck doesn't know never appears there, the gate was never needed.

Never gated, whatever the setting: "stop", a ringing timer, and anything about a timer. At a bench,
the person who needs the alarm stopped may be whoever is standing nearest.
"""

import argparse
import fcntl
import json
import logging
import math
import os
import re
import struct
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .audio_archive import level_dbfs
from .config import DATA_DIR, MODELS_DIR

log = logging.getLogger(__name__)

MODEL = MODELS_DIR / "speaker" / "wespeaker_en_voxceleb_CAM++.onnx"
FILE = DATA_DIR / "voiceprint.json"
THREADS = 2
RATE = 16000

# Measured from the user's own spread, not chosen: see the module note, and what it does not cover.
KNOWN = 0.30                 # at or above this, it is them (their own lowest of 80 was 0.35); the least
                             # a print's own line can be (Voiceprint.bar: raised once other voices are measured)
HIGHEST_BAR = 0.60
JUDGE_AT_LEAST_S = 4.0       # shorter than this, no opinion: their own short requests scatter
JUDGE_ABOVE_DBFS = -42.0     # quieter than this, no opinion
LEARN_AT_LEAST_S = 3.0       # what a print is built from
LEARN_ABOVE_DBFS = -45.0
LEARN_BELOW_DBFS = -12.0     # (louder than this is clipping, or the microphone knocked)
REAL_BODIES = ("watch", "puck")
LEAST_CLIPS = 12             # fewer than this and a print is not worth having
KEPT_CLIPS = 24              # kept and compared against one by one, newest first
MOST_CLIPS = 120             # read at most this many when learning

# Someone else's voice, for "test my voiceprint with a friend" (2026-12-19): kept apart from
# data/audio, which learn() reads as the user's, and never answered.
GUESTS_DIR = DATA_DIR / "voices" / "others"
CHECKS_NAME = "checks.jsonl"         # one line per check: whose sentences scored what
NOT_THEM_NAME = "not_them.txt"       # recordings in data/audio that are not (only) the user: "day/file.wav"
OWN_AT_MOST = 30                     # the user's own recent clips a check compares against

# Getting better with use (2026-12-19: "I want it to get better over time"). Every night the print is
# built again from the newest recordings of them -- but only from ones the current print is already
# sure are them, and the new print is kept only if it does at least as well as the old one on their
# newest recordings (which neither was built from) and on every other voice a check has recorded.
# Otherwise the old one stays: it can get better, or stay the same, and never quietly worse.
HISTORY_NAME = "voiceprint_history.jsonl"
IMPROVE_FROM_AT_MOST = 300           # the newest recordings of them a nightly print is built from
HELD_OUT = 20                        # their newest judged-length recordings, kept back to test both prints
LEAST_NEW = 5                        # fewer new recordings than this since the last print: nothing to do
SURE_AT_LEAST = 0.40                 # a recording joins only if the current print scores it this high...
SURE_ABOVE_OTHERS = 0.10             # ...and this far above the closest any other voice has come
GUEST_ASKED = 6
# Said back by the other person, one at a time. Each takes about five seconds to say in one breath,
# which is longer than the shortest speech judged at all (4 s); none of them asks Puck for anything,
# and none has "stop", "done" or a timer in it, which mean something else during the check. No
# commas: a sentence is spoken in pieces at its commas, and the screen would show only the last piece.
GUEST_SENTENCES = (
    "How many grams of sodium chloride do I need for half a liter of a one molar solution?",
    "The boiling point of ethanol is lower than water's and that is why it evaporates so quickly.",
    "If I dilute a ten times stock down to one times I add five milliliters to fifty.",
    "A plaque assay counts how many infectious phage particles are in a sample.",
    "Let the agar cool until you can hold the bottle against your wrist before you pour the plates.",
    "Most of the living things on Earth are viruses that infect bacteria and nobody ever notices them.",
    "I usually have lunch late in the afternoon when the lab finally goes quiet for an hour.",
    "The magnesium sulfate goes in after the autoclave or it comes out of solution as a white cloud.",
)


@dataclass(frozen=True)
class Clip:
    """One of the user's recordings, as the archive's index describes it."""
    key: str             # "2026-12-19/101500-005.0s.wav": how a print says what it was built from
    path: Path
    seconds: float
    level: float
    device: str          # "" before 2026-12-19, when the archive began writing it down

    @property
    def judged(self) -> bool:
        """Long and loud enough for judge() to rule on at all."""
        return self.seconds >= JUDGE_AT_LEAST_S and self.level >= JUDGE_ABOVE_DBFS


@dataclass(frozen=True)
class Verdict:
    """What Puck thinks of a voice. `them` is None when it has no opinion, which is most of the time."""
    them: bool | None
    score: float = 0.0
    why: str = ""

    @property
    def stranger(self) -> bool:
        return self.them is False


NO_OPINION = Verdict(None)


class VoicePrint:
    """The user's voice, learned from recordings Puck already has. Never raises: with no model or no
    print, every verdict is "no opinion"."""

    def __init__(self, folder: Path | None = None, path: Path | None = None) -> None:
        self.path = path or FILE
        self.folder = folder if folder is not None else DATA_DIR / "audio"
        self._lock = threading.Lock()
        self._extractor = None
        self._broken = False
        self._print: np.ndarray | None = None   # the average, for saying how near a voice is overall
        self._clips_kept: np.ndarray | None = None   # the clips themselves: what a voice is judged against
        self._clips = 0
        self._learned_at = 0.0
        self._from: set[str] = set()   # which recordings it was built from ("day/file"), when known
        # ...and which were held back to test it on, some night. Neither is new any more: counted as new,
        # the same twenty held-out clips made every night look like a night with something to learn, and
        # an identical print was counted as "got better" again and again (found by the audit, 2026-12-19).
        self._tested: set[str] = set()
        self._improved = 0             # nights it was built again and came out better
        self._bar = KNOWN              # this print's line: from what it measured, never under KNOWN
        self._mtime: int | None = None
        self.only_them = False     # answering only them: off until they ask for it
        self._load()

    # ---- the print on disk ----------------------------------------------------------------

    def _load(self) -> None:
        try:
            self._mtime = self.path.stat().st_mtime_ns   # (before reading: a write after it is seen next time)
            saved = json.loads(self.path.read_text())
            if not isinstance(saved, dict):     # a file holding a list, or a bare number
                raise ValueError("not an object")
            average, kept_rows = None, None
            numbers = saved.get("print")
            if isinstance(numbers, list) and numbers:
                v = np.array(numbers, np.float32)
                size = float(np.linalg.norm(v))
                average = v / size if size else None
            kept = saved.get("clips_kept")
            if isinstance(kept, list) and kept and all(isinstance(c, list) and c for c in kept):
                rows = np.array(kept, np.float32)
                sizes = np.linalg.norm(rows, axis=1, keepdims=True)
                kept_rows = np.divide(rows, sizes, out=np.zeros_like(rows), where=sizes > 0)
            built_from, tested = saved.get("from"), saved.get("tested")
            with self._lock:
                self._print, self._clips_kept = average, kept_rows
                self._clips = int(saved.get("clips") or 0)
                self._learned_at = float(saved.get("at") or 0)
                self._from = {k for k in built_from if isinstance(k, str)} if isinstance(built_from, list) else set()
                self._tested = {k for k in tested if isinstance(k, str)} if isinstance(tested, list) else set()
                self._improved = int(saved.get("improved") or 0)
                self._bar = _a_bar(saved.get("bar"))
                self.only_them = bool(saved.get("only_them"))
        except FileNotFoundError:
            pass
        except (ValueError, TypeError, AttributeError, OSError) as e:
            log.warning("the voiceprint file is unusable (%s): starting without one", e)

    def _save(self, expect: int | None | bool = False) -> bool:
        """Whole or not at all: the server reads it again when the nightly improvement (another
        process) writes it, and must never read half a file. Both processes write it, so a write holds
        a lock, and goes through a file of its own (a shared ".part" could be written by both at once).

        `expect`: the file as it was when this began (its mtime, or None if there was none). If anything
        else wrote it since -- "learn my voice" said while the nightly improvement ran -- nothing is
        written: the improvement is the one to lose, never what they asked for. False: write regardless."""
        part = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps({
                "print": None if self._print is None else [round(float(x), 5) for x in self._print],
                "clips_kept": None if self._clips_kept is None else
                              [[round(float(x), 5) for x in row] for row in self._clips_kept],
                "clips": self._clips, "at": self._learned_at, "only_them": self.only_them,
                "from": sorted(self._from), "tested": sorted(self._tested), "improved": self._improved,
                "bar": round(self._bar, 3)})
            with open(self.path.with_name(self.path.name + ".lock"), "a",
                      opener=lambda p, f: os.open(p, f, 0o600)) as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if expect is not False:
                    try:
                        now = self.path.stat().st_mtime_ns
                    except FileNotFoundError:
                        now = None
                    if now != expect:
                        log.warning("the voiceprint was changed by something else meanwhile: not overwriting it")
                        return False
                fd, part = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".part")
                with os.fdopen(fd, "w", encoding="utf-8") as f:   # (mkstemp makes it 0600)
                    f.write(text)
                os.replace(part, self.path)
                part = None
                self._mtime = self.path.stat().st_mtime_ns
            return True
        except OSError as e:
            log.warning("couldn't write the voiceprint: %s", e)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass

    def _fresh(self) -> None:
        """Read it again if it changed on disk since: the nightly improvement runs in its own process."""
        try:
            mtime = self.path.stat().st_mtime_ns
        except OSError:
            return
        if mtime != self._mtime:
            self._load()

    # ---- the model ------------------------------------------------------------------------

    def available(self) -> bool:
        return not self._broken and (self._extractor is not None or MODEL.exists())

    @property
    def bar(self) -> float:
        """Where this print draws the line between them and anyone else."""
        self._fresh()
        return self._bar

    @property
    def known(self) -> bool:
        """A print has been learned."""
        self._fresh()
        return self._clips_kept is not None and len(self._clips_kept) > 0

    def _model(self):
        with self._lock:
            if self._broken:
                return None
            if self._extractor is None:
                try:
                    import sherpa_onnx as sx
                    t0 = time.monotonic()
                    self._extractor = sx.SpeakerEmbeddingExtractor(sx.SpeakerEmbeddingExtractorConfig(
                        model=str(MODEL), num_threads=THREADS, provider="cpu"))
                    log.info("telling voices apart (CAM++) ready in %.1fs", time.monotonic() - t0)
                except Exception as e:  # noqa: BLE001 -- no file, no library: no opinion, ever
                    self._broken = True
                    log.warning("telling voices apart is off: %s: %s", type(e).__name__, str(e)[:200])
                    return None
            return self._extractor

    def _embed(self, audio: np.ndarray, rate: int = RATE) -> np.ndarray | None:
        model = self._model()
        if model is None or audio.size == 0:
            return None
        from .whisper import no_voice_in_it   # (it brings the speech detector along, which nothing else here needs)
        if no_voice_in_it(audio, rate):
            return None   # (a whisper, or so far off that none is left: nothing to know them by, nor to learn from)
        try:
            if audio.dtype != np.float32:
                audio = audio.astype(np.float32)
                if np.max(np.abs(audio)) > 1.5:      # 16-bit samples
                    audio = audio / 32768.0
            stream = model.create_stream()
            stream.accept_waveform(sample_rate=rate, waveform=audio)
            stream.input_finished()
            if not model.is_ready(stream):
                return None
            v = np.array(model.compute(stream), np.float32)
            size = float(np.linalg.norm(v))
            return v / size if size else None
        except Exception:  # noqa: BLE001
            log.exception("couldn't take in a voice")
            return None

    # ---- learning it ------------------------------------------------------------------------

    def learn(self, folder: Path | None = None) -> tuple[int, str]:
        """Build the print from the recordings Puck has kept. (how many clips, what to say)."""
        if not self.available():
            return 0, "I can't tell voices apart: that part isn't installed."
        root = folder or self.folder
        clips = [c for c in self._clips_worth_learning_from(root)]
        if len(clips) < LEAST_CLIPS:
            return 0, (f"I've only got {len(clips)} clear recordings of you, and I need "
                       f"{LEAST_CLIPS}. Talk to me at the bench for a day and ask me again.")
        vectors = [v for c in clips if (v := self._embed(*_read(c))) is not None]
        if len(vectors) < LEAST_CLIPS:
            return 0, "I couldn't read enough of my recordings to learn your voice."
        average, kept_rows = _build(vectors)
        if average is None:
            return 0, "I couldn't learn your voice from those recordings."
        with self._lock:
            self._print = average
            self._clips_kept = kept_rows
            self._clips = len(vectors)
            self._learned_at = time.time()
            self._from = {_key(c) for c in clips}
            self._tested = set()
            self._improved = 0
            self._bar = KNOWN        # learned from scratch: nothing measured about anyone else yet
        self._save()
        log.info("learned the user's voice from %d recordings", len(vectors))
        return len(vectors), (f"I've learned your voice from {len(vectors)} recordings. "
                              "It only works on longer sentences, so I'll keep answering short ones "
                              "whoever says them.")

    def _clips_worth_learning_from(self, root: Path) -> list[Path]:
        """Long, clear recordings, newest first. Read from the index, so nothing is decoded twice."""
        return [c.path for c in self._pool(root, MOST_CLIPS)]

    def _pool(self, root: Path, most: int) -> list[Clip]:
        """The recordings of them worth learning from, newest first: long, clear, a few words at least,
        not the test puck's synthesised voice, and not one known to have someone else in it."""
        import csv
        from .audio_archive import row_device
        out: list[Clip] = []
        not_them = _not_them()
        try:
            days = sorted((p for p in root.glob("*/index.tsv")), reverse=True)
        except OSError:
            return []
        for index in days:
            try:
                with open(index, newline="") as f:
                    for row in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                        try:
                            seconds = float(row.get("seconds") or 0)
                            level = float(row.get("level_dbfs") or -99)
                        except (TypeError, ValueError):
                            continue
                        device = row_device(row)
                        # Louder than about -30 dBFS was the synthesised voice devsim records here, as
                        # far as anyone could tell. Since 2026-12-19 the index says which body heard it,
                        # and on the watch the user is often louder than that, close to the wrist.
                        loudest = LEARN_BELOW_DBFS if device in REAL_BODIES else -30
                        if device == "sim" or seconds < LEARN_AT_LEAST_S or not (loudest >= level >= LEARN_ABOVE_DBFS):
                            continue
                        if len((row.get("heard") or "").split()) < 4:
                            continue
                        name = str(row.get("file") or "").strip()
                        if not name or "/" in name:   # (an empty name is the day's folder itself)
                            continue
                        clip = index.parent / name
                        key = f"{index.parent.name}/{clip.name}"
                        if key in not_them:
                            continue
                        if clip.is_file():
                            out.append(Clip(key, clip, seconds, level, device))
            except (OSError, csv.Error):
                continue
            if len(out) >= most:
                break
        return sorted(out, key=lambda c: c.key, reverse=True)[:most]

    # ---- using it ---------------------------------------------------------------------------

    def judge(self, audio: np.ndarray, rate: int = RATE) -> Verdict:
        """Is this them? Mostly "no opinion": only long, clear speech is judged at all."""
        if not self.known:
            return NO_OPINION
        # The gates first, which hold whether or not the model is installed: what they turn away was never going to
        # be judged, and why is worth saying.
        seconds = len(audio) / float(rate or RATE)
        if seconds < JUDGE_AT_LEAST_S:
            return Verdict(None, why="too short to tell")
        if level_dbfs(audio) < JUDGE_ABOVE_DBFS:
            return Verdict(None, why="too quiet to tell")
        if not self.available():
            return NO_OPINION
        v = self._embed(audio, rate)
        if v is None:
            return NO_OPINION
        with self._lock:
            kept = self._clips_kept
            score = float(np.max(kept @ v)) if kept is not None and len(kept) else 0.0
        return Verdict(score >= self._bar, score, "")

    def score(self, audio: np.ndarray, rate: int = RATE) -> float | None:
        """How alike this voice is to theirs, with no length or level rule: for a check, where every
        sentence is worth a number. None when nothing can be said."""
        if not self.known:
            return None
        v = self._embed(audio, rate)
        if v is None:
            return None
        with self._lock:
            kept = self._clips_kept
            return float(np.max(kept @ v)) if kept is not None and len(kept) else None

    def own_scores(self, folder: Path | None = None, most: int = OWN_AT_MOST) -> list[float]:
        """The user's own recordings that the print was not built from, scored the way judge() scores:
        what a stranger's numbers are held against. Ones it was built from would score near 1 and say
        nothing."""
        if not self.known:
            return []
        out: list[float] = []
        for clip in self._pool(folder or self.folder, IMPROVE_FROM_AT_MOST):
            if not clip.judged or not self._unseen(clip):
                continue
            if (sc := self.score(*_read(clip.path))) is not None:
                out.append(sc)
            if len(out) >= most:
                break
        return out

    def _unseen(self, clip: Clip) -> bool:
        """Not one the print was built from. A print from before that was written down: newer than it."""
        if self._from:
            return clip.key not in self._from
        try:
            return clip.path.stat().st_mtime > self._learned_at
        except OSError:
            return False

    def _is_new(self, clip: Clip) -> bool:
        """Something the nightly improvement has not had yet: neither built from nor held back to test on."""
        return self._unseen(clip) and clip.key not in self._tested

    # ---- getting better with use: every night (python -m puck_server.voiceprint) -----------

    def improve(self, guests: Path | None = None, keep: bool = True) -> dict:
        """Build the print again from their newest recordings, and keep it only if it does at least as
        well as the one it would replace. What happened, for the log and the history file."""
        self._fresh()
        began = self._mtime   # the file as this found it: if anything else writes it meanwhile, that wins
        if not self.available():
            return {"kept": "old", "why": "telling voices apart isn't installed"}
        if not self.known:
            return {"kept": "old", "why": "no print yet: say learn my voice first"}
        pool = self._pool(self.folder, IMPROVE_FROM_AT_MOST + HELD_OUT)
        new = [c for c in pool if self._is_new(c)]
        if len(new) < LEAST_NEW:
            return {"kept": "old", "why": f"only {len(new)} new recordings of them"}
        held = [c for c in new if c.judged][:HELD_OUT]
        if not held:
            return {"kept": "old", "why": "none of the new recordings is long enough to test a print on"}
        vectors = {c.key: v for c in pool if (v := self._embed(*_read(c.path))) is not None}
        theirs = _other_voices(self, guests)
        with self._lock:
            old_kept, line = self._clips_kept, self._bar
        # A recording more like a voice a check recorded than like them is that person, not them
        # (someone else talking over them, on 2026-12-19). Counted as theirs, it would reward a print for
        # taking someone else in, and pull its line down towards them. Left out of the test, and
        # never learned from (below).
        others = np.stack(theirs) if theirs else None

        def someone_else(v: np.ndarray) -> bool:
            return others is not None and float(np.max(others @ v)) >= float(np.max(old_kept @ v))
        own = [vectors[c.key] for c in held if c.key in vectors and not someone_else(vectors[c.key])]
        if not own:
            self._tested_on(held, keep, began)
            return {"kept": "old", "why": "none of the new recordings sounds enough like them to test a print on"}
        # The print in use, at the line in use: what a new one has to do at least as well as. (Measured at a
        # line worked out afresh instead, a second voice close to theirs made that line 0.30, and a print
        # that let in every sentence of both checked voices passed for one that let in a quarter of them.)
        before = _measure(old_kept, own, theirs, line)
        # Only what the print it has is already sure of: the far side of the room, not someone else.
        sure = max(SURE_AT_LEAST, (before["others_max"] or 0.0) + SURE_ABOVE_OTHERS)
        held_keys = {c.key for c in held}
        chosen = [c for c in pool if c.key not in held_keys and c.key in vectors
                  and float(np.max(old_kept @ vectors[c.key])) >= sure
                  and not someone_else(vectors[c.key])][:IMPROVE_FROM_AT_MOST]
        row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "new": len(new), "held_out": len(own),
               "other_voices": len(theirs), "sure_at": round(sure, 3), "built_from": len(chosen),
               "before": before}
        if len(chosen) < LEAST_CLIPS:
            row.update(kept="old", why=f"only {len(chosen)} recordings it is sure are them")
            return self._keep_old(row, old_kept, own, theirs, held, keep, began)
        average, kept_rows = _build([vectors[c.key] for c in chosen])
        after = _measure(kept_rows, own, theirs)
        row["after"] = after
        if not _no_worse(after, before):
            row.update(kept="old", why="the new print did worse on their newest recordings or on other voices")
            return self._keep_old(row, old_kept, own, theirs, held, keep, began)
        better = _better(after, before)
        row.update(kept="new", better=better)
        if keep:
            with self._lock:
                try:   # switched on or off since this began: that stays as they left it
                    self.only_them = bool(json.loads(self.path.read_text()).get("only_them"))
                except (OSError, ValueError, AttributeError):
                    pass
                self._print, self._clips_kept = average, kept_rows
                self._clips, self._learned_at = len(chosen), time.time()
                self._from = {c.key for c in chosen}
                self._tested |= held_keys
                self._improved += int(better)
                self._bar = after["bar"]
            if not self._save(expect=began):
                self._load()   # what is on disk is theirs (learned again, say): ours goes
                row.update(kept="old", why="the voiceprint was changed while this ran: left as it is")
                return self._history(row, keep)
            log.info("voiceprint %s: built from %d recordings; their newest now score at least %.2f (was %.2f)",
                     "improved" if better else "rebuilt, no better and no worse", len(chosen),
                     after["own_min"], before["own_min"])
        return self._history(row, keep)

    def _keep_old(self, row: dict, kept: np.ndarray, own: list[np.ndarray], theirs: list[np.ndarray],
                  held: list[Clip], keep: bool, began: int | None) -> dict:
        """The print stays. Its line may move to where what has now been measured puts it -- a check recorded
        since may show another voice coming closer than the line it was given -- but never so that more of
        the voices a check recorded get in than at the line it has: when they can't be told apart, the line
        stays where it is (it went to 0.30, the least there is, and let both checked voices in)."""
        if keep:
            best = row["before"]["best"]
            at_best = _measure(kept, own, theirs, best)
            with self._lock:
                was = self._bar
                if abs(best - was) >= 0.005 and at_best["let_in"] <= row["before"]["let_in"]:
                    self._bar = best
                    row["line"] = best
                try:   # (switched on or off meanwhile: that stays as they left it)
                    self.only_them = bool(json.loads(self.path.read_text()).get("only_them"))
                except (OSError, ValueError, AttributeError):
                    pass
                self._tested |= {c.key for c in held}
            if self._save(expect=began):
                if self._bar != was:
                    log.info("voiceprint kept, its line moved from %.2f to %.2f", was, self._bar)
            else:
                self._load()
        return self._history(row, keep)

    def _tested_on(self, held: list[Clip], keep: bool, began: int | None) -> None:
        """These were looked at, and are not new tomorrow."""
        if keep and held:
            with self._lock:
                self._tested |= {c.key for c in held}
            if not self._save(expect=began):
                self._load()

    def _history(self, row: dict, keep: bool) -> dict:
        if row.get("kept") == "old":
            log.info("voiceprint kept as it was: %s", row.get("why"))
        if keep:
            try:
                with open(self.path.with_name(HISTORY_NAME), "a", encoding="utf-8",
                          opener=lambda p, f: os.open(p, f, 0o600)) as f:
                    f.write(json.dumps(row) + "\n")
            except OSError as e:
                log.warning("couldn't write the voiceprint's history: %s", e)
        return row

    def switch(self, on: bool) -> str:
        """"Only answer me" / "answer anyone"."""
        if on and not self.available():
            return "I can't tell voices apart: that part isn't installed."
        if on and not self.known:
            return "I don't know your voice yet. Say learn my voice, and I'll learn it from my recordings."
        self._fresh()   # (the nightly improvement may have written it since: that print is the one to keep)
        self.only_them = on
        self._save()
        if on:
            # Said out loud because it is the honest limit of what was measured, not a detail.
            return ("I'll only answer you now, on longer sentences. Short ones I still answer for "
                    "anyone, and stopping a timer always works. " + others_heard(bar=self.bar) +
                    " If I ever ignore you, say answer anyone.")
        return "I'll answer anyone again."

    def describe(self) -> str:
        if not self.available():
            return "I can't tell voices apart: that part isn't installed."
        if not self.known:
            return "I haven't learned your voice. Say learn my voice, and I'll learn it from my recordings."
        when = time.strftime("%A", time.localtime(self._learned_at)) if self._learned_at else "some time ago"
        rule = "I'm only answering you" if self.only_them else "I'm answering anyone"
        if self._improved:
            times = "once" if self._improved == 1 else f"{self._improved} times"
            return (f"I learned your voice from my recordings of you, and it has got better {times} since, "
                    f"the last time on {when}, from {self._clips} recordings. {rule}.")
        return f"I learned your voice from {self._clips} recordings on {when}. {rule}."


# ---- someone else's voice: "test my voiceprint with a friend" ------------------------------------

def _not_them(root: Path | None = None) -> set[str]:
    """"day/file.wav" for each recording written down as not (only) them. Written by hand, so as a person
    writes it: a comment after the name, "data/audio/" in front of it, a byte-order mark from an editor."""
    try:
        lines = ((root or GUESTS_DIR) / NOT_THEM_NAME).read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        return set()
    out = set()
    for line in lines:
        name = line.split("#", 1)[0].strip().replace("\\", "/")
        if name:
            parts = [p for p in name.split("/") if p]
            out.add("/".join(parts[-2:]))   # (the day and the file, whatever path came before them)
    return out


def keep_guest(audio: np.ndarray, heard: str, device: str, root: Path | None = None) -> Path | None:
    """One sentence of theirs, in its own folder (never data/audio). Never raises."""
    from datetime import datetime
    from . import audio_archive
    if audio is None or len(audio) == 0:
        return None
    root, when = root or GUESTS_DIR, datetime.now()
    path = None
    try:
        day = root / f"{when:%Y-%m-%d}"
        for folder in (root.parent, root, day):   # someone else's voice: nobody else's to list, either
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(folder, 0o700)
        seconds = len(audio) / RATE
        path, f = audio_archive.create_new(day, f"{when:%H%M%S}-{seconds:05.1f}s")
        try:
            with f:
                audio_archive.write_wav(f, audio)
        except OSError:
            path.unlink(missing_ok=True)   # half a file would be read every night, and stop the night's work
            raise
        index = day / "index.tsv"
        new = not index.exists()
        with open(index, "a", encoding="utf-8", opener=audio_archive.only_mine) as idx:
            idx.write(("time\tfile\tseconds\tlevel_dbfs\tdevice\theard\n" if new else "") +
                      f"{when:%H:%M:%S}\t{path.name}\t{seconds:.2f}\t{level_dbfs(audio):.1f}\t"
                      f"{audio_archive.tsv_field(device)}\t{audio_archive.tsv_field(heard)}\n")
        return path
    except OSError as e:
        log.warning("couldn't keep their recording: %s", e)
        return None


def checks_so_far(root: Path | None = None) -> list[dict]:
    out = []
    try:
        with open((root or GUESTS_DIR) / CHECKS_NAME, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("scores"), list):
                    out.append(row)
    except OSError:
        pass
    return out


def save_check(row: dict, root: Path | None = None) -> None:
    from . import audio_archive
    try:
        folder = root or GUESTS_DIR
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / CHECKS_NAME, "a", encoding="utf-8", opener=audio_archive.only_mine) as f:
            f.write(json.dumps(row) + "\n")
    except OSError as e:
        log.warning("couldn't write down the voice check: %s", e)


def _judged(row: dict) -> list[float]:
    return [float(s) for s, sec in zip(row.get("scores") or [], row.get("seconds") or [])
            if s is not None and sec >= JUDGE_AT_LEAST_S]


def others_heard(root: Path | None = None, bar: float | None = None) -> str:
    """What Puck can honestly say about other people's voices, from the checks it has done: each of their
    sentences against the line drawn now (`bar`), which is the one that decides; a check's own line, of
    the day it was done, may have moved since."""
    rows = [r for r in checks_so_far(root) if _judged(r)]
    if not rows:
        return ("I've never checked anyone else's voice against yours, so I can only turn away a voice "
                "quite unlike yours.")
    passed = sum(1 for r in rows for s in _judged(r) if s >= (_a_bar(r.get("bar")) if bar is None else bar))
    said = sum(len(_judged(r)) for r in rows)
    who = "one other voice" if len(rows) == 1 else f"{len(rows)} other voices"
    if not passed:
        return f"I've checked {who} against yours, and none of their {said} sentences passed for you."
    return (f"I've checked {who} against yours, and {passed} of their {said} sentences passed for you, "
            "so I can't promise to turn everyone away.")


def _key(path: Path) -> str:
    return f"{path.parent.name}/{path.name}"


def _build(vectors: list[np.ndarray]) -> tuple[np.ndarray | None, np.ndarray | None]:
    """(the average, the clips kept to judge against). The clips furthest from the average are kept:
    between them they cover the far side of the room and the quiet mutter, which an average of
    everything washes out."""
    if not vectors:
        return None, None
    rows = np.stack(vectors)
    middle = rows.mean(axis=0)
    size = float(np.linalg.norm(middle))
    if not size:
        return None, None
    order = np.argsort(rows @ (middle / size))
    return middle / size, (rows[order[:KEPT_CLIPS]] if len(rows) > KEPT_CLIPS else rows)


def _other_voices(print_: "VoicePrint", root: Path | None = None) -> list[np.ndarray]:
    """Every sentence a voice check recorded, long and clear enough to be judged: what a print must
    turn away. Grows with each check."""
    out = []
    try:
        clips = sorted((root or GUESTS_DIR).glob("*/*.wav"))
    except OSError:
        return []
    for clip in clips:
        audio, rate = _read(clip)
        if len(audio) / float(rate or RATE) < JUDGE_AT_LEAST_S or level_dbfs(audio) < JUDGE_ABOVE_DBFS:
            continue
        if (v := print_._embed(audio, rate)) is not None:
            out.append(v)
    return out


def _a_bar(value) -> float:
    try:
        return min(HIGHEST_BAR, max(KNOWN, float(value)))
    except (TypeError, ValueError):
        return KNOWN


def best_bar(own: list[float], other: list[float]) -> float:
    """Where a print should draw its line: halfway between the user's low scores (the tenth
    percentile, so that one odd recording doesn't decide it) and the closest any other voice came,
    when the two are apart. Never under KNOWN, which was set from the user's spread alone; and with
    no other voice measured, exactly that."""
    if not own or not other:
        return KNOWN
    low, closest = float(np.percentile(own, 10)), max(other)
    return _a_bar((low + closest) / 2) if low > closest else KNOWN


def _measure(kept: np.ndarray | None, own: list[np.ndarray], theirs: list[np.ndarray],
             line: float | None = None) -> dict:
    """How a print does at `line` (its own best line if none is given): on the user's newest recordings
    (none of which it was built from), and on other people's."""
    mine = [float(np.max(kept @ v)) for v in own] if kept is not None else []
    other = [float(np.max(kept @ v)) for v in theirs] if kept is not None else []
    best = best_bar(mine, other)
    bar = best if line is None else line
    return {"bar": round(bar, 3), "best": round(best, 3),
            "own_min": round(min(mine), 3) if mine else None,
            "own_low": round(float(np.percentile(mine, 10)), 3) if mine else None,
            "missed": sum(1 for x in mine if x < bar),
            "others_max": round(max(other), 3) if other else None,
            "let_in": sum(1 for x in other if x >= bar)}


def _no_worse(after: dict, before: dict) -> bool:
    """Never more other voices let in, whatever else it gains: that is the mistake a gate exists to
    prevent. Then never more of theirs missed. Fewer of either wins; as many, the wider gap between
    their low scores and the closest other voice (their low scores alone, while no other voice has
    been recorded)."""
    if after["let_in"] > before["let_in"] or after["missed"] > before["missed"]:
        return False
    if after["let_in"] < before["let_in"] or after["missed"] < before["missed"]:
        return True
    if after["own_low"] is None or before["own_low"] is None:
        return False

    return _gap(after) >= _gap(before)


def _gap(m: dict) -> float:
    return m["own_low"] - (m["others_max"] if m["others_max"] is not None else 0.0)


def _better(after: dict, before: dict) -> bool:
    """Strictly better, where _no_worse() already holds: what "it has got better N times" counts. The same
    print built again from the same recordings is not (it was counted, every night, until the audit)."""
    if after["let_in"] < before["let_in"] or after["missed"] < before["missed"]:
        return True
    if after["own_low"] is None or before["own_low"] is None:
        return False
    return _gap(after) > _gap(before) + 0.005


def _scale(x: float) -> int:
    return int(round(100 * x))


def check_result(scores: list[tuple[float | None, float]], own: list[float], earlier: int = 0,
                 bar: float = KNOWN) -> str:
    """What a check found, to say out loud. scores: (score or None, seconds) for each of their
    sentences; own: the user's own recent scores; earlier: checks done before this one."""
    heard = [(sc, sec) for sc, sec in scores if sc is not None]
    if not heard:
        return "I didn't get any of their sentences clearly enough to compare. Say test my voiceprint to try again."
    judged = [sc for sc, sec in heard if sec >= JUDGE_AT_LEAST_S]
    short = len(heard) - len(judged)
    out = []
    if not judged:
        out.append("All of their sentences were too short for me to judge, and I'd answer those "
                   "whoever said them. Ask them to say each one in one go.")
    else:
        closest = max(judged)
        passed = [sc for sc in judged if sc >= bar]
        if not passed:
            mine = f" yours don't go under {_scale(min(own))}," if own else ""
            out.append(f"I can tell you apart. On my scale of how alike two voices are, their closest "
                       f"sentence came to {_scale(closest)},{mine} and I draw the line at {_scale(bar)}.")
        else:
            out.append(f"{len(passed)} of their {len(judged)} sentences passed for you, the closest at "
                       f"{_scale(closest)} on my scale, where I draw the line at {_scale(bar)}. With them "
                       "around, only answer me would still answer them sometimes.")
        if own and min(own) < bar:
            out.append(f"Some of your own sentences fall under the line too, down to {_scale(min(own))}.")
        if short:
            out.append(f"{short} of theirs {'was' if short == 1 else 'were'} too short to judge, and "
                       "short ones I answer whoever says them.")
    n = earlier + 1
    out.append("That's the first voice I've checked against yours." if n == 1 else
               f"That's {n} voices I've checked against yours.")
    return " ".join(out)


# Words that say nothing about which sentence was read: "How much sodium chloride do I need..." asked of Puck
# shares "how", "do", "I" and "need" with the first sentence, and is not a reading of it.
_FILLER = frozenset("""a an the and or but of to in on at by for with from into than then as is are was were be been
    being it its this that these those there here i you he she we they me my your our their them him her us do does
    did done so if not no yes how many much what which when where why who can could would should will shall may might
    must up down out about just very really also all any some more most only own over under again too""".split())


def _words(text: str) -> set[str]:
    from .quickparse import normalize   # (number words and digits alike: "one molar", "1 molar")
    return {w for w in re.findall(r"[a-z0-9]+", normalize(text or "").lower()) if w not in _FILLER}


def reads(heard: str, line: str) -> bool:
    """Is `heard` someone reading `line` out -- a recognizer's slips and a dropped word allowed -- rather than
    something else said meanwhile?"""
    want = _words(line)
    return bool(want) and len(want & _words(heard)) >= max(3, math.ceil(0.4 * len(want)))


class GuestCheck:
    """A check under way: whose sentence comes next, and what they have said so far."""

    def __init__(self, device: str, asked: int = GUEST_ASKED) -> None:
        self.device = device
        self.asked = min(asked, len(GUEST_SENTENCES))
        self.started = time.time()
        self.clips: list[tuple[np.ndarray, str, Path | None]] = []
        self.strays = 0   # things said in a row that weren't the sentence

    @property
    def line(self) -> str:
        return GUEST_SENTENCES[min(len(self.clips), len(GUEST_SENTENCES) - 1)]

    @property
    def done(self) -> bool:
        return len(self.clips) >= self.asked

    def continues(self, heard: str) -> bool:
        """The last sentence again, carried on after a pause: the whole of it, with the first part's words
        at its start."""
        return bool(self.clips and heard and self.clips[-1][1]
                    and heard.lower().startswith(self.clips[-1][1].lower().rstrip(".?!")))

    def take(self, audio: np.ndarray, heard: str, path: Path | None) -> None:
        """One sentence. A sentence carried on after a pause replaces the part instead of counting twice."""
        if self.continues(heard):
            self.clips[-1] = (audio, heard, path)
            return
        self.clips.append((audio, heard, path))


def finish_check(check: GuestCheck, print_: "VoicePrint", root: Path | None = None) -> str:
    """Score what they said, write it down, and say what it means. Seconds of work: off the loop."""
    scores = [(print_.score(a, RATE), len(a) / RATE) for a, _, _ in check.clips]
    own = print_.own_scores()
    earlier = len([r for r in checks_so_far(root) if r.get("scores")])
    if any(sc is not None for sc, _ in scores):
        save_check({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "device": check.device,
                    "scores": [None if sc is None else round(sc, 3) for sc, _ in scores],
                    "seconds": [round(sec, 2) for _, sec in scores],
                    "files": [p.name if p else None for _, _, p in check.clips],
                    "own": [round(x, 3) for x in own], "bar": round(print_.bar, 3)}, root)
    log.info("voice check: theirs %s, the user's own lowest %s",
             [None if sc is None else round(sc, 2) for sc, _ in scores], round(min(own), 2) if own else None)
    return check_result(scores, own, earlier, print_.bar)


def _read(path: Path) -> tuple[np.ndarray, int]:
    """(samples, rate), or nothing at all for a file that isn't 16-bit audio. Never raises: an empty or
    cut-off file (a disk that filled up mid-write) raised EOFError, and stopped every night's improvement."""
    try:
        with wave.open(str(path)) as f:
            rate, frames, channels = f.getframerate(), f.getnframes(), f.getnchannels()
            if f.getsampwidth() != 2 or channels < 1 or rate <= 0:
                raise ValueError("not 16-bit audio")
            data = f.readframes(frames)
        audio = np.frombuffer(data[:len(data) - len(data) % (2 * channels)], np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            audio = audio.reshape(-1, channels).mean(axis=1)
        return audio, rate
    except (OSError, EOFError, wave.Error, ValueError, struct.error):
        return np.zeros(0, np.float32), RATE


def main(argv: list[str] | None = None) -> int:
    """The nightly improvement (systemd/puck-voice.timer). The server reads the new print by itself."""
    parser = argparse.ArgumentParser(prog="python -m puck_server.voiceprint",
                                     description="Build the user's voiceprint again from their newer recordings, "
                                                 "and keep it only if it does at least as well.")
    parser.add_argument("--try", dest="only_try", action="store_true",
                        help="measure both and say which would be kept; change nothing")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    row = VoicePrint().improve(keep=not args.only_try)
    print(json.dumps(row, indent=1))
    return 0


if __name__ == "__main__":
    # Puck's own log as well (privlog): what the night did, with the words in it, and the journal without them.
    from . import privlog
    privlog.setup(logging.Formatter("%(message)s"), stream="nightly")
    raise SystemExit(main())
