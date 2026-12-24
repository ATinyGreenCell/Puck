"""Puck's voices: choosing one by voice, custom recipes, and every voice equally loud."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from puck_server import app as app_mod
from puck_server import brain, commands, session as session_mod, voices
from puck_server.speech import TextToSpeech, speech_level, tone

import quick

KOKORO = {"af_heart", "am_onyx", "am_michael", "bm_george", "am_puck", "bf_emma"}
TOOL = Path(__file__).resolve().parents[2] / "tools" / "puck-voice"
# What the voice tuner saves (voice-tuner/tuner.js, exported()): a recipe, and more that only its reader needs.
TUNED = {"format": "puck-voice", "version": 1, "name": "gravel", "about": "low and level", "engine": "kokoro-v1.0",
         "mix": {"am_onyx": 0.75, "bm_george": 0.25}, "speed": 0.9, "pitch": -1.5, "inflection": 0.8, "formant": -0.5,
         "highpass": 65, "eq": [{"f": 200, "g": 2, "w": 1}],
         "measured": {"text": "Timer set.", "pitch_hz": 81.2, "melody_semitones": 4.1, "words_per_second": 2.4, "seconds": 0.9},
         "made": {"with": "Puck voice tuner", "on": "2026-12-20"}, "apply": ["how to give it to Puck"]}


def book(tmp: str, **kw) -> voices.VoiceBook:
    default = voices.make("default", "af_heart", 1.05, builtin=True)
    return voices.VoiceBook(Path(tmp) / "voices.json", default, kokoro_ids=KOKORO, **kw)


class Recipes(unittest.TestCase):
    def test_blends_are_normalized_and_checked(self):
        v = voices.make("lab coat", {"am_onyx": 3, "bm_george": 1}, speed=0.8, known=KOKORO)
        self.assertEqual(v.mix, (("am_onyx", 0.75), ("bm_george", 0.25)))
        for bad, why in [({"zz_nope": 1}, "isn't one of Kokoro"), ({}, "one to four"),
                         ({"am_onyx": "loud"}, "weights"), ({"am_onyx": -1}, "one to four")]:
            with self.subTest(bad), self.assertRaisesRegex(ValueError, why):
                voices.make("x", bad, known=KOKORO)
        with self.assertRaisesRegex(ValueError, "speed"):
            voices.make("x", "am_onyx", speed=3, known=KOKORO)
        with self.assertRaisesRegex(ValueError, "eq bands"):
            voices.make("x", "am_onyx", eq=[{"f": 100, "g": 40}], known=KOKORO)
        with self.assertRaisesRegex(ValueError, "name"):
            voices.make("../etc", "am_onyx", known=KOKORO)

    def test_a_pitch_an_inflection_and_a_formant_of_its_own(self):
        v = voices.make("lab coat", "am_onyx", pitch=-2.5, inflection=0.6, formant=1, known=KOKORO)
        self.assertEqual((v.pitch, v.inflection, v.formant), (-2.5, 0.6, 1.0))
        self.assertEqual({k: v.recipe()[k] for k in ("pitch", "inflection", "formant")},
                         {"pitch": -2.5, "inflection": 0.6, "formant": 1.0})
        plain = voices.make("x", "am_onyx", known=KOKORO)
        self.assertEqual((plain.pitch, plain.inflection, plain.formant), (0.0, 1.0, 0.0), "a voice as it is")
        self.assertNotEqual(v, voices.make("lab coat", "am_onyx", known=KOKORO), "another voice, not the same one")
        for ends in (dict(pitch=12, formant=4, inflection=2.5), dict(pitch=-12, formant=-4, inflection=0)):
            voices.make("x", "am_onyx", known=KOKORO, **ends)
        for bad, why in [(dict(pitch=12.5), "pitch is"), (dict(pitch=-13), "pitch is"), (dict(formant=4.5), "formant is"),
                         (dict(formant=-5), "formant is"), (dict(inflection=-0.1), "inflection is"),
                         (dict(inflection=2.6), "inflection is"), (dict(pitch="high"), "are numbers"),
                         (dict(inflection=True), "are numbers"), (dict(formant=float("nan")), "finite"),
                         (dict(pitch=float("inf")), "finite")]:
            with self.subTest(bad), self.assertRaisesRegex(ValueError, why):
                voices.make("x", "am_onyx", known=KOKORO, **bad)

    def test_a_recipe_as_it_is_written_down(self):
        v = voices.from_recipe("gravel", TUNED, known=KOKORO)
        self.assertEqual((v.name, v.mix, v.speed, v.pitch, v.inflection, v.formant, v.highpass, v.eq, v.about),
                         ("gravel", (("am_onyx", 0.75), ("bm_george", 0.25)), 0.9, -1.5, 0.8, -0.5, 65.0,
                          ((200.0, 2.0, 1.0),), "low and level"))
        self.assertEqual(voices.from_recipe("again", v.recipe(), known=KOKORO).recipe(), {**v.recipe(), "name": "again"},
                         "what a voice writes down is what it reads back")
        old = voices.from_recipe("old", {"mix": {"am_onyx": 1}, "speed": 0.8}, known=KOKORO)   # a file from before 1.16
        self.assertEqual((old.pitch, old.inflection, old.formant, old.speed), (0.0, 1.0, 0.0, 0.8))
        nothing = voices.from_recipe("x", {"mix": {"am_onyx": 1}, "pitch": None, "inflection": None, "formant": None},
                                     known=KOKORO)
        self.assertEqual((nothing.pitch, nothing.inflection, nothing.formant), (0.0, 1.0, 0.0))
        for bad, why in [({**TUNED, "engine": "another-tts-9"}, "for the model 'another-tts-9'"), (["am_onyx"], "JSON object"),
                         ("am_onyx", "JSON object"), ({"speed": 1}, "mix"), ({**TUNED, "pitch": 40}, "pitch is"),
                         ({**TUNED, "mix": {"zz_nope": 1}}, "isn't one of Kokoro")]:
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                voices.from_recipe("x", bad, known=KOKORO)

    def test_presets_hold_their_targets(self):
        # Measured against target profiles (2026-12-13): blends, not shifted pitch.
        self.assertEqual(voices.PRESETS["tars"].mix, (("am_onyx", 0.75), ("bm_george", 0.25)))
        self.assertEqual(voices.PRESETS["case"].mix, (("am_michael", 0.8), ("am_onyx", 0.2)))


class Book(unittest.TestCase):
    def test_finding_a_voice_by_what_was_said(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = book(tmp)
            for said, name in [("TARS", "tars"), ("tars", "tars"), ("t a r s", "tars"), ("Case", "case"),
                               ("Chase from Interstellar", "case"), ("Michael's", "am_michael"),
                               ("onyx", "am_onyx"), ("the normal", "default"), ("usual", "default"),
                               ("puck", "am_puck")]:
                with self.subTest(said):
                    self.assertEqual(b.find(said).name, name)
            self.assertIsNone(b.find("a pirate"))

    def test_the_choice_lasts(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = book(tmp)
            self.assertEqual(b.now().name, "default")
            b.choose("tars")
            b.set_speed("tars", 0.9)
            again = book(tmp)
            self.assertEqual(again.now().name, "tars")
            self.assertEqual(again.now().speed, 0.9, "the pace chosen for it")
            self.assertEqual(again.get("case").speed, 0.77, "others keep theirs")

    def test_custom_voices(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = book(tmp)
            b.put(voices.make("gravel", {"am_onyx": 1, "bm_george": 1}, speed=0.8, about="rough", known=KOKORO))
            b.choose("gravel")
            self.assertEqual(book(tmp).now().about, "rough")
            for taken in ("tars", "default", "onyx", "am_onyx"):
                with self.subTest(taken), self.assertRaisesRegex(ValueError, "taken"):
                    b.put(voices.make(taken if "_" not in taken else "x", "am_onyx", known=KOKORO)
                          if "_" not in taken else voices.Voice(name=taken, mix=(("am_onyx", 1.0),)))
            b.put(voices.from_recipe("low", TUNED, known=KOKORO))
            kept = book(tmp).get("low")
            self.assertEqual((kept.pitch, kept.inflection, kept.formant, kept.about), (-1.5, 0.8, -0.5, "low and level"))
            self.assertTrue(b.remove("gravel"))
            self.assertEqual(b.current, "default", "removing the voice in use goes back to the default")
            self.assertFalse(b.remove("tars"), "presets stay")

    def test_a_broken_file_is_set_aside(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "voices.json").write_text("{not json")
            self.assertEqual(book(tmp).now().name, "default")
            self.assertTrue((Path(tmp) / "voices.broken.json").exists())
            (Path(tmp) / "voices.json").write_text(json.dumps(
                {"current": "ghost", "voices": {"bad": {"mix": {"zz_x": 1}}, "ok": {"mix": {"am_onyx": 1}}}}))
            b = book(tmp)
            self.assertEqual((b.now().name, sorted(b.custom)), ("default", ["ok"]))


class Sound(unittest.TestCase):
    def test_tone(self):
        rate = 24000
        t = np.arange(rate) / rate
        x = (0.3 * np.sin(2 * np.pi * 60 * t) + 0.3 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
        self.assertIs(tone(x, rate), x, "no tone: untouched")
        spec = lambda y: np.abs(np.fft.rfft(y))
        y = tone(x, rate, highpass=120, eq=[(1000, 6, 1.0)])
        self.assertLess(spec(y)[60] / spec(x)[60], 0.3)
        self.assertAlmostEqual(20 * np.log10(spec(y)[1000] / spec(x)[1000]), 6.0, delta=0.2)
        self.assertIsNone(speech_level(np.zeros(100, np.float32)))

    def test_every_voice_as_loud_as_the_default(self):
        class FakeKokoro:  # a voice's "style" is just how loud it speaks
            def get_voice_style(self, name):
                return np.full(4, {"af_heart": 0.3, "am_onyx": 0.1, "bm_george": 0.15, "am_michael": 0.003}[name],
                               np.float32)

            def create(self, text, voice, speed, lang):
                amp = self.get_voice_style(voice)[0] if isinstance(voice, str) else float(voice[0])
                n = int(24000 * len(text) / 30 / speed)
                return amp * np.sin(2 * np.pi * 150 * np.arange(n) / 24000), 24000

        tts = TextToSpeech.__new__(TextToSpeech)
        tts.kokoro, tts.voice, tts.speed = FakeKokoro(), "af_heart", 1.05
        tts._active, tts._gains, tts._level_target = None, {}, None
        default = speech_level(tts.render("A sentence to measure.").astype(np.float32) / 32767)
        for mix in ({"am_onyx": 1}, {"am_onyx": 0.5, "bm_george": 0.5}):
            tts.use(voices.make("v", mix, speed=0.8, known=KOKORO))
            got = speech_level(tts.render("A sentence to measure.").astype(np.float32) / 32767)
            with self.subTest(mix):
                self.assertAlmostEqual(got, default, delta=0.5)
        # A voice 40 dB down is raised 12 dB and no more: a bad measurement can't blast the speaker.
        tts.use(voices.make("v", {"am_michael": 1}, known=KOKORO))
        got = speech_level(tts.render("A sentence to measure.").astype(np.float32) / 32767)
        self.assertAlmostEqual(got, default - 40 + 12, delta=0.5)


class Asking(unittest.TestCase):
    def test_said_to_puck(self):
        for text, kind, label in [("Change your voice to TARS.", "voice_set", "TARS"),
                                  ("Sound like Chase from Interstellar.", "voice_set", "Chase from Interstellar"),
                                  ("Use Michael's voice.", "voice_set", "Michael"),
                                  ("Go back to your normal voice.", "voice_set", "default"),
                                  ("What voices do you have?", "voice_list", ""),
                                  ("What voice is this?", "voice_ask", ""),
                                  ("Speak slower.", "voice_speed", "")]:
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.label), (kind, label))

    def test_lab_talk_is_not_about_its_voice(self):
        for text in ("Change the buffer to TAE.", "Use the vortex.", "Talk to me.", "Slow down the centrifuge.",
                     "Speed up the PCR.", "The voice on the radio said rain.", "What voice model are you using?"):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertFalse(cmd is not None and cmd.kind.startswith("voice"), cmd)


class Answering(quick.Case):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.book = book(self.tmp.name)
        self.chosen = []
        ctx = types.SimpleNamespace(voices=self.book, settings=types.SimpleNamespace(about="I'm Puck."))

        async def set_voice(name):
            self.chosen.append(name)
            return self.book.choose(name)

        async def set_voice_speed(factor=1.0, percent=None):
            before = self.book.now()
            target = self.book.base_speed(before.name) * percent / 100 if percent is not None else before.speed * factor
            self.book.set_speed(before.name, target)
            return self.book.now(), self.book.now().speed != before.speed

        ctx.set_voice, ctx.set_voice_speed = set_voice, set_voice_speed
        self.s = session_mod.Session.__new__(session_mod.Session)
        self.s.ctx, self.s.conversation, self.s._utterance = ctx, brain.Conversation(), ""

    def tearDown(self):
        self.tmp.cleanup()

    async def say(self, text):
        return [line async for line in self.s.run_command(commands.parse(text))]

    async def test_speed_with_amounts_is_kept(self):
        # "...but double the speed" went to the model, which said it couldn't (2026-12-13).
        self.assertEqual(await self.say("Change your voice to CASE"), ["Okay. This is the CASE voice."])
        self.assertEqual(await self.say("Double your speed"), ["Okay, speed 200 percent."])
        self.assertAlmostEqual(self.book.now().speed, 1.54)
        self.assertEqual(book(self.tmp.name).get("case").speed, 1.54, "kept across restarts")
        self.assertEqual(await self.say("Double your speed"), ["Okay, speed 260 percent."], "Kokoro's limit: 2.0")
        self.assertEqual(await self.say("Talk faster"), ["That's as fast as I go."])
        self.assertEqual(await self.say("Set your speaking speed to 150 percent"), ["Okay, speed 150 percent."])
        self.assertEqual(await self.say("What voice is this?"),
                         ["This is the CASE voice: soft-spoken and level. At 150 percent speed."])
        self.assertEqual(await self.say("Normal speed"), ["Okay, my normal speed."])
        self.assertNotIn("case", book(self.tmp.name).speed, "its own pace again: nothing kept")
        self.assertEqual(await self.say("Change your voice to TARS"), ["Okay. This is the TARS voice."])
        self.assertEqual(await self.say("Half speed"), ["Okay, speed 69 percent."], "Kokoro's limit: 0.5")

    def test_speed_phrasings(self):
        for text, level, change in [("Double the speed.", 1.0, True), ("Talk twice as fast.", 1.0, True),
                                    ("Half speed.", -0.5, True), ("Talk 50 percent faster.", 0.5, True),
                                    ("Set your speaking speed to 150 percent.", 150, False),
                                    ("Speaking speed 1.5.", 150, False), ("Normal speed.", 100, False)]:
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.level, cmd.change), ("voice_speed", level, change))
        for text in ("Speed up the centrifuge.", "Set the speed to 300.", "Double the volume.",
                     "What speed should I spin at?"):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertFalse(cmd is not None and cmd.kind == "voice_speed", cmd)

    async def test_changing_voice(self):
        self.assertEqual(await self.say("Change your voice to TARS"), ["Okay. This is the TARS voice."])
        self.assertEqual(self.chosen, ["tars"])
        self.assertEqual(await self.say("What voice is this?"), ["This is the TARS voice: deep, dry and deadpan."])
        self.assertEqual(await self.say("Speak slower"), ["Okay, speed 90 percent."])
        self.assertAlmostEqual(self.book.now().speed, 0.65, places=2)
        self.assertIn("Right now I'm speaking as the TARS voice.", (await self.say("What model are you running?"))[0])
        self.assertEqual(await self.say("Go back to your normal voice"), ["Okay, my usual voice again."])
        (said,) = await self.say("Talk like a pirate")
        self.assertTrue(said.startswith("I don't have a voice called a pirate. I can be TARS or CASE"), said)
        (said,) = await self.say("What voices do you have?")
        self.assertIn("I can be TARS or CASE", said)


@unittest.skipUnless(TOOL.exists(), "tools/ isn't here (Puck's box has the server alone)")
class DesignTool(quick.Case):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.book = book(self.tmp.name)
        self.previews, self.used = [], []

        async def preview_voice(voice, text):
            self.previews.append((voice, text))
            return b"RIFF....WAVE"

        async def set_voice(name):
            self.used.append(name)
            return self.book.choose(name)

        async def set_voice_speed(factor=1.0, percent=None):
            before = self.book.now()
            self.book.set_speed(before.name, self.book.base_speed(before.name) * percent / 100)
            return self.book.now(), True

        app = web.Application()
        app["ctx"] = types.SimpleNamespace(voices=self.book, preview_voice=preview_voice, set_voice=set_voice,
                                           set_voice_speed=set_voice_speed)
        for path, handler in [("", app_mod.voices_list), ("/try", app_mod.voices_try), ("/save", app_mod.voices_save),
                              ("/use", app_mod.voices_use), ("/remove", app_mod.voices_remove),
                              ("/speed", app_mod.voices_speed)]:
            app.router.add_post(f"/puck/debug/voices{path}", handler)
        self.client = TestClient(TestServer(app, host="127.0.0.1"))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def post(self, path, body, debug=True):
        headers = {"X-Puck-Debug": "1", "Host": "127.0.0.1"} if debug else {}
        return await self.client.post(f"/puck/debug/voices{path}", json=body, headers=headers)

    async def test_design_then_use(self):
        r = await self.post("/try", {"mix": {"am_onyx": 1, "bm_george": 1}, "speed": 0.8, "text": "Hello."})
        self.assertEqual((r.status, await r.read()), (200, b"RIFF....WAVE"))
        self.assertEqual(self.previews[0][0].mix, (("am_onyx", 0.5), ("bm_george", 0.5)))
        self.assertEqual(self.book.current, "default", "trying changes nothing")
        r = await self.post("/save", {"name": "Gravel", "mix": {"am_onyx": 1}, "about": "rough"})
        self.assertEqual((r.status, (await r.json())["name"]), (200, "gravel"))
        r = await self.post("/use", {"name": "gravel"})
        self.assertEqual((r.status, self.used), (200, ["gravel"]))
        r = await self.post("/remove", {"name": "gravel"})
        self.assertEqual(((await r.json())["current"], self.used[-1]), ("default", "default"))
        r = await self.post("", {})
        self.assertEqual([v["name"] for v in (await r.json())["voices"]], ["default", "tars", "case"])

    async def test_the_voice_itself_from_the_tool(self):
        r = await self.post("/try", {"mix": {"am_onyx": 1}, "pitch": -3, "inflection": 0.5, "formant": 2, "text": "Hello."})
        self.assertEqual(r.status, 200)
        tried = self.previews[-1][0]
        self.assertEqual((tried.pitch, tried.inflection, tried.formant), (-3.0, 0.5, 2.0))
        r = await self.post("/save", TUNED)
        self.assertEqual({k: (await r.json())[k] for k in ("name", "pitch", "inflection", "formant")},
                         {"name": "gravel", "pitch": -1.5, "inflection": 0.8, "formant": -0.5})
        self.assertEqual(self.book.get("gravel").about, "low and level")
        self.assertEqual((await self.post("/try", {"mix": {"am_onyx": 1}, "pitch": 40})).status, 400)
        r = await self.post("/save", {**TUNED, "name": "other", "engine": "another-tts-9"})
        self.assertEqual((r.status, "another-tts-9" in await r.text()), (400, True))
        r = await self.post("", {})
        listed = {v["name"]: v for v in (await r.json())["voices"]}
        self.assertEqual((listed["gravel"]["pitch"], listed["tars"]["pitch"], listed["tars"]["inflection"]), (-1.5, 0.0, 1.0))

    async def tool(self, *args, stdin: str | None = None):
        """tools/puck-voice, against this test's server: (exit code, what it said, what it complained of)."""
        env = {**os.environ, "PUCK_SERVER": "localhost", "PUCK_PORT": str(self.client.server.port),
               "PUCK_CONFIG": self.tmp.name, "TMPDIR": self.tmp.name}   # (where it puts the sound it tried)
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(TOOL), *args, env=env, stdin=asyncio.subprocess.PIPE if stdin is not None else None,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(stdin.encode() if stdin is not None else None), 60)
        return proc.returncode, out.decode(), err.decode()

    async def test_applying_what_the_tuner_saved(self):
        saved = Path(self.tmp.name, "gravel.json")
        saved.write_text(json.dumps(TUNED))
        code, out, err = await self.tool("apply", str(saved))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("kept gravel (pitch -1.5, formant -0.5, inflection 0.8)", out)
        self.assertIn("Puck now speaks as gravel", out)
        self.assertEqual((self.used, self.book.get("gravel").pitch), (["gravel"], -1.5))
        code, out, err = await self.tool("apply", "-", "--name", "second one", "--keep", stdin=json.dumps(TUNED))
        self.assertEqual((code, self.used, self.book.get("second one").inflection), (0, ["gravel"], 0.8), err)
        self.assertIn('change your voice to second one', out)
        code, out, _ = await self.tool()
        self.assertEqual(code, 0)
        self.assertRegex(out, r"second one\s+am_onyx 0.75 \+ bm_george 0.25, speed 0.9, pitch -1.5, formant -0.5, inflection 0.8")
        self.assertRegex(out, r"tars\s+am_onyx 0.75 \+ bm_george 0.25, speed 0.72, highpass", "nothing said of what a voice doesn't have")
        code, _, _ = await self.tool("try", "--mix", "am_onyx:1", "--pitch", "-4", "--inflection", "0.3", "--formant", "1.5",
                                     "--no-play", "Hello.")
        tried = self.previews[-1][0]
        self.assertEqual((code, tried.pitch, tried.inflection, tried.formant), (0, -4.0, 0.3, 1.5))

    async def test_what_the_tool_will_not_apply(self):
        nameless = Path(self.tmp.name, "nameless.json")
        nameless.write_text(json.dumps({k: v for k, v in TUNED.items() if k != "name"}))
        broken = Path(self.tmp.name, "broken.json")
        broken.write_text("{not json")
        other = Path(self.tmp.name, "other.json")
        other.write_text(json.dumps({**TUNED, "engine": "another-tts-9"}))
        for args, stdin, why in [(("apply", str(nameless)), None, "no name"), (("apply", str(broken)), None, "isn't JSON"),
                                 (("apply", str(Path(self.tmp.name, "missing.json"))), None, "can't read"),
                                 (("apply", "-"), "[1, 2]", "isn't a voice"), (("apply", str(other)), None, "another-tts-9"),
                                 (("apply", "-", "--name", "tars"), json.dumps(TUNED), "taken")]:
            with self.subTest(why):
                code, out, err = await self.tool(*args, stdin=stdin)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(why, err)
        self.assertEqual((self.used, sorted(self.book.custom)), ([], []), "and Puck's voice is as it was")

    async def test_an_older_puck_is_told_apart(self):
        # Before 1.16 the server kept such a voice and dropped what it didn't know, without a word.
        before = lambda v: {k: x for k, x in voices.asdict(v).items() if k not in ("pitch", "inflection", "formant", "builtin")}
        with mock.patch.object(voices.Voice, "recipe", lambda v: {**before(v), "mix": dict(v.mix), "eq": []}):
            code, out, err = await self.tool("apply", "-", stdin=json.dumps(TUNED))
        self.assertEqual(code, 0)
        self.assertIn("kept gravel", out)
        self.assertNotIn("pitch", out)
        self.assertIn("doesn't know pitch, formant, inflection: it is older than 1.16", err)

    def test_where_the_tool_looks_for_puck(self):
        loader = importlib.machinery.SourceFileLoader("puck_voice_tool", str(TOOL))
        tool = importlib.util.module_from_spec(importlib.util.spec_from_loader("puck_voice_tool", loader))
        loader.exec_module(tool)
        ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(tool, "CONFIG", Path(tmp)):
            clean = {k: v for k, v in os.environ.items() if k not in ("PUCK_SERVER", "BOX", "BOX_SSH_PORT")}
            with mock.patch.dict(os.environ, clean, clear=True):
                self.assertIsNone(tool.server(), "nothing says otherwise: this machine")
                Path(tmp, "box").write_text("# where Puck is\nBOX=someone@192.0.2.7\nBOX_SSH_PORT='2222'\n\nnot a setting\n")
                self.assertEqual(tool.box(), {"BOX": "someone@192.0.2.7", "BOX_SSH_PORT": "2222"})
                self.assertEqual(tool.server(), [*ssh, "-p", "2222", "someone@192.0.2.7"])
                with mock.patch.dict(os.environ, {"BOX": "other@192.0.2.9"}):
                    self.assertEqual(tool.server(), [*ssh, "-p", "2222", "other@192.0.2.9"], "the environment's first")
                with mock.patch.dict(os.environ, {"PUCK_SERVER": "elsewhere"}):
                    self.assertEqual(tool.server(), [*ssh, "elsewhere"])
                with mock.patch.dict(os.environ, {"PUCK_SERVER": "localhost"}):
                    self.assertIsNone(tool.server())

    async def test_speed_from_the_tool(self):
        await self.post("/use", {"name": "case"})
        r = await self.post("/speed", {"percent": 121})
        self.assertEqual(await r.json(), {"voice": "case", "speed": 0.932, "percent": 121})
        self.assertEqual(book(self.tmp.name).get("case").speed, 0.932, "kept")
        for bad in (5, 500, "fast", True):
            with self.subTest(bad):
                self.assertEqual((await self.post("/speed", {"percent": bad})).status, 400)

    async def test_refused(self):
        self.assertEqual((await self.post("", {}, debug=False)).status, 403, "debug only")
        self.assertEqual((await self.post("/save", {"name": "tars", "mix": {"am_onyx": 1}})).status, 400)
        self.assertEqual((await self.post("/try", {"mix": {"zz_bad": 1}})).status, 400)
        self.assertEqual((await self.post("/use", {"name": "nobody"})).status, 404)


if __name__ == "__main__":
    unittest.main()
