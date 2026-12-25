"""The live conversation, as a full audit found it on 2026-12-22 (without a look at any audit before it): how a yes is
read, what a turn leaves open, what a tap ends, and what is written down. Each fault's test failed on the code of that
morning; the ones named "but not..." hold the fixes back, and passed then too."""

import asyncio
import json
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import quick  # noqa: E402
import test_session  # noqa: E402,F401  (sets the archive and the lab-entry files aside before anything runs)
import quick
from puck_server import commands, entrycheck, wishes  # noqa: E402
from puck_server import session as session_mod  # noqa: E402
from puck_server.session import Session  # noqa: E402
from test_session import FakeCtx, FakeWS  # noqa: E402


class Talk(quick.Case):
    """A session with a stand-in for the watch, the ear, the voice and the model."""

    def setUp(self):
        for patch in (mock.patch.object(session_mod, "TAIL_MARGIN_S", 0.0),
                      mock.patch.dict(session_mod._PRINT_OFFERS, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.s = self.session()

    def session(self, device: str = "watch", own_key: bool = True, **ctx) -> Session:
        s = Session(FakeWS(), FakeCtx(**ctx), device, own_key=own_key)
        s.asked, reply = [], s.ctx.brain.reply   # (what the model was asked)
        s.ctx.brain.reply = lambda convo, text: s.asked.append(text) or reply(convo, text)
        return s

    def said(self, s: Session, since: int = 0) -> list[str]:
        return [o["text"] for _, kind, o in s.ws.sent[since:]
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def turn(self, text: str, s: Session | None = None, cut_after: int = 0, how: str = "tap") -> list[str]:
        """One thing said, and what Puck says to it. "(okay)" in brackets: what the ear drops as noise. cut_after: it
        is cut short once so many sentences are being said (-1: before the first), by a tap or something else."""
        s = s or self.s
        noise = text.strip("()") if text.startswith("(") else ""
        s.ctx.stt = types.SimpleNamespace(
            transcribe=lambda audio, keep_all=False: (noise if keep_all else "") if noise else text)
        before, asked = len(s.ws.sent), len(s.asked)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        if cut_after:
            until = time.monotonic() + 10
            while time.monotonic() < until and not (
                    len(self.said(s, before)) >= cut_after if cut_after > 0 else
                    s._committed or len(s.asked) > asked):
                await asyncio.sleep(0.005)
            if how == "tap":
                await s.handle_text(json.dumps({"type": "abort", "reason": "tap"}))
            elif how == "alert":
                await s.alert(["The Prusa finished the gear."])
            else:   # (they carry on with the sentence)
                await s._continue_question()
        await asyncio.wait({s.task}, timeout=20)
        return self.said(s, before)

    def reads(self, *readings: list[str]) -> None:
        """What a machine says to "measure DNA", each time."""
        each, run = iter(readings), self.s.run_command

        def answers(cmd):
            return self.s._lines(next(each)) if cmd.kind.startswith(("machine", "nanodrop")) else run(cmd)
        self.s.run_command = answers
        self.s.command_for = lambda text, parse=self.s.command_for: \
            commands.Command("machine_act", label="nanodrop", text="dna") if text == "Measure DNA." else parse(text)


class AnAnswerToAnOffer(unittest.TestCase):
    """What was said to something Puck offered (commands.answer_to_offer): one reading, for every offer."""

    PRINT = ("machine_print_go", "start the P4 case on the Prusa")
    OFFERS = {"print": PRINT, "guess": ("volume", "louder"), "pause": ("machine_act", "pause the print on the Prusa"),
              "forget": ("unremember", "The tips are in drawer two."), "skill": ("skill_approve", "turn on coin_flip"),
              "undo": ("fix_undo", "undo the last fix"), "protocol": ("protocol_start", ""), "note": ("note_go_on", "")}

    def read(self, offer: str, answer: str, *said: str) -> None:
        for text in said:
            with self.subTest(offer=offer, said=text):
                self.assertEqual(commands.answer_to_offer(text, *self.OFFERS[offer]), answer)

    def test_an_ordinary_yes_is_one_for_every_offer(self):
        for offer in self.OFFERS:
            self.read(offer, "yes", "Yes.", "Yeah.", "Yep.", "Yup.", "Sure.", "Please do.", "Yes please.",
                      "Yes, thank you.",
                      "Sure, go ahead.", "That's right.", "Yes?", "Hey Puck, yes.", "Um, yes.", "Yes. Yes.")

    def test_the_act_itself_named(self):
        self.read("print", "yes", "Yes, print it.", "Print it.", "It's clear, start it.", "Yes, the bed is clear.",
                  "It is.",
                  "Yes, start the P4 case on the Prusa.", "I've cleared it.", "The bed's clear now, go ahead.")
        self.read("guess", "yes", "Yes, louder.")
        self.read("pause", "yes", "Pause it.", "Yes, pause the print on the Prusa.")
        self.read("skill", "yes", "Yes, turn it on.", "Yes, turn on the coin flip skill.")
        self.read("undo", "yes", "Yes, take it out.", "Undo it.")
        self.read("forget", "yes", "Yes, forget it.")
        self.read("protocol", "yes", "Run it.", "Yes, run it.", "Start.")

    def test_what_only_begins_like_a_yes_never_is(self):
        for offer in self.OFFERS:
            for text in ("Yes, but wait.", "Yes, but not now.", "Yes, wait.", "Yes, in a minute.", "Yeah, no.",
                         "Yes, no.",
                         "Yeah, I think so, give me a second.", "Yes, what time is it?", "Okay, what time is it?",
                         "Please stop.", "Sure, but what time is it first?",
                         "Yeah, so the budget meeting moved to Thursday.",
                         "No.", "Not yet.", "Don't.", "Right, where are the gloves?", "", "...", "It isn't clear."):
                with self.subTest(offer=offer, said=text):
                    self.assertNotEqual(commands.answer_to_offer(text, *self.OFFERS[offer]), "yes")

    def test_okay_is_a_yes_only_to_what_is_easily_taken_back(self):
        for offer in ("print", "pause", "forget", "skill", "undo"):
            self.read(offer, "unsure", "Okay.", "Right.", "All right.", "Mm-hmm.", "Okay, thanks.")
        for offer in ("guess", "protocol", "note"):
            self.read(offer, "yes", "Okay.", "All right.")

    def test_what_ends_a_talk_or_is_said_to_a_colleague_starts_no_print(self):
        """Every word of these agrees, and none of them says that the bed is clear."""
        self.read("print", "unsure", "Thanks, that's it.", "Okay, that's it.", "Okay, let's go.", "You can go.", "Go.",
                  "Yeah, right.", "Okay, that's clear.", "Everything's clear, thanks.", "Clear, please.",
                  "Please clear.", "I did.", "Oh, I do.", "That one.", "That's what I said.", "Just do.")
        for offer in ("skill", "undo"):
            self.read(offer, "unsure", "Thanks, that's it.", "Let's go.", "I did.", "That one.", "Yeah, right.")
        self.read("forget", "unsure", "Thanks, that's it.", "Yeah, right.")
        self.read("note", "unsure", "Thanks, that's it.")
        # but not with a yes in it, nor where Puck asked what was meant
        self.read("print", "yes", "Yes, that's it.", "Yes, I did.", "Yep, go.", "It's clear, go.", "Yes, that's clear.",
                  "It's clear, please go ahead.", "Let's go for it.", "Do it.", "Yeah, right now.")
        for offer in ("guess", "pause", "forget"):
            self.read(offer, "yes", "That's the one.", "That one.", "That's what I meant.", "I did.")
        self.read("guess", "yes", "That's it.", "Yes, that's it.", "Let's go.")
        self.read("protocol", "yes", "Let's go.")

    def test_a_question_mark_behind_more_than_a_yes_is_a_doubt(self):
        self.read("print", "unsure", "The bed's clear?", "Is the bed clear?", "Print it?", "Okay?", "Sure?")
        self.read("print", "", "Yes, how much filament is that?", "What time is it?", "How long will it take?")

    def test_a_no_and_a_not_yet(self):
        for offer in self.OFFERS:
            self.read(offer, "no", "No.", "Nope.", "No thanks.", "Not now.", "Never mind.", "No, don't.")
            self.read(offer, "later", "Not yet.", "Give me a second.", "Hold on.", "Yes, one second.")
        self.read("print", "later", "It isn't clear.", "The bed's not clear yet.",
                  "There's still something on the bed.")

    def test_forget_it_to_say_yes_and_i_ll_forget_it(self):
        self.read("forget", "unsure", "Forget it.", "Okay, forget it.")
        self.read("forget", "no", "No, forget it.", "Never mind.")
        self.read("print", "no", "Forget it.")

    def test_a_request_of_its_own_is_no_answer(self):
        for offer in self.OFFERS:
            self.read(offer, "", "What time is it?", "Set a timer for five minutes.", "How do I pour a plate?", "Stop.")
        self.read("print", "", "Print the P4 case.")   # (asked for again: asked back again)

    def test_no_wording_takes_long(self):
        for text in ("9" * 60, "half an " * 50, "yes " * 300 + "but", "a few more " * 60, "m" * 1500, "mm-hm" * 300,
                     "the bed " * 100, "it's not " * 60 + "clear", "give me just a " * 40,
                     "print the p4 case on " * 30, "(" * 400, "yes, " * 23 + "but"):
            for offer in self.OFFERS.values():
                with quick.at_most(0.1, text[:40]):
                    commands.answer_to_offer(text, *offer)


class CutShort(Talk):
    """An answer cut short by a tap, or by an alert, was given all the same. It was kept nowhere, so that what came next
    was taken as said to the answer before it (2026-12-22)."""

    FIRST = ["It's 250 nanograms per microliter.", "It's clean."]
    SECOND = ["It's 41 nanograms per microliter.", "There's protein in it."]

    async def test_say_that_again_is_the_second_sample_s_reading(self):
        self.reads(self.FIRST, self.SECOND)
        self.assertEqual(await self.turn("Measure DNA."), self.FIRST)
        self.assertIn(self.SECOND[0], await self.turn("Measure DNA.", cut_after=1))
        self.assertEqual(await self.turn("Say that again."), self.SECOND)

    async def test_also_when_it_was_tapped_away_before_a_word_of_it(self):
        self.reads(self.FIRST, self.SECOND)
        await self.turn("Measure DNA.")
        heard = await self.turn("Measure DNA.", cut_after=-1)
        self.assertEqual(heard, self.SECOND[:len(heard)])
        self.assertNotIn(self.FIRST[0], await self.turn("Say that again."))

    async def test_a_sentence_carried_on_with_is_taken_back_whole(self):
        await self.turn("How do I store competent cells?")
        before = list(self.s.conversation.messages)
        turn_no = self.s._turn_no
        self.s.ctx.brain.delay = 0.3
        await self.turn("What's the melting point", cut_after=-1, how="carry on")
        self.assertEqual((self.s.conversation.messages, self.s._turn_no), (before, turn_no))

    async def test_no_thanks_is_to_what_they_cut_short_not_to_the_timer_before_it(self):
        for between, cut_after in (("How do I store competent cells?", 1), ("How do I store competent cells?", -1),
                                   ("What's on my to-do list?", 1)):
            with self.subTest(between, cut_after=cut_after):
                s = self.s = self.session()
                s._last_timer, s._last_timer_turn = ("gel", "gel", 1200, time.monotonic()), s._turn_no
                s._turn_no += 1   # ("Timer set for 20 minutes.")
                self.assertEqual(s.command_for("Never mind.").kind, "timer_cancel")
                await self.turn(between, cut_after=cut_after)
                self.assertNotEqual(getattr(s.command_for("Never mind."), "kind", ""), "timer_cancel")

    async def test_but_cancel_that_still_is_when_it_was_the_timer_s_own_confirmation(self):
        def sets(label, seconds, name=""):
            self.s._last_timer, self.s._last_timer_turn = ("gel", "gel", seconds, time.monotonic()), self.s._turn_no
            return True
        for cut_after in (1, -1):
            with self.subTest(cut_after=cut_after):
                s = self.s = self.session()

                async def confirms(cmd):
                    sets("gel", 1200)
                    yield "Timer set for 20 minutes, for the gel."
                s.run_command = confirms
                await self.turn("Set a timer for twenty minutes for the gel.", cut_after=cut_after)
                self.assertEqual(s.command_for("Cancel that.").kind, "timer_cancel")
                self.assertEqual(s.command_for("Make it ten.").seconds, 600)

    async def test_a_wrong_answer_cut_short_is_put_right(self):
        kept = []
        with mock.patch.object(session_mod.memory, "add", lambda text, **k: kept.append(text) or True):
            await self.turn("What temperature for BsmBI?", cut_after=1)
            await self.turn("No, BsmBI is at 55 degrees.")
            self.assertEqual(len(kept), 1)
            self.s.ctx.brain.delay = 0.3
            await self.turn("What temperature for BsaI?", cut_after=-1)
            self.s.ctx.brain.delay = 0.0
            await self.turn("No, I meant the one at 37 degrees.")
        self.assertEqual(len(kept), 1, "the question they stopped had no answer to put right")

    async def test_a_step_cut_short_is_the_step_said_again(self):
        self.s.run_command = lambda cmd: self.s._lines(["Step 3. Add 500 microliters."])
        with mock.patch.object(self.s, "command_for", lambda text: commands.Command("protocol_next")):
            await self.turn("Next.", cut_after=1)
        self.assertTrue(self.s._protocol_turn)

    async def test_what_was_done_without_a_word_is_still_no_answer(self):
        await self.turn("How do I store competent cells?")
        self.s.run_command = lambda cmd: self.s._lines([session_mod.Quietly("Flashlight on.")])
        with mock.patch.object(self.s, "command_for", lambda text: commands.Command("flashlight", level=1)):
            await self.turn("Flashlight on.")
        self.assertTrue(self.s.conversation.messages[-1]["quiet"])


class SaidByItself(Talk):
    """What Puck says without being asked -- an alert, a skill it drafted, "Shall we pick up where we left off?" -- was
    nowhere: "what was that?" got the answer before it, and "no thanks" cancelled a timer (2026-12-22)."""

    ALERT = "The Prusa needs you: it stopped the gear at 40 percent."

    async def alerted(self, s: Session | None = None) -> None:
        s = s or self.s
        self.assertTrue(await s.alert([self.ALERT]))
        await asyncio.wait({s.task}, timeout=10)

    async def test_what_was_that(self):
        await self.turn("How do I store competent cells?")
        await self.alerted()
        for _ in range(2):   # (and once more: it is still the last thing said)
            self.assertEqual(" ".join(await self.turn("What was that?")), self.ALERT)
        await self.turn("What's on my to-do list?")
        self.assertNotIn("Prusa", " ".join(await self.turn("What was that?")), "something was answered since")

    async def test_also_in_the_watch_s_next_conversation_and_with_nothing_said_before(self):
        await self.alerted()
        later = Session(FakeWS(), self.s.ctx, "watch", own_key=True)
        self.assertEqual(" ".join(await self.turn_in(later, "What did you say?")), self.ALERT)

    async def turn_in(self, s: Session, text: str) -> list[str]:
        s.asked = []
        return await self.turn(text, s)

    async def test_not_the_question_it_cut_off_before_its_answer(self):
        self.s.ctx.brain.delay = 0.2
        await self.turn("How do I store competent cells?", cut_after=-1, how="alert")
        self.assertEqual(await self.turn("What was that?"), ["The Prusa finished the gear."])

    async def test_no_thanks_leaves_the_timer_but_make_it_ten_is_still_about_it(self):
        s = self.s
        s._last_timer, s._last_timer_turn = ("gel", "gel", 1800, time.monotonic()), s._turn_no
        s._turn_no += 1   # ("Timer set for 30 minutes.")
        await self.alerted()
        for no in ("No thanks.", "Never mind.", "Forget it."):
            self.assertNotEqual(getattr(s.command_for(no), "kind", ""), "timer_cancel", no)
        self.assertEqual(s.command_for("Make it ten.").seconds, 600)
        self.assertEqual(s.command_for("Cancel the gel timer.").kind, "timer_cancel")

    async def test_start_still_starts_the_step_s_timer_and_a_step_is_said_again_when_asked_for(self):
        s = self.s
        s._protocol_offer, s._protocol_offer_turn, s._protocol_turn = time.monotonic(), s._turn_no, True
        s._turn_no += 1   # ("Step 3. ... Say start when you want the timer.")
        s.ctx.protocols = types.SimpleNamespace(open=lambda device: types.SimpleNamespace(slug="gel", step=3))
        self.assertEqual(s.command_for("What was that?").kind, "protocol_repeat")
        await self.alerted()
        self.assertEqual(s.command_for("Start.").kind, "protocol_timer")
        self.assertEqual(s.command_for("Repeat the step.").kind, "protocol_repeat")
        self.assertEqual(s.command_for("What was that?").kind, "repeat")

    async def test_no_it_s_still_printing_corrects_no_answer(self):
        kept = []
        with mock.patch.object(session_mod.memory, "add", lambda text, **k: kept.append(text) or True):
            await self.turn("What temperature for BsmBI?")
            await self.alerted()
            await self.turn("No, it's still printing the gear.")
        self.assertEqual(kept, [])

    async def test_a_greeting_is_not_what_they_ask_to_hear_again(self):
        await self.turn("How do I store competent cells?")
        await self.s.speak_lines(["Yes?"])
        self.assertEqual(await self.turn("Say that again."), ["Keep them frozen.", "Thaw on ice."])


SALTS = entrycheck.doubts("MS salts at 3.26 grams per liter in 1000 milliliters, 4.265 grams", {"weighed": [
    {"what": "salts", "strength": "3.26 grams per liter", "volume": "1000 milliliters", "weighed": "4.265 grams"}]})[0]


class WhatPuckHasAsked(Talk):
    """The questions open now (session.OPEN_QUESTIONS), for whoever has to know that one is."""

    def ask(self, name: str, ago: float = 0.0) -> None:
        at = time.monotonic() - ago
        guess = commands.Command("volume", level=15, change=True)
        which = commands.Which({name: commands.Command("protocol_start", label=name) for name in ("Miniprep", "Maxiprep")})
        setattr(self.s, name, {"_meant": (guess, at, "louder"), "_timer_ask": ("gel", at), "_which_ask": (which, at),
                               "_remind_ask": (commands.Command("reminder_ask", text="order agar"), "when", at),
                               "_entry_ask": (None, SALTS, "", at), "_protocol_suggested": ("Miniprep", at),
                               "_bug_ask": (None, at), "_wish_ask": (wishes.Wish("read the plate reader"), at)}.get(name, at))
        if name == "_protocol_suggested":
            self.s._protocol_suggested_turn = self.s._turn_no

    async def test_each_is_open_until_its_time_is_up(self):
        for name, waits_s in session_mod.OPEN_QUESTIONS.items():
            with self.subTest(name):
                self.assertEqual(self.s._question_open(), "")
                self.ask(name, waits_s - 1)
                self.assertEqual(self.s._question_open(), name)
                self.ask(name, waits_s + 1)
                self.assertEqual(self.s._question_open(), "")
                setattr(self.s, name, None)

    async def test_an_alert_closes_every_one(self):
        """"Say run it to start." -- an alert -- "Yes." opened the protocol."""
        for name in session_mod.OPEN_QUESTIONS:
            self.ask(name)
        self.assertTrue(await self.s.alert(["The Prusa finished the gear."]))
        await asyncio.wait_for(self.s.task, 10)
        self.assertEqual([n for n in session_mod.OPEN_QUESTIONS if getattr(self.s, n) is not None], [])

    async def test_an_update_waits_for_the_answer(self):
        """"Did you mean: dim the screen? Say yes, and I will." -- and at once "Hold on, I'm installing an update"."""
        rebooted = lambda s: any(o.get("type") == "system" for _, kind, o in s.ws.sent if kind == "json")  # noqa: E731
        no_timers = mock.patch.object(Session, "timers_running", test_session.no_timers)
        for name in session_mod.OPEN_QUESTIONS:
            with self.subTest(name), no_timers:
                s = self.s = self.session()
                s.ctx.pending = {"app": True, "assets": None}
                self.ask(name)
                await s.speak_lines(["Something."])
                await s._maybe_update()
                self.assertFalse(rebooted(s))
        with no_timers:   # (a question of the model's too)
            s = self.session(replies=("How long did you boil it?",))
            s.ctx.pending = {"app": True, "assets": None}
            await self.turn("I boiled the agarose.", s)
            self.assertFalse(rebooted(s))
            s.ctx.brain.replies = ("That's long enough.",)
            await self.turn("Five minutes.", s)
            self.assertTrue(rebooted(s), "after the answer to that")

    async def test_the_lab_note_isn_t_offered_over_a_question_that_is_open(self):
        """"Is the bed clear?" -- a look at the bed, a tap, a moment's silence -- "Shall we pick up where we left off on
        the lab note?" -- "Yes.": that opened the note."""
        left = types.SimpleNamespace(asked=False, keep=lambda: None)
        self.s.listening = True
        with mock.patch.object(session_mod.dictation, "left_off", lambda: left), \
                mock.patch.object(session_mod, "GO_ON_OFFER_AFTER_S", 0.01):
            self.ask("_meant")
            await self.s._offer_to_go_on()
            self.assertEqual((left.asked, self.s._go_on_offer), (False, None))
            self.s._meant = None
            await self.s._offer_to_go_on()
            self.assertTrue(left.asked, "but with nothing open it is")
            await asyncio.wait_for(self.s.task, 10)

    async def half(self, text: str) -> None:
        """They stop for a breath here, and go on: the reply to this half of the sentence is dropped."""
        self.s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, keep_all=False: text)
        self.s.start(self.s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        while not any(o.get("type") == "stt" and o.get("text") == text
                      for _, kind, o in self.s.ws.sent if kind == "json"):
            await asyncio.sleep(0.005)
        self.assertFalse(self.s._committed)

    async def test_the_second_half_of_a_sentence_may_be_the_answer(self):
        """"For how long?" -- "Let me think." -- a breath -- "Ten minutes.": the model got it, and no timer was set."""
        done = []
        for name, first, whole, kind in (
                ("_timer_ask", "Let me think.", "Let me think. Ten minutes.", "timer_set"),
                ("_go_on_offer", "Yes.", "Yes. And then I poured plates three and four.", "note_go_on"),
                ("_todo_ask", "Um, more tips.", "Um, more tips and gloves.", "todo_add"),
                ("_meant", "Yes.", "Yes, please.", "volume"),
                ("_protocol_suggested", "Yes.", "Yes, please.", "protocol_start")):
            with self.subTest(name):
                s = self.s = self.session()
                self.ask(name)
                asked = getattr(s, name)
                with mock.patch.object(s, "run_command",
                                       side_effect=lambda cmd: done.append(cmd) or s._lines(["Done."])):
                    await self.half(first)
                    await s._continue_question()
                    self.assertEqual((getattr(s, name), done), (asked, []), "asked when it was asked")
                    await self.turn(whole)
                self.assertEqual([c.kind for c in done], [kind])
                self.assertIsNone(getattr(s, name) if name != "_protocol_suggested" else None, "answered")
                done.clear()

    async def test_but_not_once_an_alert_has_closed_it(self):
        for name in session_mod.OPEN_QUESTIONS:
            with self.subTest(name):
                self.s = self.session()
                self.ask(name)
                await self.half("How do I store competent cells?")
                self.assertTrue(await self.s.alert(["The Prusa finished the gear."]))
                await self.s._continue_question()
                self.assertEqual(self.s._question_open(), "")

    async def test_nor_when_something_else_was_answered(self):
        for name in ("_timer_ask", "_go_on_offer", "_todo_ask", "_meant"):
            with self.subTest(name):
                self.s = self.session()
                self.ask(name)
                await self.turn("How do I store competent cells?")
                self.assertEqual(self.s._question_open(), "")

    async def test_a_light_switched_on_without_a_word_answers_nothing(self):
        """"For how long?" -- "Turn on the flashlight." -- "Ten minutes."."""
        for name in session_mod.OPEN_QUESTIONS:
            with self.subTest(name):
                s = self.s = self.session()
                self.ask(name)
                with mock.patch.object(s, "run_command",
                                       side_effect=lambda cmd: s._lines([session_mod.Quietly("On.")])):
                    self.assertEqual(await self.turn("Turn on the flashlight."), [])
                    self.assertEqual(s._question_open(), name)

    async def test_a_lone_okay_opens_the_protocol_just_described(self):
        """The ear drops a lone "okay" as noise, unless it does something now."""
        self.ask("_protocol_suggested")
        with mock.patch.object(self.s, "run_command",
                               side_effect=lambda cmd: self.s._lines([f"{cmd.kind} {cmd.label}"])):
            self.assertEqual(await self.turn("(Okay.)"), ["protocol_start Miniprep"])

    async def test_but_an_okay_to_nothing_is_noise(self):
        self.assertEqual(await self.turn("(Okay.)"), [])
        self.assertEqual(self.s.asked, [])

    async def test_an_offered_guess(self):
        for answer, said in (("Okay.", "volume"), ("(Okay.)", "volume"), ("Yes, louder.", "volume"),
                             ("No.", "Okay, I'll leave it."),
                             ("Yes, but not too much.", "Did you mean: louder? Say yes, and I will.")):
            with self.subTest(answer):
                s = self.s = self.session()
                self.ask("_meant")
                run = s.run_command
                with mock.patch.object(s, "run_command", side_effect=lambda cmd: s._lines(["volume"]) if
                                       cmd.kind == "volume" else run(cmd)):
                    self.assertEqual(" ".join(await self.turn(answer)), said)
                self.assertEqual(s.asked, [])


class WhatTheModelClaims(Talk):
    """The model can only talk. A request that no command took goes to it, and what it says it did about a timer, a
    note, the list, a print, the volume or deleting isn't so, however it is put (claims.py)."""

    CLAIMS = {
        "Can you time ten minutes for me?": (
            "I'll set a timer for ten minutes.", "Ten minutes, starting now.", "Got it, ten minutes starting now.",
            "Your ten minute timer has started.", "Your ten minute timer is running.", "It'll ring in ten minutes.",
            "Setting it now.", "Set for ten minutes.", "You're all set.", "Will do.",
            "I've got a ten minute timer going."),
        "Delete that note.": (
            "Deleted.", "It's gone.", "Done.", "Okay, done.", "That note has been deleted.", "I'll delete that.",
            "Consider it done.", "Everything you said has been deleted.", "Your note is gone.", "It’s been erased."),
        "Record that the gel ran at 120 volts.": (
            "Added to your notebook.", "Logged.", "I'll write that down.", "Your entry is saved.", "It's been saved."),
        "Put milk on my list.": ("Added milk to your list.", "Milk is on your list.", "Okay, milk's been added."),
        "Cross milk off my list.": ("I've crossed that off your list.", "Milk is off the list.", "Removed."),
        "Pause the printer.": ("Okay, I've paused the printer.", "The print has been paused.", "Pausing it now.",
                               "Paused."),
        "Stop the print.": ("Okay, stopping the print now.", "Let me stop that for you.", "The print's been stopped."),
        "Start the print.": ("Starting the print now.", "It's printing."),
        "Turn it up.": ("Turning it up.", "I turned it up.", "The volume is up."),
        "Ten minutes.": ("Ten minutes it is, starting now.",),
    }
    TRUE = ("The gel is done.", "It's done at 65 degrees.", "Your last timer was for ten minutes.",
            "You noted that on Tuesday.",
            "Your note says the gel ran at 120 volts.", "You added milk on Monday.", "The print finished at noon.",
            "The print was paused at forty percent.", "Say note that, and I'll save it.", "I can't delete notes.",
            "Timers are set by saying set a timer for, and a time.", "I haven't deleted anything.",
            "Nothing was deleted.",
            "Which note do you mean?", "I can only pause a print.", "Ten minutes is about right.", "Which list?",
            "Setting the gel takes about an hour.", "Printed parts are brittle.",
            "Adding salt lowers the melting point.", "I'll need to know how long.", "It's in the freezer.",
            "The printer needs to cool first.", "I don't know that one.",
            "I'd leave it for ten minutes.", "If you say stop, I'll stop talking.", "Heat it for ten minutes.")

    def setUp(self):
        super().setUp()
        robot, printer = (types.SimpleNamespace(called=c, aliases=a)
                          for c, a in (("Jacques", ("the robot",)), ("the Prusa", ())))
        self.enrolled = [robot, printer]
        there = mock.patch.object(session_mod.claims, "machines", types.SimpleNamespace(read=lambda: self.enrolled))
        there.start()
        self.addCleanup(there.stop)

    async def test_what_it_says_it_did_is_put_right(self):
        for asked, claims in self.CLAIMS.items():
            for claim in claims:
                with self.subTest(asked=asked, claim=claim):
                    s = self.session(replies=(claim, "Anything else?"))
                    # (as if no command had taken it: some of these are understood by now, in one wording or another)
                    s.command_for, s._guess_command = lambda text: None, mock.AsyncMock(return_value=None)
                    said = " ".join(await self.turn(asked, s))
                    self.assertEqual(s.asked, [asked])
                    self.assertRegex(said, r"^I haven't .*(?:say|sent)")
                    self.assertNotIn(claim, json.dumps(s.conversation.messages, ensure_ascii=False))

    def test_and_says_how_to_ask_for_that_very_thing(self):
        for asked, claim, how in (
                ("Delete that note.", "That note has been deleted.", "say forget what I just said."),
                ("Delete that note.", "I've deleted your note.", "say forget what I just said."),
                # (that was: "to save a note, ...")
                ("Cross milk off my list.", "Removed.", "say cross off, and then the task."),
                ("Put milk on my list.", "Done.", "say add, then the task, to my to-do list."),
                ("Record that the print took ten minutes.", "Done.", "say note that, and what to write."),
                ("Great, set a timer for ten minutes.", "Done.", "say set a timer for, and the time."),
                ("Pause the printer.", "Done.", "say pause the print, or start the print."),
                ("Turn it up a notch.", "Done.", "say louder, quieter, brighter or dimmer.")):
            with self.subTest(asked):
                put_right = session_mod._claim_fix(claim, asked)
                self.assertTrue(put_right.endswith(how), put_right)

    async def test_a_yes_to_the_model_s_own_offer(self):
        for offer, put_right in (("Shall I delete that note?", "I haven't deleted anything"),
                                 ("Is it a miniprep?", "")):
            s = self.session(replies=("Done.",))
            s.conversation.messages += [{"role": "user", "content": "My last note was wrong."},
                                        {"role": "assistant", "content": offer}]
            with mock.patch.object(s, "_overheard", return_value=False):
                self.assertIn(put_right or "Done.", " ".join(await self.turn("Yes.", s)))

    async def test_but_nothing_true_is_lost(self):
        for asked in self.CLAIMS:
            for true in self.TRUE:
                with self.subTest(asked=asked, true=true):
                    self.assertIsNone(session_mod._claim_fix(true, asked))
        s = self.session(replies=self.TRUE)
        self.assertEqual(" ".join(await self.turn("Pause the printer.", s)), " ".join(self.TRUE))

    async def test_nor_is_a_question_an_order(self):
        for asked in ("Is the gel done?", "How do I start the print?", "How long does a gel take?",
                      "What happens if I pause the print?", "What volume do I need?", "What did I note about the gel?",
                      "I just put the gel on for ten minutes.",
                      "Remind me what I said about the gel.", "We set the block to 42 degrees for ten minutes.",
                      "Five.", "If I say stop, will you stop the timer?", "Give me a minute.",
                      "Change the volume to 50 microliters."):
            for said in ("Done.", "It's gone.", "It's done.", "The print is running.", "Yes, it's set."):
                with self.subTest(asked=asked, said=said):
                    self.assertIsNone(session_mod._claim_fix(said, asked))

    async def test_nor_an_answer_read_in_their_notes_or_online(self):
        async def found():
            yield "The print has started."
        self.assertEqual([x async for x in self.s.guarded_reply("Start the print.", found())],
                         ["The print has started."])

    def test_a_machine_by_its_name(self):
        for asked in ("Start Jacques.", "Can you pause the robot?"):
            self.assertEqual(session_mod._claim_fix("Jacques is running now.", asked),
                             "I haven't sent Jacques anything.")
        self.assertIsNone(session_mod._claim_fix("Jacques is a pipetting robot.", "Start Jacques."))
        self.assertEqual(session_mod._claim_fix("The Prusa is paused.", "Stop the Prusa."),
                         "I haven't sent the Prusa anything.")
        self.enrolled = []
        self.assertEqual(session_mod._claim_fix("Paused.", "Pause the printer."),
                         "I can't do that myself. I can only talk.")

    def test_made_to_be_hard(self):
        for hard in ("okay " * 400 + "x", "1" * 60 + " minutes", "half an " * 50 + "hour", "and then " * 400,
                     "the timer " * 400,
                     "it's been now " * 300, "i have now " * 300, " " * 3000, "set " * 1000, "is " * 1000, "a" * 5000,
                     "note that, " * 300 + "list", "can you please " * 300):
            for asked, said in ((hard, "Done."), ("Delete that note.", hard)):
                with quick.at_most(0.5, hard[:20]):
                    session_mod._claim_fix(said, asked)


if __name__ == "__main__":
    unittest.main()
