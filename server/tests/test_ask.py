"""Puck by text, for a Siri Shortcut (ask.py): only a token made here gets in; a timer comes back for the phone to start;
what needs the watch says so; anything else is answered as the watch would be, and kept as one exchange."""

import asyncio
import json
import tempfile
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import quick
from test_session import FakeCtx

from puck_server import ask, commands, memory, notebook, protocols, review, todo
from puck_server import session as session_mod


class Tokens(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(ask, "TOKENS", Path(self._tmp.name) / "shortcuts.json")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def test_only_a_token_made_here_and_kept_only_as_a_hash(self):
        token = ask.add("Sam's iPhone")
        self.assertEqual(ask.who(f"Bearer {token}"), "Sam's iPhone")
        self.assertIsNone(ask.who("Bearer nope"))
        self.assertIsNone(ask.who(token))          # (not without "Bearer")
        self.assertIsNone(ask.who("Bearer "))
        self.assertNotIn(token, ask.TOKENS.read_text())
        self.assertEqual(oct(ask.TOKENS.stat().st_mode & 0o777), "0o600")
        self.assertTrue(ask.remove("Sam's iPhone"))
        self.assertIsNone(ask.who(f"Bearer {token}"))


class Answers(quick.Case):
    async def test_a_timer_comes_back_for_the_phone_to_start(self):
        got = await ask.answer(FakeCtx(), "set a timer for 20 minutes for the gel", "phone")
        self.assertEqual(got["timer"], {"seconds": 1200, "label": "gel"})
        self.assertEqual(got["say"], "A 20-minute timer for the gel.")

    async def test_what_needs_the_watch_says_so(self):
        got = await ask.answer(FakeCtx(), "flashlight on", "phone")
        self.assertNotIn("timer", got)
        self.assertIn("watch", got["say"])

    async def test_a_question_is_answered_as_the_watch_would_be(self):
        ctx = FakeCtx(replies=("Keep them at minus eighty.", "Thaw them on ice."))
        got = await ask.answer(ctx, "How do I store competent cells?", "phone")
        self.assertEqual(got["sentences"], ["Keep them at minus eighty.", "Thaw them on ice."])
        self.assertEqual(got["say"], "Keep them at minus eighty. Thaw them on ice.")

    async def test_nothing_typed_nothing_answered(self):
        self.assertEqual(await ask.answer(FakeCtx(), "   ", "phone"), {"say": "", "sentences": []})


class OneRecord(unittest.TestCase):
    def test_a_typed_question_is_an_exchange_in_the_day(self):
        day = date(2026, 12, 20)
        at = datetime(2026, 12, 20, 9, 0, 0)
        lines = [review.Line(at, "1", "INFO", "puck_server.ask", "typed by shortcut:phone: 'what is the Tm of my primer'"),
                 review.Line(at, "1", "INFO", "puck_server.session", "say: About 58 degrees."),
                 review.Line(at, "1", "INFO", "puck_server.session", "turn (0.0s speech): typed, answered")]
        d = review.assemble(lines, day)
        self.assertEqual([(t.heard, t.device, t.said) for t in d.turns],
                         [("what is the Tm of my primer", "shortcut:phone", ["About 58 degrees."])])


if __name__ == "__main__":
    unittest.main()


class Doors(unittest.TestCase):
    """Each token opens one door (an audit, 2026-12-20): one overheard on the Wi-Fi at home must not open Puck from
    the internet too."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(ask, "TOKENS", Path(self._tmp.name) / "shortcuts.json")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def test_a_token_opens_its_own_door_only(self):
        away, home = ask.add("My iPhone"), ask.add("Lab iPad", home=True)
        self.assertEqual(ask.who(f"Bearer {away}", "away"), "My iPhone")
        self.assertIsNone(ask.who(f"Bearer {away}", "home"))
        self.assertEqual(ask.who(f"Bearer {home}", "home"), "Lab iPad")
        self.assertIsNone(ask.who(f"Bearer {home}", "away"))

    def test_a_token_from_before_doors_had_names_opens_the_https_one(self):
        ask.TOKENS.write_text(json.dumps({"Old phone": {"hash": ask._hash("t0k3n"), "made": "2026-12-20"}}))
        self.assertEqual(ask.who("Bearer t0k3n", "away"), "Old phone")
        self.assertIsNone(ask.who("Bearer t0k3n", "home"))

    def test_bearer_in_any_case_and_odd_headers_are_no_token(self):
        token = ask.add("My iPhone")
        self.assertEqual(ask.who(f"bearer {token}", "away"), "My iPhone")
        self.assertEqual(ask.who(f"BEARER  {token}", "away"), "My iPhone")
        self.assertIsNone(ask.who("Bearer \udcff\udcfe", "away"))   # (aiohttp's way with bytes that aren't UTF-8)
        self.assertIsNone(ask.who("Basic Zm9vOmJhcg==", "away"))
        ask.TOKENS.write_text(json.dumps({"x": {"hash": "é" * 64}}))
        self.assertIsNone(ask.who(f"Bearer {token}", "away"))


class Names(unittest.TestCase):
    """Kept as typed, matched loosely: iOS writes "Sam’s iPhone" with a curly apostrophe."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(ask, "TOKENS", Path(self._tmp.name) / "shortcuts.json")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def run_cli(self, *argv, tty=False, answer="n"):
        import io
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err), \
                mock.patch("sys.stdin", mock.Mock(isatty=lambda: tty)), mock.patch("builtins.input", lambda *_: answer):
            code = ask.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_kept_as_typed_and_removed_however_it_is_typed(self):
        ask.add("Sam’s iPhone")
        self.assertEqual(list(json.loads(ask.TOKENS.read_text())), ["Sam’s iPhone"])
        self.assertEqual(ask.remove("sam's  IPHONE"), "Sam’s iPhone")
        self.assertEqual(json.loads(ask.TOKENS.read_text()), {})

    def test_remove_says_when_there_is_nothing_by_that_name(self):
        ask.add("My iPhone")
        code, said = self.run_cli("remove", "Your iPhone")
        self.assertEqual(code, 1)
        self.assertIn("No Shortcut called 'Your iPhone'", said)
        self.assertIn("'My iPhone'", said)

    def test_add_asks_before_it_replaces_a_token(self):
        first = ask.add("My iPhone")
        code, said = self.run_cli("add", "my iphone")
        self.assertEqual((code, ask.who(f"Bearer {first}")), (1, "My iPhone"), "replaced without asking")
        self.assertIn("--replace", said)
        code, _ = self.run_cli("add", "my iphone", tty=True, answer="n")
        self.assertEqual((code, ask.who(f"Bearer {first}")), (1, "My iPhone"))
        code, _ = self.run_cli("add", "my iphone", tty=True, answer="y")
        self.assertEqual(code, 0)
        self.assertIsNone(ask.who(f"Bearer {first}"), "the old token still works")
        self.assertEqual(list(json.loads(ask.TOKENS.read_text())), ["my iphone"])

    def test_exactly_first_then_loosely_without_apostrophes_and_never_one_of_two(self):
        # as 1.14 kept them: "Lab iPad" and "lab ipad" apart, and iOS's "Sam’s iPhone" as "Sams iPhone"
        lab, lab2, sam = ask._hash("t1"), ask._hash("t2"), ask._hash("t3")
        ask.TOKENS.write_text(json.dumps({"Lab iPad": {"hash": lab}, "lab ipad": {"hash": lab2},
                                          "Sams iPhone": {"hash": sam}}))
        self.assertEqual(ask.remove("lab ipad"), "lab ipad")
        self.assertEqual(ask.who("Bearer t1", "away"), "Lab iPad", "the other one went")
        ask.TOKENS.write_text(json.dumps({"Lab iPad": {"hash": lab}, "lab ipad": {"hash": lab2}}))
        with self.assertRaises(ask.Ambiguous):
            ask.remove("LAB IPAD")
        code, said = self.run_cli("remove", "LAB IPAD")
        self.assertEqual(code, 1)
        self.assertIn("'Lab iPad', 'lab ipad'", said)
        self.assertEqual(len(json.loads(ask.TOKENS.read_text())), 2, "removed one of two")
        ask.TOKENS.write_text(json.dumps({"Sams iPhone": {"hash": sam}}))
        self.assertEqual(ask.find("Sam\u2019s iPhone"), "Sams iPhone")
        code, said = self.run_cli("add", "Sam\u2019s iPhone")
        self.assertEqual(code, 1, "a second token for the same phone, without asking")
        self.assertEqual(ask.who("Bearer t3", "away"), "Sams iPhone")

    def test_no_line_breaks_in_a_name(self):
        self.assertEqual(ask.clean_name("Lab\n12:00:00 INFO puck_server.ask: typed by"), "Lab 12:00:00 INFO puck_server.ask: typed by")


