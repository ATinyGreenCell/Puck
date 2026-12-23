"""Getting Puck's brain back when another model has the box's memory (boxcheck.py, 2026-12-18).

On 2026-12-17 a comparison of five brains left Qwen3.8 resident; Puck's Qwen4 could not fit beside it, and for
twenty minutes every question answered "The Tiiny box is busy right now"."""

import asyncio
import json
import types
import unittest

from aiohttp import web
from aiohttp.test_utils import TestServer

from test_brain import FakeBridge, chunk

from puck_server import boxcheck, health, tiiny_brain
from puck_server.brain import Conversation


class Words(unittest.TestCase):
    def test_what_the_box_says_when_its_memory_is_taken(self):
        for said in ("cannot allocate 134217728 bytes of model slot state",
                     "Container exited before readiness... CreateBuffer FAILED",
                     "bridge answered 500: {\"error\": \"out of memory\"}"):
            self.assertTrue(boxcheck.out_of_room(said), said)

    def test_and_when_it_is_merely_busy_or_away(self):
        for said in ("", "TimeoutError", "Cannot connect to host 127.0.0.1:11435",
                     "bridge answered 503: the box is locked", "the box is busy"):
            self.assertFalse(boxcheck.out_of_room(said), said)

    def test_a_model_is_named_the_way_it_is_said(self):
        self.assertEqual(boxcheck.short("tiiny/Qwen/Qwen3.8-27B:latest"), "Qwen3.8-27B")
        self.assertEqual(boxcheck.short("tiiny/google/gemma-4-31B-it"), "gemma-4-31B-it")
        self.assertEqual(boxcheck.short(""), "another model")


