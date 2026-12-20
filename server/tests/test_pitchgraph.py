"""A voice's pitch and inflection: the two inputs pitchgraph.py gives Kokoro's graph, the same sums on the box's
pitch curve (box/kokoro/kokoro_f0.py), and how speech.py hands them to whoever speaks. The model's own tests need
its file in server/models; the rest need nothing."""

import importlib.util
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import pitchgraph, speech, voices
from puck_server.pitchgraph import _const, _enc_varint, _fields, _input, _len, _node, _str

BOX = Path(__file__).resolve().parents[1] / "box" / "kokoro"
HAS_BOX = (BOX / "kokoro_f0.py").exists()      # (a copy of Puck without the Tiiny box's own voice has no such folder)
F0 = pitchgraph.F0
PHRASE = np.array([[0, 50, 83, 54, 156, 57, 135, 3, 16, 65, 156, 87, 158, 54, 46, 5, 16, 81, 102, 61, 16, 102, 68, 16, 50, 47, 63, 4, 0]],
                  np.int64)


def from_box(name: str):
    spec = importlib.util.spec_from_file_location(name, BOX / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def toy(inputs=("tokens", "style", "speed"), curve=F0) -> bytes:
    """Bytes with the shape of an ONNX file: three nodes, the middle one making the pitch curve."""
    nodes = (_node("Add", ["a", "b"], ["x"], "first") + _node("Reshape", ["x", "shape"], [curve], "/encoder/Reshape")
             + _node("Unsqueeze", [curve, "axes"], ["y"], "last"))
    graph = nodes + _str(2, "toy") + _const("w", 3.0) + b"".join(_input(n) for n in inputs)
    return _enc_varint(1 << 3) + _enc_varint(9) + _str(2, "pytorch") + _len(7, graph) + _len(14, _str(1, "k") + _str(2, "v"))


def read(model: bytes) -> dict:
    """What a model's graph holds, by name: its nodes (name, op, inputs, outputs), inputs, outputs and constants."""
    buf = memoryview(model)
    top = list(_fields(buf, 0, len(buf)))
    (_, _, _, body, end), = [f for f in top if f[0] == 7]
    text = lambda b, e: bytes(buf[b:e]).decode()
    got = {"top": [f[0] for f in top], "nodes": [], "inputs": [], "outputs": [], "constants": {}}
    for field, _, _, b, e in _fields(buf, body, end):
        inner = list(_fields(buf, b, e)) if field in (1, 5, 11, 12) else []
        if field == 1:
            got["nodes"].append({"name": next(text(x, y) for f, _, _, x, y in inner if f == 3),
                                 "op": next(text(x, y) for f, _, _, x, y in inner if f == 4),
                                 "in": [text(x, y) for f, _, _, x, y in inner if f == 1],
                                 "out": [text(x, y) for f, _, _, x, y in inner if f == 2]})
        elif field in (11, 12):
            got["inputs" if field == 11 else "outputs"].append(next(text(x, y) for f, _, _, x, y in inner if f == 1))
        elif field == 5:
            name = next(text(x, y) for f, _, _, x, y in inner if f == 8)
            got["constants"][name] = struct.unpack("<f", next(bytes(buf[x:y]) for f, _, _, x, y in inner if f == 4))[0]
    return got


class TheEdit(unittest.TestCase):
    def test_what_changes_and_what_does_not(self):
        before, after = read(toy()), read(pitchgraph.patch(toy()))
        self.assertEqual(after["top"], before["top"], "the file around the graph is as it was")
        names = [n["name"] for n in after["nodes"]]
        self.assertEqual((names[:2], names[-1]), (["first", "/encoder/Reshape"], "last"))
        added = after["nodes"][2:-1]
        self.assertEqual(len(added), 16)
        self.assertTrue(all(n["name"].startswith("/pitchgraph/") for n in added), "its nodes come right after the curve's")
        self.assertEqual(after["nodes"][1]["out"], [F0 + "/raw"], "the model's curve, under another name")
        self.assertEqual((added[-1]["op"], added[-1]["out"]), ("Where", [F0]), "and the voice's, under the model's name")
        self.assertEqual(after["nodes"][-1], before["nodes"][-1], "what reads the curve reads the voice's, unchanged")
        self.assertEqual(after["inputs"], ["tokens", "style", "speed", "pitch", "inflection"])
        self.assertEqual(after["outputs"], [F0], "the curve can be read off")
        self.assertEqual(after["constants"], {"w": 3.0, "/pitchgraph/hz": 10.0, "/pitchgraph/one": 1.0})
        made = {o for n in after["nodes"] for o in n["out"]} | set(after["inputs"]) | set(after["constants"])
        needed = {i for n in added for i in n["in"]}
        self.assertLessEqual(needed, made, "every node it adds reads something that exists")

    def test_another_curve_and_another_line_for_voiced(self):
        after = read(pitchgraph.patch(toy(curve="/other/f0"), f0="/other/f0", voiced_hz=25.0))
        self.assertEqual((after["outputs"], after["constants"]["/pitchgraph/hz"]), (["/other/f0"], 25.0))

    def test_what_it_refuses(self):
        for model, why in [(toy(curve="/some/other"), "no pitch curve"), (pitchgraph.patch(toy()), "already"),
                           (toy(inputs=("tokens", "pitch")), "already"), (b"hello, this is not a model at all", "not an ONNX"),
                           (b"", "not an ONNX"), (toy()[:-40] + b"\xff", "not an ONNX"), (toy()[:30], "not an ONNX")]:
            with self.subTest(why=why, size=len(model)), self.assertRaisesRegex(pitchgraph.NotPatchable, why):
                pitchgraph.patch(model)
        twice = toy().replace(_node("Unsqueeze", [F0, "axes"], ["y"], "last"), _node("Reshape", ["y", "s"], [F0], "again"))
        with self.assertRaisesRegex(pitchgraph.NotPatchable, "two nodes"):
            pitchgraph.patch(twice)


@unittest.skipUnless(HAS_BOX, "the Tiiny box's own voice (server/box/kokoro) isn't in this copy")
class OnTheBox(unittest.TestCase):
    """The same sums on an array (where the model is cut in two): kokoro_f0.py, which needs numpy alone."""

    def test_the_curve_as_the_voice_wants_it(self):
        f0 = from_box("kokoro_f0")
        curve = np.array([[0.2, 100.0, 200.0, 0.0, 9.9, 400.0]], np.float32)
        self.assertIs(f0.shape(curve), curve, "neutral: the very same array")
        np.testing.assert_allclose(f0.shape(curve, pitch=1.5), [[0.2, 150, 300, 0.0, 9.9, 600]], rtol=1e-6)
        flat = f0.shape(curve, inflection=0.0)
        np.testing.assert_allclose(flat, [[0.2, 200, 200, 0.0, 9.9, 200]], rtol=1e-5, err_msg="one note: the middle of the three")
        wide = f0.shape(curve, inflection=2.0)
        np.testing.assert_allclose(wide, [[0.2, 50, 200, 0.0, 9.9, 800]], rtol=1e-5, err_msg="twice as far from the middle")
        self.assertEqual((wide.dtype, wide.shape), (np.float32, curve.shape))
        silent = np.zeros((1, 5), np.float32)
        np.testing.assert_array_equal(f0.shape(silent, pitch=2.0, inflection=0.0), silent)

    def test_the_npu_voice_says_whether_it_takes_them(self):
        npu = from_box("kokoro_npu")
        worker = ("import json, struct, sys, numpy as np\n"
                  "def say(m, data=b''):\n"
                  "    t = json.dumps(m).encode(); sys.stdout.buffer.write(struct.pack('<I', len(t)) + t + data); sys.stdout.buffer.flush()\n"
                  "say({'ready': 'a stand-in'%s})\n"
                  "while len(head := sys.stdin.buffer.read(4)) == 4:\n"
                  "    h = json.loads(sys.stdin.buffer.read(struct.unpack('<I', head)[0])); got = {}\n"
                  "    for name, (dtype, shape) in h['inputs'].items():\n"
                  "        k = np.dtype(dtype); got[name] = np.frombuffer(sys.stdin.buffer.read(k.itemsize * int(np.prod(shape))), k).reshape(shape)\n"
                  "    a = np.array([float(got.get('pitch', [-1])[0]), float(got.get('inflection', [-1])[0])], '<f4')\n"
                  "    say({'samples': 2}, a.tobytes())\n")

        class Here:      # a processor's session from before this: Kokoro's own three inputs and no more
            def run(self, names, inputs):
                return [np.array(sorted(inputs), object)]

        feed = {"tokens": PHRASE, "style": np.zeros((1, 256), np.float32), "speed": np.array([1.0], np.float32),
                "pitch": np.array([1.25], np.float32), "inflection": np.array([0.5], np.float32)}
        with tempfile.TemporaryDirectory() as tmp:
            for knobs, takes in ((", 'knobs': True", True), ("", False), (", 'knobs': 'yes'", False)):
                script = Path(tmp, "worker.py")
                script.write_text(worker % knobs)
                voice = npu.NpuVoice(Here(), command=[sys.executable, str(script)], load_s=30)
                try:
                    self.assertIs(voice.knobs, takes)
                    np.testing.assert_allclose(voice.run(None, feed)[0], [1.25, 0.5], err_msg="what it is given goes to the worker")
                    voice.worker.stop()
                    voice.worker = None
                    self.assertFalse(voice.knobs, "nobody to take them while there is no worker")
                    self.assertEqual(list(voice.run(None, feed)[0]), ["speed", "style", "tokens"],
                                     "a session that knows only Kokoro's inputs is given only those")
                finally:
                    voice.close()


def _model() -> Path | None:
    for name in ("kokoro-v1.0.int8.onnx", speech.VOICE_MODEL, "kokoro-v1.0.onnx"):   # the small one first: quicker
        if (speech.MODELS_DIR / name).exists() and (speech.MODELS_DIR / "voices-v1.0.bin").exists():
            return speech.MODELS_DIR / name
    return None


@unittest.skipUnless(_model(), "the voice's model (Kokoro) isn't in server/models here")
class TheModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.log_severity_level = 3
        data = _model().read_bytes()
        cls.plain = ort.InferenceSession(data, sess_options=opts, providers=["CPUExecutionProvider"])
        cls.patched = ort.InferenceSession(pitchgraph.patch(data), sess_options=opts, providers=["CPUExecutionProvider"])
        style = np.load(speech.MODELS_DIR / "voices-v1.0.bin")["bm_george"][PHRASE.shape[1] - 3]
        cls.feed = {"tokens": PHRASE, "style": style, "speed": np.array([1.0], np.float32)}

    def said(self, pitch=1.0, inflection=1.0):
        return self.patched.run(None, {**self.feed, "pitch": np.array([pitch], np.float32),
                                       "inflection": np.array([inflection], np.float32)})

    def test_neutral_is_the_model_to_the_last_bit(self):
        sound, curve = self.said()
        np.testing.assert_array_equal(sound, self.plain.run(None, self.feed)[0])
        self.assertEqual([o.name for o in self.patched.get_outputs()][1:], [F0])
        self.assertEqual(curve.size * 300, sound.size, "the curve: 80 values a second of what was said")

    def test_pitch_moves_the_whole_curve_and_nothing_else(self):
        _, own = self.said()
        voiced = own > pitchgraph.VOICED_HZ
        self.assertGreater(voiced.mean(), 0.3)
        for semitones in (-12, -3, 4, 12):
            factor = 2 ** (semitones / 12)
            sound, curve = self.said(pitch=factor)
            with self.subTest(semitones):
                np.testing.assert_allclose(curve[voiced], own[voiced] * factor, rtol=1e-5)
                np.testing.assert_array_equal(curve[~voiced], own[~voiced], "where there is no voice: untouched")
                self.assertEqual(sound.size, own.size * 300, "as long as it was")

    def test_inflection_moves_the_melody_about_its_middle(self):
        f0 = from_box("kokoro_f0") if HAS_BOX else None
        _, own = self.said()
        voiced = own > pitchgraph.VOICED_HZ
        middle = np.exp(np.log(own[voiced]).mean())
        _, flat = self.said(inflection=0.0)
        np.testing.assert_allclose(flat[voiced], middle, rtol=1e-4, err_msg="one note")
        for pitch, inflection in ((1.0, 0.5), (1.0, 2.0), (0.8, 0.4), (1.3, 1.7)):
            _, curve = self.said(pitch, inflection)
            with self.subTest(pitch=pitch, inflection=inflection):
                spread = np.log(curve[voiced]).std() / np.log(own[voiced]).std()
                self.assertAlmostEqual(spread, inflection, delta=0.01)
                if f0 is not None:
                    np.testing.assert_allclose(f0.shape(own, pitch, inflection), curve, rtol=1e-4, atol=1e-3,
                                               err_msg="the box's sums give the graph's curve")

    def test_a_session_for_callers_that_give_them_and_callers_that_do_not(self):
        tuned = speech.Tuned(self.patched, _model())
        self.assertEqual([i.name for i in tuned.get_inputs()], ["tokens", "style", "speed"], "what kokoro_onnx fills in")
        self.assertTrue(tuned.knobs)
        np.testing.assert_array_equal(tuned.run(None, self.feed)[0], self.plain.run(None, self.feed)[0])
        own = tuned.curve.copy()
        asked = speech._Asked(tuned, 1.5, 1.0)
        asked.run(None, self.feed)
        voiced = own > pitchgraph.VOICED_HZ
        np.testing.assert_allclose(tuned.curve[voiced], own[voiced] * 1.5, rtol=1e-5)


@unittest.skipUnless(_model(), "the voice's model (Kokoro) isn't in server/models here")
class Speaking(unittest.TestCase):
    """speech.TextToSpeech with a voice that has a pitch, an inflection or a formant shift of its own."""
    TEXT = "The gel ran for forty minutes, and the bands look sharp."

    @classmethod
    def setUpClass(cls):
        with mock.patch.object(speech, "VOICE_MODEL", _model().name), mock.patch.dict(os.environ, {"PUCK_VOICE_NPU": ""}):
            cls.tts = speech.TextToSpeech("af_heart", 1.0, npu=False)

    def middle(self) -> float:
        """The middle pitch of what was just said. (Not of every voiced frame: a few at a word's edge sit just
        over the model's line for voiced, at 11 to 40 Hz, and a lower pitch takes them under it.)"""
        curve = self.tts._tuned.curve
        voiced = curve[curve > pitchgraph.VOICED_HZ]
        return float(np.median(voiced[voiced > 0.4 * np.median(voiced)]))

    def say(self, **recipe):
        voice = voices.make("t", "af_heart", **recipe)
        pcm = self.tts.render(self.TEXT, self.tts.prepare(voice))
        return pcm, self.middle()

    def test_a_voice_with_none_of_it_is_the_voice_it_was(self):
        self.assertIsNotNone(self.tts._tuned, "this model can be given a pitch")
        plain = self.tts.render(self.TEXT, self.tts.prepare(voices.make("t", "af_heart")))
        import onnxruntime as ort
        from kokoro_onnx import Kokoro
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = speech.fast_cores()
        opts.inter_op_num_threads = 1
        before = Kokoro.from_session(ort.InferenceSession(str(_model()), sess_options=opts, providers=["CPUExecutionProvider"]),
                                     str(speech.MODELS_DIR / "voices-v1.0.bin"))
        samples, _ = before.create(self.TEXT, voice="af_heart", speed=1.0, lang="en-us")
        gain = self.tts._gains[next(iter(k for k in self.tts._gains if k[0] == (("af_heart", 1.0),) and k[3:] == (0.0, 0.0, 1.0)))]
        np.testing.assert_array_equal(plain, (np.clip(np.asarray(samples, np.float32) * gain, -1.0, 1.0) * 32767).astype(np.int16))

    def test_pitch_and_inflection_are_the_models_and_the_length_stays(self):
        plain, own = self.say()
        for semitones in (-5, 3):
            pcm, hz = self.say(pitch=semitones)
            with self.subTest(semitones):
                self.assertAlmostEqual(12 * np.log2(hz / own), semitones, delta=0.05)
                self.assertEqual(len(pcm), len(plain))
        self.say(inflection=0.0)
        curve = self.tts._tuned.curve
        voiced = curve[curve > pitchgraph.VOICED_HZ]
        self.assertLess(voiced.max() / voiced.min(), 1.001, "one note")

    def test_a_formant_shift_leaves_the_pitch_and_nearly_the_pace(self):
        plain, own = self.say()
        for semitones in (-3, 3):
            ratio = 2 ** (semitones / 12)
            pcm, asked_of_model = self.say(formant=semitones)
            with self.subTest(semitones):
                self.assertAlmostEqual(12 * np.log2(asked_of_model * ratio / own), 0, delta=0.6,
                                       msg="the model is asked for the pitch the shift will undo")
                self.assertAlmostEqual(len(pcm) / len(plain), 1, delta=0.15, msg="Kokoro's pace moves in steps: nearly")
                level = lambda x: speech.speech_level(x.astype(np.float32) / 32767)
                self.assertAlmostEqual(level(pcm), level(plain), delta=1.0, msg="as loud as any voice")

    def test_whoever_speaks_is_given_them_only_if_it_takes_them(self):
        tts = self.tts
        inner = tts.kokoro.sess

        class Speaker:
            def __init__(self, takes):
                self.given = []
                if takes:
                    self.knobs = True

            def run(self, names, inputs):
                self.given.append({k: float(np.ravel(v)[0]) for k, v in inputs.items() if k in pitchgraph.INPUTS})
                return inner.run(names, inputs)

        self.addCleanup(setattr, tts.kokoro, "sess", inner)
        pitched = tts.prepare(voices.make("t", "af_heart", pitch=12))
        level = tts.prepare(voices.make("t", "af_heart", inflection=0.5))
        for takes in (True, False):
            speaker = tts.kokoro.sess = Speaker(takes)
            tts.render("Timer set.", level)
            tts.render("Timer set.", pitched)
            own = None
            with self.subTest(takes=takes):
                if takes:
                    self.assertEqual(speaker.given, [{"pitch": 1.0, "inflection": 0.5}, {"pitch": 2.0, "inflection": 1.0}])
                else:
                    self.assertEqual(speaker.given, [], "it can't: the processor's own session spoke this phrase")
                high = self.middle()
                self.assertIs(tts.kokoro.sess, speaker, "and it is back in its place afterwards")
                tts.render("Timer set.", tts.prepare(voices.make("t", "af_heart")))
                own = self.middle()
                self.assertEqual(speaker.given[-1], {}, "a voice with no pitch of its own goes to it as it always did")
                self.assertAlmostEqual(high / own, 2.0, delta=0.01)

    def test_a_model_that_cannot_be_given_a_pitch_still_speaks(self):
        tts = self.tts
        self.addCleanup(setattr, tts, "_tuned", tts._tuned)
        self.addCleanup(setattr, tts.kokoro, "sess", tts.kokoro.sess)

        class Plain:
            def __init__(self, inner):
                self.inner = inner

            def run(self, names, inputs):
                assert not set(inputs) & set(pitchgraph.INPUTS)
                return self.inner.run(names, inputs)

        tts.kokoro.sess, tts._tuned = Plain(tts.kokoro.sess), None
        tts._said_no_pitch = False
        with self.assertLogs("puck_server.speech", "WARNING") as logs:
            pcm = tts.render("Timer set.", tts.prepare(voices.make("t", "af_heart", pitch=5)))
            tts.render("Timer set.", tts.prepare(voices.make("t", "af_heart", pitch=5)))
        self.assertGreater(len(pcm), 0)
        self.assertEqual(sum("pitch" in line for line in logs.output), 1, "said once")


class Resampling(unittest.TestCase):
    def test_a_tone_moves_by_the_ratio_and_the_clip_shortens_by_it(self):
        rate = 24000
        t = np.arange(rate) / rate
        x = (0.4 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        self.assertIs(speech.resample(x, 1.0), x)
        for ratio in (2 ** (-4 / 12), 2 ** (3 / 12), 0.5, 1.9):
            y = speech.resample(x, ratio)
            with self.subTest(ratio=ratio):
                self.assertEqual(len(y), round(len(x) / ratio))
                self.assertEqual(y.dtype, np.float32)
                spectrum = np.abs(np.fft.rfft(y * np.hanning(len(y)), 1 << 18))
                self.assertAlmostEqual(np.argmax(spectrum) * rate / (1 << 18), 440 * ratio, delta=0.5)
                self.assertAlmostEqual(float(np.max(np.abs(y[2000:-2000]))), 0.4, delta=0.01, msg="as loud")
        self.assertEqual(len(speech.resample(np.zeros(0, np.float32), 1.3)), 0)

    def test_what_would_pass_half_the_rate_is_left_out(self):
        rate = 24000
        t = np.arange(rate) / rate
        x = (0.4 * np.sin(2 * np.pi * 11000 * t)).astype(np.float32)        # at 1.26 times as fast: 13.9 kHz, past 12
        self.assertLess(float(np.max(np.abs(speech.resample(x, 1.26)[2000:-2000]))), 0.01)


if __name__ == "__main__":
    unittest.main()
