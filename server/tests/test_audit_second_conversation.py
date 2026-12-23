"""What happens between the turns of a conversation: what the second review of it found (2026-12-22)."""

import asyncio
import time
import types
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

import test_audit_blind_selfchange as selfchange
import test_dictation
from test_realtime import setUpModule, tearDownModule  # noqa: F401 (a fake voice detector)

from puck_server import commands, memory, todo
from puck_server import session as session_mod
from puck_server.session import GO_ON_OFFER

ALERT = "The Prusa needs you."
BEFORE = "I heard you before the alert."
SOME = "I heard you before the alert, maybe not to the end."


class Conversation(test_dictation.Entry):
    """On the watch, with a recognizer that hears just the words whose sound it is given (test_dictation.Entry)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.patch(memory, "STATE_DIR", Path(self.tmp.name) / "memory")
        self.patch(session_mod, "BEHIND_AN_ALERT_S", 0.05)

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def connect(self, **kw):
        s = super().connect(**kw)
        self.ctx.run_blocking = asyncio.to_thread
        return s

    def hear(self, audio):
        time.sleep(self.takes)
        return super().hear(audio)

    def said(self):
        """All that Puck said since they connected: a sentence is given its voice in pieces."""
        return " ".join(self.spoken())

    async def heard(self, *said, silence=0.0):
        """They say it, and that much silence has come in behind it (None: enough for Puck to be at it)."""
        self.words += [w for w in said if w not in self.words]
        for words in said:
            await self.sound(0.6, self.words.index(words))
        await self.sound(silence or 0)
        for _ in range(50 if silence is None else 0):
            if self.s.busy:
                return
            await self.sound(0.06)
        self.assertIsNotNone(silence, "nothing came of it in three seconds")

    async def alerted(self, *more, seconds=8.0):
        """A printer needs them now: they say the rest of their sentence, if there is more, and the microphone stays on
        until all that has to be said has been."""
        self.alerted_at = time.monotonic()
        alert = asyncio.ensure_future(self.s.alert([ALERT]))
        await asyncio.sleep(0.3 if more else 0)   # (time enough for its first word)
        await self.heard(*more)
        while not alert.done() and time.monotonic() - self.alerted_at < seconds:
            await self.sound(0.06, pace=0.01)
        self.assertTrue(alert.done(), "the alert never came through")
        self.took = time.monotonic() - self.alerted_at
        await self.behind_it()
        return alert.result()

    async def tapped_quiet(self, words):
        """They say it, and tap Puck quiet at the first word of its answer."""
        said = len(self.spoken())
        await self.heard(words, silence=None)
        while len(self.spoken()) == said:
            await asyncio.sleep(0.005)
        await self.tell(type="abort", reason="user")
        await self.settle()

    async def answered(self, words):
        """What Puck says to it."""
        said = len(self.spoken())
        await self.heard(words, silence=None)
        await self.settle()
        return " ".join(self.spoken()[said:])

    def something_to_delete(self):
        """"Forget what I just said." finds something they said at 7:52, and asks whether they mean that. Returns the
        list of what was deleted for good. (What is found, and how it goes, is test_audit_blind_records.py's.)"""
        turn, gone = types.SimpleNamespace(at=datetime(2026, 12, 22, 7, 52).astimezone()), []
        for name, stand_in in (("last", lambda *a: [turn]), ("meant_before", lambda *a: turn),
                               ("begun_at", lambda *a: [turn]), ("forget", lambda *a: gone.append(turn)),
                               ("strip_conversations", lambda *a: []), ("spoken", lambda receipt: "Deleted."),
                               ("when_said", lambda turn, zone: "at 7:52")):
            self.patch(session_mod.forget_mod, name, stand_in)
        return gone

    async def behind_it(self):
        """Until the alert has been said, and what is told behind it."""
        await self.settle()
        await asyncio.sleep(0.2 + self.takes)
        await self.settle()


class JustBeforeAnAlert(Conversation):
    """A printer needs them in the second or two between their words and Puck's answer. The alert came at once, and what
    they had said was gone: no note, no timer, and not a word about it."""

    async def test_what_puck_is_to_do_is_done_and_answered_and_then_the_alert_is_said(self):
        for words, answer, there in (
                ("Note that plate three is mouldy.", "Noted.", lambda: self.entries() == ["Plate three is mouldy"]),
                ("Remember that my tips are in drawer two.", "I'll remember that.",
                 lambda: [f.text for f in memory.read()] == ["My tips are in drawer two"]),
                ("Add gloves to my to-do list.", "Added: Gloves.", lambda: todo.open_items() == ["Gloves"]),
                ("Set a timer for ten minutes.", "Timer set for 10 minutes.",
                 lambda: [t["remaining"] for t in self.ws.timers] == [600])):
            with self.subTest(words):
                self.connect()
                await self.heard(words, silence=0.3)
                self.assertTrue(await self.alerted())
                self.assertTrue(there())
                self.assertEqual(self.said(), f"{answer} {ALERT}")
                self.assertLess(self.took, 3)

    async def test_at_whatever_moment_it_comes(self):
        for n, (moment, (silence, takes)) in enumerate({
                "with their last word": (0.0, 0.0), "waiting to be sure they have stopped": (0.5, 0.0),
                "recognizing the words": (None, 0.3), "waiting whether they go on": (None, 0.0)}.items(), 1):
            with self.subTest(moment):
                self.connect()
                self.takes = takes
                await self.heard(f"Note that plate {n} is mouldy.", silence=silence)
                await self.alerted()
                self.assertEqual((self.entries()[n - 1:], self.said()), ([f"Plate {n} is mouldy"], f"Noted. {ALERT}"))

    async def test_a_sentence_is_heard_to_its_end(self):
        await self.heard("Note that the gel ran at")
        await self.alerted("120 volts.")
        self.assertEqual((self.entries(), self.said()), (["The gel ran at 120 volts"], f"Noted. {ALERT}"))

    async def test_and_so_is_one_with_a_breath_in_it(self):
        await self.heard("Note that plate three is mouldy.", silence=None)
        await asyncio.sleep(0.05)
        await self.heard("And plate four.")
        self.assertIsNotNone(self.s._carry, "they went on")
        await self.alerted()
        self.assertEqual((self.entries(), self.said()), (["Plate three is mouldy. And plate four"], f"Noted. {ALERT}"))

    async def test_the_one_they_are_in_the_middle_of_in_a_lab_entry_too(self):
        await self.say("Start a lab entry.")
        await self.heard("I put twelve micrograms")
        await self.alerted("of plasmid in the tube.")
        await self.say("End entry.")
        self.assertEqual(self.entries(), ["I put twelve micrograms of plasmid in the tube."])

    async def test_stop_listening_isn_t_the_end_before_the_alert_is_said(self):
        await self.heard("Stop listening.", silence=0.5)
        self.assertTrue(await self.alerted())
        self.assertEqual(self.said(), f"Okay. {ALERT}")


class AnAlertDoesNotWaitForEver(Conversation):
    """...for an ear, a voice or a watch that hangs, or for somebody who talks on."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.patch(session_mod, "ALERT_HEARS_THEM_OUT_S", 0.2)

    async def test_what_the_ear_hasn_t_understood_yet_is_done_and_told_behind_it(self):
        for words, answer, there in (
                ("Note that plate three is mouldy.", "Noted.", lambda: self.entries() == ["Plate three is mouldy"]),
                ("Set a timer for ten minutes.", "Timer set for 10 minutes.",
                 lambda: [t["remaining"] for t in self.ws.timers] == [600])):
            with self.subTest(words):
                self.connect()
                self.takes = 0.6
                await self.heard(words, silence=None)
                self.assertTrue(await self.alerted())
                self.assertLess(self.took, 0.5)
                self.assertTrue(there())
                self.assertEqual(self.said(), f"{ALERT} {BEFORE} {answer}")
                await asyncio.sleep(0.2)
                self.assertEqual(self.said().count(BEFORE), 1, "once")

    async def test_the_answer_the_voice_didn_t_come_to_is_told_behind_it(self):
        said, voice = self.ctx.synthesize, asyncio.Event()

        async def in_a_while(text):
            if text == "Noted.":
                await voice.wait()
            return await said(text)
        self.ctx.synthesize = in_a_while
        await self.heard("Note that plate three is mouldy.", silence=None)
        await asyncio.sleep(0.6)
        await self.alerted()
        self.assertEqual((self.entries(), self.said()), (["Plate three is mouldy"], f"{ALERT} {BEFORE} Noted."))

    async def test_a_watch_that_doesn_t_answer_is_no_timer_set(self):
        send = self.ws.send_str

        async def deaf(raw):
            if "tools/call" not in raw:
                await send(raw)
        self.ws.send_str = deaf
        await self.heard("Set a timer for ten minutes.", silence=None)
        await asyncio.sleep(0.6)
        await self.alerted()
        self.assertEqual(self.said(), f"{ALERT} {BEFORE} I can't say whether that was done: have a look.")
        await self.heard("Note that the gel started and set a timer for ten minutes.", silence=None)
        await asyncio.sleep(0.6)
        await self.alerted()
        self.assertEqual(self.entries(), ["The gel started"])
        self.assertTrue(self.said().endswith(
            f"Noted. {ALERT} {BEFORE} Noted. I can't say whether the rest was done: have a look."), self.said())

    async def test_somebody_who_talks_on_is_told_that_the_end_may_be_missing(self):
        await self.heard("Note that the gel ran at one hundred and")
        with mock.patch.object(session_mod, "ALERT_HEARS_THEM_OUT_S", 0.0):
            await self.alerted()
        self.assertEqual((self.entries(), self.said()),
                         (["The gel ran at one hundred and (maybe cut off)"], f"{ALERT} {SOME} Noted."))

    async def test_what_isn_t_done_then_is_said(self):
        """A timer that may be longer than was heard, a light nobody waits for any more, an answer to come."""
        for words, silence, answer in (
                ("Set a timer for ten minutes", 0.0, f"{SOME} I haven't set the timer: ask me again."),
                ("Set a timer.", None, f"{BEFORE} I haven't set the timer: ask me again."),
                ("Red flashlight.", None, f"{BEFORE} I haven't done that: ask me again."),
                ("Note that the gel started and set the volume to 50.", None,
                 f"{BEFORE} Noted. I haven't done the rest: ask me again."),
                ("Make a note of that.", None, f"{BEFORE} I haven't kept that: tell me what to keep.")):
            with self.subTest(words), mock.patch.object(session_mod, "ALERT_HEARS_THEM_OUT_S", 0.0):
                self.connect()
                await self.heard(words, silence=silence)
                await self.alerted()
                self.assertEqual((self.said(), self.ws.calls), (f"{ALERT} {answer}", []))

    async def test_but_not_a_question_they_can_ask_again_nor_an_answer_to_one_that_is_closed_now(self):
        for words in ("How do I store competent cells?", "What's the weather?", "No."):
            with self.subTest(words), mock.patch.object(session_mod, "ALERT_HEARS_THEM_OUT_S", 0.0):
                self.connect()
                self.s._timer_ask = ("", time.monotonic())
                await self.heard(words, silence=None)
                await self.alerted()
                self.assertEqual(self.said(), ALERT)

    async def test_the_words_of_a_lab_entry_they_had_begun_are_in_the_notebook_and_they_can_go_on(self):
        await self.heard("Start a lab entry. The gel ran at 120 volts for")
        with mock.patch.object(session_mod, "ALERT_HEARS_THEM_OUT_S", 0.0):
            await self.alerted()
        self.assertEqual(self.entries(), ["The gel ran at 120 volts for (maybe cut off)"])
        await asyncio.sleep(session_mod.GO_ON_OFFER_AFTER_S + 0.1)
        await self.settle()
        self.assertEqual(self.said(), f"{ALERT} {GO_ON_OFFER}")
        await self.say("Yes.")
        await self.say("Forty minutes.")
        await self.say("End entry.")
        self.assertIn("Forty minutes.", self.entries()[0])

    async def test_said_again_right_behind_the_alert_it_is_done_once(self):
        self.takes = 0.6
        await self.heard("Set a timer for ten minutes.", silence=None)
        with mock.patch.object(session_mod, "BEHIND_AN_ALERT_S", 30):   # (they are quicker)
            await self.alerted()
            self.takes = 0.0
            await self.say("Set a timer for ten minutes.")
        self.assertEqual((self.said(), len(self.ws.timers)), (f"{ALERT} {BEFORE} Timer set for 10 minutes.", 1))

    async def test_it_is_written_though_the_connection_goes_as_well(self):
        self.takes = 0.6
        await self.heard("Note that plate three is mouldy.", silence=None)
        self.assertTrue(await self.s.alert([ALERT]))
        self.assertEqual(self.entries(), [], "the ear is still at it")
        self.ws.closed = True
        await self.s.close()
        self.assertEqual(self.entries(), ["Plate three is mouldy"])
        self.assertEqual(self.s.conversation.messages[-1]["content"], f"{BEFORE} Noted.")
        self.assertTrue(self.s.conversation.messages[-1]["untold"])

    async def test_what_was_that_is_about_the_alert_as_well(self):
        self.takes = 0.6
        await self.heard("Note that plate three is mouldy.", silence=None)
        await self.alerted()
        self.takes = 0.0
        await self.say("What was that?")
        self.assertEqual(self.said(), " ".join([ALERT, BEFORE, "Noted."] * 2))


class AQuestionCutShort(Conversation):
    """"Do you mean what you said at 7:52? Say yes, and I'll delete that." was tapped away after its first word, and the
    next "Yes." -- to who knows what -- deleted it for good."""

    async def test_a_yes_gets_the_question_once_more_and_the_yes_to_that_counts(self):
        fact, asked = "My tobacco is in tray 4", "Do you mean: My tobacco is in tray 4? Say yes, and I'll forget it."
        memory.add(fact, told=True)
        await self.tapped_quiet("Forget about the tobacco.")
        self.assertEqual(await self.answered("Yes."), asked)
        self.assertEqual([f.text for f in memory.read()], [fact])
        self.assertEqual(await self.answered("Yes."), f"Forgotten: {fact}")
        self.assertEqual(memory.read(), [])

        memory.add(fact, told=True)
        self.assertEqual(await self.answered("Forget about the tobacco."), asked)
        self.assertEqual(await self.answered("Yes."), f"Forgotten: {fact}", "heard to its end it is asked once")

    async def test_nor_is_what_they_said_deleted_for_good(self):
        gone = self.something_to_delete()
        await self.tapped_quiet("Forget what I just said.")
        self.assertEqual(await self.answered("Yes."), "Say yes, and I'll delete what you said at 7:52.")
        self.assertEqual(gone, [])
        await self.tapped_quiet("Yes, do.")
        self.assertEqual(len(gone), 1, "this one was heard: the tap was for the answer")


class WhatWasThat(Conversation):
    """...to a question of Puck's that they didn't catch: it is asked again, and the yes to it counts. "What was that?"
    read out the answer before "Do you mean what you said at 7:52?", and "Shall I set the first, for 10 minutes?" was
    said again, but the yes to it set no timer."""

    async def test_the_question_before_something_is_deleted_for_good(self):
        gone, asked = self.something_to_delete(), "Do you mean what you said at 7:52? Say yes, and I'll delete that."
        await self.answered("What's two plus two?")
        self.assertEqual(await self.answered("Forget what I just said."), asked)
        self.assertEqual(await self.answered("What was that?"), asked)
        self.assertEqual(gone, [])
        await self.answered("Yes.")
        self.assertEqual(len(gone), 1)

    async def test_which_is_nothing_to_note(self):
        self.something_to_delete()
        await self.answered("Forget what I just said.")
        await self.answered("Make a note of that.")
        self.assertEqual(self.entries(), [])

    async def test_whether_to_set_the_first_of_the_timers_that_puck_cant_repeat(self):
        asked = "I can only ring once. Shall I set the first, for 10 minutes?"
        self.assertEqual(await self.answered("Remind me every ten minutes to check the gel."), asked)
        self.assertEqual(await self.answered("What was that?"), asked)
        await self.answered("Yes.")
        self.assertEqual([(t["remaining"], t["label"]) for t in self.ws.timers], [(600, "check the gel")])


class AMomentOrABareYes(Conversation):
    """To a question of Puck's that neither answers."""

    async def test_going_on_with_the_entry_waits_a_moment(self):
        """"Just a second." to "Shall we pick up where we left off on the lab note?" went to the model, and so did the yes
        after it."""
        s = self.connect()
        for moment in ("Just a second.", "Hold on.", "Give me a second."):
            with self.subTest(moment):
                s._go_on_offer = asked = time.monotonic() - 20
                self.assertEqual(s.command_for(moment).kind, "hold_on")
                self.assertEqual(await self.answered(moment), "Take your time.")
                self.assertGreater(s._go_on_offer, asked + 15, "still open, and for as long again")
                self.assertEqual(s.command_for("Yes.").kind, "note_go_on")
        s._go_on_offer = None
        self.assertIsNone(s.command_for("Just a second."), "with nothing asked it is no answer")

    async def test_a_yes_is_nothing_to_put_on_the_list(self):
        s = self.connect()
        for said, *comes_to in (("Yes.", ("todo_ask", "")), ("Yeah, please.", ("todo_ask", "")),
                                ("Yes, and tell me the time.", ("time", "")), ("Yes, tips.", ("todo_add", "Yes, tips.")),
                                ("Tips.", ("todo_add", "Tips."))):
            with self.subTest(said):
                s._todo_ask = time.monotonic()
                self.assertEqual([(c.kind, c.text) for c in commands.parts(s.command_for(said))], comes_to)


class TheConnectionGoes(Conversation):
    GONE = "I heard you before the connection went."
    gone_after, back = test_dictation.TheConnectionGoes.gone_after, test_dictation.TheConnectionGoes.back


class SeveralThingsAndTheConnectionGoes(TheConnectionGoes):
    """"Set a timer for ten minutes and note that the gel started.", and the Wi-Fi went. "I heard you before the
    connection went. Noted.", said Puck when they were back -- and not that there was no timer."""

    BOTH = "Set a timer for ten minutes and note that the gel started."

    def lengths(self):
        return [t["remaining"] for t in self.ws.timers]

    async def test_what_isn_t_done_is_told_with_what_is(self):
        for n, (words, rest) in enumerate((
                (self.BOTH, "I haven't set the timer: ask me again."),
                ("Note that the gel started and set the volume to 50.", "I haven't done the rest: ask me again.")), 1):
            with self.subTest(words):
                self.connect()
                await self.gone_after(words)
                self.assertEqual((self.entries(), self.ws.calls), (["The gel started"] * n, []))
                self.assertEqual(await self.back(), f"{self.GONE} Noted. {rest}")
                self.assertEqual(await self.back(), "", "once is enough")

    async def test_said_again_it_is_done_now_and_the_note_is_there_once(self):
        await self.gone_after(self.BOTH)
        await self.back(quiet_s=0)
        self.assertEqual(await self.answered(self.BOTH), f"{self.GONE} Noted. Timer set for 10 minutes.")
        self.assertEqual((self.entries(), self.lengths()), (["The gel started"], [600]))

    async def test_a_note_it_hadn_t_come_to_is_written_and_both_are_told(self):
        """(The next is begun once the one before has its voice.)"""
        async def no_voice(text):
            await asyncio.sleep(60)
        self.ctx.synthesize = no_voice
        await self.heard(self.BOTH, silence=None)
        await asyncio.sleep(0.8)
        self.assertEqual((self.entries(), self.lengths()), ([], [600]))
        await self.gone_after()
        self.assertEqual((self.entries(), self.lengths()), (["The gel started"], [600]))
        self.assertEqual(await self.back(), f"{self.GONE} Timer set for 10 minutes. Noted.")

    async def test_nor_is_a_timer_it_hadn_t_come_to_left_unsaid(self):
        async def no_voice(text):
            await asyncio.sleep(60)
        self.ctx.synthesize = no_voice
        await self.heard("Note that the gel started and set a timer for ten minutes.", silence=None)
        await asyncio.sleep(0.8)
        await self.gone_after()
        self.assertEqual((self.entries(), self.lengths()), (["The gel started"], []))
        self.assertEqual(await self.back(), f"{self.GONE} Noted. I haven't set the timer: ask me again.")

    async def test_what_was_being_done_is_not_known(self):
        send = self.ws.send_str

        async def deaf(raw):
            if "tools/call" not in raw:
                await send(raw)
        self.ws.send_str = deaf
        await self.heard("Note that the gel started and set a timer for ten minutes.", silence=None)
        await asyncio.sleep(0.8)
        await self.gone_after()
        self.assertEqual(await self.back(),
                         f"{self.GONE} Noted. I can't say whether the rest was done: have a look.")

    async def test_and_that_is_nothing_to_note(self):
        await self.gone_after("Note that the gel started.")
        self.assertEqual(await self.back(), f"{self.GONE} Noted.")
        await self.tell(type="listen", state="start", mode="realtime")   # (the watch, once Puck has spoken)
        await self.answered("Make a note of that.")
        self.assertEqual(self.entries(), ["The gel started"])

    async def test_but_an_alert_in_front_of_it_is(self):
        self.takes = 0.6
        with mock.patch.object(session_mod, "ALERT_HEARS_THEM_OUT_S", 0.2):
            await self.heard("Note that plate three is mouldy.", silence=None)
            await self.alerted()
        self.takes = 0.0
        self.assertEqual(self.said(), f"{ALERT} {BEFORE} Noted.")
        await self.answered("Make a note of that.")
        self.assertEqual(self.entries(), ["Plate three is mouldy", ALERT])


class ToldOnce(TheConnectionGoes):
    """"I heard you before the connection went. Noted.", tapped away when they had heard it, was said all over again at
    the next tap, and at the next."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.patch(session_mod, "ALERT_BEGUN_S", 0.2)

    async def back_and(self, reason, heard_s):
        """They are back, Puck begins to tell them, and so long after its first word it is stopped."""
        await self.back(quiet_s=0)
        self.ctx.synthesize = lambda text: asyncio.sleep(0, np.zeros(24000 * 2, np.int16))
        while not self.spoken():
            await asyncio.sleep(0.01)
        await asyncio.sleep(heard_s)
        await self.tell(type="abort", reason=reason)
        await self.settle()

    async def test_a_tap_when_they_have_heard_it_is_enough(self):
        await self.gone_after("Note that the gel started.")
        await self.back_and("user", 0.3)
        self.assertEqual(await self.back(), "")

    async def test_but_not_one_on_its_way_as_it_began_nor_a_look_away(self):
        for reason, heard_s in (("user", 0.0), ("out of sight", 0.3)):
            with self.subTest(reason):
                self.connect()
                await self.gone_after("Note that the gel started.")
                await self.back_and(reason, heard_s)
                self.assertEqual(await self.back(), f"{self.GONE} Noted.")

    async def test_what_it_hadn_t_come_to_is_told_the_next_time(self):
        await self.gone_after("Note that the gel started.")
        await self.back(quiet_s=0)
        await self.gone_after("Set a timer for ten minutes and note that lane two is empty.")
        await self.back_and("user", 0.3)
        self.assertEqual(await self.back(), f"{self.GONE} Noted. I haven't set the timer: ask me again.")


class TheNewsBehindATap(selfchange.Here):
    """They tapped an answer quiet, and a second later Puck began to talk by itself: the news of the night."""

    async def test_waits_for_an_answer_they_hear_to_the_end(self):
        news = "I drafted a skill to flip a coin."
        self.night("flip a coin for me", selfchange.COIN)
        with mock.patch.object(session_mod, "MENTION_AFTER_S", 0.05):
            s = self.session()
            s.ctx.synthesize = lambda text: asyncio.sleep(0, np.zeros(24000 * 5, np.int16))
            answer = asyncio.ensure_future(self.say(s, "How do I store competent cells?"))
            while not self.said(s):
                await asyncio.sleep(0.01)
            before = len(s.ws.sent)
            await s.handle_text('{"type": "abort", "reason": "user"}')
            await asyncio.wait({answer})
            self.assertEqual(await self.by_itself(s, before), "")
            s.ctx.synthesize = lambda text: asyncio.sleep(0, np.zeros(240, np.int16))
            self.assertIn(news, (await self.after(s, "How do I store competent cells?"))[1])


class ALightAndAQuestion(Conversation):
    """"Turn on the flashlight and set a timer." "For how long?" "Five minutes.", and no timer was set: after a light
    that came on without a word Puck's question from before it is open again, and there was none."""

    def connect(self, **kw):
        s = super().connect(**kw)
        self.ws.tools.add("self.screen.flashlight")   # (this watch has one: what it answers isn't looked at)
        return s

    async def test_the_question_behind_a_light_is_open(self):
        self.assertEqual(await self.answered("Turn on the flashlight and set a timer."), "For how long?")
        await self.answered("Five minutes.")
        self.assertEqual([t["remaining"] for t in self.ws.timers], [300])

    async def test_and_the_one_from_before_a_light_alone_still_is(self):
        self.assertEqual(await self.answered("Set a timer."), "For how long?")
        self.assertEqual(await self.answered("Turn on the flashlight."), "")
        await self.answered("Five minutes.")
        self.assertEqual([t["remaining"] for t in self.ws.timers], [300])
