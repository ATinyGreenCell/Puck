"""What Puck needs to know about a wish. The night's draft may come back with a question instead of a skill. It was written
under the wish and said to nobody: "What's waiting for me?" -- "Nothing is waiting for you." And the wish made again with the
answer in it, as Puck told them to, went on the list as a second wish, while the first went on asking (2026-12-25)."""

import asyncio
import json
import os
import sys
import tempfile
import time
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import test_audit_blind_selfchange as selfchange  # noqa: E402
import test_bugs  # noqa: E402
import test_drafts  # noqa: E402
import test_forget  # noqa: E402
from test_audit_blind_asks import FastTalk  # noqa: E402

from puck_server import dash, fixes, forget, session, wishes  # noqa: E402
from puck_server.skills import _draft  # noqa: E402

PHOTOS, BY = "sorting my photos", "What should sorting your photos go by \u2014 the date, or what is on them?"
READER, HOW = "read the plate reader", "How does the plate reader connect?"
I_ASK = f"I have a question about your wish, {PHOTOS}: {BY}"


def asked(text=PHOTOS, question=BY, day=None):
    wishes.add(text, day or date.today() - timedelta(days=1))
    wishes.note(wishes.read()[-1].key, "Asked", question, day or date.today())


def listed():
    return [(w.text, [(n.what, n.rest) for n in w.notes]) for w in wishes.read()]


class TheList(test_bugs.Folder):
    def test_made_again_with_the_answer_in_it_in_whatever_form(self):
        for text in ("sort my photos by date", "sort photos by the date they were taken", "have my photos sorted by date"):
            with self.subTest(text):
                wishes.path().unlink(missing_ok=True)
                asked()
                self.assertTrue(wishes.wish(text).startswith(f"Updated your wish: {text}. Tonight"))
                self.assertEqual(listed(), [(text, [])])

    def test_and_so_when_the_answer_was_misheard(self):
        asked()
        wishes.answer(wishes.read()[0].key, "buy a date")
        self.assertTrue(wishes.wish("sort my photos by date").startswith("Updated your wish"))
        self.assertEqual(listed(), [("sort my photos by date", [])])

    def test_made_again_without_one_it_is_asked_again(self):
        asked()
        self.assertEqual(wishes.wish("sort my photos"), f"That's on your wish list already: {PHOTOS}. {BY}")
        self.assertEqual(len(listed()), 1)

    def test_the_forms_of_a_word(self):
        for words in ("sort sorts sorted sorting", "note notes", "flip flips flipped flipping", "write writes writing", "plate plates",
                      "class classes", "run runs running", "evening evenings", "string strings", "speed speeds", "box boxes", "use uses"):
            self.assertEqual(len({wishes._stem(w) for w in words.split()}), 1, words)
        for words in ("plate plan", "read red", "print printer", "gel gene", "bring bread", "red reed"):
            self.assertEqual(len({wishes._stem(w) for w in words.split()}), 2, words)

    def test_another_wish_is_another(self):
        asked()
        for text in ("print my photos", "sort my samples", "read the barcode reader"):
            self.assertTrue(wishes.wish(text).startswith("On your wish list"), text)
        self.assertEqual(len(listed()), 4)
        wishes.note(wishes.read()[1].key, "Tried", "it didn't read")   # (nothing asked about this one: another way to say it is new)
        self.assertTrue(wishes.wish("printing my photos").startswith("On your wish list"))

    def test_read_out_the_question_comes_last(self):
        asked()
        self.assertEqual(wishes.say_list(), ["1 wish on your list.", f"1: {PHOTOS}. I need to know something first.", BY])
        wishes.add("flip a coin")
        self.assertEqual(wishes.say_list()[-2:], ["2: flip a coin. Not tried yet.", f"About {PHOTOS}: {BY}"])
        wishes.answer(wishes.read()[0].key, "by date")
        self.assertEqual(wishes.say_list()[1:], [f"1: {PHOTOS}. You've answered my question, so I'll try again tonight.",
                                                 "2: flip a coin. Not tried yet."])

    def test_answered_it_is_tried_again_as_often_as_a_new_one(self):
        asked()
        wish = lambda: wishes.read()[0]   # noqa: E731
        self.assertFalse(wish().open_for_drafting())
        wishes.note(wish().key, "Answered", "by date")
        for _ in range(wishes.TRIES):
            self.assertTrue(wish().open_for_drafting())
            wishes.note(wish().key, "Tried", "it didn't read")
        self.assertFalse(wish().open_for_drafting())
        wishes.note(wish().key, "Answered", "by date")
        self.assertTrue(wish().open_for_drafting(), "what failed before they answered doesn't count")
        for what in ("Asked", "Cannot", "Drafted"):
            wishes.note(wish().key, "Answered", "by date")
            wishes.note(wish().key, what, "x")
            self.assertFalse(wish().open_for_drafting(), what)

    def test_one_taken_off_meanwhile(self):
        self.assertEqual(wishes.answer("no such wish", "by date"), "That one isn't on your wish list any more.")

    def test_what_is_an_answer(self):
        for text, said in {
                "By date.": "By date", "The date.": "The date", "What is on them.": "What is on them", "Both.": "Both",
                "You should go by the date they were taken.": "go by the date they were taken", "By date?": "By date",
                "Never mind.": "", "No thanks.": "", "I don't know.": "", "Not now.": "", "No.": "",
                "Yeah.": None, "Yes.": None, "Mm-hmm.": None, "What do you mean?": None, "What time is it?": None,
                "Tell me the time.": None, "Stop.": None, "Set a timer for five minutes.": None,
                "Note that the gel ran at 100 volts.": None, "What should sorting your photos go by?": None}.items():
            self.assertEqual(wishes.said_to(BY, text), said, text)
        for text, said in {"Yes.": "Yes", "Yeah, please.": "Yeah, please", "No.": "No", "No, it shouldn't.": "No, it shouldn't",
                           "No thanks.": "", "Only at night.": "Only at night"}.items():
            self.assertEqual(wishes.said_to("Should it ring when it is done?", text), said, text)
        self.assertIsNone(wishes.said_to("How should it stop: by voice, or when I say stop?", "Stop."), "that is an order, always")
        one = "What should tidying your shelf do \u2014 put the bottles in order, or something else?"
        for text, said in {"Yes.": "Yes, put the bottles in order", "Yeah, please.": "Yeah, please, put the bottles in order",
                           "Something else.": "Something else", "No.": "", "Ask me later.": "", "Another time.": ""}.items():
            self.assertEqual(wishes.said_to(one, text), said, text)
        self.assertIsNone(wishes.said_to("What should it do \u2014 this, that, or the other?", "Yes."), "a yes to which of them?")

    def test_what_is_about_the_wish_itself(self):
        for text in ("Take it off the list.", "Okay, take that off my wish list, please.", "Remove that wish.", "Forget about that wish.",
                     "You can remove that one.", "I don't need it any more.", "I don't need that anymore.", "Never mind, it works now.",
                     "That already works.", "That works already, thanks.", "You can do that already.", "It's not needed any more.", "I no longer need it.",
                     "Scrap that wish.", "Take that wish off."):
            self.assertTrue(wishes._OFF.fullmatch(text), text)
        for text in ("That works.", "I don't want that.", "I don't need that.", "You can do that.", "Forget it.", "Take it off.", "Delete it.",
                     "Take the date off the list of names.", "It works by date.", "Forget that one and go by date.", "Take it from the top.", "Forget my last wish.", "Take that one off."):
            self.assertFalse(wishes._OFF.fullmatch(text), text)


