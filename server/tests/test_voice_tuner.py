"""The voice tuner (voice-tuner/: a web page that runs Kokoro in the browser) against Puck's own code. A voice made
there is only worth applying here if the two make the same sound, so the page's sums are run (in Node, by
voice-tuner/test/run.js) on the same numbers as the server's and compared: the edit that gives the model its pitch,
the tone, the formant resampling, the loudness, the trimming. And what the page offers is held to what Puck has:
its voices, its ready-made voices, the limits of every dial. Needs Node; without it these are skipped."""

import base64
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from puck_server import config, pitchgraph, speech, voices

sys.path.insert(0, str(Path(__file__).parent))   # (the suite runs from tests/: "tests." isn't a package there)
from test_pitchgraph import toy  # noqa: E402

TUNER = Path(__file__).resolve().parents[2] / "voice-tuner"
NODE = shutil.which("node")


def page(**ask) -> dict:
    """What the page's own code answers (voice-tuner/test/run.js)."""
    done = subprocess.run([NODE, str(TUNER / "test" / "run.js")], input=json.dumps(ask), capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(done.stdout)


def b64(samples: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(samples, "<f4").tobytes()).decode()


def floats(text: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(text), "<f4")


def speechlike(seconds: float = 1.5, rate: int = 24000, top: float = 9000.0) -> np.ndarray:
    """Harmonics of a moving pitch under a moving loudness, with silence at both ends: nothing above `top` Hz."""
    rng = np.random.default_rng(7)
    n = int(seconds * rate)
    t = np.arange(n) / rate
    pitch = 120 + 30 * np.sin(2 * np.pi * 1.3 * t)
    phase = 2 * np.pi * np.cumsum(pitch) / rate
    x = sum(rng.uniform(0.2, 1.0) / k * np.sin(k * phase + rng.uniform(0, 6.28)) for k in range(1, int(top / 150)))
    x *= 0.08 * (0.6 + 0.4 * np.sin(2 * np.pi * 3.1 * t)) * np.minimum(1, np.minimum(t, seconds - t) / 0.05)
    return np.concatenate([np.zeros(3000), x, np.zeros(5000)]).astype(np.float32)


@unittest.skipUnless(NODE, "Node isn't installed here: the page's code can't be run")
class TheSameSums(unittest.TestCase):
    def test_the_models_pitch_inputs_are_the_same_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = {"toy": Path(tmp, "toy.onnx")}
            files["toy"].write_bytes(toy())
            for name in ("kokoro-v1.0.int8.onnx", "kokoro-v1.0.onnx"):
                if (speech.MODELS_DIR / name).exists():
                    files[name] = speech.MODELS_DIR / name
            for name, path in files.items():
                with self.subTest(name):
                    ours = pitchgraph.patch(path.read_bytes())
                    theirs = page(do="patch", file=str(path), f0=pitchgraph.F0, voiced=pitchgraph.VOICED_HZ)
                    self.assertEqual(theirs, {"sha256": hashlib.sha256(ours).hexdigest(), "bytes": len(ours)})
            done = Path(tmp, "done.onnx")
            done.write_bytes(pitchgraph.patch(toy()))
            garbage = Path(tmp, "garbage.onnx")
            garbage.write_bytes(b"hello, this is not a model at all")
            for path, why in ((done, "already"), (garbage, "not an ONNX")):
                with self.subTest(why):
                    self.assertIn(why, page(do="patch", file=str(path), f0=pitchgraph.F0, voiced=10)["refused"])
                    with self.assertRaisesRegex(pitchgraph.NotPatchable, why):
                        pitchgraph.patch(path.read_bytes())
            other = Path(tmp, "other.onnx")
            other.write_bytes(toy(curve="/some/f0"))
            self.assertEqual(page(do="patch", file=str(other), f0="/some/f0", voiced=25)["sha256"],
                             hashlib.sha256(pitchgraph.patch(other.read_bytes(), f0="/some/f0", voiced_hz=25.0)).hexdigest())

    def test_the_tone(self):
        x = speechlike()
        for highpass, eq in ((65, [{"f": 200, "g": 2, "w": 1.0}, {"f": 2600, "g": 3, "w": 1.2}]), (0, [{"f": 5200, "g": -3, "w": 0.5}]),
                             (300, []), (70, [{"f": 120, "g": 12, "w": 4}, {"f": 9000, "g": -12, "w": 0.1}])):
            with self.subTest(highpass=highpass, eq=eq):
                ours = speech.tone(x, 24000, highpass, [(b["f"], b["g"], b["w"]) for b in eq])
                theirs = floats(page(do="dsp", op="tone", samples=b64(x), rate=24000, highpass=highpass, eq=eq)["samples"])
                np.testing.assert_allclose(theirs, ours, atol=2e-6)
        self.assertEqual(len(floats(page(do="dsp", op="tone", samples=b64(x), rate=24000, highpass=0, eq=[])["samples"])), len(x))

    def test_the_formant_shift(self):
        # Puck resamples on the clip's whole spectrum, the page with a windowed sinc: two ways to the same sound.
        for semitones in (-4, -1.5, 2, 4):
            ratio = 2 ** (semitones / 12)
            x = speechlike(top=9000 * min(1, 1 / ratio))
            ours = speech.resample(x, ratio)
            theirs = floats(page(do="dsp", op="resample", samples=b64(x), ratio=ratio)["samples"])
            with self.subTest(semitones):
                self.assertEqual(len(theirs), len(ours))
                self.assertLess(float(np.max(np.abs(theirs - ours))), 0.002 * float(np.max(np.abs(ours))))
        same = floats(page(do="dsp", op="resample", samples=b64(x), ratio=1)["samples"])
        np.testing.assert_array_equal(same, x)

    def test_the_loudness(self):
        x = speechlike()
        self.assertAlmostEqual(page(do="dsp", op="speechLevel", samples=b64(x))["level"], speech.speech_level(x), places=5)
        self.assertIsNone(page(do="dsp", op="speechLevel", samples=b64(np.zeros(100, np.float32)))["level"])
        for target in (-21.3, -10.0, -60.0, 20.0):
            got = page(do="dsp", op="match", samples=b64(x), target=target)
            y = floats(got["samples"])
            with self.subTest(target):
                wanted = max(-12.0, min(12.0, target - speech.speech_level(x)))
                peak = float(np.max(np.abs(x))) * 10 ** (wanted / 20)
                if peak > 0.98:     # never clipping: brought down, as speech.render does
                    self.assertAlmostEqual(float(np.max(np.abs(y))), 0.98, places=4)
                else:
                    self.assertAlmostEqual(got["gainDb"], wanted, places=4)
                    self.assertAlmostEqual(speech.speech_level(y), speech.speech_level(x) + wanted, places=3)

    def test_the_silence_taken_off_the_ends(self):
        from kokoro_onnx.trim import trim
        for x in (speechlike(), speechlike(0.3), np.concatenate([np.zeros(700, np.float32), speechlike(0.5)[3000:-5000]])):
            _, (start, end) = trim(x)
            self.assertEqual(page(do="dsp", op="trim", samples=b64(x)), {"start": int(start), "end": int(end)})
        _, (start, end) = trim(np.zeros(5000, np.float32))      # (nothing is quieter than nothing: all of it is kept)
        self.assertEqual(page(do="dsp", op="trim", samples=b64(np.zeros(5000, np.float32))), {"start": int(start), "end": int(end)})

    def test_the_file_it_plays(self):
        x = np.concatenate([speechlike(0.2), np.array([1.5, -1.5, 0.99999, -0.5], np.float32)])
        with wave.open(io.BytesIO(base64.b64decode(page(do="dsp", op="wav", samples=b64(x), rate=24000)["bytes"]))) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (24000, 1, 2))
            got = np.frombuffer(w.readframes(w.getnframes()), "<i2")
        np.testing.assert_array_equal(got, (np.clip(x, -1.0, 1.0) * 32767).astype(np.int16))

    def test_the_pitch_it_reads(self):
        curve = np.array([0.3, 11.0, 100, 110, 120, 130, 140, 0.1, 150, 160, 12.5], np.float32)
        got = page(do="dsp", op="curvePitch", samples=b64(curve), voiced=10, scale=1)["pitch"]
        self.assertAlmostEqual(got["median"], 130, places=3, msg="the frames at a word's edge, far below the voice, are left out")
        twice = page(do="dsp", op="curvePitch", samples=b64(curve * 0.5), voiced=10, scale=1)["pitch"]
        self.assertAlmostEqual(twice["median"], 65, places=3, msg="an octave down reads an octave down")
        self.assertAlmostEqual(page(do="dsp", op="curvePitch", samples=b64(curve), voiced=10, scale=1.5)["pitch"]["median"], 195, places=3)
        rate = 24000
        t = np.arange(2 * rate) / rate
        hz = 150 * 2 ** (0.25 * np.sin(2 * np.pi * 0.8 * t))
        phase = 2 * np.pi * np.cumsum(hz) / rate
        sung = (0.3 * sum(np.sin(k * phase) / k for k in range(1, 12))).astype(np.float32)
        heard = page(do="dsp", op="pitch", samples=b64(sung), rate=rate)["pitch"]
        self.assertAlmostEqual(heard["median"], float(np.median(hz)), delta=3)
        self.assertAlmostEqual(heard["spread"], 12 * np.log2(np.percentile(hz, 90) / np.percentile(hz, 10)), delta=0.6)
        self.assertIsNone(page(do="dsp", op="pitch", samples=b64(np.zeros(rate, np.float32)), rate=rate)["pitch"])


