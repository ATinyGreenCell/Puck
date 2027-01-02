"""The Chat tab (dash/chat.py): texting Puck from the dashboard is answered through ask.py's one path -- the same
conversation the watch shares -- and only behind the dashboard's own door. It never opens a second, tokenless way in,
and a change still needs X-Puck. Busy is said as /puck/ask says it. What was typed goes once, is kept once and is shown
once, whether they stay, leave the tab, or the answer is lost on its way."""

import asyncio
import json
import shutil
import tempfile
import types
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

import pages
import quick
from test_session import FakeCtx

from puck_server import app as app_mod
from puck_server import ask, config, dash, forget, session, todo
from puck_server.dash import chat


def in_two_sentences(brought: list, go_on: asyncio.Event):
    """A brain that writes one sentence, and the second only once go_on is set. brought: what it was asked."""
    async def reply(convo, text):
        brought.append(text)
        convo.messages.append({"role": "user", "content": text})
        yield "Keep them at minus eighty."
        await go_on.wait()
        yield "Thaw them on ice."
        convo.messages.append({"role": "assistant", "content": "Keep them at minus eighty. Thaw them on ice."})
    return reply


class Door(quick.Case):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = self.tmp / "data"
        self.data.mkdir()
        for p in (mock.patch.object(config, "DATA_DIR", self.data), mock.patch.object(dash, "WRONG_PAUSE_S", 0)):
            p.start()
            self.addCleanup(p.stop)
        # FakeCtx (test_session) is the one ask.answer answers on: one conversation (ctx.convo) for every body.
        self.ctx = FakeCtx(replies=("Keep them at minus eighty.", "Thaw them on ice."))
        self.ctx.away = None   # the dashboard's auth reads ctx.away (None: the home door, not the away one)
        self.ctx._conversations = {"puck": self.ctx.convo}   # (as the page is told of them)
        self.app = app_mod.build_dash_app(self.ctx)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.token = self.app["dash_keys"].token()

    def headers(self, token=True, puck=True):
        h = {}
        if token:
            h["Authorization"] = f"Bearer {self.token}"
        if puck:
            h["X-Puck"] = "1"
        return h