class OneAnswerAtATime(quick.Case):
    """The one conversation: a typed question and a voice answer (or two typed ones) never interleave (an audit,
    2026-12-20: [Q1, Q2, A1, A2] had the model read answers under the wrong questions)."""

    def pairs(self, ctx):
        return [(m["role"], m["content"]) for m in ctx.convo.messages]

    async def test_two_typed_questions_one_after_the_other(self):
        ctx = FakeCtx(replies=("Part one.", "Part two."), delay=0.05)

        async def second():
            await asyncio.sleep(0.02)
            return await ask.answer(ctx, "what buffer for the gel", "Lab iPad")
        await asyncio.gather(ask.answer(ctx, "how long do I spin the cells", "My iPhone"), second())
        await ask.settled()
        roles = [r for r, _ in self.pairs(ctx)]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant"], self.pairs(ctx))

    async def test_a_voice_answer_is_waited_for_then_busy(self):
        ctx = FakeCtx()
        ctx.live_sessions = {"watch": types.SimpleNamespace(conversation=ctx.convo, busy=True, _spec=None)}
        with mock.patch.object(ask, "BUSY_WAIT_S", 0.3):
            with self.assertRaises(ask.Busy):
                await ask.answer(ctx, "how do I store competent cells", "My iPhone")
        self.assertEqual(ctx.convo.messages, [], "nothing of the refused question joined the conversation")

    async def test_a_voice_answer_that_ends_in_time_is_waited_for(self):
        ctx = FakeCtx(replies=("Keep them at minus eighty.",))
        watch = types.SimpleNamespace(conversation=ctx.convo, busy=True, _spec=None)
        ctx.live_sessions = {"watch": watch}

        async def watch_finishes():
            await asyncio.sleep(0.2)
            ctx.convo.messages += [{"role": "user", "content": "voice question"}, {"role": "assistant", "content": "voice answer"}]
            watch.busy = False
        got, _ = await asyncio.gather(ask.answer(ctx, "how do I store competent cells", "My iPhone"), watch_finishes())
        await ask.settled()
        self.assertEqual(got["say"], "Keep them at minus eighty.")
        self.assertEqual([c for _, c in self.pairs(ctx)], ["voice question", "voice answer", "how do I store competent cells",
                                                           "Keep them at minus eighty."])

    async def test_a_voice_answer_begun_meanwhile_is_never_split(self):
        ctx = FakeCtx(replies=("Typed answer.",), delay=0.2)
        watch = types.SimpleNamespace(conversation=ctx.convo, busy=False, _spec=None)
        ctx.live_sessions = {"watch": watch}

        async def watch_speaks():   # begins while the typed answer is being written, as the real brain does
            await asyncio.sleep(0.05)
            watch.busy = True
            ctx.convo.messages.append({"role": "user", "content": "voice question"})
            await asyncio.sleep(0.4)
            ctx.convo.messages.append({"role": "assistant", "content": "voice answer"})
            watch.busy = False
        await asyncio.gather(ask.answer(ctx, "typed question", "My iPhone"), watch_speaks())
        await ask.settled()
        self.assertEqual([c for _, c in self.pairs(ctx)], ["voice question", "voice answer", "typed question", "Typed answer."])

    async def voice_answer(self, ctx, watch, stop_half_way=False, at=0.02):
        """A voice answer as the brain gives one (TiinyBrain._answer itself, around a stand-in for _answered): its
        question in the conversation when the reply begins, its answer added only while that question is the last."""
        import time
        from puck_server import tiiny_brain
        await asyncio.sleep(at)
        watch.busy = True
        question = {"role": "user", "content": "voice question"}
        ctx.convo.messages.append(question)

        async def answered(convo, q, t0):
            yield "Voice part one."
            await asyncio.sleep(0.6)
            yield "Voice part two."
            convo.messages.append({"role": "assistant", "content": "Voice part one. Voice part two."})
        gen = tiiny_brain.TiinyBrain._answer(types.SimpleNamespace(_answered=answered), ctx.convo, question, time.monotonic())
        async for sentence in gen:
            if stop_half_way:
                await asyncio.sleep(0.6)
                break
        await gen.aclose()
        watch.busy = False

    async def test_answered_at_once_and_joined_only_after_a_voice_answer_ends(self):
        """(an audit of 1.15's first fix: joined after 30 s, a typed exchange inside a voice answer made the brain drop
        the voice answer altogether)"""
        import time
        for stop_half_way, voice_said in ((False, "Voice part one. Voice part two."), (True, "Voice part one.")):
            ctx = FakeCtx(replies=("Typed answer.",), delay=0.05)
            watch = types.SimpleNamespace(conversation=ctx.convo, busy=False, _spec=None)
            ctx.live_sessions = {"watch": watch}
            voice = asyncio.ensure_future(self.voice_answer(ctx, watch, stop_half_way))
            got = await ask.answer(ctx, "typed question", "My iPhone")
            self.assertFalse(voice.done(), "the Shortcut waited for the voice answer to end")
            self.assertEqual(got["say"], "Typed answer.")
            await voice
            await ask.settled()
            self.assertEqual([c for _, c in self.pairs(ctx)],
                             ["voice question", voice_said, "typed question", "Typed answer."])

    async def test_past_the_cap_never_between_a_question_and_its_answer(self):
        """A body answering for longer than JOIN_CAP_S (stuck): the typed exchange joins without waiting longer, as a
        whole one before that body's open question -- whose answer then still finds its question last."""
        ctx = FakeCtx(replies=("Typed answer.",), delay=0.1)
        watch = types.SimpleNamespace(conversation=ctx.convo, busy=False, _spec=None)
        ctx.live_sessions = {"watch": watch}
        with mock.patch.object(ask, "JOIN_CAP_S", 0.2):
            voice = asyncio.ensure_future(self.voice_answer(ctx, watch, at=0.02))   # begins as the typed one is answered
            await ask.answer(ctx, "typed question", "My iPhone")
            await ask.settled()   # (at about 0.3 s: the voice answer goes on to 0.6)
            self.assertTrue(watch.busy, "(the voice answer was meant to be still going)")
            await voice
        self.assertEqual([c for _, c in self.pairs(ctx)],
                         ["typed question", "Typed answer.", "voice question", "Voice part one. Voice part two."])

    async def test_a_typed_fresh_start_clears_the_conversation(self):
        ctx = FakeCtx(replies=("Fine.",))
        ctx.convo.messages += [{"role": "user", "content": "my sample is called PX-17"},
                               {"role": "assistant", "content": "Noted, PX-17."}]
        got = await ask.answer(ctx, "new conversation", "My iPhone")   # (nobody answering: joined before it returns)
        self.assertTrue(got["say"].startswith("Okay, fresh start."))
        self.assertEqual(self.pairs(ctx), [], "nothing left of it, the asking for it included: as when it is spoken")

    async def test_a_shortcut_that_went_away_is_not_answered_and_nothing_joins(self):
        ctx = FakeCtx(replies=("Part one.", "Part two."), delay=0.05)
        left = {"now": False}

        def still_there():
            return not left["now"]

        async def gives_up():
            await asyncio.sleep(0.07)
            left["now"] = True
        with self.assertRaises(ask.Gone):
            await asyncio.gather(ask.answer(ctx, "how long do I spin", "My iPhone", still_there), gives_up())
        await ask.settled()
        self.assertEqual(ctx.convo.messages, [])
        with self.assertRaises(ask.Gone):   # gone before it was its turn: not answered at all
            await ask.answer(ctx, "how long do I spin", "My iPhone", lambda: False)
        self.assertEqual(ctx.convo.messages, [])

    async def test_a_shortcut_that_gives_up_over_http(self):
        """(Siri's own time limit, while the watch answers: aiohttp goes on with a handler whose client has left)"""
        import aiohttp
        from aiohttp import web
        from puck_server import app as app_mod
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ask, "TOKENS", Path(tmp) / "s.json"):
            token = ask.add("Lab iPad", home=True)
            ctx = FakeCtx(replies=("Typed answer.",))
            watch = types.SimpleNamespace(conversation=ctx.convo, busy=True, _spec=None)
            ctx.live_sessions = {"watch": watch}
            app = web.Application()
            app["ctx"] = ctx
            app.router.add_post("/puck/ask", app_mod.ask_by_text)
            runner = web.AppRunner(app, **app_mod.LISTENER)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            self.addAsyncCleanup(runner.cleanup)
            port = site._server.sockets[0].getsockname()[1]
            async with aiohttp.ClientSession() as client:
                with self.assertRaises(asyncio.TimeoutError):
                    await client.post(f"http://127.0.0.1:{port}/puck/ask", json={"text": "how long do I spin"},
                                      headers={"Authorization": f"Bearer {token}"}, timeout=aiohttp.ClientTimeout(total=0.3))
            await asyncio.sleep(0.3)
            watch.busy = False
            await asyncio.sleep(0.5)
            await ask.settled()
            self.assertEqual(ctx.convo.messages, [], "answered and joined for nobody")

    async def test_the_http_answer_to_busy(self):
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer
        from puck_server import app as app_mod
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ask, "TOKENS", Path(tmp) / "s.json"), \
                mock.patch.object(ask, "BUSY_WAIT_S", 0.2):
            token = ask.add("My iPhone", home=True)
            ctx = FakeCtx()
            ctx.live_sessions = {"watch": types.SimpleNamespace(conversation=ctx.convo, busy=True, _spec=None)}
            app = web.Application()
            app["ctx"] = ctx
            app.router.add_post("/puck/ask", app_mod.ask_by_text)
            async with TestClient(TestServer(app)) as client:
                r = await client.post("/puck/ask", json={"text": "hi there"}, headers={"Authorization": f"Bearer {token}"})
                self.assertEqual(r.status, 503)
                self.assertEqual((await r.json())["say"], ask.BUSY)