class TheNight(unittest.TestCase):
    setUp, night = test_drafts.AtNight.setUp, test_drafts.AtNight.night

    def test_the_draft_goes_by_the_answer(self):
        wishes.add(READER)
        self.night(f"NEEDS: {HOW}")
        self.assertEqual(self.night(), [], "not before it is answered")
        wishes.answer(wishes.read()[0].key, "over USB")
        model, short = test_drafts.FakeModel("NEEDS: Which model is it?"), READER
        _draft.run(ask=model, wait=False, settings=object(), today=date(2026, 12, 22))
        self.assertIn(f'----------\n{short} (Asked "{HOW}", they said: "over USB".)\n----------', model.asked[0][-1]["content"])
        self.assertEqual([what for what, _ in listed()[0][1]], ["Asked", "Answered", "Asked"])
        self.assertEqual(wishes.read()[0].question, "Which model is it?")


class InAConversation(FastTalk):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.told = Path(tmp.name) / "fixes" / "wishes-told.json"
        for patch in (mock.patch.dict(os.environ, {"PUCK_FIXES": str(self.told.parent)}),
                      mock.patch.object(fixes, "waiting_skills", lambda: [])):
            patch.start()
            self.addCleanup(patch.stop)

    async def test_asked_what_is_waiting_puck_asks_it_and_takes_the_answer(self):
        self.assertIn("Nothing is waiting for you", await self.say("What's waiting for me?"))
        asked()
        self.assertEqual(await self.say("What's waiting for me?"), I_ASK)
        self.assertEqual(self.s._question_open(), "_wish_ask")
        self.assertEqual(await self.say("By date."), "Got it: By date. Tonight I'll try again to draft a skill for it.")
        self.assertEqual(listed(), [(PHOTOS, [("Asked", BY), ("Answered", "By date")])])
        self.assertEqual((self.ctx.asked, self.s._question_open()), ([], ""), "no model, and nothing open")
        self.assertIn("Nothing is waiting for you", await self.say("What's waiting for me?"))
        self.assertTrue([m for m in self.s.conversation.messages if m["role"] == "user"][-2].get("dictated"), "never searched for")

    async def test_the_list_asks_it_too_and_so_does_the_same_wish_made_again(self):
        for said in ("What's on my wish list?", "I wish you could sort my photos."):
            with self.subTest(said):
                wishes.path().unlink(missing_ok=True)
                asked()
                self.assertTrue((await self.say(said)).endswith(BY))
                self.assertIn("Got it: The date.", await self.say("The date."))
                self.assertEqual(listed()[0][1][-1], ("Answered", "The date"))

    async def test_never_mind_leaves_it_as_it_was(self):
        asked()
        for said in ("Never mind.", "No thanks.", "I don't know."):
            await self.say("What's waiting for me?")
            self.assertEqual(await self.say(said), "Okay. It stays on your wish list.")
        self.assertEqual(listed(), [(PHOTOS, [("Asked", BY)])])
        self.assertEqual(await self.say("What's waiting for me?"), I_ASK)

    async def test_that_wish_is_the_one_it_asks_about(self):
        for said in ("Take it off the list.", "Forget that wish.", "Never mind, it works now."):
            with self.subTest(said):
                wishes.path().unlink(missing_ok=True)
                wishes.add("print my photos")   # (one with the same word in it, and an older one)
                asked()
                await self.say("What's waiting for me?")
                self.assertEqual(await self.say(said), f"Taken off your wish list: {PHOTOS}.")
                self.assertEqual(listed(), [("print my photos", [])])
        self.assertIn("Which wish?", await self.say("Forget that wish."), "and not any more later")
        asked("sorting my samples")
        wishes.add("flip a coin")
        await self.say("What's waiting for me?")
        self.assertIn("Which wish?", await self.say("Forget my last wish."), "that is another one")
        self.assertEqual(len(listed()), 3)

    async def test_whatever_puck_does_when_told_to_is_done(self):
        asked()
        for said, done in {"Set a timer for five minutes.": "Timer set for 5 minutes", "Note that the gel ran at 100 volts.": "Noted",
                           "I wish you could flip a coin.": "On your wish list: flip a coin"}.items():
            await self.say("What's waiting for me?")
            self.assertIn(done, await self.say(said))
        self.assertEqual(listed()[0], (PHOTOS, [("Asked", BY)]))
        self.assertEqual([s for s, _ in self.running()], [300])

    async def test_a_wish_may_be_the_answer(self):
        asked()
        await self.say("What's waiting for me?")
        self.assertIn("Got it: put the newest photos first.", await self.say("I wish you could put the newest photos first."))
        self.assertEqual(listed(), [(PHOTOS, [("Asked", BY), ("Answered", "put the newest photos first")])])

    async def test_said_again_it_waits_from_then(self):
        asked()
        for again in ("Say that again.", "Sorry?", "What?"):
            await self.say("What's waiting for me?")
            self.assertEqual(await self.say(again), I_ASK, again)
            self.assertEqual(self.s._question_open(), "_wish_ask", again)
        self.assertIn("Got it: By date.", await self.say("By date."))

    async def test_later_or_after_something_else_it_is_no_answer(self):
        asked()
        await self.say("What's waiting for me?")
        await self.say("What time is it?")
        self.assertIsNone(self.s.command_for("By date."))
        await self.say("What's waiting for me?")
        self.assertIsNotNone(self.s.command_for("By date."))
        self.s._wish_ask = (self.s._wish_ask[0], time.monotonic() - wishes.WAITS_S - 1)
        self.s.conversation.spoke_at = time.monotonic() - wishes.WAITS_S - 1
        self.assertIsNone(self.s.command_for("By date."))

    async def test_a_fix_comes_before_it(self):
        asked()
        fix = types.SimpleNamespace(id="x", heard="Torch away.", like="", does="turn the light off", checks={"said": "all my tests pass with it"})
        with mock.patch.object(fixes, "ready", lambda *a: [fix]), mock.patch.object(fixes, "mark_told"), \
                mock.patch.object(session.Session, "_fixes_to_watch", mock.AsyncMock()):
            said = await self.say("What's waiting for me?")
        self.assertIn("Torch away", said)
        self.assertTrue(said.endswith(BY))


