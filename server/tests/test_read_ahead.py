"""The box reads ahead what the next question's prompt will begin with, so that its first word doesn't wait
for 1,300 tokens to be read again. That only works while every prompt begins, to the letter, with what was
read ahead, and goes on where an answer would begin: one changed word near the top and nothing is gained,
silently. So that is what is checked here, over whole conversations."""

import asyncio
import json
import time
import types
import unittest
from unittest import mock

import quick
import test_brain
from test_brain import chunk
from test_lookup import ECLIPSE

from puck_server import bodies, brain, health, memory, tiiny_brain
from puck_server.brain import Conversation
from puck_server.lookup import SearchFailed
from puck_server.tiiny_brain import OPENING, TiinyBrain


class Reads(test_brain.Brain):
    for _name in [n for n in dir(test_brain.Brain) if n.startswith("test_")]:  # those run over there
        locals()[_name] = None
    del _name

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.known: list = []
        patch = mock.patch.object(memory, "relevant", lambda question, loosely=False: self.known)
        patch.start()
        self.addCleanup(patch.stop)

    def sent(self):
        return self.bridge.requests[-1]["messages"]

    async def read_ahead(self):
        self.brain._read = (float("-inf"), [])
        await self.brain.warm(self.convo)
        request = self.bridge.requests[-1]
        self.assertEqual(request["options"]["num_predict"], 1)
        self.assertEqual(request["messages"][-1]["role"], "user", "a prompt ends where an answer begins")
        return request["messages"]

    def goes_on_from(self, read, prompt, why=""):
        self.assertEqual(prompt[: len(read)], read, f"{why}: the box has to read everything again")
        self.assertEqual(prompt[len(read)]["role"], "assistant", why)

    async def turn(self, question, answer="It is. "):
        self.bridge.lines = [chunk(answer), chunk("", True, "stop")]
        said = [s async for s in self.brain.reply(self.convo, question)]
        self.assertTrue(said)
        return self.sent()


