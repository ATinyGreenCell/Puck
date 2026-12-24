"""What the audit of 2026-12-19 found in the session and the commands, each held to by a test that failed before."""

import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import quick  # noqa: E402
import test_session  # noqa: E402,F401  (sets the archive and the lab-entry files aside before anything runs)
from puck_server import commands, dictation, memory  # noqa: E402
from puck_server import session as session_mod  # noqa: E402
from puck_server.session import Session  # noqa: E402
from test_session import FakeCtx, FakeWS  # noqa: E402


class TheOfferToGoOn(unittest.TestCase):
    """"Shall we pick up where we left off?" holds the microphone open: what counts as a yes."""

    def test_a_yes(self):
        for said in ("Yes.", "Yeah, let's do it.", "Okay, Puck.", "Yes please", "Sure."):
            self.assertEqual(commands.answer_to_go_on(said).kind, "note_go_on", said)

    def test_yes_and_the_entry_in_one_breath(self):
        cmd = commands.answer_to_go_on("Yes, and then I poured plates three and four.")
        self.assertEqual((cmd.kind, cmd.text), ("note_go_on", "And then I poured plates three and four."))

    def test_talk_that_begins_with_a_yes_is_not_one(self):
        """Overheard, these opened the entry without a word and wrote the room into the notebook."""
        for said in ("Yeah, I think so, give me a second.", "Okay, how do I make LB?", "Right, where are the gloves?",
                     "Sure, but what time is it first?", "Yeah, so the budget meeting moved to Thursday."):
            self.assertIsNone(commands.answer_to_go_on(said), said)


class ATimerSaidWhileDictating(unittest.TestCase):
    def test_orders(self):
        for said in ("Set a timer for 5 minutes.", "Timer 10 minutes.", "Cancel the timer.", "Five minute timer.",
                     "Start a 20 minute timer for the gel.", "Cancel the gel timer please"):
            self.assertTrue(commands.orders_a_timer_while_dictating(said, commands.parse(said)), said)

    def test_what_is_written(self):
        """These set, cancelled or asked about a timer, and never reached the notebook."""
        # ("Kill the timer and restart the run" begins as an order to Puck, and is taken as one.)
        for said in ("Timer for the overnight cultures was 16 hours.", "The timer rang twice before we plated.",
                     "Remind me to order more agarose.", "Did the timer go off before we plated?"):
            self.assertFalse(commands.orders_a_timer_while_dictating(said, commands.parse(said)), said)

    def test_through_the_session(self):
        s = Session(FakeWS(), FakeCtx(), "test")
        entry = dictation.Dictation(hear=None)
        self.assertEqual(s._entry_command(entry, "Timer for the overnight cultures was 16 hours.").kind, "dictate")
        self.assertEqual(s._entry_command(entry, "Set a timer for 5 minutes.").kind, "timer_set")


class FollowUpsBelongToTheNextTurn(unittest.TestCase):
    """What was offered or set lapses once anything else has been answered."""

    def session(self):
        return Session(FakeWS(), FakeCtx(), "test")

    def test_never_mind_after_another_answer_leaves_the_timer(self):
        s = self.session()
        s._last_timer, s._last_timer_turn = ("gel", "gel", 1200, time.monotonic()), s._turn_no
        s._turn_no += 1          # the turn right after
        self.assertEqual(s.command_for("Never mind.").kind, "timer_cancel")
        s._turn_no += 1          # ...and once a question has been answered in between
        self.assertNotEqual(getattr(s.command_for("Never mind."), "kind", None), "timer_cancel")
        self.assertNotEqual(getattr(s.command_for("It should be 37."), "kind", None), "timer_change")

    def test_yeah_two_questions_later_starts_nothing(self):
        s = self.session()
        s._protocol_suggested, s._protocol_suggested_turn = ("Colony Cracking", time.monotonic()), s._turn_no
        s._turn_no += 1
        self.assertEqual(s.command_for("Yeah.").kind, "protocol_start")
        s._turn_no += 2
        self.assertNotEqual(getattr(s.command_for("Yeah."), "kind", None), "protocol_start")

    def test_a_change_of_mind_is_not_a_thing_to_do(self):
        s = self.session()
        s._todo_ask = time.monotonic()
        for said in ("Actually, never mind.", "No, forget it.", "Oh no, cancel that."):
            self.assertEqual(s.command_for(said).kind, "todo_none", said)
        self.assertEqual(s.command_for("Order more tips.").kind, "todo_add")

    def test_the_slow_patterns_are_quick(self):
        for text in ("?!? " * 300, "buck. uh " * 200, "?" * 1200 + " look it up"):
            took = []
            for _ in range(3):      # (the best of them: it's the patterns that are timed, not what else the computer does)
                commands._clean.cache_clear()
                t0 = time.perf_counter()
                commands.parse(text)
                took.append(time.perf_counter() - t0)
            self.assertLess(min(took), 0.2, text[:20])      # (0.06 on a laptop that is saving its battery)