class TheListeners(quick.Case):
    """What reaches /puck/ask on either listener: its door, odd headers and charsets, never a server error."""

    async def asyncSetUp(self):
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer
        from puck_server import app as app_mod
        self._tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(ask, "TOKENS", Path(self._tmp.name) / "shortcuts.json")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)
        self.away_token, self.home_token = ask.add("My iPhone"), ask.add("Lab iPad", home=True)
        ctx = FakeCtx(replies=("Fine.",))
        home = web.Application()
        home["ctx"] = ctx
        home.router.add_post("/puck/ask", app_mod.ask_by_text)
        self.home = TestClient(TestServer(home))
        self.away = TestClient(TestServer(app_mod.build_away_app(ctx)))
        for c in (self.home, self.away):
            await c.start_server()
            self.addAsyncCleanup(c.close)

    async def status(self, client, token, **kw):
        if "data" not in kw:
            kw["json"] = {"text": "hi there"}
        r = await client.post("/puck/ask", headers={"Authorization": f"Bearer {token}", **kw.pop("headers", {})}, **kw)
        return r.status

    async def test_each_token_at_its_own_listener_only(self):
        self.assertEqual(await self.status(self.away, self.away_token), 200)
        self.assertEqual(await self.status(self.home, self.away_token), 401, "an https token over plain http at home")
        self.assertEqual(await self.status(self.home, self.home_token), 200)
        self.assertEqual(await self.status(self.away, self.home_token), 401, "a token that travels in plain http, from away")

    async def test_off_home_a_home_token_is_refused(self):
        import aiohttp
        self.home.app["ctx"].at_home = False
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(local_addr=("127.0.0.2", 0))) as other:
            r = await other.post(f"http://127.0.0.1:{self.home.server.port}/puck/ask", json={"text": "hi there"},
                                 headers={"Authorization": f"Bearer {self.home_token}"})
            self.assertEqual(r.status, 403)
            self.assertEqual((await r.json())["error"], "not a home network")
        self.assertEqual(await self.status(self.away, self.away_token), 200, "the https door stays open")

    async def test_an_unknown_charset_is_a_bad_request(self):
        self.assertEqual(await self.status(self.home, self.home_token, data=b'{"text": "hi"}',
                                           headers={"Content-Type": "application/json; charset=nope"}), 400)

    async def test_bytes_in_the_header_that_are_not_text(self):
        import socket
        host, port = self.home.server.host, self.home.server.port
        reader, writer = await asyncio.open_connection(host, port)
        writer.write(b"POST /puck/ask HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer \xff\xfe\xfd\r\n"
                     b"Content-Type: application/json\r\nContent-Length: 13\r\nConnection: close\r\n\r\n{\"text\":\"hi\"}")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), 5)
        writer.close()
        self.assertIn(b"401", line)


