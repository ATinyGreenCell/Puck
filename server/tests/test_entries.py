"""Lab entries that look themselves over (entrycheck.py, entries.py; asked for on 2026-12-24).

The day before, a slip in the strength of a salt had gone into the notebook with the weight that belied it right beside it,
and nobody noticed for a day. What these hold:
- which amounts don't fit, judged by code from what the model has copied out of the entry, and what Puck proposes;
- the question comes in a gap behind "Saved to your notebook.", or in their next conversation; never over a dictation;
- their answer changes that one number and nothing else, the entry as it was is kept, and the conversation knows;
- what comes later is offered as a reminder, one at a time;
- Puck's lines go on top once nobody is talking, their own words stay to the letter below;
- what gives way to something they ask is tried again; nothing here holds a word of an entry on disk.
"""

import asyncio
import json
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
import numpy as np  # noqa: E402
from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestServer  # noqa: E402
from test_brain import chunk  # noqa: E402
from test_reminders import Talk  # noqa: E402

from puck_server import commands, dictation, entries, entrycheck, forget, memory, notebook, reminders, talking, usual  # noqa: E402
from puck_server import session as session_mod  # noqa: E402
from puck_server.brain import Conversation as Conversation_  # noqa: E402
from puck_server.tiiny_brain import TiinyBrain  # noqa: E402

SALTS = ("I made one liter of plant medium. I used MS salts at 3.26 grams per liter in 1000 milliliters, and I weighed 4.265 grams "
         "of it. The pH came to 5.7 with KOH. I will check the plates in three days.")
AMOUNTS = {"weighed": [{"what": "MS salts", "strength": "3.26 grams per liter", "volume": "1000 milliliters",
                        "weighed": "4.265 grams"}], "diluted": []}
LATER = {"later": [{"what": "check the plates", "when": "in three days"}]}
SHORT = {"title": "Plant medium with MS salts", "lines": ["MS salts at 3.26 grams per liter in 1000 milliliters, weighed 4.265 grams",
                                                         "pH 5.7 with KOH", "Check the plates in three days"]}
QUESTION = ("3.26 grams per liter in 1000 milliliters is 3.26 grams, but you weighed 4.265. "
            "Did you mean 4.26 grams per liter?")


class Conversation(Talk):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        draft = mock.patch.object(dictation, "STATE_FILE", Path(self.tmp.name) / "dictation.json")
        draft.start()
        self.addCleanup(draft.stop)
        await super().asyncSetUp()

    def begin(self, **kw):
        super().begin(**kw)
        self.answers = {"weighed": AMOUNTS, "later": LATER, "title": SHORT}
        self.listed: list[str] = []

        async def listed(system, question, schema, *, most, for_them=False):
            what = schema["required"][0]
            self.waited_for = for_them
            self.listed.append(what if what != "1" else "left out")
            got = self.answers.get(what) if what != "1" else self.left_out(question, schema)
            if isinstance(got, BaseException):
                raise got
            return got
        self.ctx.brain.listed = listed
        file = Path(self.tmp.name) / "entry-checks.json"
        file.unlink(missing_ok=True)
        usual.path().unlink(missing_ok=True)
        self.checker = self.ctx.entry_checks = entries.Checker(self.ctx, file)

    def left_out(self, question, schema):
        """The second look: nothing more to find, unless a test knows better."""
        return dict.fromkeys(schema["required"], "none")

    def said(self, since=0):
        return " ".join(o["text"] for _, k, o in self.ws.sent[since:] if k == "json" and o.get("state") == "sentence_start")

    async def entry(self, text, begin="Start a lab entry."):
        """Dictated, and ended: what Puck says to that."""
        await self.say(begin)
        self.s._dictation.text = f"{self.s._dictation.text} {text}".strip()
        since = len(self.ws.sent)
        audio = np.full(16000, 0.1, np.float32)
        self.s.start(self.s.reply_to_audio(audio, 0.0, text="End note.", cmd=commands.Command("note_end")))
        for _ in range(500):
            await asyncio.sleep(0.01)
            if not self.s.busy:
                break
        return self.said(since)

    async def gap(self, looks=3):
        """What Puck says by itself after a quiet moment."""
        since = len(self.ws.sent)
        for _ in range(looks):
            self.s._last_words = self.s._last_activity = time.monotonic() - 3
            await self.checker.look()
            for _ in range(300):
                await asyncio.sleep(0.01)
                if not self.s.busy and not self.s._background:
                    break
        return self.said(since)

    async def quiet(self):
        """Nobody has talked to Puck for a while."""
        live, self.ctx.live_sessions = self.ctx.live_sessions, {}
        for _ in range(8):   # (one entry at a time)
            self.checker._open_at = time.monotonic() - entries.QUIET_S - 1
            await self.checker.look()
        self.ctx.live_sessions = live

    def page(self):
        return notebook.read_day(notebook.day_file(datetime.now()))[1]