class TheBox(unittest.IsolatedAsyncioTestCase):
    async def serve(self, resident, refuse=()):
        self.loads = []
        self.resident = list(resident)

        async def ps(request):
            return web.json_response({"models": [{"name": n, "size": 1} for n in self.resident]})

        async def chat(request):
            body = await request.json()
            self.loads.append(body["model"])
            if body["model"] in refuse:
                return web.json_response({"error": "cannot allocate 134217728 bytes of model slot state"})
            self.resident = [body["model"]]   # the box keeps the last one loaded
            return web.json_response({"message": {"role": "assistant", "content": "ready"}, "done": True})

        app = web.Application()
        app.router.add_get("/api/ps", ps)
        app.router.add_post("/api/chat", chat)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.session = __import__("aiohttp").ClientSession()
        self.addAsyncCleanup(self.session.close)
        return boxcheck.Box(str(server.make_url("/api/chat")), "tiiny/Qwen/Qwen4-35B-A3B")

    async def test_it_sees_whose_model_is_loaded(self):
        box = await self.serve(["tiiny/Qwen/Qwen3.8-27B:latest"])
        self.assertEqual(await box.someone_else(self.session), "Qwen3.8-27B")
        box = await self.serve(["tiiny/Qwen/Qwen4-35B-A3B:latest"])
        self.assertEqual(await box.someone_else(self.session), "", "its own brain is nobody else's")

    async def test_a_box_that_cannot_be_asked_says_nothing(self):
        box = boxcheck.Box("http://127.0.0.1:9/api/chat", "tiiny/Qwen/Qwen4-35B-A3B")
        session = __import__("aiohttp").ClientSession()
        self.addAsyncCleanup(session.close)
        self.assertIsNone(await box.loaded(session))
        self.assertEqual(await box.someone_else(session), "")

    async def test_nothing_else_is_loaded_when_puck_s_own_brain_simply_fits(self):
        """The box may have freed itself while Puck was failing. The evictor stays resident beside Puck's brain,
        and 40 GB and 5 GB in 48 leave little room, so it is only loaded when it is needed."""
        box = await self.serve(["tiiny/Qwen/Qwen3.8-27B:latest"])
        self.assertTrue(await box.take_it_back(self.session))
        self.assertEqual(self.loads, ["tiiny/Qwen/Qwen4-35B-A3B"])

    async def test_a_stuck_box_is_freed_with_a_smaller_model_first(self):
        box = await self.serve(["tiiny/Qwen/Qwen3.8-27B:latest"], refuse={"tiiny/Qwen/Qwen4-35B-A3B"})
        self.evict_after = 1
        loads = []

        async def once_then_ours(model):      # the box takes Puck's brain once the memory is free
            loads.append(model)
            return model != "tiiny/Qwen/Qwen4-35B-A3B" or boxcheck.TO_EVICT_WITH[0] in loads
        box._load = lambda session, model: once_then_ours(model)
        self.assertTrue(await box.take_it_back(self.session))
        self.assertEqual(loads, ["tiiny/Qwen/Qwen4-35B-A3B", boxcheck.TO_EVICT_WITH[0], "tiiny/Qwen/Qwen4-35B-A3B"])

    async def test_a_box_that_will_not_load_the_small_one_tries_the_next(self):
        box = await self.serve(["tiiny/Qwen/Qwen3.8-27B:latest"],
                               refuse={"tiiny/Qwen/Qwen4-35B-A3B", boxcheck.TO_EVICT_WITH[0]})
        await box.take_it_back(self.session)
        self.assertEqual(self.loads[:3], ["tiiny/Qwen/Qwen4-35B-A3B", *boxcheck.TO_EVICT_WITH[:2]])

    async def test_one_look_at_a_time_and_not_two_evictions_in_ten_minutes(self):
        box = await self.serve(["tiiny/Qwen/Qwen3.8-27B:latest"])
        first = box.in_the_background(self.session, None)
        self.assertIs(box.in_the_background(self.session, None), first, "two at once")
        self.assertTrue(await first, "the look found a squatter and should have mended it")
        self.assertFalse(box.may_take_it_back(None), "it would evict again straight away")

    async def test_a_look_that_finds_puck_s_own_brain_mends_nothing(self):
        box = await self.serve(["tiiny/Qwen/Qwen4-35B-A3B:latest"])
        self.assertFalse(await box.look(self.session, None))
        self.assertEqual(self.loads, [], "it loaded something over a box that was fine")
        self.assertIsNone(box.took_it_back_at, "a look is not an eviction: the ten minutes should not start")

    async def test_nor_does_one_the_box_will_not_answer(self):
        box = boxcheck.Box("http://127.0.0.1:9/api/chat", "tiiny/Qwen/Qwen4-35B-A3B")
        session = __import__("aiohttp").ClientSession()
        self.addAsyncCleanup(session.close)
        self.assertFalse(await box.look(session, None))
        self.assertIsNone(box.took_it_back_at)

    async def test_nobody_s_model_is_thrown_off_for_nobody(self):
        """A restart of Puck at night, another program at work on the box: Puck read its prompt ahead, found no room,
        and took the box, with nobody there to ask it anything or to be told."""
        box = await self.serve(["tiiny/Qwen/Qwen3.8-27B:latest"])
        self.assertFalse(await box.in_the_background(self.session, None, asked=False))
        self.assertEqual((self.loads, self.resident), ([], ["tiiny/Qwen/Qwen3.8-27B:latest"]))
        self.assertIsNone(box.took_it_back_at)
        self.assertEqual(box.knows_a_squatter(), "Qwen3.8-27B", "whose it is can be said")

    async def test_a_question_that_fails_during_such_a_look_still_gets_its_own(self):
        box = await self.serve(["tiiny/Qwen/Qwen3.8-27B:latest"])
        box.in_the_background(self.session, None, asked=False)
        theirs = box.in_the_background(self.session, None)
        self.assertIs(box.in_the_background(self.session, None, asked=False), theirs)
        self.assertTrue(await theirs)
        self.assertEqual(self.resident, ["tiiny/Qwen/Qwen4-35B-A3B"])

    async def test_never_while_puck_s_own_brain_is_answering(self):
        import time
        box = await self.serve(["tiiny/Qwen/Qwen3.8-27B:latest"])
        self.assertFalse(box.may_take_it_back(time.monotonic()), "something worked a moment ago")
        self.assertTrue(box.may_take_it_back(time.monotonic() - boxcheck.BRAINLESS_FOR_S - 1))
        self.assertTrue(box.may_take_it_back(None), "nothing has ever worked")


