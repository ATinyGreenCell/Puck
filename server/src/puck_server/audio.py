"""Opus framing and voice-activity endpointing for the puck's audio streams.

Uplink (puck -> server): Opus, 16 kHz mono, 60 ms frames.
Downlink (server -> puck): Opus, 24 kHz mono, 60 ms frames (announced in our hello).
"""

import os
from collections import deque
from collections.abc import Iterator

import faster_whisper
import numpy as np
import onnxruntime as ort
import opuslib

IN_RATE = 16000
OUT_RATE = 24000
FRAME_MS = 60
OUT_FRAME = OUT_RATE * FRAME_MS // 1000  # 1440 samples per downlink packet


class OpusIn:
    def __init__(self) -> None:
        self._dec = opuslib.Decoder(IN_RATE, 1)

    def decode(self, packet: bytes) -> np.ndarray:
        """One Opus packet -> int16 PCM at 16 kHz (frame_size allows packets up to 120 ms)."""
        pcm = self._dec.decode(packet, IN_RATE * 120 // 1000)
        return np.frombuffer(pcm, dtype=np.int16)


class OpusOut:
    def __init__(self) -> None:
        self._enc = opuslib.Encoder(OUT_RATE, 1, opuslib.APPLICATION_VOIP)

    def encode(self, pcm: np.ndarray) -> list[bytes]:
        return list(self.packets(pcm))

    def packets(self, pcm: np.ndarray) -> Iterator[bytes]:
        """int16 mono 24 kHz PCM -> 60 ms Opus packets (the last one zero-padded), each when it is asked
        for: all of a long answer at once kept everything else waiting for up to a third of a second."""
        pad = (-len(pcm)) % OUT_FRAME
        if pad:
            pcm = np.concatenate([pcm, np.zeros(pad, np.int16)])
        for i in range(0, len(pcm), OUT_FRAME):
            yield self._enc.encode(pcm[i : i + OUT_FRAME].tobytes(), OUT_FRAME)


_vad_session: ort.InferenceSession | None = None


def _silero_session() -> ort.InferenceSession:
    """Silero VAD v6 as shipped inside faster-whisper (inputs: input[n,576], h, c)."""
    global _vad_session
    if _vad_session is None:
        path = os.path.join(os.path.dirname(faster_whisper.__file__), "assets", "silero_vad_v6.onnx")
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        _vad_session = ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])
    return _vad_session


class SileroVad:
    """Streaming wrapper: one 512-sample (32 ms) window per call, LSTM state carried over."""

    WINDOW = 512
    CONTEXT = 64

    def __init__(self) -> None:
        self._sess = _silero_session()
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), np.float32)
        self._c = np.zeros((1, 1, 128), np.float32)
        self._context = np.zeros(self.CONTEXT, np.float32)

    def prob(self, window: np.ndarray) -> float:
        x = np.concatenate([self._context, window]).astype(np.float32).reshape(1, -1)
        out, self._h, self._c = self._sess.run(None, {"input": x, "h": self._h, "c": self._c})
        self._context = window[-self.CONTEXT :]
        return float(np.asarray(out).reshape(-1)[0])


def _a_pause(windows: list[np.ndarray], quiet: list[bool], start: int) -> int:
    """Where to cut speech that goes on and on: the middle of its longest pause from `start` on (the later of
    two alike), or its softest moment if there is none. The index of the first window after the cut."""
    at, longest, run = 0, 1, 0
    for i in range(start, len(quiet)):
        run = run + 1 if quiet[i] else 0
        if run > longest or run == longest > 1:
            at, longest = i + 1 - (run + 1) // 2, run
    if at:
        return at
    rest = windows[start:]
    if not rest:   # (a piece too short to look inside: cut it where it is)
        return max(0, min(start, len(windows)))
    return start + int(np.argmin([float(np.dot(w, w)) for w in rest]))