class Asked(Conversation):
    async def test_the_number_that_was_wrong_for_a_day(self):
        self.assertIn("Saved to your notebook.", await self.entry(SALTS))
        self.assertEqual(await self.gap(), QUESTION)
        said = await self.say("Yes.")
        self.assertTrue(said.startswith("Fixed: 4.26 grams per liter, not 3.26. Shall I remind you on "), said)
        self.assertTrue(said.endswith(" at 9 AM to check the plates?"), said)
        self.assertEqual(self.page()[0].text, SALTS.replace("3.26", "4.26"), "that number, and nothing else")
        (old,) = notebook.history(f"{datetime.now():%Y-%m-%d}")
        self.assertEqual(old["text"], SALTS, "the entry as it was is kept")
        remembered = next(m["content"] for m in self.s.conversation.messages if m.get("dictated"))
        self.assertIn("4.26 grams per liter", remembered)
        self.assertNotIn("3.26", remembered)
        self.assertIn("I'll remind you on ", await self.say("Yes, please."))
        self.assertEqual([r.text for r in reminders.waiting()], ["check the plates"])
        self.assertEqual(await self.gap(), "", "and that is all")

    async def test_it_should_be_another_one(self):
        for answer, then, fixed in (("No.", "It's 4.27.", "4.27 grams per liter, not 3.26"),
                                    ("No, it's 4.27 grams per liter.", None, "4.27 grams per liter, not 3.26"),
                                    ("I weighed 3.265 grams.", None, "3.265 grams, not 4.265"),
                                    ("The weight.", "3.26.", "3.26 grams, not 4.265"),
                                    ("The volume was 1.2 liters.", None, "1.2 liters, not 1000 milliliters")):
            with self.subTest(answer):
                self.begin()
                self.answers["later"] = {"later": []}
                await self.entry(SALTS)
                self.assertEqual(await self.gap(), QUESTION)
                said = await self.say(answer)
                if then:
                    self.assertTrue(said.endswith("?") or said.endswith("Or say leave it."), said)
                    said = await self.say(then)
                self.assertTrue(said.startswith(f"Fixed: {fixed}."), said)

    async def test_what_still_does_not_fit_is_marked(self):
        self.answers["later"] = {"later": []}
        await self.entry(SALTS)
        await self.gap()
        self.assertEqual(await self.say("It's 2.26 grams per liter."),
                         "Fixed: 2.26 grams per liter, not 3.26. It still doesn't add up, so I'll mark it as something to check.")
        await self.quiet()
        self.assertIn("> - **To check:** 2.26 grams per liter in 1000 milliliters is 2.26 grams, but 4.265 grams were weighed.",
                      self.page()[0].text)

    async def test_it_is_right_as_it_stands(self):
        for answer in ("Leave it.", "No, that's right.", "Never mind.", "It's right as it is."):
            with self.subTest(answer):
                self.begin()
                await self.entry(SALTS)
                await self.gap()
                self.assertTrue((await self.say(answer)).startswith("Okay, I'll leave it as it is. Shall I remind you on "))
                self.assertEqual(self.page()[-1].text, SALTS)
                await self.say("No, thanks.")
                await self.quiet()
                self.assertNotIn("To check", self.page()[-1].text)

    async def test_a_yes_to_what_it_proposes(self):
        (d,) = entrycheck.doubts(SALTS, AMOUNTS)
        for said in ("Yes.", "Yeah, that's right.", "That's right.", "Correct.", "Yes, that's what I meant.", "I did.", "Fix it, please.",
                     "Yes please, change it.", "Oh, sorry, yes.", "Exactly.", "4.26.", "Yes, 4.26.", "You're right."):
            with self.subTest(said):
                cmd = entries.AboutEntries._an_answer(d, "", said)
                self.assertEqual((cmd.kind, cmd.label, cmd.level, cmd.place), ("entry_fix", "strength", 4.26, "g/L"))
        for said, kind in (("No, that's right.", "entry_right"), ("No, it's correct.", "entry_right"), ("No.", "entry_ask"),
                           ("I don't know.", "entry_later"), ("I'm not sure.", "entry_later"), ("Not now.", "entry_later"),
                           ("Never mind.", "entry_right"), ("I'd have to check.", "entry_later")):
            with self.subTest(said):
                self.assertEqual(entries.AboutEntries._an_answer(d, "", said).kind, kind)
        for said in ("What time is it?", "Set a timer for five minutes.", "The gel ran at 120 volts.", "What's the molar mass of KOH?"):
            with self.subTest(said):
                self.assertIsNone(entries.AboutEntries._an_answer(d, "", said))

    async def test_nobody_knows_or_nobody_answers(self):
        await self.entry(SALTS)
        await self.gap()
        said = await self.say("I don't know.")
        self.assertTrue(said.startswith("Okay. I'll mark it in the notebook as something to check. Shall I remind you"), said)
        await self.say("No.")
        await self.quiet()
        block, words = notebook.parted(self.page()[0].text)
        self.assertIn("> - **To check:** 3.26 grams per liter in 1000 milliliters is 3.26 grams, but 4.265 grams were weighed.", block)
        self.assertEqual(words, SALTS)

    async def test_they_go_on_to_something_else(self):
        await self.entry(SALTS)
        await self.gap()
        self.assertNotIn("Shall I remind", await self.say("What time is it?"))
        said = await self.gap()
        self.assertTrue(said.startswith("About your lab entry of "), said)
        self.assertIn(" to check the plates?", said)
        self.assertEqual(await self.say("Yes, but at ten."), f"I'll remind you {self.day(3)} at 10 AM to check the plates.")
        await self.quiet()
        self.assertIn("**To check:** 3.26", self.page()[0].text)
        self.assertEqual(await self.gap(), "", "asked once")

    def day(self, ahead):
        return f"on {datetime.now() + timedelta(days=ahead):%A}"

    async def test_an_entry_that_is_right_gets_no_question(self):
        self.answers |= {"weighed": {"weighed": [{**AMOUNTS["weighed"][0], "strength": "4.26 grams per liter"}], "diluted": []},
                         "later": {"later": []}}
        await self.entry(SALTS.replace("3.26", "4.26"))
        self.assertEqual(await self.gap(), "")

    async def test_nor_one_the_model_has_misread(self):
        for made_up in ({"weighed": [{"what": "MS salts", "strength": "8 grams per liter", "volume": "1000 milliliters", "weighed": "4.265 grams"}]},
                        {"weighed": "nothing"}, {"weighed": [None, 5, {"what": "x"}]}, None):
            with self.subTest(made_up):
                self.answers |= {"weighed": made_up, "later": {"later": [{"what": "order more agar", "when": "in three days"},
                                                                        {"what": "check the plates", "when": "on Friday"}]}}
                await self.entry(SALTS)
                self.assertEqual(await self.gap(), "")

    async def test_the_model_is_not_asked_about_an_entry_without_any(self):
        await self.entry("The gel ran well at 120 volts, and the bands are where they should be.")
        self.assertEqual((await self.gap(), self.listed), ("", []))

    async def test_a_ph_needs_no_model(self):
        self.ctx.brain.listed = None
        await self.entry("Made TAE. The pH came to 83, which is fine for this.")
        self.assertEqual(await self.gap(), "A pH of 83 can't be. Did you mean 8.3?")
        self.assertEqual(await self.say("Yes."), "Fixed: pH 8.3, not 83.")
        self.assertIn("The pH came to 8.3, which", self.page()[0].text)

    async def test_noted_in_one_breath(self):
        self.assertIn("Noted", await self.say("Note that I weighed 4.265 grams of MS salts for 1000 milliliters at 3.26 grams per liter."))
        self.assertEqual(await self.gap(), QUESTION)
        self.assertEqual(await self.say("Yes."), "Fixed: 4.26 grams per liter, not 3.26.")
        self.assertIn("at 4.26 grams per liter", self.page()[0].text)
        self.assertEqual(self.listed, ["weighed"], "what comes later is asked of a lab entry only")

    async def test_with_something_else_in_one_breath(self):
        await self.entry(SALTS)
        await self.gap()
        said = await self.say("Yes, and set a timer for five minutes.")
        self.assertIn("Fixed: 4.26 grams per liter, not 3.26.", said)
        self.assertIn("Timer set for 5 minutes", said)
        self.assertEqual([s for s, _ in self.running()], [300])

    async def test_said_again(self):
        await self.entry(SALTS)
        await self.gap()
        self.assertIn("Did you mean 4.26 grams per liter?", await self.say("Say that again?"))
        self.assertIn("Fixed: 4.26", await self.say("Yes."))

    async def test_changed_or_taken_out_meanwhile(self):
        await self.entry(SALTS)
        await self.gap()
        (e,) = self.page()
        notebook.change_entry(notebook.day_file(datetime.now()), 0, e.sha, "I made medium.")
        self.assertIn("I couldn't find that in the entry any more, so I left it as it is.", await self.say("Yes."))
        self.assertEqual(self.page()[0].text, "I made medium.")

    async def test_the_notebook_cannot_be_written(self):
        await self.entry(SALTS)
        await self.gap()
        with mock.patch.object(notebook, "change_entry", side_effect=OSError("full")), self.assertLogs("puck_server", "ERROR"):
            self.assertIn("Sorry, I couldn't change your notebook.", await self.say("Yes."))
        await self.quiet()
        self.assertIn("**To check:** 3.26", self.page()[0].text)

    async def test_one_amount_is_in_two_of_them(self):
        """Two salts of one volume: once the volume is right, the second fits as well."""
        text = "I made one flask of buffer in 1000 milliliters: Tris at 10 grams per liter, 5 grams of it, and salt at 8 grams per liter, 4 grams of it."
        self.answers["weighed"] = {"weighed": [
            {"what": "Tris", "strength": "10 grams per liter", "volume": "1000 milliliters", "weighed": "5 grams"},
            {"what": "salt", "strength": "8 grams per liter", "volume": "1000 milliliters", "weighed": "4 grams"}]}
        await self.entry(text)
        self.assertIn("Which number is off?", await self.gap())
        said = await self.say("The volume was 500 milliliters.")
        self.assertEqual(said, "Fixed: 500 milliliters, not 1000.")
        self.assertEqual(await self.gap(), "")