class TheBodyItNeeds(quick.Case):
    async def test_what_needs_a_screen_a_microphone_or_the_watch_s_sensors(self):
        ctx = FakeCtx()
        ctx.voiceprint = types.SimpleNamespace(available=lambda: True, known=True)
        for asked in ("test my voiceprint with a friend", "how loud is it in here", "send me the paper on phage lambda"):
            got = await ask.answer(ctx, asked, "My iPhone")
            self.assertEqual(got["say"], ask.NEEDS_A_BODY_SAID, asked)

    async def test_walk_me_through_what_isnt_kept_here_is_explained(self):
        """"That one needs your watch", and said to the watch: "I don't have a protocol for miniprep." (2027-01-01)"""
        gel = types.SimpleNamespace(title="Pouring a gel")
        for asked, kept, said in (("walk me through a miniprep", (None, []), "First you spin it down."), ("talk me through making piranha", (None, []), "First you spin it down."),
                                  ("start the miniprep protocol", (None, []), "There are no protocols on here yet."), ("walk me through pouring a gel", (gel, []), ask.NEEDS_A_BODY_SAID),
                                  ("walk me through the gel one", (None, [gel, gel]), ask.NEEDS_A_BODY_SAID)):
            ctx = FakeCtx(replies=["First you spin it down."])
            with mock.patch.object(ask.protocols, "find", lambda *_, **__: kept), mock.patch.object(ask.protocols, "all_protocols", lambda *_, **__: []):
                got = await ask.answer(ctx, asked, "the dashboard", page=True)
            self.assertEqual(got["say"], said, asked)


