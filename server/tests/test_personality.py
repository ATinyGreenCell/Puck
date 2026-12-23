"""Humor and honesty: said to Puck, kept, and in everything it says."""

import random
import tempfile
import types
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from puck_server import app as app_mod
from puck_server import brain as brain_mod
from puck_server import commands, personality, session as session_mod
from puck_server.personality import DEFAULT_MANNER, Personality
from puck_server.tiiny_brain import ANSWER_PROMPT, TiinyBrain


def tiiny(p: Personality | None) -> TiinyBrain:
    b = TiinyBrain(types.SimpleNamespace(tiiny_url="http://box", tiiny_model="tiiny/Qwen/Qwen4-35B-A3B"), None)
    b.personality = p
    return b


class Settings(unittest.TestCase):
    def test_defaults_change_nothing(self):
        # Before the settings existed, both prompts had exactly this line, and nothing else did.
        self.assertEqual(Personality().manner(), DEFAULT_MANNER)
        self.assertEqual(Personality().manner_brief(), "")
        self.assertIn(DEFAULT_MANNER, tiiny(None).system)
        self.assertEqual(tiiny(Personality()).system, tiiny(None).system)
        self.assertEqual(tiiny(Personality()).answer_prompt, ANSWER_PROMPT)

    def test_in_every_prompt(self):
        p = Personality(humor=75, honesty=90)
        b = tiiny(p)
        self.assertIn("Humor setting 75 percent: dry, deadpan wit", b.system)
        self.assertIn("Honesty setting 90 percent", b.system)
        self.assertIn("nothing you say is untrue", b.system, "candour, never untruth")
        self.assertNotIn(DEFAULT_MANNER, b.system)
        self.assertIn("Dry, deadpan wit is welcome in a short last line, never in the facts.", b.answer_prompt)
        claude = brain_mod.SYSTEM_PROMPT.format(lab="", manner=p.manner())
        self.assertIn("Humor setting 75 percent", claude)
        p.set(humor=0, honesty=100)
        self.assertIn("no jokes and no playfulness at all", b.system, "the next reply, without a restart")
        self.assertIn("no diplomatic filter", b.system)
        self.assertEqual(b.answer_prompt, f"{ANSWER_PROMPT} No jokes. No softening: unwelcome facts first.")
        p.set(honesty=20)
        self.assertIn("never in what is true", b.system)

    def test_kept_and_clamped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "personality.json"
            p = Personality.load(path)
            self.assertEqual((p.humor, p.honesty), (40, 80))
            self.assertEqual(p.set(humor=175, honesty=-5), (100, 0))
            self.assertEqual(p.set(humor="nonsense"), (100, 0))
            again = Personality.load(path)
            self.assertEqual((again.humor, again.honesty), (100, 0))
            path.write_text("{broken")
            self.assertEqual(Personality.load(path).humor, 40)

    def test_greetings_follow_humor(self):
        rng = random.Random(1)
        self.assertIn(Personality(humor=0, rng=rng).greeting(), personality.PLAIN_GREETINGS)
        self.assertIn(Personality(humor=40, rng=rng).greeting(), personality.GREETINGS)
        self.assertIn(Personality(humor=90, rng=rng).greeting(), personality.DRY_GREETINGS)
        for g in personality.ALL_GREETINGS:  # every greeting is known when it leaks into the mic
            self.assertTrue(session_mod._is_greeting_echo(g))

    def test_quips_only_when_funny_and_only_after_success(self):
        rng = random.Random(7)
        self.assertIsNone(Personality(humor=59, rng=rng).quip("timer"))
        high = Personality(humor=100, rng=rng)
        said = [high.quip("timer") for _ in range(400)]
        self.assertAlmostEqual(sum(q is not None for q in said) / 400, 0.5, delta=0.08)
        self.assertTrue(all(q in personality.QUIPS["timer"] for q in said if q))
        self.assertIsNone(high.quip(None))
        self.assertEqual(personality.quip_kind("timer_set"), "timer")
        self.assertIsNone(personality.quip_kind("stop"), "stopping a ringing timer stays plain")
        self.assertIsNone(personality.quip_kind("mic_calibrate"))
        self.assertTrue(personality.failed("Sorry, I couldn't set the timer."))
        self.assertFalse(personality.failed("Timer set for 5 minutes."))