class InAGap(Conversation):
    async def test_never_over_a_dictation_or_a_question(self):
        await self.entry(SALTS)
        await self.checker.look()   # (read out of it, and nothing asked yet)
        await self.say("Start a lab entry.")
        self.assertEqual(await self.gap(), "")
        await self.s._finish_entry(1, "test")
        await self.say("Set a timer.")
        self.assertEqual(await self.gap(1), "", "Puck has asked for how long")

    async def test_not_right_on_the_heels_of_an_answer(self):
        await self.entry(SALTS)
        since = len(self.ws.sent)
        await self.checker.look()
        await asyncio.sleep(0.05)
        self.assertEqual(self.said(since), "")

    async def test_in_their_next_conversation(self):
        """The watch was put down before the box had read it."""
        from test_commands import PuckWS
        await self.entry(SALTS)
        self.ctx.live_sessions = {}
        await self.checker.look()
        ws = PuckWS()
        self.s = ws.session = session_mod.Session(ws, self.ctx, "test", own_key=True)
        self.addAsyncCleanup(self.s.close)
        self.ws, self.s.listening, self.s._mentioned = ws, True, True
        self.ctx.live_sessions = {"test": self.s}
        self.assertEqual(await self.gap(), "", "not before what they came for")
        await self.say("What time is it?")
        said = await self.gap()
        self.assertTrue(said.startswith("About your lab entry of "), said)
        self.assertTrue(said.endswith(QUESTION), said)

    async def test_not_of_somebody_else_s(self):
        await self.entry(SALTS)
        self.s.own_key, self.ctx.live_sessions = False, {"another": self.s}
        self.assertEqual(await self.gap(), "")

    async def test_not_a_day_later(self):
        await self.entry(SALTS)
        await self.checker.look()
        for c in self.checker.checks.values():
            c.at -= entries.ASK_WITHIN_S
        self.assertEqual(await self.gap(), "")

    async def test_one_that_was_cut_off_waits_for_the_rest(self):
        await self.say("Start a lab entry.")
        self.s._dictation.text = SALTS
        self.s.save_dictation("the connection went", cut_off=True)
        self.assertEqual((await self.gap(), self.listed), ("", []))
        for c in self.checker.checks.values():
            c.not_before = 0
        self.assertTrue((await self.gap()).endswith(QUESTION))