@unittest.skipUnless(NODE, "Node isn't installed here: the page's code can't be run")
class WhatThePageOffers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = page(do="engine")

    def test_it_is_pucks_model(self):
        from kokoro_onnx.config import DEFAULT_VOCAB
        self.assertEqual((self.engine["id"], self.engine["rate"], self.engine["f0"]),
                         (voices.ENGINE, speech.TextToSpeech.RATE, pitchgraph.F0))
        self.assertEqual(self.engine["vocab"], DEFAULT_VOCAB, "the phonemes it knows, and their numbers")
        self.assertEqual(self.engine["native"]["speed"], list(voices.SPEED_RANGE))
        self.assertEqual(self.engine["native"]["blend"], 4)
        with self.assertRaisesRegex(ValueError, "one to four"):
            voices.make("x", {v: 1 for v in self.engine["voices"][:5]})

    def test_every_voice_the_model_has(self):
        file = speech.MODELS_DIR / "voices-v1.0.bin"
        if not file.exists():
            self.skipTest("the voices file isn't in server/models here")
        english = sorted(v for v in np.load(file).files if v[:2] in ("af", "am", "bf", "bm"))   # as speech.py picks them
        self.assertEqual(sorted(self.engine["voices"]), english)

    def test_pucks_ready_made_voices(self):
        presets = {p["name"]: p for p in self.engine["presets"]}
        self.assertEqual(list(presets), ["default", *voices.PRESETS])
        for name, ours in voices.PRESETS.items():
            with self.subTest(name):
                theirs = voices.from_recipe(name, {**presets[name]["recipe"], "about": presets[name]["about"]}, builtin=True)
                self.assertEqual(theirs, ours)
        source = Path(config.__file__).read_text()
        voice = re.search(r'env\("PUCK_VOICE", "(\w+)"\)', source)[1]
        speed = float(re.search(r'env\("PUCK_VOICE_SPEED", "([\d.]+)"\)', source)[1])
        self.assertEqual(voices.from_recipe("default", presets["default"]["recipe"], builtin=True),
                         voices.make("default", voice, speed, builtin=True), "what Puck speaks with out of the box")

    def test_no_dial_goes_where_puck_will_not(self):
        limits = {key: tuple(value[:2]) for key, value in self.engine["limits"].items()}
        self.assertEqual(limits, {"speed": voices.SPEED_RANGE, "pitch": voices.PITCH_RANGE, "inflection": voices.INFLECTION_RANGE,
                                  "formant": voices.FORMANT_RANGE, "highpass": (0, 400)})
        plain = voices.make("x", "am_onyx")
        self.assertEqual(self.engine["neutral"], {"speed": 1, "pitch": plain.pitch, "inflection": plain.inflection,
                                                  "formant": plain.formant, "highpass": plain.highpass})
        ends = {key: [low, high] for key, (low, high) in limits.items()}
        for pick in (0, 1):
            voices.make("x", "am_onyx", **{key: value[pick] for key, value in ends.items()})
        bands = [{"f": 1000, "g": 1, "w": 1}] * self.engine["mostBands"]
        voices.make("x", "am_onyx", eq=bands)
        with self.assertRaisesRegex(ValueError, "eq bands"):
            voices.make("x", "am_onyx", eq=[*bands, bands[0]])
        for band in ({"f": 20, "g": -12, "w": 0.1}, {"f": 11000, "g": 12, "w": 4}):   # the ends of what the tone's curve lets a band be
            voices.make("x", "am_onyx", eq=[band])


if __name__ == "__main__":
    unittest.main()
