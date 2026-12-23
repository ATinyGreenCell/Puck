"""Local speech recognition (faster-whisper) and speech synthesis (Kokoro) for the puck."""

import logging
import os
import sys
import re
import time

from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel
from kokoro_onnx import Kokoro

from . import labwords, pitchgraph
from .config import DATA_DIR, MODELS_DIR

log = logging.getLogger(__name__)

# Nudges recognition toward bench vocabulary without forcing it.
BENCH_HINT = (
    "Lab bench notes. PCR, primers, Tm, annealing, ligation, agarose gel, miniprep, plasmid, "
    "colony, kanamycin, ampicillin, LB, microliters, nanomolar, micromolar, centrifuge, "
    "Agrobacterium, lettuce leaf disks, cscA."
)

# What Whisper tends to "hear" in noise or silence.
_HALLUCINATIONS = {
    "", "you", "thank you", "thanks", "thank you for watching", "thanks for watching",
    "bye", "okay", "so", "um", "uh",
}


# Lab words the recognizers get wrong (seen in tests/bench_asr.py and real use), fixed after the fact.
_LAB_FIXES = [(re.compile(p, re.I), r) for p, r in [
    # Not a bare "ipt": that's the ipt gene (isopentenyl transferase, Agrobacterium).
    (r"\bipt(?:i|y|ee|g)\b|\bipt g\b|\bi p t g\b", "IPTG"),
    (r"\bcanamycin\b", "kanamycin"),
    (r"\bspect[ae]n?omycin\b|\bspectromycin\b", "spectinomycin"),
    (r"\bcarbon[ie]cillin\b|\bcarbin[ie]cillin\b", "carbenicillin"),
    (r"\bnurs[ei]?[ao]?thr[ao]?[cs]in\b|\bnourseo?thr[ao]?[cs]in\b", "nourseothricin"),
    (r"\bamplican\b", "amplicon"),
    (r"\bmeno ?prep\b|\bmini prep\b", "miniprep"),
    (r"\bagro bacterium\b", "Agrobacterium"),
    (r"\bx[- ]?gal\b|\bexgal\b", "X-gal"),
    (r"\bmicro ?leaders?\b", "microliters"),
    # "And for a liter?" is written "And for a leader", whoever says it (Parakeet, in four voices of four: 2026-12-22).
    # Only where an amount belongs, so "the leader of the group" stays one.
    (r"\bmilli ?leaders?\b", "milliliters"),
    (r"\b(half a|per|(?<!the )(?<!our )(?:\d+(?:\.\d+)?|two|three|four|five|ten|twenty)) leader(s?)\b", r"\1 liter\2"),
    (r"\b((?:for|in|into|to|make|makes|need|prepare|pour|add|of|with|use|and|autoclave)(?: me| up)? (?:a|one)) leader\b"
     r"(?= of (?!(?:the|our|a|an|my|your|his|her|their|this|that|men|people)\b)|\W*$)", r"\1 liter"),
    (r"\bnano molar\b", "nanomolar"),
    (r"\bmicro molar\b", "micromolar"),
    (r"\bmilli molar\b", "millimolar"),
    (r"\blegation\b", "ligation"),
    (r"\bed ?2\b", "EDTA"),   # its letters, said one by one
    # Gelrite, a gellan gum that sets plant media: written "gel right" in a dictated entry
    # (2026-12-17). Only where a strength follows, so "run the gel right now" is left alone.
    (r"\bgelright\b", "gelrite"),
    (r"\bgel right\b(?=\s*(?:at\b|\d))", "gelrite"),
    (r"\bx ?tae\b", "X TAE"),
    # Puck's own brain, as Cohere writes it: Quen, QN4, QM 3.6, QWEM4 (2026-12-15)
    (r"\bquen\b", "Qwen"),
    (r"\bq(?:w?e?[mn]) ?(?=\d)", "Qwen "),
]]


def fix_lab_terms(text: str) -> str:
    for pattern, repl in _LAB_FIXES:
        text = pattern.sub(repl, text)
    return text


def _filtered(text: str, keep_all: bool = False) -> str:
    """'' for what recognizers "hear" in noise or silence, unless keep_all."""
    return text if keep_all or text.lower().strip(" .!?,") not in _HALLUCINATIONS else ""


def dropped_as_noise(text: str) -> bool:
    """Whether these are words _filtered drops: heard, but as likely in noise as said."""
    return bool(text) and not _filtered(text)