class OnTop(Conversation):
    LONG = SALTS + " Um, I also autoclaved the bottles for twenty minutes, and I poured the plates in the hood after they had cooled down a bit."

    async def test_once_nobody_is_talking(self):
        await self.entry(self.LONG)
        await self.gap()
        await self.say("Yes.")
        await self.say("Yes.")
        self.answers["title"] = {**SHORT, "lines": [x.replace("3.26", "4.26") for x in SHORT["lines"]]}
        self.assertNotIn("title", self.listed)
        await self.quiet()
        day = datetime.now() + timedelta(days=3)
        block, words = notebook.parted(self.page()[0].text)
        self.assertEqual(words, self.LONG.replace("3.26", "4.26"))
        self.assertEqual(block, "> **In short, by Puck:** Plant medium with MS salts\n"
                                "> - MS salts at 4.26 grams per liter in 1000 milliliters, weighed 4.265 grams\n> - pH 5.7 with KOH\n"
                                "> - Check the plates in three days\n> - **Put right:** 4.26 grams per liter, not 3.26\n"
                                f"> - **Later:** check the plates, {day:%A} {day.day} {day:%B} (I'll remind you at 9 AM)")
        self.assertEqual(notebook.last_entry()[1], words, "read back, it is what they said")
        self.assertFalse(any(c.waits(time.time()) for c in self.checker.checks.values()))
        before = self.page()
        await self.quiet()
        self.assertEqual(self.page(), before)

    async def test_nothing_on_a_short_one_that_is_right(self):
        await self.entry("The gel ran well at 120 volts.")
        await self.quiet()
        self.assertEqual((self.page()[0].text, self.listed), ("The gel ran well at 120 volts.", []))

    async def test_a_number_it_made_up_is_never_in_it(self):
        self.answers |= {"title": {**SHORT, "lines": ["Glycerol at 7 percent"]}, "later": {"later": []}}
        await self.entry(self.LONG)
        await self.gap()
        await self.say("Leave it.")
        await self.quiet()
        self.assertEqual(self.page()[0].text, self.LONG)

    async def test_their_own_words_where_it_wrote_a_wrong_number(self):
        self.answers |= {"title": {**SHORT, "lines": ["MS salts at 7 grams per liter"]}, "later": {"later": []}}
        await self.entry(self.LONG)
        await self.gap()
        await self.say("Leave it.")
        await self.quiet()
        block, theirs = notebook.parted(self.page()[0].text)
        self.assertEqual(theirs, self.LONG)
        self.assertNotIn("7 grams per liter", block)
        self.assertIn("> - I used MS salts at 3.26 grams per liter in 1000 milliliters", block)

    async def test_what_they_changed_there_by_hand_stays(self):
        await self.entry(self.LONG)
        await self.quiet()
        (e,) = self.page()
        path = notebook.day_file(datetime.now())
        notebook.change_entry(path, 0, e.sha, e.text.replace("**In short, by Puck:** Plant medium", "**In short, by Puck:** My medium"))
        await self.gap()
        await self.say("Yes.")
        await self.quiet()
        self.assertIn("My medium", self.page()[0].text)
        self.assertNotIn("Put right", self.page()[0].text)
        self.assertIn("4.26 grams per liter in 1000", self.page()[0].text, "what they said yes to is done all the same")

    async def test_gone_on_with(self):
        await self.entry(self.LONG)
        await self.gap()
        await self.say("Yes.")
        await self.say("No.")
        await self.quiet()
        await self.entry("The next day I poured 20 plates.", begin="Go on with my lab entry.")
        self.assertEqual(len(self.page()), 1)
        self.assertEqual(await self.gap(), "", "it was asked about before")
        self.answers["title"] = {"title": "Medium and plates", "lines": ["Medium with MS salts", "20 plates poured the next day"]}
        await self.quiet()
        block, words = notebook.parted(self.page()[0].text)
        self.assertTrue(words.endswith("The next day I poured 20 plates."))
        self.assertIn("> - 20 plates poured the next day", block)
        self.assertIn("**Put right:** 4.26 grams per liter, not 3.26", block)
        self.assertEqual(self.page()[0].text.count("by Puck"), 1)

    async def test_after_a_restart(self):
        """Its question asked and never answered: that comes to stand there, and nothing is asked twice."""
        await self.entry(self.LONG)
        await self.gap()
        self.assertNotIn("salts", self.checker.file.read_text())
        self.checker = self.ctx.entry_checks = entries.Checker(self.ctx, self.checker.file)
        self.assertEqual(await self.gap(), "")
        await self.quiet()
        block, words = notebook.parted(self.page()[0].text)
        self.assertIn("**To check:** 3.26 grams per liter", block)
        self.assertIn("**Later:** check the plates, ", block)
        self.assertEqual(words, self.LONG)

    async def test_read_out(self):
        self.answers["later"] = {"later": []}
        await self.entry(self.LONG)
        await self.gap()
        await self.say("Leave it.")
        await self.quiet()
        self.assertIn("I made one liter of plant medium.", await self.say("Read my last note."))
        said = await self.say("Read me the short version of my last note.")
        self.assertIn("Plant medium with MS salts", said)
        self.assertNotIn("*", said)
        self.assertNotIn("Um", said)
        self.assertNotIn("Puck", said)

    async def test_in_short_before_there_is_a_short_version(self):
        await self.entry(self.LONG)
        for asked in ("Can you summarize my last lab entry?", "Read me the short version of my last note."):
            with self.subTest(asked):
                self.listed.clear()
                self.assertRegex(await self.say(asked), r"^Your last note, from .*, in short\. Plant medium with MS salts\. MS salts at 3\.26 grams per liter "
                                                        r"in 1000 milliliters, weighed 4\.265 grams\. pH 5\.7 with KOH\. Check the plates in three days\.$")
                self.assertEqual((self.listed, self.waited_for), (["title"], True))
        for wrote in ({**SHORT, "lines": ["Glycerol at 7 percent"]}, None, talking.GaveWay(), RuntimeError("no box")):
            with self.subTest(wrote):
                self.answers["title"] = wrote
                self.assertIn("I made one liter of plant medium.", await self.say("Summarize my last lab entry."), "as it is, then")

    async def test_in_short_what_is_short(self):
        await self.entry("The gel ran well at 120 volts.")
        self.listed.clear()
        self.assertIn("The gel ran well at 120 volts.", await self.say("Summarize my last lab entry."))
        self.assertEqual(self.listed, [])


