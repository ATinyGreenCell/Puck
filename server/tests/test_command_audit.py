"""Regression tests from the 2026-12 adversarial audit of commands and sessions.

Timers are mission critical: a phrase that sets, cancels or changes a timer when it shouldn't (or
doesn't when it should) is a failure. Every phrase here was found to misbehave before the audit.
"""

import asyncio
import json
import time
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from puck_server import commands, notebook, session as session_mod, training
from puck_server.commands import Command, parse, parse_duration_answer, parse_followup

import quick
import test_realtime
from test_commands import PuckWS
from test_realtime import Recorder

setUpModule = test_realtime.setUpModule
tearDownModule = test_realtime.tearDownModule

M, H = 60, 3600


def kind(said):
    cmd = parse(said)
    return None if cmd is None else cmd.kind


class NothingHappensToATimer(unittest.TestCase):
    """Questions, negations, statements and other machines' alarms."""

    NEVER_CANCEL = [
        "Don't stop the timer.", "Do not cancel the timer", "Please don't stop the timer",
        "I don't want to cancel the timer", "Don't cancel the gel timer", "The timer will end at three",
        "How do I turn off the freezer alarm?", "I reset the timer on the thermocycler",
        "stop the timer on the thermocycler", "stop the centrifuge after 10 minutes",
    ]
    QUERIES = [
        "When does the timer end?", "When will the timer end?", "What time does the timer end?",
        "Did the timer end?", "Why did the timer stop?", "Is the timer still running?",
        "how long until the timer goes off", "what's left on the timer", "how many minutes are left on the timer",
        "How long did I set the timer for?", "timer status", "How much time is left?",
    ]
    NOT_TIMERS = [
        "Tell me if 30 minutes at 37 is enough for the digest", "Can you tell me if 30 minutes is enough?",
        "Tell me what happens if I incubate for 2 hours", "Tell me about the 5 minute incubation",
        "Tell me how to make a 10 minute gel", "Remind me, do I heat shock for 45 seconds or 90 seconds?",
        "Remind me why we incubate for 1 hour", "Can you remind me what the 30 second step is for?",
        "My timer says 3 minutes left, can I open the lid?", "Can I leave it for 30 minutes without a timer?",
        "If the alarm goes off in 5 minutes, what do I do?", "I set a timer for 10 minutes on my phone",
        "I already set a timer for 5 minutes", "The PCR timer is set for 2 hours",
        "The water bath timer is set to 30 minutes", "the timer ran out 5 minutes ago",
        "Do a second wash in 10 minutes", "How long should I set a timer for my digest?",
    ]
    NOT_CLOCK = [
        "What time constant should I expect for electroporation?", "What is the time for the extension step?",
        "What time point should I sample at?", "What time should I add IPTG?", "what's the time course",
        "what's today's protocol", "What's the date on the antibody?",
    ]
    NOT_MODES = [
        "I have a training session at 3", "The safety training session is tomorrow",
        "We need to record training data for the model", "I'll record the wake word later",
        "We should teach you the wake word sometime", "Let's record that sound", "Can you record the noise level?",
        "Note that?", "Write down the steps for a miniprep", "Can you write down the recipe for LB?",
    ]

    def test_never_cancelled(self):
        for said in self.NEVER_CANCEL:
            with self.subTest(said):
                self.assertNotIn(kind(said), ("timer_cancel", "timer_set", "timer_ask"))

    def test_questions_about_timers_are_answered_from_the_puck(self):
        for said in self.QUERIES:
            with self.subTest(said):
                self.assertEqual(kind(said), "timer_query")

    def test_talk_about_durations_sets_nothing(self):
        for said in self.NOT_TIMERS:
            with self.subTest(said):
                self.assertNotIn(kind(said), ("timer_set", "timer_ask", "timer_cancel"))

    def test_lab_questions_about_time_are_not_the_clock(self):
        for said in self.NOT_CLOCK:
            with self.subTest(said):
                self.assertNotIn(kind(said), ("time", "date"))

    def test_chatter_does_not_switch_modes(self):
        for said in self.NOT_MODES:
            with self.subTest(said):
                self.assertNotIn(kind(said), ("training_start", "record_noise", "note", "note_start"))

    def test_another_machines_alarm_is_looked_up_by_name_never_the_only_timer(self):
        cmd = parse("Stop the freezer alarm")
        self.assertEqual((cmd.kind, cmd.label), ("timer_cancel", "freezer"))  # "I couldn't find..."


