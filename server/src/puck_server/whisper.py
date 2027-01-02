"""Whispering: Puck speaks in a whisper, and understands one (asked for on 2026-12-24, for where Puck has to be quiet).

**Speaking.** Whatever voice Puck has is made into a whisper of it here (`whispered`), so there is no second voice to
load, and what is voiced ahead stays of use. A whisper is speech without the vocal cords: the mouth shapes hissing air
instead of a tone. So of every 24 ms the shape is kept (an all-pole fit of the spectrum) and filled with noise instead of
the voice; an s or a t, which has no voice in it, stays as it is. Read back by a recognizer it is as clear as the voice
it came from, also in a noisy room (0.0% and 3.4% of the words wrong, against 0.0% and 5.7%). It takes 40 ms for three
seconds of speech on the box.

How loud it is, is made here too, not with the watch's volume: the watch app evens out what it plays (its VoiceShaper),
so a whisper sent as loud as the voice comes out as loud. AT is what leaves the watch about 14 dB below the voice.

**Hearing.** The usual detector (audio.Endpointer) was made for voices: of a whisper it mostly has the loudest part. So
there is a second ear (`Ear`), for which a quiet room is made louder, by as much as it is quiet, and which begins and ends
at less. Measured with 480 whispers (34 recordings of real people, of one word up to six seconds, which are public), put
into rooms the watch has listened in, about 8 dB above the noise there, and through its codec:

                             noticed    all of it there
    the usual ear alone        51%            5%
    whisper mode off           88%           78%
    whisper mode on            91%           85%

Of the words in those noticed 4.7% were wrong, about as many as in the recordings themselves (4.4%), if the recognizer
gets the whisper alone (`closely`). With the room around it Cohere made nothing of 29 in 87, and 27% of the words were
wrong; what it still makes nothing of is Parakeet's (`_recognizer`).

With whisper mode off, on the watch, the closer ear listens beside the usual one (`Ears`): what is whispered is taken from
it, so that "whisper mode" can be whispered as well, and is answered in a whisper; everything else is the usual one's, as
ever. In whisper mode what only the closer one noticed counts as well, whispered or not. Beside others who talk it finds
no end, so there the usual one's counts, and somebody who whispers has to tap. Whispers computed from a voice, as Puck
makes them, are not the thing to test this with: they are far easier to tell and to hear than anybody's own.

**Telling a whisper**, with whisper mode off (`was_whispered`). Three things have to be so: hardly a piece of it has a tone;
its hiss, which is most of a whisper, stands out of the room; and the room is a quiet one. The tone alone won't do. Beside a
hood and from across the room a voice has little of one left, and up to 37% of what was said there was taken for a whisper.
Of 1361 sentences in a normal voice, the watch's own recordings as they were and put beside a hood, two to four metres
away and next to somebody who talks, one is now, and the others come out just as they do without the second ear. It costs
some whispers: the difference between the two last lines above. In whisper mode only the tone counts (`no_voice_in_it`).

What is kept, by device, in data/whisper.json: whether it is on, how loud, when it was last used. It stays on until it is
told to stop, also through a restart: forgotten, it would speak up at just the wrong moment. It says that it is still on
instead, after a longer while.

**The way out of it.** "Normal voice mode.", twice, got "Normal voice mode is on." from the model, whispered, and it went on
whispering for a day (2026-12-30). So there are four now, each for what the one before it misses. The words, in any order
(commands.out_loud): done at once, or asked back where they may be about something else ("Can I talk normally?"). The model,
which is told how to hand it over while Puck whispers (handback.menu): that is asked back first, since a voice in a library is
worse than a question, and done when they plainly ask for it again. What the model says of its own voice, which is never true
(`says_its_voice_is_back`): taken as what they asked for. And typed, in the dashboard's Chat or by a Shortcut, where nothing
can be misheard: that ends it on every one of their devices.
"""

import asyncio
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path

import numpy as np

from . import commands, speech
from .audio import IN_RATE, OUT_RATE, Endpointer, SileroVad
from .config import DATA_DIR

log = logging.getLogger(__name__)

PATH = DATA_DIR / "whisper.json"
AT = {"watch": -50.0}           # dBFS, what a whisper is sent at (measured through the watch app's VoiceShaper)
AT_ELSEWHERE = -36.0            # (nothing evens it out there: 14 dB below the voice, which has -22)
STEP_DB, LOUDEST, SOFTEST = 5.0, 3, -2   # "louder" and "quieter" while whispering: so much, and so many times at most
STILL_ON_AFTER_S = 4 * 3600     # not used for so long: it says that it is still whispering
ASKED_TWICE_S = 180.0           # "Did you mean: stop whispering?", and so soon after it the same again: done
STOP = "stop whispering"        # Puck's own words for it, in which the model hands it over and it is offered
FULL_VOICE = "For my full voice, say normal voice."
HINTS = 3                       # it says how to end it the first few times it is switched on
NO_VOICE = "shortcut:"          # the dashboard's Chat and the Shortcuts (ask.py), which have none to whisper in


# ---- the sound of it -------------------------------------------------------------------------