PARAKEET_DIR = MODELS_DIR / "asr" / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
# Rare lab words (drug, enzyme, species names) the recognizer is told to listen for: it boosts them
# while decoding. Measured on synthetic speech: hard lab terms right 39/120 -> 106/120, ordinary
# speech no worse (WER 2.4% -> 1.5%), ~75 ms more per sentence. Not so for the shortest things people say, which
# weren't measured then: "Sure.", "Start.", "Skip." and "Sunday." came out as "Salmonella." (2026-12-22), so what
# it hears that way is checked (ParakeetSTT.checked).
LAB_WORDS_FILE = Path(__file__).with_name("lab_words.txt")
HOTWORDS_SCORE = 3.0


def lab_words(path: Path = LAB_WORDS_FILE) -> list[str]:
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    return [w for w in (line.split("#", 1)[0].strip() for line in lines) if w]


def write_hotwords(words: list[str], tokens: Path, out_dir: Path) -> tuple[str, Path] | None:
    """What to listen for, as sherpa-onnx takes it with each recording (every word as said mid-sentence and
    capitalized, with a slash between), and a BPE vocab for it to split them into the model's word pieces
    (BPE piece score = -merge rank = -id)."""
    if not words:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    vocab = out_dir / "bpe.vocab"
    pieces = [line.rsplit(" ", 1) for line in tokens.read_text().splitlines() if " " in line]
    vocab.write_text("".join(f"{p}\t{0 if i == '0' else -int(i)}\n" for p, i in pieces))
    return "/".join(dict.fromkeys(v for w in words for v in (w, w[0].upper() + w[1:]))), vocab


# This laptop's CPU mixes 4.7 GHz performance cores with 3.4 GHz efficiency cores; ONNX models run
# fastest on 4 threads (measured: Parakeet 155 ms per short command at 4 threads, 344 ms at 8).
PARAKEET_THREADS = 4


class ParakeetSTT:
    """NVIDIA Parakeet TDT 0.6B v2 (int8) via sherpa-onnx: ~5-10x faster than Whisper small.en here,
    with the same word error rate on bench questions (tests/bench_asr.py), and no 30 s padding,
    so short commands take ~0.15 s."""

    def __init__(self) -> None:
        import sherpa_onnx

        t = time.monotonic()
        d = PARAKEET_DIR
        common = dict(encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
                      joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"),
                      num_threads=PARAKEET_THREADS, model_type="nemo_transducer")
        self.recognizer, self.listen_for, self.lab = None, "", set()
        words = lab_words()
        try:
            if made := write_hotwords(words, d / "tokens.txt", DATA_DIR / "asr"):
                self.recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                    **common, decoding_method="modified_beam_search", hotwords_score=HOTWORDS_SCORE,
                    modeling_unit="bpe", bpe_vocab=str(made[1]))
                self.listen_for, self.lab = made[0], {labwords.flat(w) for w in words} - {"puck"}
        except Exception as e:  # never lose speech recognition over the word list
            log.warning("lab word list not used (%s); plain decoding", e)
            self.recognizer, self.listen_for, self.lab = None, "", set()
        if self.recognizer is None:
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                **common, decoding_method="greedy_search")
        self.transcribe(np.zeros(16000, np.float32))  # warm-up
        log.info("speech recognition (Parakeet TDT 0.6B, %d lab words) ready in %.1fs",
                 len(words) if self.listen_for else 0, time.monotonic() - t)

    def _hear(self, audio: np.ndarray, listen_for: str = "") -> str:
        stream = self.recognizer.create_stream(listen_for) if listen_for else self.recognizer.create_stream()
        stream.accept_waveform(16000, audio)
        self.recognizer.decode_stream(stream)
        return fix_lab_terms(stream.result.text.strip())

    def listening(self, audio: np.ndarray) -> str:
        """What it hears while it listens for the lab words. Now and then that is one nobody said (checked)."""
        return self._hear(audio, self.listen_for)

    def checked(self, audio: np.ndarray, heard: str) -> str:
        """What `listening` heard, with only the lab words that were said: with one in it the recording is heard once
        more without the list, and it stays only where that hearing has something that sounds like it. That takes as
        long again, but only where there is one."""
        if not any(labwords.is_lab(w, self.lab) for w in heard.split()):
            return heard
        plain = self._hear(audio)
        text = labwords.only_those_said(heard, plain, self.lab)
        if text != heard:
            log.info("heard %r, listening for the lab words %r: %r", plain, heard, text)
        return text

    def transcribe(self, audio: np.ndarray, keep_all: bool = False) -> str:
        """float32 mono 16 kHz -> text ('' when nothing intelligible was said). keep_all: also
        what's usually dropped as noise ("okay", "thank you"), e.g. to label a training recording."""
        return _filtered(self.checked(audio, self.listening(audio)), keep_all)