class TheBox(Conversation):
    async def test_what_gives_way_is_tried_again(self):
        self.answers["weighed"] = talking.GaveWay()
        await self.entry(SALTS)
        self.assertEqual(await self.gap(), "")
        self.answers["weighed"] = AMOUNTS
        for c in self.checker.checks.values():
            self.assertLess(c.not_before - time.time(), entries.AGAIN_S + 0.1)
            self.assertEqual(c.tries, 0)
            c.not_before = 0
        self.assertEqual(await self.gap(), QUESTION)

    async def test_a_box_that_does_not_answer_is_left_alone_in_the_end(self):
        self.answers["weighed"] = RuntimeError("the box is loading")
        await self.entry(SALTS)
        waits = []
        with self.assertLogs("puck_server.entries", "WARNING"):
            for _ in range(entries.MOST_TRIES + 2):
                for c in self.checker.checks.values():
                    waits.append(c.not_before)
                    c.not_before = 0
                await self.checker.look()
        self.assertEqual(self.listed.count("weighed"), entries.MOST_TRIES)
        self.assertFalse(any(c.waits(time.time()) for c in self.checker.checks.values()))
        self.assertEqual(self.page()[0].text, SALTS)

    async def test_not_while_puck_answers_something(self):
        await self.entry(SALTS)
        self.s.busy = True
        await self.checker.look()
        self.assertEqual(self.listed, [])
        self.s.busy = False


