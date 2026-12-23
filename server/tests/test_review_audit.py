"""What an independent review found in the changes of 2026-12-19 before they went out (puck-v1.8.0).

Each of these was introduced by a fix made that night, and each was found by running it rather than by
reading it: a name put right that stopped a ringing timer from being stopped, a pattern that could stop
the whole server, a silent light that made a protocol lose its place. The fixes they belong to are tested
where they live (test_realtime, test_sound, test_meant, test_review, test_cohere, test_lookup); here are
the ways those fixes were themselves wrong.
"""

import asyncio
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

import test_protocol_session
import test_realtime
from test_realtime import Recorder, setUpModule, tearDownModule  # noqa: F401 (a fake voice detector)

from puck_server import commands, turnend
from puck_server import session as session_mod
from puck_server.session import Prepared, Quietly, Speculation


class OkayPuck(test_realtime.Realtime):
    """A call with nothing after it reaches every parser spelled right. But "Okay, Puck." is not only a
    call: it turns off a ringing timer and it is a yes. Rewritten as "Hey Puck." the timer rang on."""

    for _name in [n for n in dir(test_realtime.Realtime) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    def test_it_still_says_okay(self):
        for heard in ("Okay, Puck.", "OK Puck", "Okay, Buck.", "Ok, pug.", "okay puck"):
            shown = commands.without_the_call(heard)
            self.assertEqual(shown, "Okay, Puck.", heard)
            self.assertEqual(commands.parse_alarm_reply(shown).kind, "stop", heard)
            self.assertEqual(commands.answer_to_go_on(shown).kind, "note_go_on", heard)
        # ...wherever in the call the okay stands (the review of this fix: only the first word was looked at)
        for heard in ("Hey, okay, Puck.", "Puck. Okay, Puck.", "Hey Puck, okay Puck.", "Yo, okay Puck!"):
            shown = commands.without_the_call(heard)
            self.assertEqual(shown, "Okay, Puck.", heard)
            self.assertEqual(commands.parse_alarm_reply(shown).kind, "stop", heard)
        for heard in ("Hey Buck.", "Yo Puck.", "A buck.", "Haybook."):
            self.assertEqual(commands.without_the_call(heard), "Hey Puck.", heard)
        self.assertEqual(commands.without_the_call("Okay, Puck, stop the timer."), "stop the timer.")

    async def test_a_call_is_not_a_thing_to_do(self):
        """After "What should I add?" the next thing said is the item. Calling Puck again is not one: it went
        on the list, as "Hey Buck."."""
        s = self.session(Recorder(text=""))
        s._todo_ask = time.monotonic()
        for heard in ("Hey Buck.", "Okay, Puck."):
            self.assertIsNone(s.command_for(s._asked(heard, say_so=False)), heard)
        cmd = s.command_for(s._asked("Hey Buck, fresh ampicillin.", say_so=False))
        self.assertEqual((cmd.kind, cmd.text), ("todo_add", "fresh ampicillin."))

    async def test_it_turns_off_a_ringing_timer(self):
        for said in ("Okay.", "Okay, Puck.", "OK Puck", "Okay, Buck.", "Hey, okay, Puck."):
            self.ws.closed = False
            s = self.session(Recorder(text=said))
            calls = []

            async def device_tool(name, arguments, wait_s=None, _calls=calls):
                _calls.append(name)
                if name == "self.timer.list":
                    return "ok", {"timers": [{"label": "gel", "remaining_s": 0, "ringing": True, "done": True}], "ringing": 1}
                return "ok", {"cancelled": [{"label": "gel"}]}

            s.device_tool = device_tool
            s._alarm_session = True          # the puck opened this conversation because a timer is ringing
            with self.assertLogs("puck_server.session", level="INFO") as log:
                s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
                await self.settle(s)
            lines = [r.getMessage() for r in log.records]
            self.assertFalse(any("not a stop, ignored" in line for line in lines), f"{said!r}: the timer rang on")
            self.assertTrue(any(line.startswith("command: Command(kind='stop'") for line in lines), f"{said!r}: {lines}")


class APatternThatCouldStopTheServer(unittest.TestCase):
    def test_a_phrase_said_over_and_over_fails_at_once(self):
        """ "right now" could be read as itself or as "right" and "now": two ways each, so 2**n ways to fail on n
        of them, on the thread that carries the microphone. 22 took 0.8 s and each one more doubled it."""
        # (24 of them: three seconds as it was, so that this fails rather than hangs if it ever comes back)
        # (a "no" in front of a request and politeness behind it are no part of it since the fixes of 2026-12-22)
        for stuck, kind in (("How loud am I" + " right now" * 24 + " okay then", None),
                            ("How loud is my voice" + " right" * 80 + " then", None),
                            ("No " * 200 + "how loud is my voice then", "speech_level"),
                            ("Tell me all your recent updates" + " please" * 80 + " then", "whats_new")):
            began = time.monotonic()
            self.assertEqual(getattr(commands.parse(stuck), "kind", None), kind, stuck[:40])
            self.assertLess(time.monotonic() - began, 0.5, stuck[:40])
        self.assertEqual(commands.parse("How loud am I right now?").kind, "speech_level")
        self.assertEqual(commands.parse("How loud is my voice right now currently?").kind, "speech_level")


class ALightInTheMiddleOfAProtocol(test_protocol_session.Walking):
    """The flashlight comes on without a word, so the step is still the last thing they heard: "again", "go on"
    and "done" still mean the protocol. They went to the model, or closed the conversation."""

    for _name in [n for n in dir(test_protocol_session.Walking) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    async def turn(self, s, said):
        s.ctx.stt.transcribe = lambda audio, _said=said: _said
        before = len(self.ws.sent)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await self.settle(s)
        return [o["text"] for _, k, o in self.ws.sent[before:]
                if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def walk(self, after: str, light: bool):
        self.ws.closed = False
        s = self.puck()
        await self.turn(s, "Run the colony cracking protocol.")
        await self.turn(s, "Next.")
        if light:
            self.assertEqual(await self.turn(s, "Red flashlight."), [], "the light is not announced")
        return await self.turn(s, after), self.ws.closed

    async def test_what_they_say_next_means_what_it_meant_without_the_light(self):
        for after in ("Again.", "Go on.", "More.", "Done.", "What was that?"):
            with_light, without = await self.walk(after, light=True), await self.walk(after, light=False)
            self.assertTrue(without[0], f"{after!r} says nothing even without the light: this tests nothing")
            self.assertEqual(with_light, without, after)


class TheLabWordDrill(test_realtime.Realtime):
    """In a training session what the recognizer wrote is the thing being collected. Asked to say "Puck", they
    did; "Buck." and "A book." were what was heard, and all three were being filed as "Hey Puck."."""

    for _name in [n for n in dir(test_realtime.Realtime) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    async def test_a_call_alone_is_kept_as_it_was_heard(self):
        saved = []
        real = session_mod.training.save
        session_mod.training.save = lambda kind, utt, label="", heard="", device="": saved.append(heard) or Path("x.wav")
        try:
            for heard in ("Puck.", "Buck.", "A book."):
                s = self.session(Recorder(text=heard))
                s._training, s._prompt = "speech", "Puck"
                s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
                await self.settle(s)
        finally:
            session_mod.training.save = real
        self.assertEqual(saved, ["Puck.", "Buck.", "A book."])


class ThePauseIsJudgedOnTheSameWords(test_realtime.Realtime):
    """ "Hey Buck, set a timer." did not parse with the call in front of it, so nothing said the length was on its
    way: the pause ended after 0.6 s and "For how long?" landed on "...for five minutes"."""

    for _name in [n for n in dir(test_realtime.Realtime) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    async def test_a_timer_asked_for_after_the_call_is_given_time_to_go_on(self):
        said = "Hey Buck, set a timer."
        self.assertEqual(turnend.finished(commands.without_the_call(said)), "done", "or the rule under test never applies")
        s = await self.watch(Recorder(text=said))
        ep = s.endpointer
        ep.in_speech = True
        spec = object.__new__(Speculation)
        spec.session, spec.version, spec.heard_s = s, ep.speech_version, 1.5
        spec.committed = spec.dropped = False
        spec.prepared = None
        heard = asyncio.get_running_loop().create_future()
        heard.set_result(said)
        spec._on_transcript(heard)
        self.assertEqual(ep._end_now, round(session_mod.WATCH_MORE_SILENCE_MS / ep.WINDOW_MS),
                         "the pause was not made longer for the length that is on its way")
        self.assertIsNone(spec.prepared, "a timer is never set on a guess")
        await s.close()

    async def judged(self, said: str):
        s = await self.watch(Recorder(text=said))
        ep = s.endpointer
        ep.in_speech = True
        spec = object.__new__(Speculation)
        spec.session, spec.version, spec.heard_s = s, ep.speech_version, 1.0
        spec.committed = spec.dropped = False
        spec.prepared, spec.convo_len = None, len(s.conversation.messages)
        heard = spec.stt = asyncio.get_running_loop().create_future()
        heard.set_result(said)
        spec._on_transcript(heard)
        if spec.prepared is not None:
            spec.drop()
        end = ep._end_now
        await s.close()
        return end

    async def test_a_call_with_a_comma_after_it_is_someone_on_the_way_to_a_question(self):
        """Found in the review of the fix above: the call spelled right is "Hey Puck." with a full stop, so
        "Hey Puck," had lost the comma that said more was coming, and Puck greeted them mid-question."""
        more = round(session_mod.WATCH_MORE_SILENCE_MS / session_mod.Endpointer.WINDOW_MS)
        for said in ("Hey Puck,", "Hey Buck,", "Okay, Puck,"):
            self.assertEqual(turnend.finished(said), "more", "or the rule under test never applies")
            self.assertEqual(await self.judged(said), more, said)
        # ...and a call with a full stop is not hurried to its end, as "Hey Buck." used to be
        self.assertEqual(turnend.finished("Hey Buck."), "done")
        self.assertIsNone(await self.judged("Hey Buck."), "the question that follows a call was cut off at 0.6 s")


class NeverGivenAVoice(unittest.IsolatedAsyncioTestCase):
    """`Quietly` is passed over where sentences become sound, so that no caller can speak one by forgetting to
    look. The tests of the flashlight never reached that line: what records the turn takes it out first."""

    async def test_whoever_hands_it_over(self):
        voiced = []

        class Ctx:
            async def synthesize(self, text):
                voiced.append(text)
                return np.zeros(240, np.int16)

        async def lines():
            yield Quietly("Flashlight on.")
            yield "Said aloud."
            yield Quietly("Blackout mode: everything's red now.")

        prepared = Prepared(Ctx(), lines())
        pieces = []
        while (item := await asyncio.wait_for(prepared.queue.get(), 5)) is not None:
            pieces.append(item[0])
        self.assertEqual((pieces, voiced), (["Said aloud."], ["Said aloud."]))
        self.assertIsNone(prepared.error)


class AReplyMadeForOtherWords(test_realtime.Realtime):
    """The reply made during a pause and the turn that plays it answer the same words by construction now. If
    they ever part again, what was made for one sentence is not played as the answer to another."""

    for _name in [n for n in dir(test_realtime.Realtime) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    async def test_it_is_made_again_and_the_first_is_taken_back(self):
        ctx = Recorder(text="Hey Buck, can you hear me?")
        s = self.session(ctx)
        await self.feed(s, 900, True)
        await self.feed(s, 400, False)
        self.assertIsNotNone(s._spec.prepared, "this is about the reply made during the pause")
        real = commands.without_the_call
        commands.without_the_call = lambda text: "what time zone is this?"   # the two have parted
        try:
            with self.assertLogs("puck_server.session", level="WARNING") as log:
                await self.feed(s, 600, False)
                await self.settle(s)
        finally:
            commands.without_the_call = real
        self.assertTrue(any("making it again" in r.getMessage() for r in log.records))
        self.assertEqual(ctx.asked, ["can you hear me?", "what time zone is this?"])
        self.assertEqual([m["content"] for m in ctx.convo.messages if m["role"] == "user"], ["what time zone is this?"],
                         "the question nobody asked is still in the conversation")
        self.assertEqual(self.stt_messages(), ["what time zone is this?"])


if __name__ == "__main__":
    unittest.main()