class Chat(Door):
    async def say(self, text, **kw):
        return await self.client.post("/api/v1/chat", json={"text": text}, headers=self.headers(**kw))

    async def test_a_typed_question_is_answered_in_the_one_conversation(self):
        r = await self.say("How do I store competent cells?")
        self.assertEqual(r.status, 200)
        got = await r.json()
        self.assertEqual(got["sentences"], ["Keep them at minus eighty.", "Thaw them on ice."])
        self.assertEqual(got["say"], "Keep them at minus eighty. Thaw them on ice.")
        await ask.settled()
        # It joined the one conversation (the same ctx.convo a body speaks in): the question, then Puck's answer.
        pairs = [(m["role"], m["content"]) for m in self.ctx.convo.messages]
        self.assertEqual(pairs[-2:], [("user", "How do I store competent cells?"),
                                      ("assistant", "Keep them at minus eighty. Thaw them on ice.")])

    async def test_a_timer_is_offered_as_a_reminder_since_nothing_rings_from_a_page(self):
        """"A 20 minutes timer for the gel", said the page, "it rings on your watch": nothing had told the watch (2026-12-31)."""
        with mock.patch.object(ask, "datetime", types.SimpleNamespace(now=lambda: datetime(2026, 12, 31, 10, 4, 30))):
            got = await (await self.say("set a timer for 20 minutes for the gel")).json()
        self.assertNotIn("timer", got)
        self.assertEqual(got["say"], "Nothing can ring from this page. Shall I remind you today at 10:25 AM instead, on your "
                                     "watch? Say yes, and I will.")

    async def test_the_yes_sets_that_reminder(self):
        done = []

        async def carried(s, cmd, text, said):
            done.append(cmd)
            yield "Done."
        with mock.patch.object(ask, "datetime", types.SimpleNamespace(now=lambda: datetime(2026, 12, 31, 23, 50))):
            await self.say("20 minute timer")
        with mock.patch.object(session.Session, "carry_out", carried):
            self.assertEqual((await (await self.say("yes")).json())["say"], "Done.")
        self.assertEqual([(c.kind, c.text, c.place) for c in done],
                         [("reminder_set", "20 minutes are over", "tomorrow at 12:10 AM")])

    async def test_a_timer_too_near_for_the_watch_to_hear_of_in_time(self):
        """The watch asks for news every five minutes: a reminder for in two would come after it is due."""
        for asked in ("set a timer for 2 minutes", "set a timer for 90 seconds"):
            self.assertEqual((await (await self.say(asked)).json())["say"], "Nothing can ring from this page. Set that one on your watch.")

    async def test_two_timers_in_one_breath(self):
        got = await (await self.say("set a timer for 20 minutes and another for 40 minutes")).json()
        self.assertNotIn("timer", got)
        self.assertRegex(got["say"], r"^Nothing can ring from this page\. Shall I remind you .* Ask me again for the 40-minute one\.$")

    async def test_each_sentence_comes_as_soon_as_it_is_there(self):
        go_on = asyncio.Event()

        async def slowly(convo, text):
            yield "Keep them at minus eighty."
            await go_on.wait()
            yield "Thaw them on ice."
        self.ctx.brain.reply = slowly
        r = await self.client.post("/api/v1/chat", json={"text": "How do I store competent cells?", "stream": True},
                                   headers=self.headers())
        self.assertEqual((r.status, r.content_type), (200, "application/x-ndjson"))
        first = json.loads(await asyncio.wait_for(r.content.readline(), 5))
        self.assertEqual(first, {"sentence": "Keep them at minus eighty."})   # ...with the second not even written
        go_on.set()
        rest = [json.loads(line) for line in (await r.content.read()).splitlines()]
        self.assertEqual(rest, [{"sentence": "Thaw them on ice."},
                                {"say": "Keep them at minus eighty. Thaw them on ice.",
                                 "sentences": ["Keep them at minus eighty.", "Thaw them on ice."]}])

    async def test_a_page_that_goes_away_half_way_gets_no_more_written(self):
        gone, ended = asyncio.Event(), []

        async def slowly(convo, text):
            try:
                yield "Keep them at minus eighty."
                await gone.wait()
                await asyncio.sleep(0.1)
                yield "Thaw them on ice."
                yield "Never refreeze them."
            finally:
                ended.append(True)
        self.ctx.brain.reply = slowly
        r = await self.client.post("/api/v1/chat", json={"text": "How do I store competent cells?", "stream": True},
                                   headers=self.headers())
        await r.content.readline()
        r.close()
        gone.set()
        for _ in range(100):
            if ended:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(ended, [True], "the brain is let go")
        await ask.settled()
        self.assertEqual(self.ctx.convo.messages, [], "what nobody was there to read isn't in the conversation")

    async def test_busy_is_the_same_with_or_without_the_stream(self):
        self.ctx.live_sessions = {"watch": types.SimpleNamespace(conversation=self.ctx.convo, busy=True, _spec=None)}
        with mock.patch.object(ask, "BUSY_WAIT_S", 0.2):
            r = await self.client.post("/api/v1/chat", json={"text": "hi there", "stream": True}, headers=self.headers())
        self.assertEqual((r.status, (await r.json())["busy"]), (503, True))

    async def test_all_but_the_question_is_read_while_they_type(self):
        read = []
        self.ctx.warm_brain = read.append
        r = await self.client.post("/api/v1/chat/ready", json={}, headers=self.headers())
        self.assertEqual((r.status, await r.json()), (200, {"ok": True}))
        self.assertEqual(len(read), 1)
        self.assertIn("on your Chat page", read[0].briefing)
        self.assertIsNot(read[0], self.ctx.convo)
        self.assertEqual(self.ctx.convo.briefing, "", "the conversation they talk in is left as it is")
        # ...and once more after the answer, with the answer in it
        await self.say("How do I store competent cells?")
        self.assertEqual([m["content"] for m in read[-1].messages][-1], "Keep them at minus eighty. Thaw them on ice.")
        # Not for anybody without the token, nor for another site's page
        for kw in ({"token": False}, {"puck": False}):
            r = await self.client.post("/api/v1/chat/ready", json={}, headers=self.headers(**kw))
            self.assertIn(r.status, (401, 403))
        self.assertEqual(len(read), 2)

    async def test_nothing_is_read_for_the_page_while_somebody_talks_to_puck(self):
        self.ctx.live_sessions = {"watch": types.SimpleNamespace(conversation=self.ctx.convo, busy=False, _spec=None, closed=False)}
        await self.client.post("/api/v1/chat/ready", json={}, headers=self.headers())
        self.assertEqual(getattr(self.ctx, "read_ahead", 0), 0)

    async def test_nothing_is_answered_without_the_dashboard_token(self):
        r = await self.say("How do I store competent cells?", token=False)
        self.assertEqual(r.status, 401)
        self.assertEqual(self.ctx.convo.messages, [], "nothing of an unauthenticated ask reaches the conversation")
        wrong = await self.client.post("/api/v1/chat", json={"text": "hi"},
                                       headers={"X-Puck": "1", "Authorization": "Bearer " + "0" * 64})
        self.assertEqual(wrong.status, 401)
        self.assertEqual(self.ctx.convo.messages, [])

    async def test_a_change_needs_x_puck(self):
        r = await self.say("hi there", puck=False)
        self.assertEqual(r.status, 403)   # the CSRF guard: no other site's page can add X-Puck without asking
        self.assertEqual(self.ctx.convo.messages, [])

    async def test_empty_text_is_a_bad_request(self):
        self.assertEqual((await self.say("   ")).status, 400)

    async def test_busy_while_a_body_is_answering(self):
        self.ctx.live_sessions = {"watch": types.SimpleNamespace(conversation=self.ctx.convo, busy=True, _spec=None)}
        with mock.patch.object(ask, "BUSY_WAIT_S", 0.2):
            r = await self.say("how do I store competent cells")
        self.assertEqual(r.status, 503)
        got = await r.json()
        self.assertEqual((got["busy"], got["say"]), (True, ask.BUSY))