class Learning(Conversation):
    """The loop: what they answer to one question shows in the next (usual.py)."""

    SALTS_ONLY = "Another flask of medium today, with MS salts at 3.26 grams per liter, and it's in the autoclave now."
    ONLY = {"weighed": [{"what": "MS salts", "strength": "3.26 grams per liter", "volume": "", "weighed": ""}], "diluted": []}
    KAN = "Added the kanamycin. The stock is 50 mg/mL, and 5 mL went into 500 mL of LB for 50 micrograms per mL."
    KAN_ROWS = {"weighed": [], "diluted": [{"what": "kanamycin", "stock": "50 mg/mL", "added": "5 mL", "volume": "500 mL",
                                            "final": "50 micrograms per mL"}]}

    def usual(self):
        return [x[2:] for x in usual.path().read_text().splitlines() if x.startswith("- ")] if usual.path().exists() else []

    def before(self, what, value, *days_ago):
        for n in days_ago:
            usual.learn(what, value, datetime.now().date() - timedelta(days=n))

    TODAY = property(lambda self: f"({datetime.now():%Y-%m-%d})")

    async def ask(self, text=SALTS, **answers):
        self.answers |= {"later": {"later": []}, **answers}
        await self.entry(text)
        return await self.gap()

    async def test_an_entry_whose_amounts_fit(self):
        self.assertEqual(await self.ask(SALTS.replace("3.26", "4.26"), weighed={
            "weighed": [{**AMOUNTS["weighed"][0], "strength": "4.26 grams per liter"}], "diluted": []}), "")
        self.assertEqual(self.usual(), [f"MS salts: 4.26 grams per liter {self.TODAY}"])

    async def test_a_yes_and_another_number(self):
        for answer, learned in (("Yes.", "4.26"), ("It's 4.27.", "4.27"), ("It's 2.26 grams per liter.", None), ("I don't know.", None)):
            with self.subTest(answer):
                self.begin()
                self.assertEqual(await self.ask(), QUESTION)
                await self.say(answer)
                self.assertEqual(self.usual(), [f"MS salts: {learned} grams per liter {self.TODAY}"] if learned else [])

    async def test_stop_asking_in_the_middle_of_it(self):
        """The next one was still to be asked, and the reminder still to be offered."""
        await self.entry(SALTS)
        self.assertEqual(await self.gap(), QUESTION)
        self.assertIn("no more questions about your lab entries", await self.say("Stop asking me about my lab entries."))
        self.assertEqual(await self.gap(), "")
        self.assertNotIn("Fixed", await self.say("Yes."))
        self.assertEqual(reminders.waiting(), [])
        await self.quiet()
        self.assertIn("**To check:** 3.26 grams per liter", self.page()[0].text)

    async def test_the_same_slip_again(self):
        self.before("MS salts", "4.27 grams per liter", 1)
        self.assertTrue((await self.ask()).endswith("Did you mean 4.27 grams per liter, like last time?"))
        self.before("MS salts", "4.27 grams per liter", 2)
        await self.say("Yes.")
        self.assertTrue((await self.ask()).endswith("Did you mean 4.27 grams per liter, as usual?"))

    async def test_a_slip_with_nothing_to_hold_it_against(self):
        self.before("MS salts", "4.26 grams per liter", 1)
        self.assertEqual(await self.ask(self.SALTS_ONLY, weighed=self.ONLY), "", "once before isn't usual")
        self.before("MS salts", "4.26 grams per liter", 2)
        self.assertEqual(await self.ask(self.SALTS_ONLY, weighed=self.ONLY),
                         "You said 3.26 grams per liter of MS salts, and usually it's 4.26. Did you mean 4.26 grams per liter?")
        self.assertEqual(await self.say("Yes."), "Fixed: 4.26 grams per liter, not 3.26.")
        self.assertIn("MS salts at 4.26 grams per liter, and", self.page()[-1].text)

    async def test_and_they_did_mean_it(self):
        self.before("MS salts", "4.26 grams per liter", 1, 2)
        await self.ask(self.SALTS_ONLY, weighed=self.ONLY)
        self.assertEqual(await self.say("No, that's right."), "Okay, I'll leave it as it is.")
        self.assertIn(f"MS salts: 3.26 grams per liter {self.TODAY}", self.usual())
        self.assertEqual(await self.ask(self.SALTS_ONLY, weighed=self.ONLY), "", "not asked again")

    async def test_nor_where_both_are_named(self):
        self.before("MS salts", "4.26 grams per liter", 1, 2)
        self.assertEqual(await self.ask("One flask has MS salts at 4.26 grams per liter, the other has Gamborg's at 3.26 grams per liter.",
                                        weighed={"weighed": [], "diluted": []}), "")

    async def test_nor_of_two_recipes(self):
        self.before("sucrose", "30 grams per liter", 1, 2)
        self.assertEqual(await self.ask("The new medium has sucrose at 20 grams per liter, in 1 liter, weighed out by Kim.", weighed={
            "weighed": [{"what": "sucrose", "strength": "20 grams per liter", "volume": "1 liter", "weighed": ""}], "diluted": []}), "")

    async def test_what_is_right_as_it_stands(self):
        await self.ask()
        await self.say("Leave it.")
        self.assertEqual(self.usual(), [f"MS salts: 3.26 grams per liter, made as 4.26 grams per liter, is right {self.TODAY}"])
        self.assertEqual(await self.ask(), "", "not asked about that again")
        other = SALTS.replace("4.265", "5.265")
        self.assertIn("but you weighed 5.265", await self.ask(other, weighed={
            "weighed": [{**AMOUNTS["weighed"][0], "weighed": "5.265 grams"}], "diluted": []}))

    async def test_a_dilution(self):
        said = "5 milliliters of a 50 milligram per milliliter stock in 500 milliliters makes 500 micrograms per milliliter, not 50."
        self.assertEqual(await self.ask(self.KAN, weighed=self.KAN_ROWS), f"{said} Which number is off?")
        self.assertEqual(await self.say("I added 0.5 mL."), "Fixed: 0.5 milliliters, not 5.")
        self.assertEqual(self.usual(), [f"kanamycin: 50 micrograms per milliliter {self.TODAY}", f"kanamycin stock: 50 milligrams per milliliter {self.TODAY}"])
        self.assertEqual(await self.ask(self.KAN, weighed=self.KAN_ROWS), f"{said} Did you mean 0.5 milliliters?")
        await self.say("Yes.")
        weak = {"weighed": [], "diluted": [{**self.KAN_ROWS["diluted"][0], "stock": "5 mg/mL", "added": "0.5 mL"}]}
        self.assertTrue((await self.ask(self.KAN.replace("50 mg/mL", "5 mg/mL").replace("and 5 mL", "and 0.5 mL"), weighed=weak)).endswith(
            "makes 5 micrograms per milliliter, not 50. Did you mean 50 milligrams per milliliter, like last time?"))

    async def test_for_nothing_too_often(self):
        rows = [{**AMOUNTS["weighed"][0], "what": name} for name in ("salts", "sugar", "agar", "yeast", "starch")]
        for i, row in enumerate(rows):
            asked = await self.ask(weighed={"weighed": [row], "diluted": []})
            if i == 4:
                self.assertEqual(asked, "")
                break
            self.assertEqual(asked, QUESTION)
            said = await self.say("Leave it.")
        self.assertEqual(said, "Okay, I'll leave it as it is. I've asked a few of these for nothing now, so I'll only write them down from here on.")
        await self.quiet()
        self.assertIn("**To check:** 3.26 grams per liter in", self.page()[-1].text)
        self.checker = entries.Checker(self.ctx, self.checker.file)
        self.assertFalse(self.checker.worth_asking("weighed"), "also after a restart")
        self.assertTrue(self.checker.worth_asking("diluted"))
        for a in self.checker.answers:
            a[0] = "2026-01-01"
        self.assertTrue(self.checker.worth_asking("weighed"), "not for good")

    async def test_changed_back(self):
        await self.ask(later=LATER)
        self.assertIn("Shall I remind you", await self.say("Yes."))
        said = await self.say("No, change it back.")
        self.assertTrue(said.startswith("Fixed: 3.26 grams per liter, not 4.26. Shall I remind you on "), said)
        self.assertEqual((self.page()[0].text, self.usual()), (SALTS, []))
        self.assertIn("I'll remind you", await self.say("Yes."))
        await self.quiet()
        self.assertIn("**To check:** 3.26", self.page()[0].text)
        self.assertNotIn("Put right", self.page()[0].text)
        self.assertIn("3.26", next(m["content"] for m in self.s.conversation.messages if m.get("dictated")))

    async def test_a_reminder_not_wanted(self):
        fits = {"weighed": [], "diluted": []}
        self.assertIn("Shall I remind you", await self.ask(weighed=fits, later=LATER))
        self.before("no reminder to", "check the plates", 1)
        await self.say("No, thanks.")
        await asyncio.sleep(0.05)
        self.assertEqual(await self.ask(weighed=fits, later=LATER), "", "twice is enough")
        usual.path().unlink()
        await self.ask(weighed=fits, later=LATER)
        self.before("no reminder to", "check the plates", 1)
        await self.say("Yes, please.")
        await asyncio.sleep(0.05)
        self.assertEqual(self.usual(), [])

    async def test_the_hour_they_like(self):
        fits = {"weighed": [], "diluted": []}
        self.assertIn(" at 9 AM ", await self.ask(weighed=fits, later=LATER))
        self.assertIn(" at 10 AM ", await self.say("Yes, but at ten."))
        self.assertEqual(self.usual(), [f"reminders: 10 AM {self.TODAY}"])
        self.before("reminders", "10 AM", 1)
        self.assertIn(" at 10 AM ", await self.say("Remind me on Friday to order agar."))
        for r in reminders.waiting():
            reminders.cancel(r)
        self.assertIn(" at 10 AM to check the plates?", await self.ask(weighed=fits, later=LATER))

    async def test_or_one_they_set_themselves(self):
        self.assertIn(" at 9 AM ", await self.say("Remind me tomorrow to order agar."))
        self.assertIn(" at 10 AM ", await self.say("Make it ten."))
        self.assertEqual(self.usual(), [f"reminders: 10 AM {self.TODAY}"])
        await self.say("Remind me tomorrow at three to call the greenhouse.")
        await self.say("Make it four.")
        self.assertEqual(self.usual(), [f"reminders: 10 AM {self.TODAY}"], "that one had an hour of its own")

    async def test_no_questions_or_none_of_it(self):
        self.assertIn("no more questions", await self.say("Stop asking me about my lab entries."))
        self.assertEqual(await self.ask(), "")
        await self.quiet()
        self.assertIn("**To check:** 3.26", self.page()[-1].text)
        self.assertEqual(await self.say("Stop checking my lab entries."), "Okay, I'll leave your lab entries alone.")
        self.listed.clear()
        self.assertEqual((await self.ask(), self.listed), ("", []))
        await self.quiet()
        self.assertEqual(self.page()[-1].text, SALTS)
        self.assertIn("I'll check your lab entries", await self.say("Check my lab entries again."))
        self.assertEqual(await self.ask(), QUESTION)

    async def test_asked_what_it_has_learned(self):
        self.assertIn("Nothing yet.", await self.say("What have you learned from me?"))
        self.before("MS salts", "4.26 grams per liter", 1, 2)
        self.assertEqual(await self.say("What have you learned from me?"), "MS salts: 4.26 grams per liter.")
        self.assertEqual(await self.say("What's my usual strength for MS salts?"), "MS salts: 4.26 grams per liter.")
        self.assertNotIn("usual", await self.say("What's my usual strength for kanamycin?"), "the model has their notes")
        self.assertEqual(await self.say("Forget what you learned about MS salts."), "Okay, forgotten: MS salts.")
        self.assertEqual((self.usual(), await self.say("Forget my usual MS salts.")), ([], "I have nothing usual about MS salts."))