class ATurn(quick.Case):
    def setUp(self):
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0

    def tearDown(self):
        session_mod.TAIL_MARGIN_S = self._tail

    async def turn(self, s, text):
        s.ctx.stt.transcribe = lambda audio: text
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 10)
        return [o["text"] for _, kind, o in s.ws.sent[before:] if kind == "json" and o.get("type") == "tts"
                and o.get("state") == "sentence_start"]

    async def test_a_correction_is_one_to_the_models_answer(self):
        """"No, set a timer..." (a command), and "No, the other one" to someone else long after an answer, were kept
        for good as things they had put Puck right about."""
        s = Session(FakeWS(), FakeCtx(), "test")
        kept = []
        with mock.patch.object(memory, "add", lambda text, **k: kept.append(text) or True):
            await self.turn(s, "No, what is the boiling point of ethanol?")   # (a question: and no answer before it)
            await self.turn(s, "No, it's actually 78 degrees for ethanol.")    # to the model's answer
            s._model_answered_at = time.monotonic() - session_mod.CORRECTION_WITHIN_S - 1
            await self.turn(s, "No, the other one, Dave, the blue one.")       # long after
        self.assertEqual(kept, [f"{memory.PUT_RIGHT} No, it's actually 78 degrees for ethanol."])

    async def test_repeat_that_keeps_the_question_open(self):
        s = Session(FakeWS(), FakeCtx(), "test")
        s._timer_ask = ("gel", time.monotonic())
        with mock.patch.object(Session, "run_command", self.saying("For how long?")):
            await self.turn(s, "Repeat that.")
        self.assertIsNotNone(s._timer_ask)
        self.assertEqual(s.command_for("Five minutes.").kind, "timer_set")

    @staticmethod
    def saying(line):
        async def run(self, cmd):
            yield line
        return run

    async def test_flicking_is_doing_something(self):
        s = Session(FakeWS(), FakeCtx(), "test")
        s._training = "flick"
        s._last_activity = 0.0
        await s._wrist_movement({"samples": [[0, 0.1, 0.2, 0.3]] * 20, "decided": False})
        self.assertGreater(s._last_activity, time.monotonic() - 5)

    async def test_flick_training_picked_up_watches_the_wrist_again(self):
        ctx = FakeCtx()
        ctx.training_paused = {"kind": "flick", "place": 0, "counts": {"flick": 5}, "at": time.monotonic(),
                               "flick": (2, {"flick": 5})}
        ws = FakeWS()
        s = Session(ws, ctx, "test")
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        self.assertEqual(s._training, "flick")
        self.assertEqual(s._flick_place, 2)
        self.assertIn(("gesture", "start"), [(o.get("type"), o.get("state")) for _, kind, o in ws.sent if kind == "json"])