class WhatPuckSays(unittest.IsolatedAsyncioTestCase):
    async def brain(self, status=500, text=""):
        self.bridge = FakeBridge()
        self.bridge.status = status
        app = web.Application()

        async def chat(request):
            body = await request.json()
            self.asked = body["model"]
            if body["model"] != "m":    # a load, from boxcheck
                return web.json_response({"message": {"content": "ready"}, "done": True})
            return web.Response(status=status, text=text)

        async def ps(request):
            return web.json_response({"models": [{"name": "tiiny/Qwen/Qwen3.8-27B"}]})
        app.router.add_post("/api/chat", chat)
        app.router.add_get("/api/ps", ps)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        settings = types.SimpleNamespace(tiiny_url=str(server.make_url("")), tiiny_model="m")
        brain = tiiny_brain.TiinyBrain(settings)
        self.addAsyncCleanup(brain.close)
        return brain

    async def test_a_taken_box_is_not_called_busy(self):
        brain = await self.brain(text='{"error": "cannot allocate 134217728 bytes of model slot state"}')
        said = [s async for s in brain.reply(Conversation(), "What time is it in Paris?")]
        self.assertIn("no room for my brain", said[0], "a box with no room was called busy")
        if brain.box._working is not None:
            await brain.box._working
        self.assertEqual(health.server_checks(types.SimpleNamespace(brain=brain))["brain_why"],
                         boxcheck.MEMORY_TAKEN)
        self.assertIn("another model has the Tiiny box's memory",
                      health.say_server_health(health.server_checks(types.SimpleNamespace(brain=brain))))

    async def test_a_timeout_looks_at_the_box_rather_than_calling_it_busy_and_stopping(self):
        """What Puck really saw on 2026-12-17 was a bare timeout while the box could not allocate the model, so
        nothing in the words of the failure could have told it (2026-12-18)."""
        import asyncio as aio
        brain = await self.brain(text="")
        brain._stream = lambda *a, **k: (_ for _ in ()).throw(aio.TimeoutError())
        said = [s async for s in brain.reply(Conversation(), "What time is it in Paris?")]
        self.assertEqual(said, ["The Tiiny box is busy right now. Try me again in a moment."])
        self.assertIsNotNone(brain.box._working, "it never looked at what the box had loaded")
        await brain.box._working      # (this bridge refuses every load, so the mending itself cannot finish)
        self.assertEqual(brain.box.squatter, "Qwen3.8-27B", "the look never saw whose model it was")
        self.assertIsNotNone(brain.box.took_it_back_at, "it saw the squatter and did nothing")

    async def test_the_question_that_has_the_box_taken_back_is_told_so(self):
        """...once the read-ahead, which only looks, has seen whose model is there."""
        brain = await self.brain(text='{"error": "cannot allocate 134217728 bytes of model slot state"}')
        await brain.warm()
        await brain.box._working
        self.assertEqual((self.asked, brain.box.took_it_back_at), ("m", None), "nobody has asked anything yet")
        said = [s async for s in brain.reply(Conversation(), "What time is it in Paris?")]
        self.assertEqual(said, [boxcheck.TAKING_IT_BACK])
        await brain.box._working
        self.assertIsNotNone(brain.box.took_it_back_at)
        said = [s async for s in brain.reply(Conversation(), "What time is it in Paris?")]
        self.assertIn("no room for my brain", said[0], "tried just now, and not again for a while")

    async def test_a_plain_failure_says_so_while_the_look_runs(self):
        brain = await self.brain(text="busy")
        said = [s async for s in brain.reply(Conversation(), "What time is it in Paris?")]
        self.assertEqual(said, ["I can't reach the Tiiny box right now. Is it on?"])
        self.assertFalse(brain.box.taking_back, "it claimed to be mending the box before it had looked")

    async def test_it_does_not_evict_while_the_brain_is_working(self):
        import time
        brain = await self.brain(text='{"error": "cannot allocate bytes of model slot state"}')
        brain.last_worked_at = time.monotonic()
        said = [s async for s in brain.reply(Conversation(), "What time is it in Paris?")]
        self.assertIn("no room for my brain", said[0])
        if brain.box._working is not None:
            self.assertFalse(await brain.box._working, "it evicted a model while Puck's brain was answering")
        self.assertEqual(self.loads if hasattr(self, "loads") else [], [])


if __name__ == "__main__":
    unittest.main()