class Remembered(Conversation):
    """What Puck learned from an entry has its wrong number too, and the night reads the day once more (memory.py)."""

    def begin(self, **kw):
        super().begin(**kw)
        for patch in (mock.patch.object(memory, "STATE_DIR", Path(self.tmp.name) / "memory"),):
            patch.start()
            self.addCleanup(patch.stop)

    async def test_a_fact_from_last_night(self):
        memory.add("Makes plant medium with MS salts at 3.26 grams per liter.", words=[SALTS])
        memory.add("Uses 3.26 grams per liter of Gamborg's for tobacco.", told=True)
        await self.entry(SALTS)
        await self.gap()
        self.assertTrue((await self.say("Yes.")).startswith("Fixed: 4.26 grams per liter, not 3.26. I've changed it in what I remember, too."))
        self.assertEqual({f.text for f in memory.read()}, {"Makes plant medium with MS salts at 4.26 grams per liter.",
                                                            "Uses 3.26 grams per liter of Gamborg's for tobacco."})
        self.assertIn("Fixed: 3.26 grams per liter, not 4.26.", await self.say("Change it back."))
        self.assertIn("Makes plant medium with MS salts at 3.26 grams per liter.", {f.text for f in memory.read()})

    async def test_nothing_to_change_there(self):
        memory.add("Keeps the MS salts in the cold room.", words=["x"])
        await self.entry(SALTS)
        await self.gap()
        self.assertNotIn("remember", await self.say("Yes."))

    def test_what_the_night_reads(self):
        day = [{"at": "2026-12-23T14:17:00", "did": "dictate", "heard": SALTS, "said": ["Saved to your notebook."]},
               {"at": "2026-12-23T14:17:30", "did": "entry_fix", "heard": "Yes.", "said": ["Fixed: 4.26 grams per liter, not 3.26."]},
               {"at": "2026-12-23T14:20:00", "did": "note", "heard": "Note that the pH came to 83 today.", "said": ["Noted."]},
               {"at": "2026-12-23T14:20:09", "did": "entry_fix", "heard": "Yes.", "said": ["Fixed: pH 8.3, not 83. Shall I remind you?"]}]
        read = [e["heard"] for e in memory.worth_reading(day)]
        self.assertEqual(read, [SALTS.replace("3.26", "4.26"), "Note that the pH came to 8.3 today."])
        self.assertEqual(day[0]["heard"], SALTS, "the record keeps what was said")
        back = [*day[:2], day[1] | {"heard": "Change it back.", "said": ["Fixed: 3.26 grams per liter, not 4.26."]}]
        self.assertEqual([e["heard"] for e in memory.worth_reading(back)], [SALTS])
        self.assertEqual([e["heard"] for e in memory.worth_reading(day[:1])], [SALTS])

    def test_the_sentence_is_read_as_it_is_said(self):
        for old, new in (("3.26 grams per liter", "4.26 grams per liter"), ("5 milliliters", "500 microliters"), ("50 mg/mL", "50 micrograms per mL"),
                         ("1000 milliliters", "1.2 liters"), ("1 percent", "0.8 percent"), ("50x", "10x"), ("1 molar", "100 millimolar"),
                         ("1 gram", "2 grams"), ("2 liters", "1 liter")):
            with self.subTest(old):
                (a,), (b,) = entrycheck.places(old), entrycheck.places(new)
                was, now = entrycheck.what_was_fixed(entrycheck.fixed_aloud(a.amount, b.amount))
                self.assertTrue(entrycheck.same(was, a.amount) and entrycheck.same(now, b.amount), (was, now))
        for said in ("Fixed: the printer, not the plotter.", "Fixed.", "I fixed 3.26, not 4.26.", "Fixed: 3.26, not 4.26."):
            self.assertIsNone(entrycheck.what_was_fixed(said))