class ForgettingAsks(unittest.TestCase):
    def test_one_shared_word_is_not_enough(self):
        facts = [memory.Fact("My PCR program for the GFP insert of the binary vector is 30 cycles", "2026-12-16")]
        with mock.patch.object(memory, "read", lambda: facts):
            self.assertIsNone(memory.find("the PCR"))
            self.assertIsNotNone(memory.find("the PCR program for the GFP insert"))


if __name__ == "__main__":
    unittest.main()


class FactsAreTheirWords(unittest.TestCase):
    """The nightly memory kept Puck's own answer as a fact about them, which then vouched for Puck's numbers."""

    TALK = [{"at": "2026-12-16T10:00:00", "heard": "What do you know about Patunia callus induction?",
             "did": "model", "said": ["Try 5 micromolar picloram."]},
            {"at": "2026-12-16T10:01:00", "heard": "What are the ranges of TDZ two four D and BAP for that?",
             "did": "model", "said": ["Okay."]}]

    def test_pucks_words_are_not_theirs(self):
        for fact in ("Uses five micromolar picloram for Petunia callus induction.",
                     "Was looking into Petunia callus induction with picloram.",
                     "Uses picloram for Petunia callus induction."):
            self.assertTrue(memory.why_not(fact, [1, 2], self.TALK), fact)

    def test_their_own_still_are(self):
        self.assertEqual(memory.why_not("Was looking into Petunia callus induction: TDZ, 2,4-D and BAP.",
                                        [1, 2], self.TALK), "")


class TheSecondReview(unittest.TestCase):
    """What the second review found in the fixes themselves (2026-12-19)."""

    def test_timer_orders_while_dictating(self):
        for said in ("Set a timer for 10 minutes and 30 seconds.", "Set a timer for an hour and a half.",
                     "Set timers for 5 and 10 minutes.", "Start a timer for 30 minutes while the plates dry.",
                     "Set a timer for 45 minutes for the second round of washes.", "Set a timer for the gel.",
                     "Can you set a timer?", "Remind me in ten minutes to check the plates."):
            self.assertTrue(commands.orders_a_timer_while_dictating(said, commands.parse(said)), said)

    def test_yes_continue_the_entry(self):
        for said in ("Yes, continue the entry.", "Yes, go on with the entry.", "Yes, continue the lab entry."):
            self.assertEqual(getattr(commands.answer_to_go_on(said), "kind", None), "note_go_on", said)

    def test_a_short_fact_can_be_forgotten(self):
        facts = [memory.Fact("I'm a postdoc.", "2026-12-16")]
        with mock.patch.object(memory, "read", lambda: facts):
            self.assertIsNotNone(memory.find("I'm a postdoc."))
            self.assertIsNotNone(memory.find_loosely("the postdoc thing"))


class TurnsThatDontCount(ATurn):
    async def test_a_repeat_or_a_silent_light_does_not_lapse_the_timer_undo(self):
        s = Session(FakeWS(), FakeCtx(), "test")
        s._last_timer, s._last_timer_turn = ("gel", "gel", 1200, time.monotonic()), s._turn_no
        s._turn_no += 1          # the turn that set it, answered
        with mock.patch.object(Session, "run_command", self.saying("Timer set for 20 minutes: gel.")):
            await self.turn(s, "Repeat that.")
        self.assertEqual(s.command_for("Never mind.").kind, "timer_cancel")

    async def test_done_ends_training_picked_up_by_a_tap(self):
        ctx = FakeCtx()
        ctx.training_paused = {"kind": "wake_word", "place": 0, "counts": {"wake_word": 12}, "at": time.monotonic()}
        s = Session(FakeWS(), ctx, "test")
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        self.assertEqual(s._training, "wake_word")
        await asyncio.sleep(0.05)   # ("Back to it..." is said meanwhile)
        said = " ".join(await self.turn(s, "Done."))
        self.assertIn("recordings", said, "it took the done for a question, and asked to be picked up again next tap")
        self.assertIsNone(getattr(ctx, "training_paused", None))