class WhatWasReadIsHowThePromptBegins(Reads):
    async def test_the_first_question_of_all(self):
        read = await self.read_ahead()
        self.assertEqual([m["role"] for m in read], ["system"] + ["user", "assistant"] * (len(OPENING) - 1) + ["user"])
        prompt = await self.turn("Why does agarose melt?")
        self.goes_on_from(read, prompt)
        self.assertEqual(len(prompt), len(read) + 2, "nothing else in front of it")

    async def test_a_question_about_the_conversation_is_told_what_was_said_in_it(self):
        """It said they had asked about EDTA and the capital of Japan. Without those in front the box read it all again, 3 s:
        now they stay, and what they did say stands in a list (bench/20261231-reasoning/recall.py)."""
        read = await self.read_ahead()
        prompt = await self.turn("What did I ask you before?")
        self.goes_on_from(read, prompt)
        self.assertIn(tiiny_brain.NOTHING_SO_FAR, prompt[-2]["content"])
        await self.turn("How do tomatoes root?")
        for question in ("Can you recap our conversation?", "What was the first thing I asked you?"):
            read = await self.read_ahead()
            prompt = await self.turn(question)
            self.goes_on_from(read, prompt)
            self.assertIn('1. "What did I ask you before?"\n2. "How do tomatoes root?"\n', prompt[-2]["content"])
            self.assertNotIn("EDTA", prompt[-2]["content"])
            self.assertEqual(prompt[-1]["content"], question)
        self.assertNotIn("practice", " ".join(m["content"] for m in self.convo.messages))

    async def test_and_of_what_came_before_that(self):
        for i in range(10):
            await self.turn(f"Question {i} about the gel?")
        listed = (await self.turn("What did I ask you first?"))[-2:]
        self.assertIn("since that reminder", listed[0]["content"])
        self.assertNotIn("Question 0 ", listed[0]["content"])
        self.assertIn("They said: Question 0 about the gel?", "".join(m["content"] for m in self.sent() if "Earlier in this" in m["content"]))
        convo = brain.Conversation()
        convo.messages = [{"role": "user", "content": "I put " + "a drop of water and " * 30 + "salt in it."}, {"role": "assistant", "content": "Noted."},
                          {"role": "user", "content": "What did I say?"}]
        self.assertRegex(self.brain._said_so_far(convo), r'1\. "I put a drop of .{150,190} \.\.\."\nNothing else')

    async def test_every_question_of_a_long_conversation(self):
        """Past the six exchanges that go along word for word, the oldest goes with every question."""
        for i in range(10):
            read = await self.read_ahead()
            self.goes_on_from(read, await self.turn(f"Question {i} about the gel?"), f"question {i}")

    async def test_what_goes_with_one_question_only_stays_out_of_what_is_read(self):
        for i in range(9):   # long enough for exchanges older than the window
            self.convo.wearer = f"From their watch: {1000 + i * 37} steps today, heart rate {60 + i}."
            self.known = [memory.Fact("Compares IAA and IBA on tomato", "2026-12-15")] if i % 2 else []
            read = await self.read_ahead()
            prompt = await self.turn(f"Is the ampicillin on tomato number {i} bad for my heart?")
            self.goes_on_from(read, prompt, f"question {i}")
            self.assertIn(self.convo.wearer, [m["content"] for m in prompt])
        self.assertTrue(any("Earlier in this conversation" in m["content"] for m in prompt))

    async def test_after_commands_in_between(self):
        await self.turn("Why is my gel smiling?")
        self.convo.messages += [{"role": "user", "content": "Set a timer for five minutes."},
                                {"role": "assistant", "content": "Timer set for 5 minutes."}]
        read = await self.read_ahead()
        self.goes_on_from(read, await self.turn("And if I run it colder?"))

    async def test_after_a_lookup_while_its_pages_are_shown_and_once_they_are_not(self):
        class Web:
            async def search(self, query):
                return ECLIPSE

            async def close(self):
                pass
        self.brain.web = Web()
        self.bridge.lines = [chunk("It's on February 6, 2027, per NASA. "), chunk("", True, "stop")]
        self.assertTrue([s async for s in self.brain.look_up(self.convo, "Look up the next eclipse", "next eclipse")])
        for i, shown in enumerate((True, False, False)):
            read = await self.read_ahead()
            prompt = await self.turn(f"Where will it be visible, part {i}?")
            self.goes_on_from(read, prompt, f"follow-up {i}")
            self.assertEqual(any("Web search results" in m["content"] for m in prompt), shown)

    async def test_after_a_quiet_spell_the_old_talk_is_gone_from_both(self):
        await self.turn("Why is my gel smiling?")
        for m in self.convo.messages:
            m["at"] = time.time() - 3 * brain.TOPIC_GAP_S
        read = await self.read_ahead()
        self.assertEqual(len(read), 2 * len(OPENING), "only the opening")
        self.goes_on_from(read, await self.turn("What is a T-DNA border?"))

    async def test_what_that_is_never_comes_from_the_opening(self):
        """With nothing said before it, "why does that work" was about the EDTA of the practice."""
        async def words(said, *before, wrote="SEARCH: why EDTA inhibits nuclease activity"):
            convo = brain.Conversation()
            convo.messages = [*({"role": r, "content": c} for r, c in before), {"role": "user", "content": said}]
            self.bridge.lines = [chunk(wrote), chunk("", True, "stop")]
            return await self.brain._search_words(convo, unasked=True)
        self.assertEqual(await words("Why does that work?"), "")
        self.assertIn(tiiny_brain.NOTHING_BEFORE, self.sent()[-1]["content"])
        self.assertTrue(await words("Why do we add EDTA to a miniprep buffer?"))
        self.assertTrue(await words("Why does that work?", ("user", "TE keeps DNA for years."), ("assistant", "It does.")))
        self.assertIn("TE keeps DNA for years.", self.sent()[-1]["content"])

    async def test_words_for_a_search_are_asked_for_behind_what_was_read(self):
        """"Why does agarose melt?" took two seconds to "Searching online.": the box read all of it again."""
        await self.turn("How do tomatoes root?")
        read = await self.read_ahead()
        self.bridge.lines = [chunk("SEARCH: why agarose melts"), chunk("", True, "stop")]
        self.assertEqual(await self.brain._search_words(self.convo.asked({"role": "user", "content": "Why does agarose melt?"}), unasked=True), "why agarose melts")
        self.goes_on_from(read, self.sent())

    async def test_how_they_are_goes_along_only_where_it_matters(self):
        self.convo.wearer = "From their watch: heart rate 91."
        self.assertNotIn(self.convo.wearer, [m["content"] for m in await self.turn("Why does agarose melt?")])
        self.assertIn(self.convo.wearer, [m["content"] for m in await self.turn("Am I okay? My heart is racing.")])

    def test_the_opening_is_for_every_body_and_says_what_stays_the_same(self):
        watch = bodies.Body(kind="watch", model="Pixel Watch 4", readings={"heart_rate": 80, "steps_today": 12})
        before = bodies.prompt_line(watch)
        watch.readings = {"heart_rate": 91, "steps_today": 3456, "moving": True}
        self.assertEqual(bodies.prompt_line(watch), before)