class LetGo(Conversation):
    async def test_nothing_is_asked_about_what_was_deleted(self):
        await self.entry(SALTS)
        await self.checker.look()
        with mock.patch.object(forget, "AFTER_DELETING", [self.checker.let_go]):
            forget._let_go()
        self.assertEqual(await self.gap(), "")

    async def test_nothing_is_written_into_the_registers_about_it_either(self):
        """The deletion has just taken those words out of the registers; an entry still waiting to be looked over
        would have written them back minutes afterwards, the receipt already given (2026-12-25)."""
        await self.entry(SALTS)
        with mock.patch.object(forget, "AFTER_DELETING", [self.checker.let_go]):
            forget._let_go()
        for c in self.checker.checks.values():
            self.assertTrue(c.registered)
        was = len(self.listed)
        for _ in range(3):
            await self.checker.look()
        self.assertNotIn("cultures", self.listed[was:])
        self.assertNotIn("name", self.listed[was:])


class OnTheSide(quick.Case):
    """TiinyBrain.listed: the box writes for one at a time, and they come first."""

    async def asyncSetUp(self):
        self.hold, self.closed, self.asked = asyncio.Event(), 0, []
        self.answer = json.dumps({"later": []})

        async def chat(request):
            body = await request.json()
            self.asked.append(body)
            resp = web.StreamResponse()
            await resp.prepare(request)
            if "format" not in body:
                await resp.write(chunk("Keep them frozen. ") + chunk("", True, "stop"))
                return resp
            try:
                await resp.write(chunk(self.answer[:5]))
                while not self.hold.is_set():
                    await asyncio.sleep(0.02)
                    await resp.write(chunk(""))
                await resp.write(chunk(self.answer[5:]) + chunk("", True, "stop"))
            except (ConnectionResetError, asyncio.CancelledError):
                self.closed += 1
                raise
            return resp
        app = web.Application()
        app.router.add_post("/api/chat", chat)
        self.server = TestServer(app)
        await self.server.start_server()
        self.brain = TiinyBrain(types.SimpleNamespace(tiiny_url=str(self.server.make_url("")), tiiny_model="m"))

    async def asyncTearDown(self):
        await self.brain.close()
        await self.server.close()

    def listed(self):
        return self.brain.listed(entrycheck.LATER, SALTS, entrycheck.LATER_SCHEMA, most=200)

    async def test_an_answer_in_the_form_it_was_asked_for(self):
        self.hold.set()
        self.assertEqual(await self.listed(), {"later": []})
        (body,) = self.asked
        self.assertEqual((body["format"], body["options"]), (entrycheck.LATER_SCHEMA, {"temperature": 0, "num_predict": 200}))
        for wrote in ('{"later": [{"wh', '["later"]', "5", ""):   # (cut off, or no such thing)
            with self.subTest(wrote):
                self.answer = wrote
                self.assertIsNone(await self.listed())

    async def test_what_they_ask_stops_it(self):
        async def wait(for_it):
            for _ in range(200):
                await asyncio.sleep(0.01)
                if for_it():
                    return
            self.fail("never")
        aside = asyncio.create_task(self.listed())
        await wait(lambda: self.asked)
        with self.assertRaises(talking.GaveWay):   # (one at a time)
            await self.listed()
        said = [s async for s in self.brain.reply(Conversation_(), "How do I store competent cells?")]
        self.assertEqual(said, ["Keep them frozen."])
        with self.assertRaises(talking.GaveWay):
            await aside
        await wait(lambda: self.closed)   # (so the box has stopped writing it)
        self.hold.set()
        self.assertEqual(await self.listed(), {"later": []}, "and another time it is answered")

    async def test_one_they_wait_for_goes_before_another(self):
        aside = asyncio.create_task(self.listed())
        await asyncio.sleep(0.05)
        self.hold.set()
        self.assertEqual(await self.brain.listed(entrycheck.LATER, SALTS, entrycheck.LATER_SCHEMA, most=200, for_them=True), {"later": []})
        with self.assertRaises(talking.GaveWay):
            await aside

    async def test_one_who_no_longer_waits_is_no_giving_way(self):
        aside = asyncio.create_task(self.listed())
        await asyncio.sleep(0.05)
        aside.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await aside


if __name__ == "__main__":
    unittest.main()