def make_stt(name: str):
    """'cohere' (default: Cohere Transcribe 2 with Parakeet's help; Parakeet alone where it isn't
    installed), 'parakeet', or a faster-whisper model name such as 'small.en'."""
    if name == "cohere":
        from . import cohere   # (it imports this module)
        # Another worker speaking the same protocol: on the Tiiny box, the encoder on its NPU and the decoder on its
        # processor (server/box/cohere, installed by tools/box-install).
        if (worker := os.environ.get("PUCK_COHERE_WORKER", "").split()):
            return cohere.CohereSTT(command=worker)
        missing = [p for p in (cohere.PYTHON, cohere.MODEL_DIR / "model.safetensors") if not p.exists()]
        if not missing:
            return cohere.CohereSTT()
        log.warning("Cohere isn't installed here (no %s): hearing with Parakeet alone", missing[0])
        name = "parakeet"
    return ParakeetSTT() if name == "parakeet" else SpeechToText(name)


class SpeechToText:
    def __init__(self, model_name: str) -> None:
        t = time.monotonic()
        threads = min(8, os.cpu_count() or 4)
        self.model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=threads)
        self.transcribe(np.zeros(16000, np.float32))  # warm-up
        log.info("speech recognition (%s) ready in %.1fs", model_name, time.monotonic() - t)

    def transcribe(self, audio: np.ndarray, keep_all: bool = False) -> str:
        """float32 mono 16 kHz -> text ('' when nothing intelligible was said); keep_all as for
        ParakeetSTT."""
        segments, _ = self.model.transcribe(
            audio,
            language="en",
            beam_size=1,
            temperature=0.0,
            condition_on_previous_text=False,
            initial_prompt=BENCH_HINT,
            without_timestamps=True,
            vad_filter=False,
        )
        parts = [
            s.text.strip()
            for s in segments
            if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)
        ]
        return _filtered(fix_lab_terms(" ".join(p for p in parts if p).strip()), keep_all)


# Which Kokoro file speaks on the processor. The full one is the default; on the Tiiny box's ARM cores the int8 one
# is 3.4 times faster (0.50 s a phrase on 8 cores against 1.72 s, 2026-12-19) and is what keeps the first word
# prompt there. (Where there is a graphics card, voice_card.py speaks with the full model either way.)
VOICE_MODEL = os.environ.get("PUCK_VOICE_MODEL", "kokoro-v1.0.onnx")
PACE = (0.5, 2.0)   # what Kokoro's pace may be asked to be


class Tuned:
    """Kokoro's session once its graph has the pitch and inflection inputs (pitchgraph.py), for callers that give
    them and callers that don't: without them it speaks exactly as the model always did, to the last bit. It is
    what kokoro_onnx is built from, and what the NPU's and the graphics card's voices keep behind them."""
    knobs = True    # (what tells the voices in front of it that the two inputs can be handed on)

    def __init__(self, session, model: Path) -> None:
        self.session = session
        self._model_path = str(model)       # kokoro_onnx reads it from the session it is built from
        self.curve: np.ndarray | None = None   # the pitch curve of the last phrase, in Hz, 80 values a second
        self._one = np.array([1.0], np.float32)

    def get_inputs(self):                   # what kokoro_onnx fills in: the model's own three
        return [i for i in self.session.get_inputs() if i.name not in pitchgraph.INPUTS]

    def get_outputs(self):
        return self.session.get_outputs()

    def get_modelmeta(self):
        return self.session.get_modelmeta()

    def run(self, names, inputs):
        if not all(name in inputs for name in pitchgraph.INPUTS):
            inputs = {**{name: self._one for name in pitchgraph.INPUTS}, **inputs}
        out = self.session.run(names, inputs)
        self.curve = out[1] if len(out) > 1 else None
        return out