class OnceForEachMessage(Door):
    """A message with an id of its own (ask.Once). An answer that had got lost was asked for again, and the order carried out
    a second time (2027-01-01)."""
    ID = "9f1c20d4b7a3e655"
    CELLS = "How do I store competent cells?"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.brought, self.go_on = [], asyncio.Event()
        self.ctx.brain.reply = in_two_sentences(self.brought, self.go_on)

    async def send(self, text=CELLS, mark=ID, **more):
        return await self.client.post("/api/v1/chat", json={"text": text, "id": mark, **more}, headers=self.headers())

    async def lines(self, **kw):
        r = await self.send(stream=True, **kw)
        self.assertEqual((r.status, r.content_type), (200, "application/x-ndjson"))
        return [json.loads(line) for line in (await r.content.read()).splitlines()]

    def said(self):
        return [(m["role"], m["content"]) for m in self.ctx.convo.messages]

    WHOLE = {"say": "Keep them at minus eighty. Thaw them on ice.", "sentences": ["Keep them at minus eighty.", "Thaw them on ice."]}

    async def test_sent_again_its_answer_comes_again_and_nothing_else_happens(self):
        self.go_on.set()
        first = await self.send()
        self.assertEqual((first.status, await first.json()), (200, self.WHOLE))
        await ask.settled()
        self.assertEqual(await self.lines(), [{"going_on": True}, {"sentence": "Keep them at minus eighty."}, {"sentence": "Thaw them on ice."}, self.WHOLE])
        self.assertEqual(await (await self.send(again=True)).json(), self.WHOLE)
        await ask.settled()
        self.assertEqual(self.brought, [self.CELLS])
        self.assertEqual(self.said(), [("user", self.CELLS), ("assistant", self.WHOLE["say"])])

    async def test_while_it_is_being_answered_the_second_waits_for_the_same_answer(self):
        first = await self.send(stream=True)
        for want in ({"going_on": True}, {"sentence": "Keep them at minus eighty."}):
            self.assertEqual(json.loads(await asyncio.wait_for(first.content.readline(), 5)), want)
        second = await self.send(stream=True)
        for want in ({"going_on": True}, {"sentence": "Keep them at minus eighty."}):   # (from the first sentence on, though that is long said)
            self.assertEqual(json.loads(await asyncio.wait_for(second.content.readline(), 5)), want)
        whole = asyncio.ensure_future(self.send())
        self.go_on.set()
        rest = [[json.loads(line) for line in (await r.content.read()).splitlines()] for r in (first, second)]
        self.assertEqual(rest, [[{"sentence": "Thaw them on ice."}, self.WHOLE]] * 2)
        self.assertEqual(await (await whole).json(), self.WHOLE)
        self.assertEqual(self.brought, [self.CELLS])

    async def test_the_page_that_went_away_half_way_finds_it_answered(self):
        """Without an id nothing more is written then, and nothing of it joins (above): the page asks for this one again."""
        r = await self.send(stream=True)
        for _ in range(2):
            await r.content.readline()
        r.close()
        await asyncio.sleep(0.1)
        self.go_on.set()
        await self.comes(lambda: all(m.end for m in ask._kept(self.ctx).values()))
        await ask.settled()
        self.assertEqual(self.said()[-1], ("assistant", self.WHOLE["say"]))
        self.assertEqual((await self.lines(again=True))[-1], self.WHOLE)
        self.assertEqual(self.brought, [self.CELLS])

    async def round_and_round(self, **how):
        """A question that comes to no end, and its page, which is closed again after a moment. Gives back what Puck has of it."""
        asking = asyncio.ensure_future(self.send(**how))
        await self.comes(lambda: self.brought)
        if how.get("stream"):
            (await asking).close()
        else:
            asking.cancel()
        return ask._kept(self.ctx)["", self.ID]

    async def test_one_that_nobody_follows_any_more_is_given_up(self):
        """A question went round without a sentence, and had the box at work for hours behind a closed page (2027-01-01)."""
        for stream in (True, False):
            with self.subTest(stream=stream):
                self.brought.clear()
                one = await self.round_and_round(stream=stream)
                await asyncio.sleep(ask.ALONE_S - 5)
                self.assertIsNone(one.end, "the page may only have lost us for a moment")
                await asyncio.sleep(2 * chat.STILL_S + 10)   # (that it is gone is noticed at the next line for it)
                self.assertEqual(one.end[0], 500)
                self.assertEqual((await self.lines(again=True))[-1], {"error": "Puck's answer broke off: ask again?"})
                self.assertEqual(self.said(), [])
                ask._kept(self.ctx).clear()

    async def test_as_long_as_somebody_follows_it_goes_on(self):
        r = await self.send(stream=True)
        await asyncio.sleep(3 * ask.ALONE_S)
        self.go_on.set()
        self.assertEqual(json.loads((await r.content.read()).splitlines()[-1]), self.WHOLE)

    async def test_never_mind_that_one(self):
        """The next question doesn't wait for it, and nothing of it is left in the conversation."""
        async def never_mind(mark=self.ID, **headers):
            r = await self.client.post("/api/v1/chat/stop", json={"id": mark}, headers={**self.headers(), **headers})
            return r.status, (await r.json()).get("stopped")
        r = await self.send(stream=True)
        await r.content.readline()
        self.assertEqual(await never_mind("another-message"), (200, False))
        self.assertEqual(await never_mind("../etc"), (400, None))
        token, self.token = self.token, "nobody's"
        self.assertEqual((await never_mind())[0], 401)
        self.token = token
        self.assertEqual(await never_mind(), (200, True))
        told = await (await self.client.get("/api/v1/conversations", headers=self.headers())).json()
        self.assertEqual(told["asked"], [], "a page that is loaded again doesn't take it up again")
        asked_at = asyncio.get_running_loop().time()
        self.go_on.set()
        self.assertEqual((await self.send("And for how long?", "message-2")).status, 200)
        self.assertLess(asyncio.get_running_loop().time() - asked_at, 5.0)
        await ask.settled()
        self.assertEqual(self.said(), [("user", "And for how long?"), ("assistant", self.WHOLE["say"])])
        self.assertEqual(await never_mind(), (200, False), "it was over by then")

    async def test_a_long_think_ends_with_never_mind_and_with_the_page(self):
        """"Think hard ..." is an order as Puck reads it, and orders are carried out to their end: the box went on for minutes,
        and nothing else could be asked (a second review, 2027-01-01)."""
        for how in ("never mind", "the page is closed"):
            with self.subTest(how), mock.patch.object(ask, "ALONE_S", 1.0):
                begun, over = asyncio.Event(), asyncio.Event()

                async def think(convo, text, what):
                    begun.set()
                    try:
                        await asyncio.Event().wait()
                        yield ""
                    finally:
                        over.set()
                self.ctx.brain.think = think
                r = await self.send("Think hard about why my gel is smeared.", f"a-long-think-{how[:3]}", stream=True)
                await asyncio.wait_for(begun.wait(), 10)
                if how == "never mind":
                    await self.client.post("/api/v1/chat/stop", json={"id": f"a-long-think-{how[:3]}"}, headers=self.headers())
                else:
                    r.close()
                await asyncio.wait_for(over.wait(), 30)

    async def comes(self, what):
        async with asyncio.timeout(30):
            while not what():
                await asyncio.sleep(0.02)

    async def test_one_that_puck_knows_nothing_of_is_not_begun_when_only_its_answer_is_asked_for(self):
        """Puck was restarted in between, and the order may have been carried out just before: the page asks by itself, and
        whether to do it again isn't for a page to say."""
        r = await self.send(again=True, stream=True)
        self.assertEqual(r.status, 404)
        self.assertIn("Send it again?", (await r.json())["error"])
        self.assertEqual((self.brought, self.said()), ([], []))

    async def test_a_line_says_so_while_there_is_nothing_to_say_yet(self):
        with mock.patch.object(chat, "STILL_S", 0.05):
            r = await self.send(stream=True)
            still, got = {"going_on": True}, []
            async with asyncio.timeout(30):
                while got[-3:] != [{"sentence": "Keep them at minus eighty."}, still, still]:
                    got.append(json.loads(await r.content.readline()))
            self.go_on.set()
            await r.content.read()
        self.assertEqual(got[:-3], [still] * (len(got) - 3))
        self.assertGreater(len(got), 3, "and one at once")

    async def test_an_id_is_one_message_s_and_looks_like_one(self):
        self.go_on.set()
        await self.send()
        self.assertEqual((await self.send("Start the centrifuge.")).status, 409)
        for mark in ("", "short", "x" * 65, "../../etc/passwd", "h\u00e9llo-w\u00f6rld", 12345678, ["9f1c20d4b7a3e655"], True):
            with self.subTest(mark=mark):
                self.assertEqual((await self.send(mark=mark)).status, 400)
        self.assertEqual(self.brought, [self.CELLS])

    async def test_busy_isn_t_its_answer(self):
        """Nothing was done about it: sent again, it is asked."""
        self.go_on.set()
        self.ctx.live_sessions = {"watch": types.SimpleNamespace(conversation=self.ctx.convo, busy=True, _spec=None)}
        with mock.patch.object(ask, "BUSY_WAIT_S", 0.2):
            r = await self.send()
            self.assertEqual((r.status, (await r.json())["busy"]), (503, True))
            self.assertEqual((await self.lines())[-1], {"say": ask.BUSY, "sentences": [ask.BUSY], "busy": True})
        self.ctx.live_sessions = {}
        self.assertEqual(await (await self.send()).json(), self.WHOLE)

    async def test_what_went_wrong_is(self):
        """(Some of it may have been done.)"""
        asked = []

        async def breaks(ctx, text, name, **_):
            asked.append(text)
            raise RuntimeError("the gel doc is on fire")
        with mock.patch.object(ask, "answer", breaks), self.assertLogs("puck_server.ask", "ERROR"):
            r = await self.send()
            self.assertEqual((r.status, await r.json()), (500, {"error": "that went wrong: Puck's own log says why"}))
            self.assertEqual(await self.lines(), [{"going_on": True}, {"error": "that went wrong: Puck's own log says why"}])
        self.assertEqual(asked, [self.CELLS])

    async def test_an_order_that_broke_off_may_have_been_done(self):
        """Its words came back into the box with "that went wrong" alone, and sent once more the gloves were on the list twice (2027-01-01)."""
        with mock.patch.object(session.Session, "remember_command", side_effect=RuntimeError("the gel doc is on fire")), self.assertLogs("puck_server.ask", "ERROR"):
            r = await self.send("Put gloves on my to-do list.")
        self.assertEqual((r.status, await r.json()), (500, {"error": ask.HALF_DONE_SAID}))
        self.assertEqual(todo.open_items(), ["Gloves"])
        with mock.patch.object(session.Session, "remember_command", side_effect=RuntimeError("the gel doc is on fire")), self.assertLogs("puck_server.ask", "ERROR"):
            r = await self.send("What time is it?", "message-2")
        self.assertEqual(await r.json(), {"error": "that went wrong: Puck's own log says why"}, "nothing was to be done there")

    async def test_each_sign_in_has_its_own(self):
        self.go_on.set()
        await self.send()
        cookies = {}
        for name in ("one", "two"):
            r = await self.client.post("/api/v1/login", json={"token": self.token}, headers={"X-Puck": "1"})
            cookies[name] = r.headers["Set-Cookie"].split(";")[0]
            self.client.session.cookie_jar.clear()

        async def as_(name, **more):
            return await self.client.post("/api/v1/chat", json={"text": "What is the Tm of my primer?", "id": self.ID, **more},
                                          headers={"X-Puck": "1", "Cookie": cookies[name]})
        self.assertEqual((await as_("one", again=True)).status, 404, "another's is unknown to it, other words or not")
        self.assertEqual((await as_("one")).status, 200)
        self.assertEqual((await as_("two", again=True)).status, 404)
        self.assertEqual(self.brought, [self.CELLS, "What is the Tm of my primer?"])

    async def test_no_more_are_kept_than_there_is_room_for(self):
        self.go_on.set()
        kept = lambda: sorted(mark for _, mark in ask._kept(self.ctx))   # noqa: E731
        with mock.patch.object(ask, "KEEP_EACH", 3):
            for n in range(5):
                self.assertEqual((await self.send(f"Question {n}?", f"message-{n}")).status, 200)
            self.assertEqual(kept(), ["message-2", "message-3", "message-4"])
        with mock.patch.object(ask, "KEEP_CHARS", 0):
            await self.send("And another?", "message-5")
            self.assertEqual(kept(), ["message-5"], "(the one being answered is always kept)")
        with mock.patch.object(ask, "KEEP_S", 0.0):
            await self.send("The last?", "message-6")
            self.assertEqual(kept(), ["message-6"])

    async def test_and_no_more_are_begun_than_that(self):
        """What is still being answered isn't given up for the next one: that one is told to wait."""
        begun = []

        async def waits(ctx, text, name, **_):
            begun.append(text)
            await self.go_on.wait()
            return {"say": "Done.", "sentences": ["Done."]}
        with mock.patch.object(ask, "KEEP_EACH", 2), mock.patch.object(ask, "answer", waits):
            under_way = [asyncio.ensure_future(self.send(f"Question {n}?", f"message-{n}")) for n in range(2)]
            await self.comes(lambda: len(begun) == 2)
            r = await self.send("A third?", "message-3")
            self.assertEqual((r.status, (await r.json())["busy"]), (503, True))
            self.go_on.set()
            self.assertEqual([(await x).status for x in under_way], [200, 200])
            self.assertEqual((await self.send("A third?", "message-3")).status, 200)
        self.assertEqual(len(begun), 3)

    async def test_deleting_something_for_good_leaves_no_answer_here(self):
        self.go_on.set()
        await self.send()
        forget.strip_conversations([forget.Exchange(date(2027, 1, 1), datetime(2027, 1, 1, 9), "Something else.")], self.ctx)
        self.assertEqual(ask._kept(self.ctx), {})
        self.assertEqual((await self.send(again=True)).status, 404)

    async def test_the_conversation_says_which_of_them_it_has(self):
        """A page that is opened again shows each message once: out of the conversation, or as it is being answered."""
        async def told():
            r = await (await self.client.get("/api/v1/conversations", headers=self.headers())).json()
            return [(m["role"], m.get("typed")) for c in r["conversations"] for m in c["latest"]], r["asked"]
        r = await self.send(stream=True)
        for _ in range(2):
            await r.content.readline()
        self.assertEqual(await told(), ([], [{"id": self.ID, "text": self.CELLS}]))
        # Somebody speaks to Puck meanwhile: it joins once that answer is over, and until then it isn't there yet
        body = types.SimpleNamespace(conversation=self.ctx.convo, busy=True, _spec=None)
        self.ctx.live_sessions = {"watch": body}
        self.go_on.set()
        await r.content.read()
        self.assertEqual(await told(), ([], [{"id": self.ID, "text": self.CELLS}]))
        body.busy = False
        await ask.settled()
        self.assertEqual(await told(), ([("user", self.ID), ("assistant", None)], []))