class WhatPuckAskedThem(quick.Case):
    """"Do you mean: My tomatoes are Moneymaker? Say yes, and I'll forget it." -- "Yes" -- "Forgotten.", said the model, and
    it was still kept: each typed request is a conversation of its own, and no question outlived it (2026-12-22)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(notebook, "NOTEBOOK_DIR", Path(tmp.name)), mock.patch.dict(ask._ASKED, clear=True),
                  mock.patch.object(memory, "STATE_DIR", Path(tmp.name) / "memory")):   # (else the real one is written)
            p.start()
            self.addCleanup(p.stop)
        memory.add("My tomatoes are Moneymaker")
        self.asked = []
        self.ctx = FakeCtx(replies=("Forgotten.",))
        reply = self.ctx.brain.reply
        self.ctx.brain.reply = lambda convo, text: self.asked.append(text) or reply(convo, text)

    async def typed(self, text: str, name: str = "My iPhone") -> str:
        said = (await ask.answer(self.ctx, text, name))["say"]
        await ask.settled()
        return said

    def kept(self) -> list[str]:
        return [f.text for f in memory.read()]

    async def test_their_yes_is_the_answer_to_it(self):
        self.assertIn("Say yes, and I'll forget it.", await self.typed("Forget what I told you about tomatoes"))
        self.assertIn("Forgotten", await self.typed("Yes, please"))
        self.assertEqual((self.kept(), self.asked), ([], []))

    async def test_no_other_phone_s_yes_and_none_said_at_the_bench(self):
        offer = "Forget what I told you about tomatoes"
        await self.typed(offer)
        self.assertEqual(await self.typed("Yes", "Lab iPad"), "Forgotten.")   # (the stand-in model's)
        watch = session_mod.Session(mock.Mock(), self.ctx, "watch", own_key=True)
        self.assertIsNone(watch.command_for("Yes."))
        self.assertEqual(self.kept(), ["My tomatoes are Moneymaker"])
        self.assertIn("Forgotten: ", await self.typed("Yes"), "and it is still theirs to answer")
        watch._meant = (commands.Command("volume", level=15, change=True), 0.0, "louder")
        self.assertEqual(await self.typed("Yes"), "Forgotten.", "nor theirs an offer made on the watch")

    async def test_anything_else_ends_it_and_so_do_two_minutes(self):
        offer = "Forget what I told you about tomatoes"
        for between in ("What's on my to-do list?", "How do I store competent cells?", "Set a timer for ten minutes"):
            await self.typed(offer)
            await self.typed(between)
            await self.typed("Yes")
        await self.typed(offer)
        with mock.patch.object(ask, "TYPED_ANSWER_S", 0.0):
            await self.typed("Yes")
        self.assertEqual(self.kept(), ["My tomatoes are Moneymaker"])

    async def test_a_no_a_not_quite_yes_and_what_needs_the_watch(self):
        offer = "Forget what I told you about tomatoes"
        await self.typed(offer)
        self.assertEqual(await self.typed("okay"), "Say yes, and I'll forget it.")
        self.assertEqual(await self.typed("okay"), "Say yes, and I'll forget it.")
        self.assertEqual(await self.typed("okay"), "Okay, I'll keep it.", "asked twice more, then it is a no")
        await self.typed(offer)
        self.assertEqual(await self.typed("What did you say?"), ask.NEEDS_A_BODY_SAID)   # (it is on their screen)
        self.assertEqual(await self.typed("No"), "Okay, I'll keep it.")
        await self.typed("Yes")
        self.assertEqual(self.kept(), ["My tomatoes are Moneymaker"])
        self.assertEqual(self.asked, ["Yes"])

    async def test_the_to_do_it_asked_for(self):
        self.assertEqual(await self.typed("Add something to my to-do list"), "What should I add?")
        self.assertEqual(await self.typed("Buy agarose"), "Added: Buy agarose.")
        self.assertEqual(todo.open_items(), ["Buy agarose"])

    async def test_one_gone_before_the_question_was_not_asked_it(self):
        there = iter((True, True))
        with self.assertRaises(ask.Gone):
            await ask.answer(self.ctx, "Forget what I told you about tomatoes", "My iPhone", lambda: next(there, False))
        await self.typed("Yes")
        self.assertEqual(self.kept(), ["My tomatoes are Moneymaker"])

    async def test_a_protocol_is_described_but_not_offered_where_it_cannot_run(self):
        folder = notebook.NOTEBOOK_DIR / "protocols"
        folder.mkdir()
        (folder / "miniprep.md").write_text("# Miniprep\n\n## Steps\n\n### Spin\nSpin down.\n\n### Mix\nResuspend.\n")
        with mock.patch.object(protocols, "PROTOCOLS_DIR", folder):
            self.assertEqual(await self.typed("What's the protocol for a miniprep?"), "Miniprep: 2 steps.")
            await self.typed("Yes")
            self.assertEqual(self.asked, ["Yes"])
            self.assertEqual(await self.typed("What protocols do you have?"), "I have 1: Miniprep.")


class TheRecordWithAnyName(unittest.TestCase):
    """A Shortcut's name with spaces, curly apostrophes and colons in it: still an exchange in the day's record."""

    def test_quoted_names_and_the_lines_1_14_wrote(self):
        day, at = date(2026, 12, 20), datetime(2026, 12, 20, 9, 0, 0)
        lines = []
        for name, logged in (("Sam’s iPhone", "typed by %r: %r" % ("shortcut:Sam’s iPhone", "what is the Tm")),
                             ("Lab: bench 2", "typed by %r: %r" % ("shortcut:Lab: bench 2", "how long to spin")),
                             ("My iPhone", "typed by shortcut:My iPhone: 'which buffer'")):   # (as 1.14 wrote it)
            lines += [review.Line(at, "1", "INFO", "puck_server.ask", logged),
                      review.Line(at, "1", "INFO", "puck_server.session", f"say: For {name}."),
                      review.Line(at, "1", "INFO", "puck_server.session", "turn (0.0s speech): typed, answered")]
        got = [(t.heard, t.device, t.said) for t in review.assemble(lines, day).turns]
        self.assertEqual(got, [("what is the Tm", "shortcut:Sam’s iPhone", ["For Sam’s iPhone."]),
                               ("how long to spin", "shortcut:Lab: bench 2", ["For Lab: bench 2."]),
                               ("which buffer", "shortcut:My iPhone", ["For My iPhone."])])

    def test_what_ask_writes_is_what_the_review_reads(self):
        import io
        import logging
        out = io.StringIO()
        handler = logging.StreamHandler(out)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger = logging.getLogger("puck_server.ask")
        logger.addHandler(handler)
        old = logger.level
        logger.setLevel(logging.INFO)
        try:
            quick.run(ask.answer(FakeCtx(replies=("Fifty-eight.",)), "what is the Tm of my primer", "Sam’s iPhone"))
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old)
        typed = next(line for line in out.getvalue().splitlines() if line.startswith("typed by"))
        at = datetime(2026, 12, 20, 9, 0, 0)
        d = review.assemble([review.Line(at, "1", "INFO", "puck_server.ask", typed)], date(2026, 12, 20))
        self.assertEqual([(t.heard, t.device) for t in d.turns], [("what is the Tm of my primer", "shortcut:Sam’s iPhone")])