class Durations(unittest.TestCase):
    CASES = [
        ("set a timer for one and a quarter hours", 4500), ("set a timer for one and three quarter hours", 6300),
        ("set a timer for three quarters of an hour", 2700), ("set a timer for an hour and a quarter", 4500),
        ("set a timer for an hour and half", 5400), ("set a timer for a minute thirty", 90),
        ("set a timer for 1 minute 30", 90), ("set a timer for 5 minutes 30", 330),
        ("set a timer for one hour fifteen", 4500), ("set a timer for an hour twenty", 4800),
        ("set a timer for 2 1/2 minutes", 150), ("set a timer for 1 and 1/2 hours", 5400),
        ("set a timer for a half hour", 1800), ("set a timer for 1 hour and 1 minute", 3660),
        ("Remind me to check the 2 hour digest in 10 minutes", 600),
        ("Remind me to stop the one hour digest in 15 minutes", 900),
        ("Remind me to do the acetone second wash in 10 minutes", 600),
        ("Remind me to spin the plasma second time in 5 minutes", 300),
        ("Set the gel timer, the gamma second exposure, for 30 seconds", 30),
        ("set a time for 5 minutes", 300), ("time me for 10 minutes", 600), ("let me know in 10 minutes", 600),
        ("Okay Puck, can you please set a timer for twenty minutes for the digest", 1200),
    ]

    def test_durations(self):
        for said, seconds in self.CASES:
            with self.subTest(said):
                cmd = parse(said)
                self.assertEqual((cmd.kind, cmd.seconds), ("timer_set", seconds))

    def test_conflicting_durations_are_asked_about(self):
        cmd = parse("Set the 5 minute timer for 10 minutes")
        self.assertEqual((cmd.kind, cmd.text), ("timer_ask", "Is that 5 minutes or 10 minutes?"))

    def test_two_timers_in_one_breath(self):
        cmd = parse("set a timer for 5 minutes and another for 10 minutes")
        self.assertEqual((cmd.kind, cmd.seconds, cmd.then.kind, cmd.then.seconds), ("timer_set", 300, "timer_set", 600))
        self.assertEqual(kind("set two timers, one for 5 minutes and one for 10"), "timer_multi")

    def test_cancel_then_set(self):
        cmd = parse("cancel the PCR timer and set a new one for 10 minutes")
        self.assertEqual((cmd.kind, cmd.label, cmd.then.seconds, cmd.then.label), ("timer_cancel", "PCR", 600, "PCR"))

    def test_too_long_and_clock_times_are_refused(self):
        self.assertEqual(kind("set a timer for 48 hours"), "timer_too_long")
        self.assertEqual(kind("Remind me to flip the plates at 3 PM"), "reminder_set")   # (reminders.py, 2026-12-24)
        self.assertEqual(kind("Wake me up at 6"), "timer_clock")

    def test_labels(self):
        self.assertEqual(parse("cancel the timer for the gel").label, "gel")
        self.assertEqual(parse("cancel the five minute timer").label, "5 minute")
        self.assertEqual(parse("Remind me to check the 2 hour digest in 10 minutes").label, "check the 2 hour digest")
        self.assertEqual(parse("Start the PCR and set a timer for 2 hours").label, "")
        self.assertEqual(parse("Remind me to take out the plates").text, "In how long?")

    def test_answers_to_for_how_long(self):
        for said, seconds in (("Five.", 300), ("10 please", 600), ("1:30", 90), ("A half hour.", 1800),
                              ("an hour", 3600), ("two hours thirty minutes", 9000)):
            with self.subTest(said):
                self.assertEqual(parse_duration_answer(said).seconds, seconds)

    def test_followups(self):
        for said in ("Cancel that.", "cancel it", "Never mind", "scratch that"):
            with self.subTest(said):
                self.assertEqual(parse_followup(said).kind, "timer_cancel")
        self.assertEqual(parse_followup("No, make it ten.").seconds, 600)
        self.assertIsNone(parse_followup("thanks"))

    def test_notes(self):
        self.assertEqual(parse("Start a lab entry, the gel ran at 120 volts").text, "The gel ran at 120 volts")
        self.assertEqual(parse("Remember that the buffer is in the fridge"),
                         Command("remember", text="The buffer is in the fridge"))
        self.assertEqual(parse("Note: plate 3 had no colonies").text, "Plate 3 had no colonies")
        self.assertEqual(commands.split_dictation_end("The gel ran at 120 volts, end entry."),
                         ("The gel ran at 120 volts", True))
        for said in ("and entry", "uh end entry", "I'm done", "all done"):
            self.assertTrue(commands.is_dictation_end(said), said)