class _Asked:
    """A session for the length of one phrase, with that phrase's pitch and inflection added to what it is given."""

    def __init__(self, session, pitch: float, inflection: float) -> None:
        self.session = session
        self.extra = {"pitch": np.array([pitch], np.float32), "inflection": np.array([inflection], np.float32)}

    def run(self, names, inputs):
        return self.session.run(names, {**inputs, **self.extra})


def voice_session(model: Path, opts):
    """Kokoro on the processor: with the pitch and inflection inputs if its graph can be given them, and as it
    always was if not (voices then keep the pitch they have: said once, when one asks for another)."""
    import onnxruntime as ort
    providers = ["CPUExecutionProvider"]
    try:
        session = ort.InferenceSession(pitchgraph.patch(model.read_bytes()), sess_options=opts, providers=providers)
    except Exception as e:  # noqa: BLE001 -- a graph it can't change, or one that won't load changed: never no voice
        log.warning("%s can't be given a pitch of its own (%s): voices keep the pitch they have", model.name, e)
        return ort.InferenceSession(str(model), sess_options=opts, providers=providers)
    return Tuned(session, model)


class TextToSpeech:
    """Kokoro, in whichever voice is chosen (voices.py): one of its own, or a blend of them with a pace, a pitch,
    an inflection, a formant shift and a tone. Not thread-safe: the app calls it from one thread (its TTS pool)
    only."""
    RATE = 24000
    # The sentence each voice is measured on, once, to bring it to the default voice's loudness. At
    # its own pace, never the chosen one: loudness doesn't change with pace, and re-measuring for
    # every "talk slower" blocked the voice for seconds (audit).
    CALIBRATION = "The gel ran for forty minutes, and the bands look sharp."

    def __init__(self, voice: str, speed: float, *, npu: bool = True) -> None:
        t = time.monotonic()
        # Own session: the fast cores only (measured on two laptops: 4 of one's, all 8 of the other's) and
        # no spin-waiting, so it doesn't fight the speech recognizer and VAD threads in the same process.
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = fast_cores()
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        model = MODELS_DIR / VOICE_MODEL
        if not model.exists():   # a slip in PUCK_VOICE_MODEL must not leave Puck without a voice (an audit)
            log.warning("no voice model %s: speaking with the full one", model.name)
            model = MODELS_DIR / "kokoro-v1.0.onnx"
        session = voice_session(model, opts)
        self._tuned = session if getattr(session, "knobs", False) else None   # what can always speak a pitch
        self.kokoro = Kokoro.from_session(session, str(MODELS_DIR / "voices-v1.0.bin"))
        # On the Tiiny box, its NPU speaks (server/box/kokoro, put under PUCK_VOICE_NPU by tools/box-install): 0.39 s a
        # phrase against 0.83 on its processor, and nearer the full model than the int8 one by a factor of ten
        # (2026-12-19). The processor's session stays behind it: a phrase too long for its graphs, or a worker that
        # dies, is spoken by that; and if it can't start at all, the processor speaks everything, as before.
        if npu and (root := os.environ.get("PUCK_VOICE_NPU")):
            try:
                if root not in sys.path:
                    sys.path.insert(0, root)
                from kokoro_npu import NpuVoice
                self.kokoro.sess = NpuVoice(session, root=root, front=os.environ.get("PUCK_VOICE_NPU_FRONT", "fp32"))
                log.info("speech synthesis on %s", getattr(self.kokoro.sess, "name", "the NPU"))
            except Exception as e:  # noqa: BLE001 -- whatever stops it, the processor speaks
                log.warning("the NPU voice didn't start (%s): speaking with the processor", e)
        # English voices only: Puck speaks en-us (af_/am_ American, bf_/bm_ British).
        self.kokoro_ids = {v for v in self.kokoro.get_voices() if v[:2] in ("af", "am", "bf", "bm")}
        self.voice = voice
        self.speed = speed
        self._active: tuple | None = None   # (voice, style, gain): what synthesize() speaks with
        self._gains: dict[tuple, float] = {}
        self._level_target: float | None = None
        self.synthesize("Hi.")  # warm-up
        log.info("speech synthesis (Kokoro, voice %s) ready in %.1fs", voice, time.monotonic() - t)

    def use_card(self, after=None) -> None:
        """The graphics card too, where there is one (voice_card.py). after: what it lets go first."""
        from . import voice_card
        if voice_card.PYTHON.exists() and not isinstance(self.kokoro.sess, voice_card.CardVoice):
            self.kokoro.sess = voice_card.CardVoice(self.kokoro.sess, MODELS_DIR / "kokoro-v1.0.onnx", after)

    def close(self) -> None:
        if hasattr(self.kokoro.sess, "close"):
            self.kokoro.sess.close()

    def _style(self, mix: tuple[tuple[str, float], ...]):
        """A Kokoro voice id, or the weighted blend of their style vectors."""
        if len(mix) == 1:
            return mix[0][0]
        return sum(w * self.kokoro.get_voice_style(v) for v, w in mix)

    def _raw(self, text: str, style, speed: float, pitch: float = 1.0, inflection: float = 1.0) -> np.ndarray:
        """The model's own sound. pitch: a factor on the voice's own (1: as it is); inflection: how much its melody
        moves (1: as it does). Whoever speaks now is given the two if it takes them (the processor's session, the
        NPU's voice); if it doesn't (the graphics card's), the processor speaks this phrase."""
        speaker = getattr(self.kokoro, "sess", None)
        asked = None
        if (pitch != 1.0 or inflection != 1.0) and speaker is not None:
            takes = speaker if getattr(speaker, "knobs", False) else getattr(self, "_tuned", None)
            if takes is not None:
                asked = self.kokoro.sess = _Asked(takes, pitch, inflection)
            elif not getattr(self, "_said_no_pitch", False):
                self._said_no_pitch = True
                log.warning("this voice asks for a pitch or an inflection of its own and the model can't be given one: "
                            "spoken without")
        try:
            samples, rate = self.kokoro.create(text, voice=style, speed=speed, lang="en-us")
        finally:
            if asked is not None:
                self.kokoro.sess = speaker
        samples = np.asarray(samples, dtype=np.float32)
        if rate != self.RATE:
            n = int(len(samples) * self.RATE / rate)
            samples = np.interp(np.linspace(0, len(samples), n, endpoint=False), np.arange(len(samples)),
                                samples).astype(np.float32)
        return samples

    def _shaped(self, text: str, voice, style, speed: float) -> np.ndarray:
        """`voice`'s own sound at `speed`, before its loudness is matched: the pitch and the inflection are the
        model's (it renders the curve it is given), the formant shift is the whole sound played faster or slower,
        made up for in the pace and the pitch asked of the model so that neither changes, and the tone comes last."""
        ratio = 2.0 ** (getattr(voice, "formant", 0.0) / 12)
        pace = min(PACE[1], max(PACE[0], speed / ratio))
        samples = self._raw(text, style, pace, 2.0 ** (getattr(voice, "pitch", 0.0) / 12) / ratio,
                            getattr(voice, "inflection", 1.0))
        return tone(resample(samples, ratio), self.RATE, voice.highpass, voice.eq)

    def _gain(self, voice, style) -> float:
        """Linear gain bringing this voice to the default voice's loudness (measured once each)."""
        key = (voice.mix, voice.highpass, voice.eq, getattr(voice, "pitch", 0.0), getattr(voice, "formant", 0.0),
               getattr(voice, "inflection", 1.0))
        if key not in self._gains:
            level = speech_level(self._shaped(self.CALIBRATION, voice, style, 1.0))
            if self._level_target is None:  # the default voice sets the level every voice matches
                self._level_target = speech_level(self._raw(self.CALIBRATION, self.voice, 1.0))
            db = 0.0 if level is None or self._level_target is None else self._level_target - level
            self._gains[key] = 10 ** (max(-12.0, min(12.0, db)) / 20)
        return self._gains[key]

    def prepare(self, voice) -> tuple:
        """What it takes to speak as `voice` (a voices.Voice): its style and its loudness."""
        style = self._style(voice.mix)
        return voice, style, self._gain(voice, style)

    def use(self, voice) -> None:
        """Speak as this voice from now on."""
        self._active = self.prepare(voice)

    def render(self, text: str, prepared: tuple | None = None) -> np.ndarray:
        """text -> int16 mono PCM at 24 kHz, as `prepared` (default: the voice in use)."""
        if prepared is None:
            prepared = self._active
        if prepared is None:  # the configured voice, as it always was
            samples = self._raw(text, self.voice, self.speed)
        else:
            voice, style, gain = prepared
            samples = self._shaped(text, voice, style, voice.speed) * gain
            peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
            if peak > 0.98:  # never clip: a loud sentence comes down, the rest are untouched
                samples = samples * (0.98 / peak)
        return (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)

    def synthesize(self, text: str) -> np.ndarray:
        """text -> int16 mono PCM at 24 kHz, in the voice in use."""
        return self.render(text)