@pages.needs_node
class ChatPage(pages.Pages):
    """The Chat tab's page itself (app.js, run in Node): a typed message is shown as yours, Puck's reply as Puck's, in
    the one conversation; the box is empty from the moment it goes, and has the words again when there is no answer; busy
    is said and nothing is left half-said."""

    async def asyncSetUp(self):
        await super().asyncSetUp()   # (patches the data folders; builds a fake_ctx app we swap for a brain-capable one)
        await self.client.close()
        self.ctx = FakeCtx(replies=("Keep them at minus eighty.", "Thaw them on ice."))
        self.ctx.away = None
        self.ctx._conversations = {"puck": self.ctx.convo}
        self.app = app_mod.build_dash_app(self.ctx)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.token = self.app["dash_keys"].token()

    async def test_a_message_is_sent_and_the_reply_is_shown(self):
        seen = await self.page("""
          const box = await page.until(() => page.$('textarea'));
          page.type(box, 'How do I store competent cells?');
          page.button('Send').click();
          await page.until(() => page.text().includes('minus eighty'));
          await page.still();
          return { text: page.text(), you: page.$$('.bubble.you').map((b) => b.textContent),
                   puck: page.$$('.bubble.puck').map((b) => b.textContent), box: box.value };
        """, at="#/chat")
        await ask.settled()
        self.assertTrue(any("How do I store competent cells?" in t for t in seen["you"]))
        self.assertTrue(any("minus eighty" in t for t in seen["puck"]))
        self.assertEqual(seen["box"], "", "the box empties once the message has gone through")

    async def test_the_first_sentence_is_there_before_the_second_is_written(self):
        go_on = asyncio.Event()

        async def slowly(convo, text):
            yield "Keep them at minus eighty."
            await go_on.wait()
            yield "Thaw them on ice."
        self.ctx.brain.reply = slowly
        seen = await self.page("""
          const box = await page.until(() => page.$('textarea'));
          page.type(box, 'How do I store competent cells?');
          page.button('Send').click();
          const b = await page.until(() => page.$('.bubble.puck.writing'));
          const first = b.textContent, dots = page.$$('.bubble.thinking').length;
          await page.act('go_on');
          await page.until(() => !page.$('.bubble.puck.writing'));
          await page.still();
          return { first, dots, whole: page.$$('.bubble.puck').map((b) => b.textContent), box: box.value };
        """, at="#/chat", go_on=go_on.set)
        self.assertIn("minus eighty", seen["first"])
        self.assertNotIn("Thaw", seen["first"])
        self.assertEqual(seen["dots"], 0, "the sentence took the place of the thinking dots")
        self.assertEqual(seen["whole"], ["PuckKeep them at minus eighty. Thaw them on ice."])
        self.assertEqual(seen["box"], "")

    async def test_an_answer_that_breaks_off_isnt_left_standing(self):
        async def breaks_off(ctx, text, name, still_there=None, tell=None, page=False, mark=""):
            await tell("Keep them at")
            raise ask.Gone("the connection is gone")
        with mock.patch.object(ask, "answer", breaks_off):
            seen = await self.page("""
              const box = await page.until(() => page.$('textarea'));
              page.type(box, 'how do I store competent cells');
              page.button('Send').click();
              await page.until(() => page.toast().includes('broke off'));
              await page.still();
              return { bubbles: page.$$('.bubble').length, box: box.value };
            """, at="#/chat")
        self.assertEqual(seen, {"bubbles": 0, "box": "how do I store competent cells"})

    async def test_puck_gets_ready_when_they_open_the_tab_and_again_as_they_type(self):
        seen = await self.page("""
          const box = await page.until(() => page.$('textarea'));
          await page.still();
          const opened = page.net.asked.filter((a) => a.endsWith('/chat/ready')).length;
          page.type(box, 'how'); page.type(box, 'how do'); page.type(box, 'how do I');
          await page.still();
          return { opened, typed: page.net.asked.filter((a) => a.endsWith('/chat/ready')).length };
        """, at="#/chat")
        self.assertEqual(seen, {"opened": 1, "typed": 1}, "read once, and not again at every letter")

    async def test_busy_is_said_and_the_message_is_not_left_half_said(self):
        self.ctx.live_sessions = {"watch": types.SimpleNamespace(conversation=self.ctx.convo, busy=True, _spec=None)}
        with mock.patch.object(ask, "BUSY_WAIT_S", 0.2):
            seen = await self.page("""
              const box = await page.until(() => page.$('textarea'));
              page.type(box, 'how do I store competent cells');
              page.button('Send').click();
              await page.until(() => page.toast().includes('middle of another answer'));
              await page.still();
              return { toast: page.toast(), puck: page.$$('.bubble.puck').length, box: box.value };
            """, at="#/chat")
        self.assertIn("middle of another answer", seen["toast"])
        self.assertEqual(seen["puck"], 0, "no reply bubble when Puck was busy")
        self.assertEqual(seen["box"], "how do I store competent cells", "the words stay in the box to try again")

    # ── once, wherever they are by then (2027-01-01) ──

    HELPERS = """
      const box = () => page.$('textarea'), bubbles = () => page.$$('.bubble').map((b) => b.textContent.replace(/^(You|Puck)/, '$1: '));
      const asked = () => page.net.sent.filter(([path]) => path === '/api/v1/chat').map(([, sent]) => sent);
      const write = async (words) => { await page.until(box); page.type(box(), words); page.button('Send').click(); };
      const away = async () => { await page.go('#/todo'); await page.until(() => page.text().includes('Open (')); };
      const back = async () => { await page.go('#/chat'); await page.until(box); await page.until(() => !page.net.open || page.$('.bubble')); };
    """
    CELLS, WHOLE = "How do I store competent cells?", "Puck: Keep them at minus eighty. Thaw them on ice."

    def slowly(self) -> asyncio.Event:
        """What its second sentence waits for."""
        self.brought, go_on = [], asyncio.Event()
        self.ctx.brain.reply = in_two_sentences(self.brought, go_on)
        return go_on

    async def at_the_chat(self, scenario, **acts):
        return await self.page(self.HELPERS + scenario, at="#/chat", **acts)

    async def test_a_look_at_another_tab_while_it_is_being_answered(self):
        """The message was in its box again, as if it had never gone, and nothing of its answer was to be seen: it was sent
        a second time."""
        go_on = self.slowly()
        seen = await self.at_the_chat("""
          await write('How do I store competent cells?');
          const sent = box().value;
          await page.until(() => page.$('.bubble.puck.writing'));
          await away(); await back(); await page.until(() => page.$('.bubble.puck.writing')); await page.sleep(50);
          const meanwhile = { box: box().value, bubbles: bubbles() };
          await page.act('go_on'); await page.until(() => !page.$('.bubble.puck.writing')); await page.still();
          return { sent, meanwhile, then: bubbles(), box: box().value, asked: asked().length };
        """, go_on=go_on.set)
        self.assertEqual((seen["sent"], seen["meanwhile"]), ("", {"box": "", "bubbles": [f"You: {self.CELLS}", "Puck: Keep them at minus eighty."]}))
        self.assertEqual((seen["then"], seen["box"], seen["asked"]), ([f"You: {self.CELLS}", self.WHOLE], "", 1))

    async def test_answered_while_they_were_on_another_tab(self):
        go_on = self.slowly()
        seen = await self.at_the_chat("""
          await write('How do I store competent cells?');
          await page.until(() => page.$('.bubble.puck.writing'));
          await away(); await page.act('go_on'); await page.still();
          const out = [];
          for (let n = 0; n < 2; n++) { await back(); await page.until(() => bubbles().length); await page.still(); out.push([bubbles(), box().value]); await away(); }
          return out;
        """, go_on=go_on.set)
        self.assertEqual(seen, [[[f"You: {self.CELLS}", self.WHOLE], ""]] * 2)

    async def test_one_that_takes_long_can_be_let_go(self):
        """(It may go round and round. One at a time, and a page that was loaded again took it up again: there was no way out.)"""
        brought = []

        async def reply(convo, text):
            brought.append(text)
            convo.messages.append({"role": "user", "content": text})
            if "primes" in text:
                await asyncio.Event().wait()
            yield "Fifty-eight degrees."
            convo.messages.append({"role": "assistant", "content": "Fifty-eight degrees."})
        self.ctx.brain.reply = reply
        with mock.patch.object(chat, "STILL_S", 0.05):
            out = await self.at_the_chat("""
              await write('How many primes are there?'); const way = await page.until(() => page.button('Never mind'));
              const says = page.$('.bubble .note').textContent; await page.sleep(150); const same = page.button('Never mind') === way;
              way.click(); const gone = [bubbles(), page.button('Send').disabled, box().value];
              await write('What is the Tm of my primer?'); await page.until(() => /Fifty-eight/.test(page.text()) && !page.$('.bubble.puck.writing'));
              return { says, same, gone, bubbles: bubbles() };
            """)
        self.assertEqual(out["says"], "Puck is still thinking.Never mind")
        self.assertTrue(out["same"], "the button was another one at each line, under a finger perhaps")
        self.assertEqual(out["gone"], [[], False, ""])
        self.assertEqual(out["bubbles"], ["You: What is the Tm of my primer?", "Puck: Fifty-eight degrees."])
        self.assertEqual(brought, ["How many primes are there?", "What is the Tm of my primer?"])
        self.assertEqual([m["content"] for m in self.ctx.convo.messages], ["What is the Tm of my primer?", "Fifty-eight degrees."])

    async def test_what_is_typed_meanwhile_is_the_next_message(self):
        """It was typed on to the one that was on its way: two questions in one."""
        go_on = self.slowly()
        seen = await self.at_the_chat("""
          await write('How do I store competent cells?');
          await page.until(() => page.$('.bubble.puck.writing'));
          page.type(box(), box().value + 'And how long do they keep?'); page.press(box(), 'Enter');
          const said = page.toast(), one = asked().length;
          await page.act('go_on'); await page.until(() => !page.$('.bubble.puck.writing')); await page.still();
          return [one, said, box().value, bubbles()];
        """, go_on=go_on.set)
        self.assertEqual(seen, [1, "Puck is still answering: one at a time.", "And how long do they keep?", [f"You: {self.CELLS}", self.WHOLE]])

    async def test_a_page_loaded_again_in_the_middle_shows_what_it_had_asked(self):
        go_on = self.slowly()
        await self.at_the_chat("""
          await write('How do I store competent cells?'); await page.until(() => page.$('.bubble.puck.writing'));
        """)
        seen = await self.at_the_chat("""
          await page.until(() => page.$('.bubble.puck.writing')); const first = bubbles();
          await page.act('go_on'); await page.until(() => !page.$('.bubble.puck.writing')); await page.still();
          return [first, bubbles()];
        """, go_on=go_on.set)
        self.assertEqual(seen, [[f"You: {self.CELLS}", "Puck: Keep them at minus eighty."], [f"You: {self.CELLS}", self.WHOLE]])
        self.assertEqual(self.brought, [self.CELLS])

    async def test_an_answer_that_gets_lost_is_fetched_and_nothing_done_twice(self):
        """The connection broke: in the middle of the answer, or just as all of it was there."""
        for when, cut in {"in the middle": "await page.until(() => page.$('.bubble.puck.writing')); page.net.cut();",
                          "at its end": ""}.items():
            with self.subTest(when):
                go_on = self.slowly()
                self.ctx.convo.messages.clear()
                seen = await self.at_the_chat("""
                  page.hurry(10); let n = 0;
                  if (%s) { page.net.after = async (_, path) => { if (path === '/api/v1/chat' && !n++) { await page.act('go_on'); throw new TypeError('network error'); } }; }
                  await write('How do I store competent cells?');
                  %s
                  await page.until(() => page.$('.note') && page.$('.note').textContent); const note = page.$('.note').textContent;
                  await page.act('go_on');
                  await page.until(() => /Thaw/.test(page.text()) && !page.$('.bubble.puck.writing'));
                  return { note, bubbles: bubbles(), box: box().value, again: asked().map((a) => a.again), ids: new Set(asked().map((a) => a.id)).size };
                """ % ("false" if cut else "true", cut), go_on=go_on.set)
                self.assertEqual(seen["note"], "Puck isn't answering. I'm still trying to get its answer.")
                self.assertEqual((seen["bubbles"], seen["box"]), ([f"You: {self.CELLS}", self.WHOLE], ""))
                self.assertEqual((seen["again"][0], set(seen["again"][1:]), seen["ids"]), (False, {True}, 1))
                self.assertEqual(self.brought, [self.CELLS])

    async def test_after_a_restart_it_is_for_them_to_send_it_again(self):
        go_on = self.slowly()

        def restarted():
            self.ctx.typed_once = {}
        seen = await self.at_the_chat("""
          page.hurry(10);
          await write('Start the centrifuge.'); await page.until(() => page.$('.bubble.puck.writing'));
          await page.act('restarted'); page.net.cut();
          await page.until(() => /Send it again/.test(page.toast()));
          return [bubbles(), box().value, page.button('Send').disabled];
        """, restarted=restarted)
        go_on.set()
        self.assertEqual(seen, [[], "Start the centrifuge.", False])
        self.assertEqual(self.brought, ["Start the centrifuge."])

    async def test_when_no_answer_ever_comes_the_words_are_in_the_box_again(self):
        """...under the same id as long as they are the same: should it have got there after all, it isn't done twice."""
        go_on = self.slowly()
        seen = await self.at_the_chat("""
          page.hurry(30);
          await write('How do I store competent cells?'); await page.until(() => page.$('.bubble.puck.writing'));
          page.net.down = true; page.net.cut();
          await page.until(() => /isn't answering/.test(page.toast()) && box().value);
          const out = { bubbles: bubbles(), box: box().value };
          page.net.down = false; await page.act('go_on'); page.button('Send').click();
          await page.until(() => /Thaw/.test(page.text()) && !page.$('.bubble.puck.writing'));
          return { ...out, ids: new Set(asked().map((a) => a.id)).size, then: bubbles() };
        """, go_on=go_on.set)
        self.assertEqual(seen, {"bubbles": [], "box": self.CELLS, "ids": 1, "then": [f"You: {self.CELLS}", self.WHOLE]})
        self.assertEqual(self.brought, [self.CELLS])

    async def test_it_had_got_there_after_all_and_doesn_t_wait_in_the_box(self):
        go_on = self.slowly()
        seen = await self.at_the_chat("""
          page.hurry(30);
          await write('How do I store competent cells?'); await page.until(() => page.$('.bubble.puck.writing'));
          page.net.down = true; page.net.cut(); await page.act('go_on');
          await page.until(() => /isn't answering/.test(page.toast()) && box().value);
          page.net.down = false; await away(); await back(); await page.until(() => bubbles().length && !box().value);
          return [bubbles(), box().value];
        """, go_on=go_on.set)
        self.assertEqual(seen, [[f"You: {self.CELLS}", self.WHOLE], ""])

    async def test_one_that_failed_while_other_words_were_in_the_box(self):
        """They are left alone, and it stays where it is with what was the matter."""
        self.ctx.live_sessions = {"watch": types.SimpleNamespace(conversation=self.ctx.convo, busy=True, _spec=None)}
        self.slowly().set()
        with mock.patch.object(ask, "BUSY_WAIT_S", 0.3):
            seen = await self.at_the_chat("""
              await write('How do I store competent cells?'); page.type(box(), 'And how long');
              await page.until(() => page.button('Send again')); const out = [bubbles(), box().value];
              await away(); await back(); out.push(!!await page.until(() => page.button('Send again')));
              await page.act('quiet'); page.button('Send again').click();
              await page.until(() => /Thaw/.test(page.text()) && !page.$('.bubble.puck.writing')); await page.still();
              return [...out, bubbles(), box().value];
            """, quiet=lambda: self.ctx.live_sessions.clear())
        self.assertEqual(seen, [[f"You: {self.CELLS}{ask.BUSY}Send againNever mind"], "And how long", True,
                                [f"You: {self.CELLS}", self.WHOLE], "And how long"])

    async def test_signed_out_on_purpose_nothing_of_it_is_left_for_the_next_one(self):
        go_on = self.slowly()
        seen = await self.at_the_chat(f"""
          await write('How do I store competent cells?'); await page.until(() => page.$('.bubble.puck.writing'));
          page.net.down = true; page.net.cut(); page.button('Sign out').click(); const token = await page.until(() => page.$('input[type="password"]'));
          page.net.down = false; await page.act('go_on'); await page.act('forgotten');
          page.type(token, {json.dumps(self.token)}); page.$('form').dispatchEvent(new page.Ev('submit'));
          await page.until(() => page.text().includes('Say hello')); await page.still();
          return [bubbles(), box().value];
        """, go_on=go_on.set, forgotten=self.ctx.convo.messages.clear)
        self.assertEqual(seen, [[], ""])

    async def test_what_was_said_before_and_can_t_be_had(self):
        """It said "Say hello", as if nothing ever had been."""
        self.ctx.convo.messages += [{"role": "user", "content": "Good morning."}, {"role": "assistant", "content": "Good morning."}]
        seen = await self.at_the_chat("""
          page.net.before = async (_, path) => { if (path === '/api/v1/conversations') throw new TypeError('Failed to fetch'); };
          await away(); await back(); const again = await page.until(() => page.button('Try again'));
          const said = page.text(); page.net.before = null; again.click();
          await page.until(() => bubbles().length); await page.still();
          return [said.includes('Say hello'), said.includes("can't be shown"), bubbles(), !!page.button('Try again')];
        """)
        self.assertEqual(seen, [False, True, ["You: Good morning.", "Puck: Good morning."], False])

    async def test_who_reads_along_sees_each_sentence_and_who_reads_further_up_stays_there(self):
        """It was looked at after the sentence had been added, and then the end was too far off to be followed: until the
        last one, which took everybody down with it."""
        for reads_along in (True, False):
            with self.subTest(reads_along=reads_along):
                go_on = self.slowly()
                self.ctx.convo.messages.clear()
                seen = await self.at_the_chat("""
                  await page.until(() => page.$('.thread')); await page.still();
                  const t = page.$('.thread'); t.clientHeight = 300;   // (each bubble is as high as it has words)
                  Object.defineProperty(t, 'scrollHeight', { get: () => 300 + 10 * bubbles().join('').length });
                  await write('How do I store competent cells?'); const at_once = t.scrollTop;
                  if (!%s) t.scrollTop = 0;
                  await page.until(() => page.$('.bubble.puck.writing')); const first = t.scrollTop, end = t.scrollHeight;
                  await page.act('go_on'); await page.until(() => !page.$('.bubble.puck.writing')); await page.still();
                  return { at_once: at_once > 300, first: first === end, last: t.scrollTop === t.scrollHeight, up: t.scrollTop === 0 };
                """ % json.dumps(reads_along), go_on=go_on.set)
                self.assertEqual(seen, {"at_once": True, "first": reads_along, "last": reads_along, "up": not reads_along})


if __name__ == "__main__":
    import unittest
    unittest.main()
