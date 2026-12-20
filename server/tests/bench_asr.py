"""Speech-to-text shoot-out on bench-style questions: accuracy (WER) and latency per engine.

    uv run --with sherpa-onnx --with useful-moonshine-onnx python tests/bench_asr.py

Test audio is synthesized with Kokoro in 5 voices, clean and with added noise, at 16 kHz.
Synthetic speech is easier than real speech: use this to rank engines, not as absolute WER.
"""

import re
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from puck_server.config import MODELS_DIR  # noqa: E402
from puck_server.speech import BENCH_HINT, TextToSpeech  # noqa: E402

SENTENCES = [
    "How many microliters of a ten micromolar primer stock do I need for fifty microliters at two hundred nanomolar?",
    "Set a timer for five minutes.",
    "What's the annealing temperature for a primer with a Tm of fifty eight degrees?",
    "How do I make two liters of one X TAE from ten X?",
    "How much sodium chloride do I weigh for five hundred milliliters of one molar?",
    "Next step.",
    "Go back to the previous step.",
    "Note: plate three has about forty white colonies and five blue ones.",
    "How long should I spin the miniprep columns?",
    "What's the difference between kanamycin and ampicillin selection?",
    "What ligation ratio should I use for a three to one insert to vector?",
    "How do I store competent cells?",
    "Start a timer for thirty minutes for the gel.",
    "What's the extension time for a two kilobase amplicon?",
    "Read me the next step of the colony PCR protocol.",
    "How much IPTG do I add to induce a one liter culture?",
    "Is it okay to freeze thaw restriction enzymes?",
    "What temperature does Agrobacterium grow at?",
    "Pause the timer.",
    "How many cells should I seed per well in a twenty four well plate?",
]
VOICES = ["am_adam", "af_bella", "bf_emma", "am_michael", "af_nicole"]

_NUM = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
        "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
        "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def normalize(text: str) -> list[str]:
    text = text.lower().replace("-", " ").replace("1x", "1 x").replace("10x", "10 x")
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    words, out, i = text.split(), [], 0
    while i < len(words):  # spelled-out numbers -> digits ("two hundred" -> 200, "fifty eight" -> 58)
        w = words[i]
        if w in _NUM or (w == "hundred" and out and out[-1].isdigit()):
            value = 0
            while i < len(words) and (words[i] in _NUM or words[i] == "hundred"):
                value = value * 100 if words[i] == "hundred" else value + _NUM[words[i]]
                i += 1
            out.append(str(value))
            continue
        out.append(w)
        i += 1
    return out


def wer(ref: list[str], hyp: list[str]) -> int:
    d = list(range(len(hyp) + 1))
    for r in ref:
        prev, d[0] = d[0], d[0] + 1
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[-1]


def make_audio():
    tts = TextToSpeech("am_adam", 1.0)
    rng = np.random.default_rng(0)
    clips = []
    for k, text in enumerate(SENTENCES):
        tts.voice = VOICES[k % len(VOICES)]
        pcm24 = tts.synthesize(text).astype(np.float32) / 32768
        n = int(len(pcm24) * 16000 / 24000)
        clean = np.interp(np.linspace(0, len(pcm24), n, endpoint=False), np.arange(len(pcm24)), pcm24)
        clean = np.concatenate([np.zeros(3200), clean, np.zeros(3200)]).astype(np.float32)
        noise = rng.standard_normal(len(clean)).astype(np.float32)
        noise = np.convolve(noise, np.ones(8) / 8, mode="same")  # duller, fan-like noise
        snr_db = 12
        noise *= np.sqrt(np.mean(clean**2) / (np.mean(noise**2) * 10 ** (snr_db / 10)))
        clips.append((text, "clean", clean))
        clips.append((text, "noisy", np.clip(clean + noise, -1, 1).astype(np.float32)))
    return clips


def whisper_engine(name):
    from faster_whisper import WhisperModel
    model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=8)

    def run(audio):
        segs, _ = model.transcribe(audio, language="en", beam_size=1, temperature=0.0,
                                   condition_on_previous_text=False, initial_prompt=BENCH_HINT,
                                   without_timestamps=True, vad_filter=False)
        return " ".join(s.text.strip() for s in segs)
    return run


def parakeet_engine():
    import sherpa_onnx
    d = MODELS_DIR / "asr/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
        joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"),
        num_threads=8, model_type="nemo_transducer", decoding_method="greedy_search")

    def run(audio):
        s = rec.create_stream()
        s.accept_waveform(16000, audio)
        rec.decode_stream(s)
        return s.result.text
    return run


def moonshine_engine(name):
    from moonshine_onnx import MoonshineOnnxModel, load_tokenizer
    model, tok = MoonshineOnnxModel(model_name=name), load_tokenizer()

    def run(audio):
        return tok.decode_batch(model.generate(audio[None, :]))[0]
    return run


ENGINES = {
    "whisper small.en (now)": lambda: whisper_engine("small.en"),
    "whisper base.en": lambda: whisper_engine("base.en"),
    "whisper distil-small.en": lambda: whisper_engine("distil-small.en"),
    "parakeet tdt 0.6b v2": parakeet_engine,
    "moonshine base": lambda: moonshine_engine("moonshine/base"),
}


def main():
    clips = make_audio()
    print(f"{len(clips)} clips, {sum(len(c[2]) for c in clips) / 16000:.0f}s of audio\n")
    only = sys.argv[1:] or list(ENGINES)
    for name in ENGINES:
        if not any(o in name for o in only):
            continue
        try:
            run = ENGINES[name]()
            run(clips[0][2])  # warm-up
        except Exception as e:
            print(f"{name:26s} FAILED to load: {e}")
            continue
        errs = {"clean": [0, 0], "noisy": [0, 0]}
        times, misses = [], []
        for ref, cond, audio in clips:
            t = time.perf_counter()
            hyp = run(audio)
            times.append(time.perf_counter() - t)
            r, h = normalize(ref), normalize(hyp)
            e = wer(r, h)
            errs[cond][0] += e
            errs[cond][1] += len(r)
            if e and cond == "clean":
                misses.append(f"    {ref!r}\n -> {hyp!r}")
        t = np.array(times)
        print(f"{name:26s} WER clean {100 * errs['clean'][0] / errs['clean'][1]:5.1f}%  "
              f"noisy {100 * errs['noisy'][0] / errs['noisy'][1]:5.1f}%  |  "
              f"latency mean {1000 * t.mean():5.0f} ms  p90 {1000 * np.percentile(t, 90):5.0f} ms")
        for m in misses[:4]:
            print(m)


if __name__ == "__main__":
    main()