def fast_cores(cpus: Path = Path("/sys/devices/system/cpu")) -> int:
    """How many cores run at (nearly) the top speed: the slow ones of a mixed processor hold the rest up."""
    try:
        speeds: dict[str, int] = {}
        for cpu in cpus.glob("cpu[0-9]*"):
            core = (cpu / "topology" / "thread_siblings_list").read_text().strip()
            speeds[core] = int((cpu / "cpufreq" / "cpuinfo_max_freq").read_text())
        top = max(speeds.values())   # (ValueError where none say)
        # Within a fifth of the top speed: one laptop's 3.4 GHz efficiency cores against 4.7 GHz stay out (4), all of
        # another's count (8), and so do the Tiiny box's 2.2 to 2.6 GHz cores, not its 1.8 GHz ones (8). At 95 %
        # the box got 4 threads and spoke a phrase in 1.7 s instead of 0.5 (2026-12-19).
        return max(2, min(8, sum(s >= 0.80 * top for s in speeds.values())))
    except (OSError, ValueError):
        return 4


def resample(samples: np.ndarray, ratio: float) -> np.ndarray:
    """The clip played `ratio` times as fast: above 1 it is higher and shorter, and everything in it moves up
    together, pitch and formants (what would pass half the sample rate is left out). How a voice's formants are
    moved: a few milliseconds for a sentence (up to 20 for ten seconds of speech, measured), and nothing at all at
    ratio 1. Done on the whole clip's spectrum, padded to a power of two, so the ratio it really uses is one whole
    number of samples over another: a few parts in a million from the one asked for. The voice tuner does the same
    in the browser with a windowed sinc, stepping by that same ratio (voice-tuner/dsp.js)."""
    n = len(samples)
    if ratio == 1.0 or n == 0:
        return samples
    nfft = 1 << int(np.ceil(np.log2(n + 2400)))     # padded: no wrap-around between the ends
    out = max(2, int(round(nfft / ratio)))
    spectrum = np.fft.rfft(samples, nfft)
    bins = out // 2 + 1
    spectrum = spectrum[:bins] if bins <= len(spectrum) else np.pad(spectrum, (0, bins - len(spectrum)))
    played = np.fft.irfft(spectrum, out) * (out / nfft)
    return played[: max(1, int(round(n / ratio)))].astype(np.float32)