def _frames(x: np.ndarray, size: int, hop: int) -> np.ndarray:
    n = 1 + max(0, -(-(len(x) - size) // hop))
    if (short := (n - 1) * hop + size - len(x)) > 0:
        x = np.concatenate([x, np.zeros(short, x.dtype)])
    return np.lib.stride_tricks.sliding_window_view(x, size)[::hop][:n]


def voicing(x: np.ndarray, rate: int, size_s: float = 0.032, hop_s: float = 0.008) -> tuple[np.ndarray, np.ndarray]:
    """How much of a tone there is in each piece of it, 0 to 1 (how well it repeats itself, 70 to 400 times a second),
    and how loud each is."""
    size, hop = int(size_s * rate), int(hop_s * rate)
    f = _frames(np.asarray(x, np.float32), size, hop)
    f = f - f.mean(axis=1, keepdims=True)
    w = np.hanning(size).astype(np.float32)
    n = 1 << int(np.ceil(np.log2(1.5 * size)))
    ac = np.fft.irfft(np.abs(np.fft.rfft(f * w, n)) ** 2)
    aw = np.fft.irfft(np.abs(np.fft.rfft(w, n)) ** 2)
    lo, hi = int(rate / 400), int(rate / 70)
    r = ac[:, lo:hi] / np.maximum(ac[:, :1], 1e-12) / np.maximum(aw[lo:hi] / aw[0], 1e-3)
    return np.clip(r.max(axis=1), 0, 1), np.sqrt(np.mean(f ** 2, axis=1))


def _envelopes(power: np.ndarray, order: int) -> tuple[np.ndarray, np.ndarray]:
    """The shape of each spectrum, as an all-pole filter and its gain (Levinson-Durbin, all of them at once)."""
    r = np.fft.irfft(power)[:, :order + 1]
    r[:, 0] = r[:, 0] * (1 + 1e-5) + 1e-12
    a = np.zeros((len(r), order + 1))
    a[:, 0] = 1
    e = r[:, 0].copy()
    for i in range(1, order + 1):
        k = -np.einsum("ij,ij->i", a[:, :i], r[:, i:0:-1]) / e
        a[:, 1:i + 1] += k[:, None] * a[:, i - 1::-1][:, :i]
        e *= 1 - k * k
    return a, np.sqrt(np.maximum(e, 1e-14))


def whispered(x: np.ndarray, rate: int, seed: int = 7, lift_db: float = 5.0) -> np.ndarray:
    """The same speech, whispered: noise in the shape of its voice, and what had no voice as it was. As long as it was.
    lift_db: a whisper has less of the low tones, by so much an octave."""
    x = np.asarray(x, np.float32)
    hop = int(0.006 * rate)
    size = 4 * hop
    y = np.concatenate([np.zeros(size, np.float32), x, np.zeros(2 * size, np.float32)])
    w = np.sin(np.pi * (np.arange(size) + 0.5) / size).astype(np.float32)
    f = _frames(y, size, hop)
    n = 1 << int(np.ceil(np.log2(1.5 * size)))
    spec, hz = np.fft.rfft(f * w, n), np.fft.rfftfreq(n, 1 / rate)
    falls = np.abs(1 - 0.95 * np.exp(-2j * np.pi * hz / rate))   # (a voice falls off towards the high tones)
    a, gain = _envelopes((np.abs(spec) * falls) ** 2, int(rate / 1000) + 4)
    shape = gain[:, None] / np.maximum(np.abs(np.fft.rfft(a, n)), 1e-6) / falls
    noise = np.random.default_rng(seed).standard_normal(len(y), np.float32)
    lift = 10 ** (np.clip(lift_db * np.log2(np.maximum(hz, 60) / 1000) - 6, -26, 4) / 20)
    made = np.fft.rfft(_frames(noise, size, hop)[:len(f)] * w, n) * (shape * lift / np.sqrt(np.sum(w ** 2)))
    v, _ = voicing(y, rate, hop_s=hop / rate)
    v = np.convolve(np.pad(np.interp(np.arange(len(f)), np.arange(len(v)), v), 2, mode="edge"), np.ones(5) / 5, mode="valid")
    share = np.clip((v - 0.2) / 0.2, 0, 1)[:, None]
    out = np.fft.irfft(made * np.sqrt(share) + spec * (1 - share) * (hz > 80), n)[:, :size] * w
    sound = np.zeros((4, len(out) * hop + 2 * size), np.float32)
    for k in range(4):
        part = out[k::4].reshape(-1)
        sound[k, k * hop:k * hop + len(part)] = part
    return sound.sum(axis=0)[size:size + len(x)] / 2


def loudness(x: np.ndarray, rate: int, frame_s: float = 0.02) -> float:
    """dBFS, of the pieces within 20 dB of its loudest: the pauses don't count."""
    k = int(frame_s * rate)
    if len(x) < k:
        return -99.0
    r = np.mean(np.asarray(x[:len(x) // k * k], np.float64).reshape(-1, k) ** 2, axis=1)
    return float(10 * np.log10(np.mean(r[r >= r.max() * 0.01]) + 1e-12))


def spoken(pcm: np.ndarray, at_dbfs: float) -> np.ndarray:
    """What Puck is about to say (int16, 24 kHz), whispered, and as loud as a whisper."""
    if not len(pcm):
        return pcm
    soft = whispered(pcm.astype(np.float32) / 32768, OUT_RATE)
    if (now := loudness(soft, OUT_RATE)) < -80:
        return np.zeros_like(pcm)   # (a silence, which stays one)
    return (np.clip(soft * 10 ** ((at_dbfs - now) / 20), -1, 1) * 32767).astype(np.int16)


# ---- hearing one -----------------------------------------------------------------------------

LOOK_AT_S = 6.0              # (of a long one the beginning tells: this much of it)
A_TONE, MOST = 0.33, 0.10    # a piece that repeats itself this well has a voice in it; a whisper has it in fewer than so many
HISS_HZ, HISS_DB = (2000, 5000), 8.0   # where a whisper is loudest, and has to stand out of the room by so much
NOT_ON_DBFS = -100.0         # a microphone that isn't on yet, or not theirs: not a quiet room
LOUD_ROOM_DBFS = -48.0       # nobody whispers beside a flow hood, and there a voice has no tone left either
STANDS_OUT_DB, AROUND_S = 8.0, 0.35   # closely()
OVER_THE_ROOM_DB, PIECES = 6.0, 8   # of the pieces that stand out of the room by so much, and there have to be so many


def tones(x: np.ndarray, rate: int = IN_RATE) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """How well each piece of it repeats itself, 0 to 1, how loud it is, and how much of that is hiss. The mouth's own
    resonances repeat a little as well, in a whisper too: so the spectrum is flattened first, and what is left of it is the
    voice's overtones. 64 ms at a time: a low voice's are close together."""
    size, hop, n = int(0.064 * rate), int(0.016 * rate), 2 << int(np.ceil(np.log2(0.064 * rate)))
    f = _frames(np.asarray(x, np.float32), size, hop)
    f = f - f.mean(axis=1, keepdims=True)
    power, hz = np.abs(np.fft.rfft(f * np.hanning(size).astype(np.float32), n)) ** 2, np.fft.rfftfreq(n, 1 / rate)
    k = max(1, round(80 * n / rate))
    c = np.cumsum(np.pad(power, ((0, 0), (k + 1, k)), mode="edge"), axis=1)
    around = (c[:, 2 * k + 1:] - c[:, :-(2 * k + 1)]) / (2 * k + 1)
    flat = np.where((hz > 70) & (hz < 1800), power / (around + 1e-9 * power.max(axis=1, keepdims=True) + 1e-15), 0)
    r = np.fft.irfft(flat)
    tone = r[:, int(0.0028 * rate):rate // 70].max(axis=1) / np.maximum(r[:, 0], 1e-12)
    return tone, np.sqrt(np.mean(f ** 2, axis=1)), power[:, (hz >= HISS_HZ[0]) & (hz < HISS_HZ[1])].sum(axis=1)


def _looked_at(x: np.ndarray, rate: int, floor_db: float | None) -> tuple[bool, float, float]:
    """(is there no voice in what stands out of the room, by how much its hiss does, dB, how loud the room is)"""
    tone, level, hiss = tones(x[:int(LOOK_AT_S * rate)], rate)
    db = 20 * np.log10(level + 1e-9)
    on = db > NOT_ON_DBFS
    tone, hiss, db = tone[on], hiss[on], db[on]
    if len(db) < PIECES:
        return False, 0.0, NOT_ON_DBFS
    room = float(np.percentile(db, 10)) if floor_db is None else floor_db
    loud = db > max(room + OVER_THE_ROOM_DB, float(np.percentile(db, 98)) - 14)
    if int(loud.sum()) < PIECES:
        return False, 0.0, room
    out = float(hiss[loud].mean() / (hiss[db <= np.percentile(db, 20)].mean() + 1e-12))
    return float(np.mean(tone[loud] > A_TONE)) < MOST, 10 * float(np.log10(out + 1e-9)), room


def no_voice_in_it(x: np.ndarray, rate: int = IN_RATE, floor_db: float | None = None) -> bool:
    """There is something, and it has no tone. Enough to go on listening to a whisper, not to take something for one: noise
    and an echo hide a voice's tone as well."""
    return _looked_at(x, rate, floor_db)[0]


def was_whispered(x: np.ndarray, rate: int = IN_RATE, floor_db: float | None = None) -> bool:
    """floor_db: how loud the room is, if that is known better than by the quietest of this.

    If in doubt it wasn't. Beside a hood and from across the room a voice has little of a tone left, and was taken for a
    whisper: they asked aloud and were answered in one, which nobody hears beside a hood (a review, 2026-12-25). But then
    its hiss doesn't stand out of the room either, and of a whisper that is most of it."""
    toneless, hiss_db, room = _looked_at(x, rate, floor_db)
    return toneless and hiss_db > HISS_DB and room < LOUD_ROOM_DBFS


def _without_the_hum(hz: float = 1200.0, taps: int = 96, rate: int = IN_RATE) -> np.ndarray:
    """A second-order high-pass, as the short row of numbers it answers a click with."""
    w = 2 * np.pi * hz / rate
    c, al = np.cos(w), np.sin(w) / np.sqrt(2)
    b, a = np.array([(1 + c) / 2, -(1 + c), (1 + c) / 2]) / (1 + al), np.array([-2 * c, 1 - al]) / (1 + al)
    out = np.zeros(taps)
    for i in range(taps):
        out[i] = (b[i] if i < 3 else 0) - sum(a[k] * out[i - 1 - k] for k in range(2) if i > k)
    return out.astype(np.float32)


def closely(x: np.ndarray, rate: int = IN_RATE) -> np.ndarray:
    """Without the room in front of it and behind it, which the closer ear keeps a lot of: from a little before the first
    that stands out of the room to a little after the last. Cohere makes nothing of a whisper with much silence around it."""
    k, taps = SileroVad.WINDOW, len(_Closer.HIGH) - 1
    if len(x) < 4 * k:
        return x
    high = np.convolve(np.concatenate([np.zeros(taps, np.float32), x]), _Closer.HIGH, "valid")
    level = 10 * np.log10(np.mean(high[:len(high) // k * k].reshape(-1, k) ** 2, axis=1) + 1e-12)
    out = level >= np.percentile(level, 10) + STANDS_OUT_DB
    there = np.flatnonzero(out[:-1] & out[1:])   # (one alone is a click)
    if not len(there):
        return x
    around = int(AROUND_S * rate)
    return x[max(0, there[0] * k - around):(there[-1] + 2) * k + around]


class _Closer:
    """The detector, with the room's hum taken away (a whisper has nothing down there, and a room has most of its noise
    there) and what is left made louder: by as much as the room is quiet, up to MOST_DB. Only for the detector: what is
    recognized is the recording as it was."""

    TO_DBFS, MOST_DB = -40.0, 40.0
    WINDOWS = 4 * IN_RATE // SileroVad.WINDOW   # the room is what is quietest in the last 4 s
    HIGH = _without_the_hum()

    def __init__(self, vad: SileroVad) -> None:
        self.vad = vad
        self._levels: deque[tuple[float, float]] = deque(maxlen=self.WINDOWS)   # (as it is, without the hum)
        self._before = np.zeros(len(self.HIGH) - 1, np.float32)

    def reset(self) -> None:
        self.vad.reset()   # (the room is still the same one)

    @property
    def floor_db(self) -> float:
        return float(np.percentile([a for a, _ in self._levels], 10)) if self._levels else -99.0

    def prob(self, window: np.ndarray) -> float:
        high = np.convolve(np.concatenate([self._before, window]), self.HIGH, "valid").astype(np.float32)
        self._before = window[-len(self._before):]
        level, rest = (20 * float(np.log10(np.sqrt(np.mean(w ** 2)) + 1e-6)) for w in (window, high))
        if level <= NOT_ON_DBFS:
            return self.vad.prob(window)
        self._levels.append((level, rest))
        louder = min(self.MOST_DB, max(0.0, self.TO_DBFS - float(np.percentile([b for _, b in self._levels], 10))))
        return self.vad.prob(np.clip(high * 10 ** (louder / 20), -1, 1).astype(np.float32))


class Ear(Endpointer):
    """Hears a whisper, all of it. (A voice too: as well as the usual one does.)"""

    def __init__(self, end_silence_ms: int = 1000, **kw) -> None:
        # (a whisper is noticed late, one in ten only after two seconds: with 1.6 s kept, one in nine lost its first words)
        super().__init__(start_thresh=0.2, end_thresh=0.08, end_silence_ms=max(1000, end_silence_ms), preroll_ms=2500, **kw)
        self.vad = _Closer(self.vad)

    @property
    def floor_db(self) -> float:
        return self.vad.floor_db


class Ears:
    """What a conversation listens with. It is used as an Endpointer is, and is two of them: the usual one, and the closer
    one (`soft`), which hears a whisper.

    beside: both listen, and what a sentence was said with decides which of them it is taken from. One with a voice in it is
    the usual one's, just as it would be without the other.
    always: whisper mode. What only the closer one noticed counts as well, whispered or not."""

    LOOK, LOOKS = 20, 2   # windows of speech (0.64 s) after which it can be told, and again after as many; that is enough
    SHORTEST = 8          # ...or as soon as there is a pause, after this many ("stop")
    WAITS_S = 1.5         # the usual one found the end: so long the closer one may go on, and then while it hears a whisper
    BEFORE_S = 3.5        # what the closer one has from before the usual one's beginning is theirs, up to this much
    KEPT_S, WORTH_A_LOOK_S = 20.0, 0.6   # unnoticed(): at most, and at least

    def __init__(self, usual: Endpointer, always: bool = False, beside: bool = False) -> None:
        self.usual, self.always, self.beside = usual, always, beside
        self.soft = Ear(usual.end_silence_windows * usual.WINDOW_MS, max_ms=usual.max_windows * usual.WINDOW_MS)
        self.lead: Endpointer = self.soft if always else usual   # which one the conversation goes by at the moment
        self.whispered = False   # the last sentence was: known only with whisper mode off
        self._since: deque[np.ndarray] = deque()
        self._told_anew()

    def __getattr__(self, name: str):
        return getattr(self.__dict__["lead"], name)   # in_speech, silence_s, ended_after_s, snapshot(), ...

    # (what one ear counted is never taken for the other's: a transcript made of what the usual one had of a whisper is not
    # the whisper's)
    @property
    def speech_version(self) -> float:
        return self.lead.speech_version + (0.5 if self.lead is self.soft else 0)

    @property
    def last_speech_version(self) -> float:
        return self.lead.last_speech_version + (0.5 if self.lead is self.soft else 0)

    @property
    def closer(self) -> bool:
        return self.lead is self.soft

    def end_this_pause_after(self, seconds: float) -> None:
        for ear in (self.usual, self.soft):   # (or the usual one ends a pause that the words say isn't the end)
            ear.end_this_pause_after(seconds)

    def whisper_mode(self, on: bool) -> None:
        self.always, self.lead, self.whispered = on, self.soft if on else self.usual, False
        self.reset()

    def reset(self) -> None:
        self.usual.reset()
        self.soft.reset()
        self._told_anew()
        self._since.clear()

    def _told_anew(self) -> None:
        self._look_at, self._looked = self.LOOK, 0
        # samples: what the usual one had of a sentence that it found the end of and the closer one not yet, how long that
        # one has been waited for, and when to ask whether to go on
        self._had, self._waited, self._ask_at = 0, 0, self.WAITS_S * IN_RATE

    def _whisper(self, sound: np.ndarray) -> bool:
        return was_whispered(sound, floor_db=self.soft.floor_db)

    def _maybe(self, sound: np.ndarray) -> bool:
        return no_voice_in_it(sound, floor_db=self.soft.floor_db)

    def _taken(self, sound: np.ndarray, ear: Endpointer, whispered_it: bool = False) -> np.ndarray:
        """This is what they said, as that one has it. The other begins again."""
        self.lead, self.whispered = ear, whispered_it
        (self.usual if ear is self.soft else self.soft).reset()
        self._told_anew()
        self._since.clear()
        return sound

    def _theirs(self, sound: np.ndarray) -> np.ndarray:
        """What the closer one has, without what it was on before they began."""
        return sound[-(self._had + self._waited + int(self.BEFORE_S * IN_RATE)):] if self._had else sound

    def _ended_here(self, whispered_it: bool = False) -> np.ndarray:
        sound = self._theirs(self.soft.snapshot())
        self.soft.flush()
        return self._taken(sound, self.soft, whispered_it)

    def _on_something_else(self, had: np.ndarray) -> bool:
        """The usual one has so much of a sentence, with a voice in it. Had the closer one begun long before?"""
        return len(self.soft.snapshot()) > len(had) + self.BEFORE_S * IN_RATE and not self._maybe(had)

    def feed(self, pcm16: np.ndarray) -> np.ndarray | None:
        if not self.soft.in_speech:
            self.lead = self.soft if self.always else self.usual   # (every sentence is told anew)
        utt = self.usual.feed(pcm16)
        if not self.beside and not self.always:
            return utt
        soft = self.soft.feed(pcm16)
        if self._had:
            self._waited += len(pcm16)
        if soft is not None:
            whispered_it = not self.always and (self._whisper(soft) or self.lead is self.soft and self._maybe(soft))
            if self.always or whispered_it or self._had:   # (or there was more to it than a whisper)
                return self._taken(self._theirs(soft), self.soft, whispered_it)
            self._told_anew()   # somebody at the next table, or the usual one's to end
        if utt is not None:
            if soft is not None or not self.soft.in_speech:
                return self._taken(utt, self.usual)
            if not self._had and not (self._maybe(utt) if self.always else self.lead is self.soft or self._whisper(utt)):
                if not self.always or self._on_something_else(utt):
                    return self._taken(utt, self.usual)
                self._had = len(utt)
                return self._ended_here()
            # It had the loudest of a whisper. The closer one has all of it, in a moment.
            self.lead, self._had, self._waited = self.soft, max(len(utt), self._had + self._waited), 0
            self._ask_at = self.WAITS_S * IN_RATE
        if self._had and self._waited >= self._ask_at:
            self._ask_at += IN_RATE // 2
            if self._over():
                return self._ended_here(whispered_it=not self.always)
        if self.always:
            self._since.append(pcm16)
            while sum(map(len, self._since)) > self.KEPT_S * IN_RATE:
                self._since.popleft()
            return None
        said = self.soft.speech_version
        if self.soft.in_speech and self._looked < self.LOOKS and not self._had and (
                said >= self._look_at or self._looked == 0 and said >= self.SHORTEST and self.soft.silence_s > 0.1):
            self._look_at, self._looked = said + self.LOOK, self._looked + 1
            self.lead = self.soft if self._whisper(self.soft.snapshot()) else self.usual
        return None

    def carrying_on(self, pcm16: np.ndarray) -> None:
        """Puck is thinking about what they said, and they may not have finished. Who whispered it whispers the rest as
        well. Otherwise the closer ear isn't asked: it hears somebody across the room, whose sentence became the end of
        their question, and was done (a review, 2026-12-25)."""
        if self.always or self.whispered:
            self.feed(pcm16)
        else:
            self.lead = self.usual
            self.usual.feed(pcm16)

    def _over(self) -> bool:
        """The usual one found the end a while ago. Is what the closer one still hears not theirs? (The next table, a hood
        that rattles.) Its own pause it ends by itself."""
        return not self.usual.in_speech and self.soft.silence_s < 0.3 \
            and not self._maybe(self.soft.snapshot()[-int(self.WAITS_S * IN_RATE):])

    def unnoticed(self) -> np.ndarray | None:
        """Whisper mode: everything since the last sentence, for a tap that says that was all when none of it was noticed.
        The recognizer has better ears than any detector. (In an empty room it hears a word in one of twenty: good enough
        for a question, never for a lab entry.)"""
        if not self.always or sum(map(len, self._since)) < self.WORTH_A_LOOK_S * IN_RATE:
            return None
        return np.concatenate(self._since).astype(np.float32) / 32768

    def flush(self) -> np.ndarray | None:
        if self.always:
            self.lead = self.usual if self.usual.in_speech and (
                not self.soft.in_speech or self._on_something_else(self.usual.snapshot())) else self.soft
        else:
            sound = self.soft.snapshot() if self.beside and self.soft.in_speech else None
            self.whispered = sound is not None and (self._whisper(sound) or self.lead is self.soft and self._maybe(sound))
            self.lead = self.soft if self.whispered or self._had else self.usual
        utt = self.lead.flush()
        self.reset()
        return utt


# ---- what is kept ----------------------------------------------------------------------------

_unwritten: dict[str, dict] = {}   # by device, what couldn't be written down (a full disk): it holds all the same, until Puck is started again


def _not_kept() -> dict:
    """...and of that, what they asked for. (That it was used is noted behind the scenes, and "I couldn't write that down" came again for that.)"""
    return {device: {k: v for k, v in its.items() if k not in ("used", "told")} for device, its in _unwritten.items()}


def _all() -> dict:
    try:
        kept = json.loads(PATH.read_text())
    except (OSError, ValueError):
        kept = {}
    return (kept if isinstance(kept, dict) else {}) | _unwritten


def kept(device: str) -> dict:
    """{on, step, used (when, seconds since 1970), told (how often it said how to end it), back (False: not by itself)}"""
    of_it = _all().get(device)
    return of_it if isinstance(of_it, dict) else {}


_ONE_AT_A_TIME = threading.Lock()   # (one that only noted that it was used wrote "on" back, just after it was switched off)


def keep(device: str, **what) -> None:
    with _ONE_AT_A_TIME:
        everything = _all()
        everything[device] = kept(device) | what
        try:
            _write(everything)
        except OSError as e:
            # ("Normal voice." got "Sorry, I couldn't change that.", in a whisper, for as long as the disk was full: a review, 2027-01-01)
            log.warning("couldn't write down how I speak: %s", e)
            _unwritten[device] = everything[device]
        else:
            _unwritten.clear()


def _write(everything: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".whisper.", dir=PATH.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(everything, f, indent=1)
        os.replace(tmp, PATH)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def on(device: str) -> bool:
    return kept(device).get("on") is True and not device.startswith(NO_VOICE)


def where() -> list[str]:
    """The devices on which it is on. (It was noted of the Chat as well, and from then on it was always on somewhere: a review, 2027-01-01.)"""
    return [device for device, of_it in _all().items() if isinstance(of_it, dict) and of_it.get("on") is True and not device.startswith(NO_VOICE)]


# "Normal voice mode is on.", "I'll speak normally from now on.", "I've stopped whispering.": the model says so, and can't do it. (Not "Speak
# normally and slowly.", to somebody with a talk to give, or "Normal volume is 50 microliters.")
_OF_ITSELF = re.compile(
    r"^\W*(?:(?:okay|ok|sure|alright|all right|done|got it|yes|yep|right|great|good|there|of course|no problem|understood|thanks|sorry)\W+)*(?:and |so |now )?"
    r"(?:i|i'?m|i'?ll|i'?ve|my|we'?re|back|switching|switched|going|returning|returned|using|speaking|talking|this is|here'?s|voice|(?:the )?(?:normal|regular|usual|full) (?:voice|speech|mode)|"
    r"(?:the )?whisper(?:ing)?|no (?:more|longer)|not|stopp(?:ed|ing))\b", re.I)
_ITS_VOICE_IS_BACK = re.compile(
    r"\bvoice(?:'?s| is| has)? (?:now )?(?:back|on|restored|returned|normal|reset|changed|switched)\b|\b(?:back|returned|reset|switched|changed) to normal\b|"
    r"\b(?:normal|regular|usual|full|default|real|speaking|standard|own) (?:speaking |talking )?(?:voice|speech)\b|"
    r"\b(?:i'?m|i'?ll|i am|i will|my)\b[^.?!]{0,40}\b(?:normal|regular|usual|full) (?:volume|tone|mode)\b|\b(?:normal|regular) mode (?:is )?(?:now )?(?:back )?(?:on|active|activated|enabled|restored)\b|"
    r"\b(?:speak|talk|answer|respond)(?:ing)?\b[^.?!]{0,24}\b(?:normally|out loud|aloud|regularly|as usual|up)\b|"
    r"\b(?:no longer|not|stop(?:ped)?|done|quit|without) whispering\b|\bno more whisper(?:s|ing)?\b|"
    r"\bwhisper(?:ing)?(?: mode)?(?:'?s| is| has been)? (?:now )?(?:off|over|ended|disabled|deactivated|turned off|switched off)\b", re.I)
# Nor is it true that nobody can: "I can't change my voice.", "Just say change your voice and a name."
_IT_COULD_NOT = re.compile(
    r"\b(?:can'?t|cannot|can not|unable to|don'?t have a way to|no way to) (?:change|adjust|raise|control|alter|switch) (?:my|the|its) (?:voice|volume|tone)\b|\bchange (?:your|my) voice\b", re.I)
_ONLY_HOW_TO = re.compile(r"\?\W*$|\b(?:say|says|saying)\b.{0,12}\b(?:normal voice|stop whispering|whisper mode)\b|\b(?:if|when|until|unless|once|want|haven'?t)\b", re.I)
_A_QUESTION = re.compile(r"^\W*(?:(?:so|and|but|ok|okay|hey|puck|um|uh)\W+)*(?:what|which|who|whose|where|when|how|why|is|are|was|were|do|does|did|has|have)\b", re.I)


def says_its_voice_is_back(sentence: str, asked: str) -> bool:
    """Does the model say here that Puck speaks normally, or will, or never could, to somebody who wanted something? (Not to "What's your
    normal voice?", and not "say normal voice to end it".)"""
    sentence = sentence.replace("\u2019", "'")
    return bool(asked) and not _A_QUESTION.match(asked) and not _ONLY_HOW_TO.search(sentence) and (
        _IT_COULD_NOT.search(sentence) is not None or _OF_ITSELF.match(sentence) is not None and _ITS_VOICE_IS_BACK.search(sentence) is not None)


# Asked for a second time, in words that are at least about it. "Shh, I'm still in the seminar.", twice, had it speak up there.
_ABOUT_IT = re.compile(r"\b(?:voice|whisper\w*|hear|loud(?:er|ly)?|aloud|speak\w*|talk\w*|normal(?:ly)?)\b", re.I)
_OR_THE_OTHER_WAY = re.compile(r"\b(?:sh+|hush|quiet\w*|soft\w*|still|keep|stay|don'?t|do not|not|never|no|later|when|once|after|until|if|like|love|great|nice|good)\b", re.I)


def answers_back(device: str) -> bool:
    """Is a whisper answered in one, with whisper mode off?"""
    return kept(device).get("back") is not False


def step(device: str) -> int:
    n = kept(device).get("step")
    return max(SOFTEST, min(LOUDEST, n)) if isinstance(n, int) and not isinstance(n, bool) else 0


def at_dbfs(device: str, body: str) -> float:
    return AT.get(body, AT_ELSEWHERE) + STEP_DB * step(device)


def forgotten(device: str, now: float | None = None) -> bool:
    """On, and not used for a longer while: do they still know?"""
    of_it = kept(device)
    used = of_it.get("used")
    return of_it.get("on") is True and isinstance(used, (int, float)) and \
        (time.time() if now is None else now) - used > STILL_ON_AFTER_S


QUIET_MODE = re.compile(r"\bquiet mode\b", re.I)
ITS_OWN = re.compile(r"\b(?:own|default|original)\b", re.I)   # not somebody else's: about that, unless it whispers just now


class AboutWhispering:
    """The session's part of it (session.Session)."""

    _whispered_to = False        # what they said last was whispered (only the watch can tell: Ears)
    _lately = False              # Puck has whispered in this conversation: "normal voice" is about that
    _aloud_all_the_same = False  # "normal voice", in a whisper: none of this conversation's are answered in one
    _was_whispered = False       # what is being answered was
    _carry_whispered = False     # the first half of a question that went on was
    _ear_as_ever = False         # the closer ear is off: _recording()
    _still_on = False            # whisper mode is on from another time, and they haven't been told
    _asked_back: float | None = None   # when they were asked whether they mean that it is to stop
    _told_the_way_out = False    # "Speak up." got a louder whisper, and how to have its voice: once in a conversation

    def _whispers(self) -> bool:
        """Is what Puck says now to be whispered?"""
        device = getattr(self, "device_id", "")
        return on(device) or (self._whispered_to and not self._aloud_all_the_same and answers_back(device))

    async def _in_its_voice(self, pcm: np.ndarray) -> np.ndarray:
        """What it is about to say, as it says it now. Whispered here, at the last moment: what was voiced ahead, and
        while they were still talking, is of use either way."""
        if not self._whispers():
            return pcm
        at = at_dbfs(self.device_id, getattr(getattr(self, "body", None), "kind", ""))
        try:
            return await asyncio.to_thread(spoken, pcm, at)
        except Exception:  # noqa: BLE001 -- its voice then, but no louder: they are somewhere quiet
            log.exception("couldn't whisper that")
            return (np.asarray(pcm) * 10 ** ((at + 22) / 20)).astype(np.int16)

    def _ears(self, usual: Endpointer) -> Ears:
        return Ears(usual.usual if isinstance(usual, Ears) else usual, always=on(self.device_id), beside=self._on_watch())

    def _both_halves(self, second: np.ndarray | None, gap: np.ndarray) -> np.ndarray | None:
        """A question they paused in, all of it. It was whispered if its first half was."""
        first, self._carry = self._carry, None
        if first is None:
            return second
        if isinstance(self.endpointer, Ears):
            self.endpointer.whispered = self._carry_whispered
        return first if second is None else np.concatenate([first, gap, second])

    def _recognizer(self, still_talking: bool = False):
        """What makes words of what was said, or is being said. Where they whisper it gets that alone, without the room
        around it, and if Cohere makes nothing of it, what Parakeet beside it heard counts. (Elsewhere it doesn't: in a
        noise Parakeet hears words that nobody said.)"""
        ears, hear = self.endpointer, self.ctx.stt.transcribe
        if not (getattr(ears, "always", False) or getattr(ears, "closer" if still_talking else "whispered", False)):
            return hear

        def either(audio: np.ndarray) -> str:
            audio = closely(audio)
            try:
                words = hear(audio, keep_all=True)
            except TypeError:   # (a recognizer that is one only)
                return hear(audio)
            return "" if speech.dropped_as_noise(words) else words
        return either

    def _that_was_all(self) -> np.ndarray | None:
        """They tapped to say they had finished: what they said, if anything."""
        ears = self.endpointer
        unnoticed = ears.unnoticed() if isinstance(ears, Ears) and not self._capturing() else None
        return utt if (utt := ears.flush()) is not None else unnoticed

    def _recording(self) -> bool:
        """What they say is kept as they said it ("Hey Puck" for the training), or measured: that is for the usual ear. The
        closer one has too much of the room around it."""
        return any(getattr(self, name, None) is not None for name in ("_training", "_guest", "_mic_check"))

    def _listen_as_set(self) -> None:
        """Whisper mode was switched on or off meanwhile, here or in another conversation of the same watch."""
        ears, self._ear_as_ever = getattr(self, "endpointer", None), self._recording()
        if not isinstance(ears, Ears):
            return
        always, ears.beside = on(self.device_id) and not self._ear_as_ever, self._on_watch() and not self._ear_as_ever
        if ears.always != always:
            ears.whisper_mode(always)

    def _said_so(self, whispered_it: bool) -> None:
        """They have said something."""
        if whispered_it:
            log.info("that was whispered")
        self._lately = self._lately or self._whispers()   # (the answer before this one)
        self._whispered_to = whispered_it
        if on(self.device_id):
            self._still_on = self._still_on or forgotten(self.device_id)
            if not self._still_on:   # (only once they have been told: the first answer may be tapped away, and the news with it)
                self._spawn(self._used())

    async def _used(self) -> None:
        try:
            await asyncio.to_thread(keep, self.device_id, used=time.time())
        except OSError as e:
            log.warning("couldn't note that whisper mode was used: %s", e)

    def _about_whispering(self, text: str) -> commands.Command | None:
        """What is about whispering only here and now. "Normal voice", while it whispers: otherwise it is about which voice
        Puck has, or how fast it speaks. "Quiet mode", on the watch: that has no quieter screen, as the puck does."""
        typed = self._typed() and bool(where())   # (on a device of theirs it does)
        lately, quiet = self._lately or self._whispers() or typed, self._on_watch() and QUIET_MODE.search(text) is not None
        if not lately and not quiet or commands.to_others(text):
            return None

        def means(said: str, alone: bool = False) -> commands.Command | None:
            if quiet and QUIET_MODE.search(said) and (cmd := commands.parse_one(said)) is not None and cmd.kind == "screen_style":
                return commands.Command("whisper_on")
            if (self._whispers() or typed) and commands.how_to_end_it(said):
                return commands.Command("whisper_ask", label="how")
            if alone and (self._whispers() or typed) and commands.out_loud_later(said):
                return commands.Command("whisper_ask", label="later")
            if not lately or not commands.out_loud(said, alone) or not (self._whispers() or typed) and ITS_OWN.search(said):
                return None
            cmd = commands.parse_one(said)   # ("Back to normal.": the colours of its screen as well)
            if cmd is not None and cmd.kind == "screen_style" and not self._on_watch() and not typed:
                return None   # (the puck on the bench has a quiet screen)
            return commands.Command("whisper_off", then=cmd if cmd is not None and cmd.kind == "screen_mode" else None)
        cmd = means(text, alone=True) or commands.in_one_breath(text, means=means)
        if cmd is None or not any(c.kind.startswith("whisper_") for c in commands.parts(cmd)):
            if not lately or (rest := commands.beside_its_voice(text)) is None or means(rest) is not None:
                # ("Can I talk normally?", "That's my normal voice.": meant so, maybe. Then it is asked, and nothing is done yet)
                return commands.Command("whisper_ask", label="stop", text=text) if cmd is None and (self._whispers() or typed) and \
                    commands.out_loud(text, sure=False) and commands.parse(text) is None else None
            cmd = commands.and_then(commands.Command("whisper_off"), also) if (also := commands.parse(rest)) is not None else \
                commands.Command("whisper_off", then=None if commands.remarks(rest) else commands.Command("not_done", text=commands.LEFT_OUT))
        # ("Read back my last note, and do it in your normal voice.": in that, then)
        its_voice = [c for c in commands.parts(cmd) if c.kind == "whisper_off"]
        # ("I can't hear you when you whisper. Normal voice.": why it is to end, and no louder whisper, which had it whispering again at once)
        return commands.all_of([*its_voice, *(c for c in commands.parts(cmd) if c.kind not in ("whisper_off", "whisper_louder"))]) if its_voice else cmd

    def _typed(self) -> bool:
        return getattr(getattr(self, "body", None), "kind", "") == "phone"

    def _asked_back_lately(self) -> bool:
        return self._asked_back is not None and time.monotonic() - self._asked_back < ASKED_TWICE_S

    def _once_more(self, asked: str) -> bool:
        """They are about to be asked whether Puck is to stop whispering. Were they a moment ago, and want the same again? Then it is
        done: nobody has to find the right words."""
        again, self._asked_back = self._asked_back_lately(), time.monotonic()
        return again and _ABOUT_IT.search(asked) is not None and _OR_THE_OTHER_WAY.search(asked) is None

    def _still_whispering(self) -> str:
        """For the news after the first answer, or "" when it isn't any."""
        news, self._still_on = self._still_on and on(self.device_id), False
        if news:
            self._spawn(self._used())
        return "I'm still whispering. Say normal voice when I can talk again." if news else ""

    async def _whisper(self, cmd: commands.Command) -> AsyncIterator[str]:
        before = _not_kept()
        try:
            async for line in getattr(self, f"_{cmd.kind}")(cmd):
                yield line
            if (now := _not_kept()) and now != before:
                yield "But I couldn't write that down, so it's only until I'm restarted."
        except OSError:
            log.exception("couldn't write down how I speak")
            yield "Sorry, I couldn't change that."

    async def _whisper_on(self, cmd: commands.Command) -> AsyncIterator[str]:
        self._aloud_all_the_same = self._still_on = False
        if on(self.device_id):
            yield "I'm whispering already. For my full voice, say normal voice."
            return
        told = kept(self.device_id).get("told")
        told = told if isinstance(told, int) else 0
        await asyncio.to_thread(keep, self.device_id, on=True, used=time.time(), told=told + 1)
        self._listen_as_set()
        self._tell_brain_the_body()   # (now: the next answer is prepared while they pause, before their turn begins, and the model didn't know)
        yield "Okay, I'm whispering."
        if told < HINTS:
            yield "You can whisper too. Say normal voice when I can talk again."
        elif cmd.label:   # ("...until I leave the library": it can't tell)
            yield "Say normal voice when I can talk again."

    async def _whisper_off(self, cmd: commands.Command) -> AsyncIterator[str]:
        self._asked_back = None
        if self._typed():   # (the Chat page has no voice, and what they want is that of their watch)
            devices = where()
            for device in devices:
                await asyncio.to_thread(keep, device, on=False)
            self._tell_brain_the_body()
            # (no whisper mode, and they whisper to their watch: "I'm not whispering anywhere.", and it whispered on. A review, 2027-01-01)
            back = [s for s in (getattr(self.ctx, "live_sessions", None) or {}).values() if isinstance(s, AboutWhispering) and s._whispers()]
            for s in back:
                s._aloud_all_the_same = True
            yield "Okay, I'll speak in my normal voice again, on your watch too." if devices or back else "I'm not whispering anywhere."
            if back:
                yield "When you whisper to your watch, I whisper back. Tell it don't whisper back, and I won't."
            return
        if not self._whispers() and (not self._lately or self._aloud_all_the_same):
            yield "I'm not whispering. This is my normal voice."
            return
        if on(self.device_id):
            await asyncio.to_thread(keep, self.device_id, on=False)
            self._listen_as_set()
            self._tell_brain_the_body()
        self._aloud_all_the_same = True   # (also if they whispered this: they said so)
        yield "Okay, this is my normal voice again."

    async def _whisper_back(self, cmd: commands.Command) -> AsyncIterator[str]:
        back = cmd.label.lower() != "off"
        await asyncio.to_thread(keep, self.device_id, back=back)
        self._aloud_all_the_same = False
        if not back:
            yield "Okay, I won't whisper back. For a whisper, say whisper mode."
        elif self._on_watch():
            yield "Okay. When you whisper, I whisper back."
        else:
            yield "Okay. On your watch I can tell when you whisper, and whisper back there."

    async def _whisper_ask(self, cmd: commands.Command) -> AsyncIterator[str]:
        about = cmd.label.lower()
        if about == "stop" and (self._whispers() or self._typed() and where()):
            if self._once_more(cmd.text):
                async for line in self._whisper_off(cmd):
                    yield line
                return
            self._offer(commands.Command("whisper_off"), STOP)
            yield f"Did you mean: {STOP}? Say yes, and I will."
        elif about == "how" and (self._whispers() or self._typed() and where()):
            yield "Say normal voice, and I stop whispering."
        elif about == "later" and (self._whispers() or self._typed() and where()):
            yield "Tell me then: say normal voice, and I stop whispering."
        elif about in ("what", "how"):
            yield "Say whisper mode, and I whisper until you say normal voice."
            yield ("I also listen closer, so you can whisper to me. If I don't notice that you've finished, tap."
                   if self._on_watch() else "I also listen closer, so you can whisper to me.")
        elif on(self.device_id) or self._typed() and where():
            yield "Because whisper mode is on. Say normal voice to end it." if about == "why" else \
                "Yes, whisper mode is on. Say normal voice to end it."
        elif self._whispers():
            yield "Because you did. To have me whisper all the time, say whisper mode."
        else:
            yield "I'm not whispering. Say whisper mode, and I will."

    async def _whisper_louder(self, cmd: commands.Command) -> AsyncIterator[str]:
        """"Louder", "quieter" while it whispers: a louder whisper, never the voice. ("Whisper louder", when it doesn't.) Typed, which only
        the model hands back: that of the devices they hear. (The Chat was noted as whispering itself: a review, 2027-01-01.)"""
        typed = self._typed()
        devices = where() if typed else [self.device_id]
        if not devices:
            yield "I'm not whispering anywhere."
            return
        if not typed and not self._whispers():
            await asyncio.to_thread(keep, self.device_id, step=1 if cmd.level > 0 else 0)
            async for line in self._whisper_on(cmd):
                yield line
            return
        by = (2 if abs(cmd.level) >= 30 else 1) * (1 if cmd.level > 0 else -1)
        new = {device: max(SOFTEST, min(LOUDEST, step(device) + by)) for device in devices}
        if all(new[device] == step(device) for device in devices):
            yield f"I can't whisper any louder. {FULL_VOICE}" if by > 0 else \
                "I can't whisper any softer."
            return
        for device in devices:
            await asyncio.to_thread(keep, device, step=new[device])
        told, self._told_the_way_out = self._told_the_way_out, self._told_the_way_out or by > 0
        yield "A bit softer." if by < 0 else "A bit louder." if told else f"A bit louder. {FULL_VOICE}"