class BehindTheScenes(Reads):
    async def test_the_last_one_wins_and_one_at_a_time(self):
        first, second, third = Conversation(), Conversation(), Conversation()
        for convo, text in ((first, "one"), (second, "two"), (third, "three")):
            convo.messages = [{"role": "user", "content": text}, {"role": "assistant", "content": "Yes."}]
        for convo in (first, second, third):
            self.brain.get_ready(convo)
        await asyncio.wait_for(self.brain._reading, 5)
        read = [r["messages"][-1]["content"] for r in self.bridge.requests]
        self.assertEqual(read, ["three"], "asked three times before it could begin: only the latest counts")

    async def test_not_twice_in_a_row_but_again_after_anything_else(self):
        await self.brain.warm(self.convo)
        await self.brain.warm(self.convo)
        self.assertEqual(len(self.bridge.requests), 1)
        self.bridge.extract = {"applies": False}
        await self.brain._extract("dilution", "Dilute it", [])   # another prompt: the box has forgotten
        await self.brain.warm(self.convo)
        self.assertEqual(len(self.bridge.requests), 3)

    async def test_a_box_that_is_off_is_no_trouble(self):
        self.bridge.status = 500
        await self.brain.warm(self.convo)
        await self.server.close()
        await self.brain.warm(self.convo)
        self.assertIsNotNone(self.brain.last_failure_at, "and \"is anything not working?\" knows of it")

    async def test_while_it_waits_for_the_box_that_can_be_told(self):
        """...by "is anything not working?" (health.py): a box that takes the call and says nothing isn't working."""
        self.brain.get_ready(self.convo)
        await asyncio.sleep(0)
        self.assertIsNotNone(self.brain.waiting_since)
        await asyncio.wait_for(self.brain._reading, 5)
        self.assertIsNone(self.brain.waiting_since)
        self.assertIsNotNone(self.brain.last_worked_at)

    async def test_a_calculator_s_numbers_and_a_skill_s_question_are_answers_too(self):
        """...after which nothing may say that the brain isn't working (health.py)."""
        self.bridge.extract, self.bridge.lines = {"applies": False}, [chunk("Because.", done=True)]
        for ask in (lambda: self.brain._extract("dilution", "Dilute it", []),
                    lambda: self.brain.one_off("Be short.", "Why?")):
            self.bridge.status = 500
            await self.brain.warm(self.convo)
            self.assertFalse(health.server_checks(types.SimpleNamespace(brain=self.brain))["brain"])
            self.bridge.status = 200
            await ask()
            self.assertTrue(health.server_checks(types.SimpleNamespace(brain=self.brain))["brain"])

    async def kept(self, convo=None):
        self.brain.keep_read(convo or self.convo)
        if self.brain._reading is not None:
            await asyncio.wait_for(self.brain._reading, 5)
        return len(self.bridge.requests)

    async def test_between_conversations_the_next_one_s_beginning_stays_read(self):
        """40 of 66 conversations began with the box reading everything again, 2 s (2026-12-20 to 24)."""
        self.assertEqual(await self.kept(), 1)
        self.assertEqual(await self.kept(), 1, "still there: nothing is asked")
        self.bridge.extract = {"applies": False}
        await self.brain._extract("dilution", "Dilute it", [])   # another prompt of Puck's own: gone
        self.assertEqual(await self.kept(), 3)
        self.brain._read = (time.monotonic() - tiiny_brain.KEPT_READ_S - 1, self.brain._read[1])
        self.assertEqual(await self.kept(), 4, "another program may have been at it: looked now and then")

    async def test_another_topic_by_now_begins_without_the_last_one(self):
        """What the box kept is how the last conversation ended; a quarter of an hour on, no question begins so."""
        await self.turn("How do tomatoes root?")
        await self.kept()
        self.assertIn("How do tomatoes root?", [m["content"] for m in self.sent()])
        n = len(self.bridge.requests)
        for m in self.convo.messages:
            m["at"] = m.get("at", time.time()) - brain.TOPIC_GAP_S - 60
        self.assertEqual(await self.kept(), n + 1)
        read = self.sent()
        self.assertNotIn("How do tomatoes root?", [m["content"] for m in read])
        self.goes_on_from(read, await self.turn("Why does agarose melt?"))

    async def test_a_box_that_is_busy_at_night_is_no_trouble_of_anybody_s(self):
        self.bridge.status = 500
        with self.assertNoLogs("puck_server.tiiny_brain", "WARNING"):
            await self.kept()
        self.assertIsNone(self.brain.last_failure_at)
        self.bridge.status = 200
        self.assertEqual(await self.kept(), 2, "and it is tried again")

    async def test_somebody_who_begins_to_talk_meanwhile_is_next(self):
        other = Conversation()
        other.messages = [{"role": "user", "content": "one"}, {"role": "assistant", "content": "Yes."}]
        self.brain.keep_read(self.convo)
        self.brain.get_ready(other)
        self.brain.keep_read(self.convo)   # (one is being read: nothing more)
        await asyncio.wait_for(self.brain._reading, 5)
        self.assertEqual(self.sent()[-1]["content"], "one")
        self.assertEqual(len(self.bridge.requests), 2)

    async def test_stopping_the_server_stops_it(self):
        self.brain.get_ready(self.convo)
        reading = self.brain._reading
        await self.brain.close()
        with self.assertRaises(asyncio.CancelledError):
            await reading



