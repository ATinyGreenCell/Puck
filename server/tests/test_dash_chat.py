"""The Chat tab (dash/chat.py): texting Puck from the dashboard is answered through ask.py's one path -- the same
conversation the watch shares -- and only behind the dashboard's own door. It never opens a second, tokenless way in,
and a change still needs X-Puck. Busy is said as /puck/ask says it."""

import asyncio
import json
import shutil
import tempfile
import types
from datetime import datetime
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

import pages
import quick
from test_session import FakeCtx

from puck_server import app as app_mod
from puck_server import ask, config, dash, session


class Chat(quick.Case):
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


@pages.needs_node
class ChatPage(pages.Pages):
    """The Chat tab's page itself (app.js, run in Node): a typed message is shown as yours, Puck's reply as Puck's, in
    the one conversation; the box empties only once it has gone through; busy is said and nothing is left half-said."""

    async def asyncSetUp(self):
        await super().asyncSetUp()   # (patches the data folders; builds a fake_ctx app we swap for a brain-capable one)
        await self.client.close()
        self.ctx = FakeCtx(replies=("Keep them at minus eighty.", "Thaw them on ice."))
        self.ctx.away = None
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
        async def breaks_off(ctx, text, name, still_there=None, tell=None, page=False):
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


if __name__ == "__main__":
    import unittest
    unittest.main()