class SaidUnasked(selfchange.Here):
    """Once, after an answer of Puck's the day after: it had promised to try that night, and that was the last they heard."""

    ASK = "How do I store competent cells?"

    def setUp(self):
        super().setUp()
        soon = mock.patch.object(session, "MENTION_AFTER_S", 0.01)
        soon.start()
        self.addCleanup(soon.stop)

    async def test_once_and_what_they_say_to_it_is_the_answer(self):
        asked()
        s = self.session()
        self.assertEqual((await self.after(s, "What time is it?"))[1], I_ASK)   # (after which it soon stops listening)
        self.assertEqual((s._question_open(), s._quick_follow_up), ("_wish_ask", False), "the microphone stays on for it")
        self.assertIn("Got it: By date.", await self.say(s, "By date."))
        self.assertEqual(listed()[0][1][-1], ("Answered", "By date"))
        self.assertEqual((await self.after(self.session(), self.ASK))[1], "")
        self.assertNotIn("photos", (self.root / "fixes" / "wishes-told.json").read_text(), "none of their words")

    async def test_not_twice_but_the_next_question_about_it_is_news(self):
        asked()
        self.assertEqual((await self.after(self.session(), self.ASK))[1], I_ASK)
        self.assertEqual((await self.after(self.session(), self.ASK))[1], "")
        wishes.answer(wishes.read()[0].key, "by date")
        wishes.note(wishes.read()[0].key, "Asked", "Newest first, or oldest first?")
        self.assertIn("Newest first, or oldest first?", (await self.after(self.session(), self.ASK))[1])

    async def test_nor_when_it_was_asked_already_or_long_ago(self):
        asked()
        s = self.session()
        s._mentioned = True
        await self.say(s, "What's on my wish list?")
        self.assertEqual((await self.after(self.session(), self.ASK))[1], "")
        wishes.path().unlink()
        asked(day=date.today() - wishes.TOLD_FOR - timedelta(days=1))
        self.assertEqual((await self.after(self.session(), self.ASK))[1], "")
        self.assertIn(BY, await self.say(self.session(), "What's waiting for me?"), "it is still there for the asking")

    async def test_one_at_a_time_and_after_what_waits_for_a_yes(self):
        asked()
        asked(READER, HOW)
        self.night("flip a coin for me", selfchange.COIN)
        news = (await self.after(self.session(), self.ASK))[1]
        self.assertIn("I drafted a skill to flip a coin", news)
        self.assertNotIn("?", news)
        self.assertEqual((await self.after(self.session(), self.ASK))[1], I_ASK)
        self.assertEqual((await self.after(self.session(), self.ASK))[1], f"I have a question about your wish, {READER}: {HOW}")
        self.assertEqual((await self.after(self.session(), self.ASK))[1], "")

    async def test_tapped_away_it_is_neither_asked_nor_open_and_comes_another_time(self):
        asked()
        s = self.session()
        await self.say(s, self.ASK)
        before = len(s.ws.sent)
        s.ctx.synthesize = lambda text: asyncio.sleep(0, np.zeros(24000 * 5, np.int16))
        while not self.said(s, before):
            await asyncio.sleep(0.01)
        self.assertEqual(s._question_open(), "_wish_ask", "nothing else is said meanwhile")
        await s.handle_text(json.dumps({"type": "abort"}))   # (a tap, for the next question)
        await asyncio.wait([s.task], timeout=10)
        self.assertEqual((s._question_open(), len(wishes.untold())), ("", 1))
        self.assertIsNone(s.command_for("By date."))
        self.assertEqual((await self.after(self.session(), self.ASK))[1], I_ASK)

    async def test_one_that_cant_be_a_skill_is_told_too(self):
        wishes.add("water my plants")
        wishes.note(wishes.read()[0].key, "Cannot", "a skill can't reach a pump.")
        self.assertEqual((await self.after(self.session(), self.ASK))[1],
                         "I can't make a skill of your wish, water my plants: a skill can't reach a pump.")
        self.assertEqual((await self.after(self.session(), self.ASK))[1], "")
        wishes.add("read the barcode on my plates")
        wishes.note(wishes.read()[1].key, "Cannot", "that takes a camera or a scanner, and a skill has none of these: " + "only the timers, the notes, " * 3)
        self.assertEqual((await self.after(self.session(), self.ASK))[1], "I can't make a skill of your wish, read the barcode "
                         "on my plates. Ask me what's on the wish list to hear why.")
        self.assertIn("that takes a camera", await self.say(self.session(), "What's on the wish list?"))


class Kept(test_forget.World):
    def test_a_deletion_says_the_answer_is_still_on_the_list(self):
        asked(day=date(2026, 12, 19))
        wishes.note(wishes.read()[0].key, "Answered", "by the date they were taken", date(2026, 12, 20))
        e = forget.Exchange(date(2026, 12, 20), datetime(2026, 12, 20, 2, 28, 10), "By the date they were taken.")
        self.assertEqual([x["as"] for x in forget._still_yours([e])], ["wish"])
        self.assertIn("wish list", forget._STAYS["wish"])


class OnTheDashboard(test_bugs.Folder):
    def test_the_question_is_shown(self):
        asked()
        wishes.add("flip a coin")
        self.assertEqual([w["question"] for w in asyncio.run(dash.wishes_list(None, None))["wishes"]], [BY, ""])


if __name__ == "__main__":
    unittest.main()