class Endpointer:
    """Turns a continuous 16 kHz stream into finished utterances.

    Speech starts after `start_windows` consecutive windows above `start_thresh`; it ends after
    `end_silence_ms` below `end_thresh`. A short pre-roll keeps the first syllable.

    One that reaches `max_ms` ends at the longest pause in its last third, and what came after that pause is
    the beginning of the next one (`in_speech` is still true then): nothing is lost. It used to end on the spot,
    in the middle of a word: "2.5 grams per liter", in a recipe, was heard as "2.5. 5 grams" (2026-12-17).
    """

    WINDOW_MS = SileroVad.WINDOW * 1000 // IN_RATE  # 32 ms

    def __init__(
        self,
        start_thresh: float = 0.5,
        end_thresh: float = 0.35,
        start_windows: int = 3,
        end_silence_ms: int = 550,
        preroll_ms: int = 320,
        max_ms: int = 15000,  # steady noise (a flow hood) can look like endless speech: cut it
        min_speech_ms: int = 250,
    ) -> None:
        self.vad = SileroVad()
        self.start_thresh = start_thresh
        self.end_thresh = end_thresh
        self.start_windows = start_windows
        self.end_silence_windows = end_silence_ms // self.WINDOW_MS
        self.max_windows = max_ms // self.WINDOW_MS
        self.min_speech_windows = min_speech_ms // self.WINDOW_MS
        self._preroll: deque[np.ndarray] = deque(maxlen=max(1, preroll_ms // self.WINDOW_MS))
        self.ended_after_s = self.end_silence_s   # the silence the last utterance actually ended after
        self.reset()

    @property
    def end_silence_s(self) -> float:
        """Silence waited for before declaring the end of speech."""
        return self.end_silence_windows * self.WINDOW_MS / 1000

    def end_this_pause_after(self, seconds: float) -> None:
        """For the pause going on now only: end the utterance after this much silence instead of end_silence_ms
        (turnend.py: the words so far say whether they finished). Speech again, and the usual wait is back."""
        if self.in_speech and seconds == seconds and seconds > 0:   # (not NaN, not a negative: a caller's slip)
            self._end_now = max(1, round(min(seconds, 30.0) * 1000 / self.WINDOW_MS))

    @property
    def silence_s(self) -> float:
        """Trailing silence so far in the current utterance (0 when not in speech)."""
        return self._silence * self.WINDOW_MS / 1000 if self.in_speech else 0.0

    @property
    def speech_version(self) -> int:
        """Changes whenever more speech arrives; a speculative transcript of a snapshot is still
        valid at the end of the utterance if this hasn't changed since the snapshot."""
        return self._speech_windows

    def snapshot(self) -> np.ndarray:
        """The current utterance so far (float32, 16 kHz), for speculative transcription."""
        return np.concatenate(self._utt) if self._utt else np.zeros(0, np.float32)

    def reset(self) -> None:
        self.vad.reset()
        self._pending = np.zeros(0, np.float32)
        self._preroll.clear()
        self._utt: list[np.ndarray] = []
        self._quiet: list[bool] = []   # of each window in _utt: no speech in it
        self._mid_speech = False       # _utt is the rest of one that got too long
        self.in_speech = False
        self._run = 0
        self._silence = 0
        self._speech_windows = 0
        self._end_now: int | None = None   # end_this_pause_after
        self.last_speech_version = -1

    def _finish(self) -> np.ndarray | None:
        utt = np.concatenate(self._utt) if self._utt else None
        # (a short sound alone is a cough; at the end of something longer it is its last word)
        enough = self._speech_windows >= (1 if self._mid_speech else self.min_speech_windows)
        self.last_speech_version = self._speech_windows
        self.ended_after_s = self._silence * self.WINDOW_MS / 1000
        self.in_speech = self._mid_speech = False
        self._utt, self._quiet = [], []
        self._run = self._silence = self._speech_windows = 0
        self._end_now = None
        return utt if enough else None

    def _cut(self) -> np.ndarray:
        """As long as one may get, and they are still talking."""
        at = _a_pause(self._utt, self._quiet, len(self._utt) - len(self._utt) // 3)
        utt, self._utt = np.concatenate(self._utt[:at]), self._utt[at:]
        self._quiet = self._quiet[at:]
        self._mid_speech = True
        self._speech_windows = self._quiet.count(False)
        self._silence = min(self._silence, len(self._utt))
        self.ended_after_s = 0.0        # nobody waited for silence here: they are still talking
        self.last_speech_version = -1   # what was transcribed on a guess had all of it, not this much
        return utt

    def feed(self, pcm16: np.ndarray) -> np.ndarray | None:
        """Add PCM; returns a finished utterance (float32, 16 kHz) when one ends."""
        self._pending = np.concatenate([self._pending, pcm16.astype(np.float32) / 32768.0])
        done = None
        while len(self._pending) >= SileroVad.WINDOW and done is None:
            w = self._pending[: SileroVad.WINDOW]
            self._pending = self._pending[SileroVad.WINDOW :]
            p = self.vad.prob(w)
            if not self.in_speech:
                self._preroll.append(w)
                self._run = self._run + 1 if p >= self.start_thresh else 0
                if self._run >= self.start_windows:
                    self.in_speech = True
                    self._utt = list(self._preroll)
                    self._quiet = [i < len(self._utt) - self._run for i in range(len(self._utt))]
                    self._preroll.clear()
                    self._speech_windows = self._run
                    self._silence = 0
            else:
                self._utt.append(w)
                self._quiet.append(p < self.end_thresh)
                if p < self.end_thresh:
                    self._silence += 1
                else:
                    self._silence = 0
                    self._speech_windows += 1
                    self._end_now = None   # a new pause will be judged on its own words
                if self._silence >= (self._end_now or self.end_silence_windows):
                    done = self._finish()
                elif len(self._utt) >= self.max_windows:
                    done = self._cut()
        return done

    def flush(self) -> np.ndarray | None:
        """Force-end the current utterance (the puck sent listen/stop)."""
        if not self.in_speech:
            return None
        return self._finish()
