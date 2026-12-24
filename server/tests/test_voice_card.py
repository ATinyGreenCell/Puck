"""Speaking with the graphics card (voice_card.py): the same sound, and never less of it. The process on the
card is played by a small script here; the real one needs the card."""

import sys
import time
import unittest
import unittest.mock
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import numpy as np

from puck_server import card, voice_card
from puck_server.speech import fast_cores
from puck_server.voice_card import CardVoice

FAKE = """
import json, struct, sys, time, numpy as np
def say(m, data=b""):
    t = m if isinstance(m, bytes) else json.dumps(m).encode(); sys.stdout.buffer.write(struct.pack("<I", len(t)) + t + data); sys.stdout.buffer.flush()
say({"ready": "a card"})
while len(head := sys.stdin.buffer.read(4)) == 4:
    h = json.loads(sys.stdin.buffer.read(struct.unpack("<I", head)[0])); got = {}
    for name, (dtype, shape) in h["inputs"].items():
        k = np.dtype(dtype); got[name] = np.frombuffer(sys.stdin.buffer.read(k.itemsize * int(np.prod(shape))), k).reshape(shape)
    %s
"""
PHRASE = {"tokens": np.array([[0, 5, 6, 7, 0]], np.int64), "style": np.full((1, 256), 0.5, np.float32), "speed": np.array([0.9], np.float32)}


class Here:
    def run(self, names, inputs):
        return [np.full(3, -1, np.float32)]   # what the processor makes of it


class Speaking(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(card, "RETRY_S", (0.05,)))
        self.enterContext(mock.patch.object(voice_card, "LATE_S", 0.4))

    def voice(self, does, **kw):
        v = CardVoice(Here(), Path("model"), command=[sys.executable, "-c", FAKE % does], **kw)
        self.addCleanup(v.close)
        return v

    def until(self, true):
        for _ in range(300):
            if true():
                return
            time.sleep(0.02)
        self.fail("it never came")

    def test_what_goes_there_and_what_comes_back(self):
        v = self.voice('a = np.concatenate([got["tokens"].ravel(), got["style"][0, :2], got["speed"]]).astype("<f4"); '
                       'say({"samples": len(a)}, a.tobytes())')
        self.until(lambda: v.worker)
        for _ in range(3):
            np.testing.assert_allclose(v.run(None, PHRASE)[0], [0, 5, 6, 7, 0, 0.5, 0.5, 0.9])

    def test_a_phrase_it_cannot_do_is_spoken_anyway_and_it_stays(self):
        v = self.voice('say({"refused": "out of memory"}) if got["tokens"].shape[1] > 5 else say({"samples": 1}, np.ones(1, "<f4").tobytes())')
        self.until(lambda: v.worker)
        first = v.worker
        self.assertEqual(v.run(None, {**PHRASE, "tokens": np.zeros((1, 9), np.int64)})[0].tolist(), [-1, -1, -1])
        self.assertEqual(v.run(None, PHRASE)[0].tolist(), [1])
        self.assertIs(v.worker, first)

    def test_whatever_goes_wrong_it_speaks_and_the_card_comes_back(self):
        for wrong in ("sys.exit(3)", 'say({"error": "CUDA"}); break', "time.sleep(60)", 'say(b"not json")', 'say({"samples": -5})',
                      'say({"samples": 10**12})', 'say({"samples": 5}, b"1234"); sys.exit()', 'say({"samples": "x"})'):
            with self.subTest(wrong):
                v = self.voice(wrong)
                self.until(lambda: v.worker)
                v.command = [sys.executable, "-c", FAKE % 'say({"samples": 1}, np.ones(1, "<f4").tobytes())']
                t = time.monotonic()
                self.assertEqual(v.run(None, PHRASE)[0].tolist(), [-1, -1, -1])
                self.assertLess(time.monotonic() - t, 10)   # (not the minute that one of them takes)
                self.until(lambda: v.worker)
                self.assertEqual(v.run(None, PHRASE)[0].tolist(), [1])
                v.close()

    def test_hearing_gets_the_card_first(self):
        hearing = []
        v = self.voice("pass", after=lambda: bool(hearing))
        time.sleep(0.4)
        self.assertIsNone(v.worker)
        self.assertEqual(v.run(None, PHRASE)[0].tolist(), [-1, -1, -1], "and Puck speaks meanwhile")
        hearing.append(True)
        self.until(lambda: v.worker)