class TwoThingsInOneBreath(unittest.TestCase):
    """Found while the sentences taken for commands were gone over (2027-01-01)."""

    def orders(self, said):
        return [(c.kind, c.label or c.text) for c in commands.parts(parse(said))] if parse(said) is not None else []

    def test_what_goes_on_the_list_is_no_part_of_the_note(self):
        """All of it was noted, or reminded of, and the gloves were on no list."""
        for said, want in (
                ("note that the gel ran well and add gloves to my to-do list", [("note", "The gel ran well"), ("todo_add", "gloves")]),
                ("remember that the tips are in drawer two and add gloves to my to-do list", [("remember", "The tips are in drawer two"), ("todo_add", "gloves")]),
                ("Remind me at 5 to water the plants and add gloves to my list.", [("reminder_set", "water the plants"), ("todo_add", "gloves")]),
                # ("well" was read as "we'll")
                # (what somebody wants of them is told, and "it" is what was said before)
                ("note that Dave wants me to add gloves to my to-do list", [("note", "Dave wants me to add gloves to my to-do list")]),
                ("remind me at 5 to check the gel and put it on my list", [("reminder_set", "check the gel and put it on my list")])):
            self.assertEqual(self.orders(said), want, said)

    def test_the_list_beside_an_order(self):
        """"Put gloves on the list", in front of a reminder: gone without a word. By itself it is asked about."""
        for said, want in (
                ("Put gloves on the list and remind me tomorrow morning to water the plants.", [("todo_add", "gloves"), ("reminder_set", "water the plants")]),
                ("set a timer for 5 minutes and put gloves on the list", [("timer_set", ""), ("todo_add", "gloves")]),
                ("set a timer for 5 minutes and put it on the list", [("timer_set", "")]), ("put gloves on the list", [])):
            self.assertEqual(self.orders(said), want, said)

    def test_a_list_that_isnt_pucks_beside_an_order(self):
        """"Add ethanol to my shopping list and set a timer": the timer was set, and the ethanol was gone without a word. (By itself it is the model's, which
        offers the to-do list.)"""
        left = ("not_done", commands.LEFT_OUT)
        for said, want in (
                ("Add ethanol to my shopping list and set a timer for five minutes.", [("timer_set", ""), left]),
                ("Set a timer for five minutes and add ethanol to my shopping list.", [("timer_set", ""), left]),
                ("put milk on the grocery list and turn on the flashlight", [("flashlight", "white"), left]),
                ("Write filter tips on our order list. What time is it?", [("time", ""), left]),
                ("add ethanol to my shopping list", []),
                # (Puck's own, and what isn't said to it)
                ("Add ethanol to my list and set a timer for five minutes.", [("todo_add", "ethanol"), ("timer_set", "")]),
                ("Put the plate on the list of things to throw away and set a timer for five minutes.", [("timer_set", "")]),
                ("Add 50 microliters of buffer and set a timer for five minutes.", [("timer_set", "")])):
            self.assertEqual(self.orders(said), want, said)

    def test_enough_of_a_mode(self):
        """"That's enough, whisper mode." began it: only the second half was read."""
        for said in ("That's enough, whisper mode.", "Turn this off, whisper mode.", "Whisper mode, that's enough.", "Enough with the whispering.", "I'm done with whisper mode."):
            self.assertEqual(self.orders(said), [("whisper_off", "")], said)
        for said in ("Okay, that's enough, blackout mode.", "Stop it, blackout mode.", "That'll do, blackout mode, thanks.", "Blackout mode, turn it off.", "Enough blackout mode."):
            self.assertEqual(self.orders(said), [("screen_mode", "normal")], said)
        for said, want in (("Stop, whisper mode.", "whisper_on"), ("No, whisper mode.", "whisper_on"), ("Okay, whisper mode.", "whisper_on"), ("It's bright enough, blackout mode.", "screen_mode"), ("Is that enough, whisper mode?", None)):
            self.assertEqual(kind(said), want, said)
        self.assertEqual(parse("It's bright enough, blackout mode.").label, "blackout")

    def test_what_is_left_of_something_is_no_timer(self):
        """"Two thirds of my 300 mils is gone, how much is left?": "No timers running." """
        for said in ("two thirds of my 300 mils is gone how much is left", "half my media is gone, how much is left?", "how much is left of the 300 mils if a third is gone"):
            self.assertNotEqual(kind(said), "timer_query", said)
        for said in ("how much is left", "how much time is left", "the gel is running, how much is left?", "half the time is gone how much is left", "the timer says half is gone how much is left", "i've used 3 of the 12 minutes how much is left"):
            self.assertEqual(kind(said), "timer_query", said)