class WhileNobodyTalks(unittest.IsolatedAsyncioTestCase):
    async def test_only_then(self):
        from puck_server import app, talking
        convo, asked = Conversation(), []
        ctx = types.SimpleNamespace(brain=types.SimpleNamespace(keep_read=asked.append), likely_next=lambda: convo)
        with mock.patch.object(app, "KEEP_READ_EVERY_S", 0.001), mock.patch.object(talking, "now", return_value=False) as now:
            task = asyncio.create_task(app._keep_read(ctx))
            try:
                await self.until(lambda: len(asked) > 2)
                self.assertIs(asked[0], convo)
                app._live_sessions(ctx)["02:00:00:00:01:01"] = object()
                await asyncio.sleep(0.01)
                n = len(asked)
                await asyncio.sleep(0.02)
                self.assertEqual(len(asked), n, "someone is talking")
                app._live_sessions(ctx).clear()
                now.return_value = True   # (a typed question)
                await asyncio.sleep(0.02)
                self.assertEqual(len(asked), n)
                now.return_value = False
                await self.until(lambda: len(asked) > n)
            finally:
                task.cancel()

    async def until(self, so):
        for _ in range(2000):
            if so():
                return
            await asyncio.sleep(0.001)
        self.fail("never")


class OnConnect(quick.Case):
    """A connection, its hello, and the tap that comes with it. The tap used to read ahead at once, before the place
    was known, and the connection again with it: the box read everything twice, 2-3 s each, and the first question
    waited for the second (2026-12-19)."""

    async def test_one_read_ahead_and_the_place_is_in_it(self):
        from test_session import FakeCtx, FakeWS
        from puck_server import location
        from puck_server.session import Session
        ctx = FakeCtx()
        read = []
        ctx.warm_brain = lambda convo=None: read.append(convo.where)

        class Locator:
            enabled = True

            async def where(self, via):
                await asyncio.sleep(0.05)
                return location.Place("Boston", "Massachusetts", "United States", "US", "America/New_York")
        ctx.locator = Locator()
        s = Session(FakeWS(), ctx, "02:00:00:00:00:0a")
        await s.handle_text(json.dumps({"type": "hello"}))
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        await asyncio.sleep(0.3)
        self.assertEqual(len(read), 1, "once")
        self.assertIn("Boston", read[0], "and with the place in it")
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        self.assertEqual(len(read), 2, "a later tap reads ahead again: the box may have done something else since")
        await s.close()

    async def test_a_place_that_comes_late_and_the_same_is_not_read_twice(self):
        from test_session import FakeCtx, FakeWS
        from puck_server import location
        from puck_server.session import Session
        boston = location.Place("Boston", "Massachusetts", "United States", "US", "America/New_York")
        ctx = FakeCtx()
        ctx.convo.where = boston.prompt_line()   # (as a restart now brings it back)
        read = []
        ctx.warm_brain = lambda convo=None: read.append(convo.where)

        class Slow:
            enabled = True

            async def where(self, via):
                await asyncio.sleep(0.6)   # past LOCATE_FIRST_S
                return boston
        ctx.locator = Slow()
        s = Session(FakeWS(), ctx, "02:00:00:00:00:0a")
        await s.handle_text(json.dumps({"type": "hello"}))
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        await asyncio.sleep(0.9)
        self.assertEqual(read, [boston.prompt_line()], "the place it already had: nothing new to read")
        await s.close()

    async def test_after_a_simulator_the_real_conversation_is_read_again(self):
        """It took the box's memory of the real one: the first real question after a test waited for it."""
        from test_session import FakeCtx, FakeWS
        from puck_server.session import Session
        ctx, real = FakeCtx(), Conversation()
        real.messages = [{"role": "user", "content": "How long does the gel run?"}, {"role": "assistant", "content": "Forty minutes."}]
        read = []
        ctx.warm_brain = lambda convo=None: read.append(convo)
        ctx.likely_next = lambda: real
        for device, expected in (("02:00:00:00:00:0a", []), ("sim:00:00:00:00:01", [real])):
            read.clear()
            s = Session(FakeWS(), ctx, device)
            await s.close()
            self.assertEqual(read, expected, device)

if __name__ == "__main__":
    unittest.main()