class Cores(unittest.TestCase):
    def test_the_fast_ones_count(self):
        def machine(folder, cores):
            n = 0
            for khz, threads in cores:
                ids = list(range(n, n + threads))
                for i in ids:
                    cpu = Path(folder) / f"cpu{i}"
                    (cpu / "topology").mkdir(parents=True)
                    (cpu / "cpufreq").mkdir()
                    (cpu / "topology" / "thread_siblings_list").write_text(",".join(map(str, ids)) + "\n")
                    (cpu / "cpufreq" / "cpuinfo_max_freq").write_text(f"{khz}\n")
                n += threads
            return fast_cores(Path(folder))
        with TemporaryDirectory() as d:
            self.assertEqual(machine(d, [(4_600_000, 2)] * 8), 8)
        with TemporaryDirectory() as d:
            self.assertEqual(machine(d, [(4_700_000, 2)] * 4 + [(3_400_000, 1)] * 8), 4)
        with TemporaryDirectory() as d:   # the Tiiny box: four 1.8 GHz cores, the rest 2.2 to 2.6 GHz
            box = [(1_800_000, 1)] * 4 + [(2_200_000, 1)] * 2 + [(2_300_000, 1)] * 2 + \
                [(2_500_000, 1)] * 2 + [(2_600_000, 1)] * 2
            self.assertEqual(machine(d, box), 8)
        self.assertEqual(fast_cores(Path("/nowhere")), 4)


if __name__ == "__main__":
    unittest.main()


def _have_the_voice() -> bool:
    from puck_server import speech
    return (speech.MODELS_DIR / "kokoro-v1.0.onnx").exists() or (speech.MODELS_DIR / speech.VOICE_MODEL).exists()


@unittest.skipUnless(_have_the_voice(), "the voice's model (Kokoro) isn't in server/models here")
class TheNpuVoice(unittest.TestCase):
    """PUCK_VOICE_NPU: the Tiiny box's NPU speaks, with the processor's session behind it (server/box/kokoro)."""

    def voice_with(self, module_text):
        import os, sys
        from puck_server import speech
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        Path(d.name, "kokoro_npu.py").write_text(module_text)
        sys.modules.pop("kokoro_npu", None)
        self.addCleanup(sys.modules.pop, "kokoro_npu", None)
        with unittest.mock.patch.dict(os.environ, {"PUCK_VOICE_NPU": d.name}):
            return speech.TextToSpeech("af_heart", 1.0)

    def test_it_speaks_through_the_npu_when_it_starts(self):
        tts = self.voice_with(
            "class NpuVoice:\n"
            "    name = 'a stand-in NPU'\n"
            "    def __init__(self, session, root, front):\n"
            "        self.session, self.front, self.used = session, front, 0\n"
            "    def run(self, *a, **k):\n"
            "        self.used += 1\n"
            "        return self.session.run(*a, **k)\n"
            "    def get_inputs(self): return self.session.get_inputs()\n"
            "    def get_outputs(self): return self.session.get_outputs()\n")
        self.assertEqual(tts.kokoro.sess.name, "a stand-in NPU")
        self.assertEqual(tts.kokoro.sess.front, "fp32")
        self.assertGreater(len(tts.synthesize("Timer set.")), 0)
        self.assertGreater(tts.kokoro.sess.used, 0)

    def test_the_simulated_speaker_never_takes_the_npu(self):
        import os, sys
        from puck_server import speech
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        Path(d.name, "kokoro_npu.py").write_text("raise AssertionError('the NPU voice was loaded')\n")
        sys.modules.pop("kokoro_npu", None)
        with unittest.mock.patch.dict(os.environ, {"PUCK_VOICE_NPU": d.name}):
            tts = speech.TextToSpeech("af_heart", 1.0, npu=False)
        self.assertNotIn("kokoro_npu", sys.modules)
        self.assertGreater(len(tts.synthesize("Timer set.")), 0)

    def test_the_processor_speaks_when_it_cannot_start(self):
        with self.assertLogs("puck_server.speech", "WARNING") as logs:
            tts = self.voice_with("class NpuVoice:\n    def __init__(self, *a, **k): raise RuntimeError('no NPU here')\n")
        self.assertFalse(hasattr(tts.kokoro.sess, "name") and tts.kokoro.sess.name == "a stand-in NPU")
        self.assertTrue(any("no NPU here" in line for line in logs.output))
        self.assertGreater(len(tts.synthesize("Timer set.")), 0)