class ThroughTheSession(quick.Case):
    session = test_realtime.Realtime.session
    feed = test_realtime.Realtime.feed
    settle = test_realtime.Realtime.settle

    async def asyncSetUp(self):
        self.mic = test_realtime.Mic()

    def start(self, ctx, ws=None):
        self.ws = ws or PuckWS()
        s = self.session(ctx)
        self.ws.session = s
        return s

    async def say(self, s, ms=600):
        await self.feed(s, ms, True)
        await self.feed(s, 900, False)
        await self.settle(s)

    def said(self):
        return [o["text"] for _, k, o in self.ws.sent
                if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def test_carrying_on_after_a_timer_command_sets_one_timer_for_all_of_it(self):
        ctx = Recorder()
        ctx.stt.transcribe = lambda audio: ("Set a timer for five minutes." if len(audio) < 20000
                                            else "Set a timer for five minutes for the gel.")
        s = self.start(ctx)
        await self.feed(s, 600, True)
        await self.feed(s, 600, False)   # the end of "...five minutes": the command waits a moment
        await self.feed(s, 600, True)    # "...for the gel"
        await self.feed(s, 900, False)
        await self.settle(s)
        await asyncio.sleep(0.2)
        await self.settle(s)
        self.assertEqual(self.ws.calls, [("self.timer.set", {"seconds": 300, "label": "gel"})])
        self.assertEqual(self.said(), ["Timer set for 5 minutes: gel."])

    async def test_cancel_that_right_after_setting_a_timer(self):
        ctx = Recorder(text="Set a timer for five minutes.")
        s = self.start(ctx)
        await self.say(s)
        ctx.stt.transcribe = lambda audio: "Cancel that."
        await self.say(s)
        self.assertEqual(self.ws.calls[-1], ("self.timer.cancel", {"label": "5 minute", "all": False}))
        self.assertEqual(self.said()[-1], "Cancelled the 5 minute timer.")
        self.assertEqual(self.ws.timers, [])
        self.assertEqual(ctx.asked, [])

    async def test_no_make_it_ten(self):
        ctx = Recorder(text="Set a timer for five minutes.")
        s = self.start(ctx)
        await self.say(s)
        ctx.stt.transcribe = lambda audio: "No, make it ten."
        await self.say(s)
        self.assertEqual([t["remaining"] for t in self.ws.timers], [600])
        self.assertEqual(self.said()[-1], "Timer set for 10 minutes.")

    async def test_bare_number_answers_for_how_long(self):
        ctx = Recorder(text="Set a timer.")
        s = self.start(ctx)
        await self.say(s)
        ctx.stt.transcribe = lambda audio: "Five."
        await self.say(s)
        self.assertEqual(self.said(), ["For how long?", "Timer set for 5 minutes."])

    async def test_hey_puck_set_a_timer_in_one_breath(self):
        # The puck streams only after the wake word: "Hey Puck, set a timer for thirty seconds"
        # arrives as "For thirty seconds." (seen on the real puck, 2026-12-09).
        ctx = Recorder(text="For thirty seconds.")
        s = self.start(ctx)
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "hey puck"}))
        await self.say(s)
        self.assertEqual(self.ws.calls[-1], ("self.timer.set", {"seconds": 30, "label": "30 second"}))
        self.assertEqual(self.said()[-1], "Timer set for 30 seconds.")
        self.assertEqual(ctx.asked, [])

    async def test_a_lone_duration_later_in_a_session_is_not_a_timer(self):
        ctx = Recorder(text="What's the extension time?")
        s = self.start(ctx)
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "hey puck"}))
        await self.say(s)
        ctx.stt.transcribe = lambda audio: "For thirty seconds."
        await self.say(s)
        self.assertNotIn("self.timer.set", [c[0] for c in self.ws.calls])

    async def on_the_watch(self, said, before=None):
        """The first thing said after a tap on the watch, which has no wake word."""
        ctx = Recorder(text=said)
        s = self.start(ctx)
        await s.handle_text(json.dumps({"type": "hello", "version": 1, "transport": "websocket",
                                        "body": {"kind": "watch", "model": "Pixel Watch 4"}}))
        if before:   # (said a moment ago, over an earlier connection)
            s.conversation.messages += [{"role": "user", "content": "Is it done?"}, {"role": "assistant", "content": before}]
            s.conversation.spoke_at, s.conversation.last_said = time.monotonic(), before
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        await self.say(s)
        return ctx, s

    async def test_twenty_minutes_for_the_gel_on_the_watch(self):
        """The README's first example went to the model there (2026-12-22): only the puck's wake word came before it."""
        ctx, s = await self.on_the_watch("Twenty minutes for the gel.")
        self.assertEqual([c for c in self.ws.calls if c[0] == "self.timer.set"],
                         [("self.timer.set", {"seconds": 1200, "label": "gel"})])
        self.assertEqual(ctx.asked, [])
        ctx.stt.transcribe = lambda audio: "Ten minutes for the plates."   # (later on: an answer, or bench talk)
        await self.say(s)
        self.assertEqual(len([c for c in self.ws.calls if c[0] == "self.timer.set"]), 1)

    async def test_a_time_that_answers_puck_s_question_is_no_timer(self):
        ctx, _ = await self.on_the_watch("Five minutes.", before="How long did you boil it?")
        self.assertEqual([c for c in self.ws.calls if c[0] == "self.timer.set"], [])
        self.assertEqual(ctx.asked, ["Five minutes."])

    def ear(self, words):
        """The recognizer as it is: these words are among those it drops as noise, unless asked for everything."""
        from puck_server.speech import _filtered
        return lambda audio, keep_all=False: _filtered(words, keep_all)

    async def test_a_lone_bye_ends_the_conversation(self):
        """It never did (2026-12-22): "bye" is among the words recognizers hear in noise, and was dropped as that."""
        ctx = Recorder(text="Set a timer for five minutes.")
        s = self.start(ctx)
        await self.say(s)
        ctx.stt.transcribe = self.ear("Bye.")
        await self.say(s)
        self.assertTrue(self.ws.closed)
        self.assertEqual(ctx.asked, [])

    async def test_but_an_okay_or_a_thank_you_to_nothing_is_still_noise(self):
        for words in ("Okay.", "Thank you.", "You.", "So."):
            with self.subTest(words):
                ctx = Recorder(text="Set a timer for five minutes.")
                s = self.start(ctx, PuckWS())
                await self.say(s)
                said = len(self.said())
                ctx.stt.transcribe = self.ear(words)
                await self.say(s)
                self.assertFalse(self.ws.closed)
                self.assertEqual((ctx.asked, len(self.said())), ([], said))

    async def test_okay_to_going_on_with_an_entry_is_a_yes(self):
        ctx = Recorder(text="Okay.")
        ctx.stt.transcribe = self.ear("Okay.")
        s = self.start(ctx)
        s._go_on_offer = time.monotonic()
        with mock.patch.object(s, "command_for", wraps=s.command_for) as understood:
            await self.say(s)
        self.assertEqual([s_.args[0] for s_ in understood.mock_calls], ["Okay."])
        self.assertEqual(commands.answer_to_go_on("Okay.").kind, "note_go_on")
        self.assertTrue(self.said(), "taken as an answer, not as noise")
        self.assertEqual(ctx.asked, [])

    async def test_a_ringing_timer_is_not_silenced_by_noise(self):
        """Its own beeps are what a recognizer hears an "okay" in."""
        ctx, ws = await self.ring_session("Okay.")   # (as said, and heard: that does stop it)
        self.assertEqual(ws.timers, [])
        ws = PuckWS(timers=[{"label": "gel", "remaining": 0, "ringing": True, "snoozed": False}])
        ctx = Recorder(text="")
        ctx.stt.transcribe = self.ear("Okay.")       # (as the real ear gives it: dropped)
        s = self.start(ctx, ws)
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "timer"}))
        await self.settle(s)
        await self.say(s)
        self.assertEqual(len(ws.timers), 1)

    async def ring_session(self, said):
        """The puck opens a conversation by itself when a timer rings ("timer" instead of a wake word)."""
        ws = PuckWS(timers=[{"label": "5 second", "remaining": 0, "ringing": True, "snoozed": False}])
        ctx = Recorder(text=said)
        s = self.start(ctx, ws)
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "timer"}))
        await self.settle(s)
        self.assertEqual(self.said(), [], "no greeting over the alarm")
        await self.say(s)
        return ctx, ws

    async def test_saying_stop_while_it_rings_needs_no_wake_word(self):
        for said in ("Stop.", "Okay, thanks.", "Turn it off.", "Stop the timer."):
            with self.subTest(said):
                ctx, ws = await self.ring_session(said)
                self.assertEqual(ws.timers, [], said)
                self.assertTrue(ws.closed, "the conversation only opened to hear that")
                self.assertEqual(ctx.asked, [])

    async def test_chatter_next_to_the_alarm_is_ignored(self):
        ctx, ws = await self.ring_session("Where did you put the ethanol?")
        self.assertEqual(len(ws.timers), 1)
        self.assertEqual(self.said(), [])
        self.assertEqual(ctx.asked, [], "lab chatter must not reach the model")

    async def test_hey_puck_stop_the_timer_in_one_breath(self):
        ws = PuckWS(timers=[{"label": "gel", "remaining": 0, "ringing": True, "snoozed": True}])
        ctx = Recorder(text="The timer.")  # what's left of "Hey Puck, stop the timer"
        s = self.start(ctx, ws)
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "hey puck"}))
        await self.settle(s)
        await self.say(s)
        self.assertEqual(ws.timers, [])
        self.assertEqual(self.said()[-1], "Timer stopped.")

    async def test_stop_turns_off_a_ringing_timer(self):
        ws = PuckWS(timers=[{"label": "gel", "remaining": 0, "ringing": True, "snoozed": True}])
        ctx = Recorder(text="Stop.")
        s = self.start(ctx, ws)
        await self.say(s)
        self.assertEqual(self.said(), ["Timer stopped."])
        self.assertEqual(ws.timers, [])
        self.assertTrue(ws.closed)

    async def test_wake_word_while_a_timer_rings_says_which_and_how_to_stop_it(self):
        ws = PuckWS(timers=[{"label": "gel", "remaining": 0, "ringing": True, "snoozed": True}])
        s = self.start(Recorder(), ws)
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "hey puck"}))
        await self.settle(s)
        self.assertEqual(self.said(), ["The gel timer is done. Say stop to turn it off."])

    async def test_a_missed_timer_is_mentioned_once_when_woken(self):
        class Missed(PuckWS):
            def cancel(self, label, every):
                return super().cancel(label, every)
        ws = Missed()
        real_send = ws.send_str

        async def send_str(raw):  # the puck's list says a "gel" timer went unanswered
            msg = json.loads(raw)
            if msg.get("type") == "mcp" and msg["payload"]["params"]["name"] == "self.timer.list":
                await test_realtime.ClosableWS.send_str(ws, raw)
                reply = {"jsonrpc": "2.0", "id": msg["payload"]["id"], "result": {"content": [
                    {"type": "text", "text": json.dumps({"timers": [], "missed": 1, "missed_label": "gel"})}]}}
                asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(
                    ws.session.handle_text(json.dumps({"type": "mcp", "payload": reply}))))
                return
            await real_send(raw)
        ws.send_str = send_str
        ctx = Recorder()
        s = self.start(ctx, ws)
        for _ in range(2):
            await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "hey puck"}))
            await self.settle(s)
        said = " ".join(self.said())
        self.assertEqual(said.count("The gel timer went off while you were away."), 1, said)

    async def test_the_model_never_claims_to_have_set_a_timer(self):
        ctx = Recorder(text="Can you keep an eye on my digest?",
                       replies=("Sure, I've set a timer for 10 minutes.", "It will ring."))
        s = self.start(ctx)
        await self.say(s)
        self.assertEqual(" ".join(self.said()), "I haven't set anything: to set a timer, say set a timer for, and the time.")
        self.assertNotIn("I've set", json.dumps(ctx.convo.messages))

    async def test_no_update_reboot_right_after_for_how_long(self):
        ctx = Recorder(text="Set a timer.")
        ctx.pending = {"app": True, "assets": None}
        s = self.start(ctx)
        await self.say(s)
        reboots = [o for _, k, o in self.ws.sent if k == "json" and o.get("type") == "system"]
        self.assertEqual(reboots, [], "the answer to 'For how long?' would go nowhere")

    async def test_timers_work_while_dictating(self):
        ctx = Recorder(text="Start a lab entry.")
        s = self.start(ctx)
        with tempfile.TemporaryDirectory() as d:
            saved = notebook.NOTEBOOK_DIR
            notebook.NOTEBOOK_DIR = Path(d)
            try:
                await self.say(s)
                ctx.stt.transcribe = lambda audio: "Set a timer for ten minutes."
                await self.say(s)
                self.assertEqual(self.ws.calls[-1][0], "self.timer.set")
                self.assertEqual(s._dictation.text, "", "the timer request isn't part of the entry")
            finally:
                notebook.NOTEBOOK_DIR = saved
                await s.close()

    async def test_a_note_that_cannot_be_written_is_kept(self):
        ctx = Recorder(text="Note that plate 3 had no colonies.")
        s = self.start(ctx)
        with tempfile.TemporaryDirectory() as d:
            saved = notebook.add_entry, session_mod.UNSAVED_NOTES

            def broken(*a, **k):
                raise OSError("disk full")
            notebook.add_entry, session_mod.UNSAVED_NOTES = broken, Path(d) / "unsaved.md"
            try:
                await self.say(s)
                self.assertIn("Plate 3 had no colonies", (Path(d) / "unsaved.md").read_text())
                self.assertEqual(" ".join(self.said()), "I couldn't write to the notebook, so I kept the note on the server.")
            finally:
                notebook.add_entry, session_mod.UNSAVED_NOTES = saved

    async def test_wordless_training_recordings_are_kept(self):
        ctx = Recorder(text="")  # "okay", "thanks": the recognizer drops them, but they're good negatives
        s = self.start(ctx)
        s._training = "not_wake_word"
        saved, calls = training.save, []
        training.save = lambda *a, **k: calls.append((a, k)) or Path("x.wav")
        try:
            await self.say(s)
        finally:
            training.save = saved
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0][0], "not_wake_word")

    async def test_a_session_hearing_only_noise_ends(self):
        saved = session_mod.NO_WORDS_CLOSE_S
        session_mod.NO_WORDS_CLOSE_S = 1.0
        ctx = Recorder(text="")  # the voice detector hears "speech" (a fan), the recognizer no words
        s = self.start(ctx)
        try:
            await s.handle_text(json.dumps({"type": "hello", "audio_params": {}}))
            for _ in range(3):
                await self.feed(s, 600, True)
                await self.feed(s, 300, False)
            await asyncio.sleep(1.2)
            self.assertTrue(self.ws.closed, "the mic would stream forever next to the flow hood")
        finally:
            session_mod.NO_WORDS_CLOSE_S = saved
            await s.close()

    async def test_a_late_answer_from_the_puck_is_checked_not_reported_as_failure(self):
        class Late(PuckWS):
            async def send_str(self, raw):
                msg = json.loads(raw)
                if msg.get("type") == "mcp" and msg["payload"]["params"]["name"] == "self.timer.set":
                    await test_realtime.ClosableWS.send_str(self, raw)  # recorded, never answered
                    args = msg["payload"]["params"]["arguments"]
                    self.timers.append({"label": args["label"], "remaining": args["seconds"]})
                    return  # it set the timer but the answer never arrives
                await super().send_str(raw)
        saved = session_mod.TOOL_WAIT_S
        session_mod.TOOL_WAIT_S = 0.2
        try:
            s = self.start(Recorder(text="Set a timer for five minutes."), Late())
            await self.say(s)
        finally:
            session_mod.TOOL_WAIT_S = saved
        self.assertEqual(self.said(), ["Timer set for 5 minutes."])


if __name__ == "__main__":
    unittest.main()