def tone(samples: np.ndarray, rate: int, highpass: float = 0.0, eq=()) -> np.ndarray:
    """A voice's tone: a 2nd-order highpass and peaking bands (Hz, dB, width in
    octaves), applied as one zero-phase gain curve over the sentence's spectrum. A few
    milliseconds for a sentence; nothing at all when the voice has no tone of its own."""
    if (not highpass and not eq) or len(samples) == 0:
        return samples
    n = len(samples)
    nfft = 1 << int(np.ceil(np.log2(n + rate // 10)))  # padded: no wrap-around between the ends
    freqs = np.fft.rfftfreq(nfft, 1 / rate)
    gain = np.ones_like(freqs)
    if highpass:
        gain /= np.sqrt(1 + (highpass / np.maximum(freqs, 1e-3)) ** 4)
    octaves = np.log2(np.maximum(freqs, 1.0))
    for f0, db, width in eq:
        sigma = width / 2.355  # the band is `width` octaves wide at half its gain
        gain *= 10 ** (db * np.exp(-0.5 * ((octaves - np.log2(f0)) / sigma) ** 2) / 20)
    return np.fft.irfft(np.fft.rfft(samples, nfft) * gain, nfft)[:n].astype(np.float32)


def speech_level(samples: np.ndarray, frame: int = 480) -> float | None:
    """Loudness of the speech in a clip, in dB: the RMS of its voiced 20 ms frames (silence and
    breath excluded), which is what two voices are matched on."""
    n = len(samples) // frame
    if n == 0:
        return None
    rms = np.sqrt(np.mean(np.square(samples[: n * frame].reshape(n, frame).astype(np.float64)), axis=1))
    voiced = rms[rms > max(1e-4, 0.1 * float(np.max(rms)))]
    return float(20 * np.log10(np.mean(voiced))) if len(voiced) else None