class Said(unittest.TestCase):
    def test_phrasings(self):
        for text, kind, label, level in [("Set humor to 75 percent.", "persona_set", "humor", 75),
                                         ("Honesty setting 90.", "persona_set", "honesty", 90),
                                         ("Set humor to seventy five percent.", "persona_set", "humor", 75),
                                         ("No more jokes.", "persona_set", "humor", 0),
                                         ("Be a lot more serious.", "persona_step", "humor", -30),
                                         ("Be more blunt.", "persona_step", "honesty", 15),
                                         ("Be more tactful.", "persona_step", "honesty", -15),
                                         ("What are your settings?", "persona_ask", "", 0)]:
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.label.lower(), cmd.level), (kind, label, level))

    def test_lab_talk_isnt_it(self):
        for text in ("Set the incubator to 75.", "Is that honest?", "That's funny.", "Be careful.",
                     "What's the setting on the centrifuge?"):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertFalse(cmd is not None and cmd.kind.startswith("persona"), cmd)


class Answering(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.persona = Personality.load(Path(self.tmp.name) / "personality.json")
        self.persona.rng = random.Random(3)
        self.s = session_mod.Session.__new__(session_mod.Session)
        self.s.ctx = types.SimpleNamespace(personality=self.persona)
        self.s.conversation, self.s._utterance = brain_mod.Conversation(), ""

    def tearDown(self):
        self.tmp.cleanup()

    async def say(self, text):
        return [line async for line in self.s.run_command(commands.parse(text))]

    async def test_setting_it_by_voice(self):
        self.assertEqual(await self.say("Set humor to 75 percent"), ["Humor set to 75 percent. Dry, mostly."])
        self.assertEqual(await self.say("Honesty 90"), ["Honesty set to 90 percent."])
        self.assertEqual(await self.say("What are your settings?"), ["Humor 75 percent, honesty 90 percent."])
        self.assertEqual(await self.say("Be a bit more blunt"), ["Honesty set to 95 percent."])
        self.assertEqual(await self.say("No more jokes"), ["Humor set to 0 percent. No more jokes."])
        self.assertEqual(await self.say("Set honesty to 30 percent"),
                         ["Honesty set to 30 percent. I'll put things more gently, but every fact stays exact."])
        self.assertEqual(await self.say("Humor 150"), ["Settings go from zero to 100 percent."])

    async def test_quips_follow_confirmations(self):
        self.persona.set(humor=100)

        async def confirmed():
            yield "Timer set for 5 minutes."

        async def refused():
            yield "Sorry, I couldn't set the timer."

        timer = commands.parse("Set a timer for 5 minutes")
        seen = []
        for _ in range(60):
            seen.append([line async for line in self.s._with_quip(timer, confirmed())])
        self.assertTrue(all(lines[0] == "Timer set for 5 minutes." for lines in seen))
        self.assertTrue(any(len(lines) == 2 for lines in seen), "now and then a dry line after it")
        for _ in range(30):
            self.assertEqual([line async for line in self.s._with_quip(timer, refused())],
                             ["Sorry, I couldn't set the timer."])


class Endpoint(unittest.IsolatedAsyncioTestCase):
    async def test_set_from_the_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = web.Application()
            app["ctx"] = types.SimpleNamespace(personality=Personality.load(Path(tmp) / "p.json"))
            app.router.add_post("/puck/debug/personality", app_mod.personality_settings)
            async with TestClient(TestServer(app, host="127.0.0.1")) as client:
                h = {"X-Puck-Debug": "1", "Host": "127.0.0.1"}
                r = await client.post("/puck/debug/personality", json={"humor": 75, "honesty": 90}, headers=h)
                self.assertEqual(await r.json(), {"humor": 75, "honesty": 90})
                r = await client.post("/puck/debug/personality", json={}, headers=h)
                self.assertEqual(await r.json(), {"humor": 75, "honesty": 90})
                r = await client.post("/puck/debug/personality", json={"humor": 101}, headers=h)
                self.assertEqual(r.status, 400)
                r = await client.post("/puck/debug/personality", json={"humor": True}, headers=h)
                self.assertEqual(r.status, 400)
                r = await client.post("/puck/debug/personality", json={"humor": 5})
                self.assertEqual(r.status, 403, "debug only")


if __name__ == "__main__":
    unittest.main()
