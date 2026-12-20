"""What an audit of live conversations found (2026-12-17): said and not heard, heard and lost, or kept waiting."""

import asyncio
import json
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import test_realtime
from test_commands import PuckWS
from test_realtime import Recorder, setUpModule, tearDownModule  # noqa: F401 (a fake voice detector)

from puck_server import dictation, notebook, protocols
from puck_server import session as session_mod
from puck_server.brain import Conversation
from puck_server.session import BREATH_CHARS, Session, in_breaths

RINGING = {"label": "gel", "remaining": 0, "ringing": True, "snoozed": True}


class Talk(unittest.IsolatedAsyncioTestCase):
    def session(self, ctx, ws=None, watch=False):
        self.ws = ws or PuckWS()
        self.s = s = Session(self.ws, ctx, "test")
        self.ws.session, s.listening, self.mic = s, True, test_realtime.Mic()
        if watch:
            s.body = session_mod.bodies.Body(kind="watch")
            s.endpointer = session_mod.Endpointer(end_silence_ms=session_mod.WATCH_END_SILENCE_MS)
        self.addAsyncCleanup(s.close)
        return s

    async def feed(self, ms, loud, realtime=True):
        for _ in range(round(ms / 60)):
            await self.s.handle_audio(self.mic.frame(loud))
            await asyncio.sleep(0.06 if realtime else 0)

    async def settle(self):
        for _ in range(400):
            if not self.s.busy:
                return
            await asyncio.sleep(0.02)
        self.fail("still busy")

    async def tell(self, **m):
        await self.s.handle_text(json.dumps(m))

    def of(self, kind):
        return [o for _, k, o in self.ws.sent if k == "json" and o.get("type") == kind]

    def said(self):
        return [o["text"] for o in self.of("tts") if o.get("state") == "sentence_start"]


class ARingingTimer(Talk):
    async def woken(self, words, delay_ms=1500):
        class Slow(Recorder):
            async def synthesize(self, text):   # as long as it takes to say
                return np.zeros(int(24000 * len(text) / 14), np.int16)
        self.session(Slow(text=words), PuckWS(timers=[dict(RINGING)]))
        await self.tell(type="listen", state="detect", text="hey puck")
        await self.feed(delay_ms, False)
        await self.feed(480, True)
        await self.feed(900, False)
        await self.settle()

    async def test_stop_said_over_the_announcement_is_theirs(self):
        """Every word of "Stop." is also in "The gel timer is done. Say stop to turn it off."."""
        await self.woken("Stop.")
        self.assertEqual(self.ws.timers, [])
        self.assertEqual(self.said()[-1], "Timer stopped.")

    def test_but_never_the_announcement_itself(self):
        for leaked in ("Say stop to turn it off.", "stop to turn it off", "The gel timer is done.", "Timer is done. Say stop."):
            self.assertFalse(session_mod._is_stop_not_echo(leaked), leaked)
        for theirs in ("Stop.", "Turn it off.", "Stop the timer.", "Turn off the gel timer.", "Okay, stop."):
            self.assertTrue(session_mod._is_stop_not_echo(theirs), theirs)

    async def stop(self, device_tool):
        s = self.session(Recorder())
        s._stop_means_the_alarm, s._alarm_session = True, True
        s.device_tool = device_tool
        return [line async for line in s.run_command(session_mod.commands.Command("stop"))]

    async def test_okay_is_never_the_answer_while_it_goes_on_ringing(self):
        calls = []

        async def slow_list(name, args, wait_s=None):
            calls.append(name)
            return ("none", None) if name == "self.timer.list" else ("ok", {"cancelled": [{"label": "gel"}]})
        self.assertEqual(await self.stop(slow_list), ["Timer stopped."])
        self.assertEqual(calls, ["self.timer.list", "self.timer.cancel"])

        async def nothing_cancelled(name, args, wait_s=None):   # the watch, with several: it didn't say which
            return ("ok", {"timers": [dict(RINGING)]}) if name == "self.timer.list" else \
                ("ok", {"cancelled": [], "ambiguous": True})
        self.assertIn("Tap the screen", (await self.stop(nothing_cancelled))[0])
        self.assertFalse(self.s._end_after_reply)


class SaidWithAPause(Talk):
    async def test_set_a_timer_for_five_minutes_with_a_breath_in_it(self):
        for watch, pause in ((False, 660), (True, 1140)):
            words = iter(["Set a timer.", "Set a timer.", "Set a timer for five minutes.", "Set a timer for five minutes."])
            ctx = Recorder()
            last = ["Set a timer."]

            def transcribe(audio, last=last):   # what is heard depends on how much of it there is
                return "Set a timer for five minutes." if len(audio) > 1.9 * 16000 else last[0]
            ctx.stt.transcribe = transcribe
            self.session(ctx, watch=watch)
            await self.feed(600, True)
            await self.feed(pause, False)
            await self.feed(900, True)
            await self.feed(1300, False)
            await self.settle()
            self.assertEqual([t["remaining"] for t in self.ws.timers], [300], "watch" if watch else "puck")
            del words

    async def test_a_question_in_two_parts_is_prepared_in_its_second_pause_too(self):
        ctx = Recorder()
        s = self.session(ctx)
        s._carry, s._carry_since = np.full(16000, 0.1, np.float32), time.monotonic()
        await self.feed(600, True)
        await self.feed(360, False)
        self.assertIsNotNone(s._spec, "it waited for all of the pause before it even began to transcribe")
        self.assertGreater(ctx.heard[-1], 1.5, "and both parts are in it")
        await self.feed(400, False)
        await self.settle()
        self.assertEqual(len(ctx.heard), 1, "once is enough")


class TappedToSayTheyWereDone(Talk):
    async def test_the_watch_hears_something_back_even_without_an_answer(self):
        """It went on showing "Listening", microphone on, while nobody here listened."""
        for words, speech in (("", 600), ("Anything", 0)):
            self.session(Recorder(text=words), watch=True)
            if speech:
                await self.feed(speech, True)
            await self.tell(type="listen", state="stop")
            await self.settle()
            await asyncio.sleep(0.05)
            self.assertEqual([o["state"] for o in self.of("tts")], ["start", "stop"], repr(words))


class ALabEntryCutShort(Talk):
    async def entry(self, then):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(notebook, "NOTEBOOK_DIR", Path(d)):
            s = self.session(Recorder(text="Plates five and six at 30 degrees."))
            s._dictation = dictation.Dictation(s._transcribe, "Streaked plate four.")
            await self.feed(3000, True, realtime=False)
            await then(s)
            await s.close()
            await s.close()   # (twice is no trouble)
            return "".join(p.read_text() for p in Path(d).rglob("*.md"))

    async def test_the_sentence_they_were_in_is_kept(self):
        async def nothing(s):
            pass

        async def being_transcribed(s):
            async def slow(fn, *a):
                await asyncio.sleep(0.2)
                return fn(*a)
            s.ctx.run_blocking = slow
            await self.feed(700, False, realtime=False)
        for then in (nothing, being_transcribed):
            self.assertIn("Streaked plate four. Plates five and six at 30 degrees.", await self.entry(then), then.__name__)

    async def test_and_one_next_to_a_fan_ends(self):
        s = self.session(Recorder(text=""))
        s._dictation = dictation.Dictation(s._transcribe, "First part.")
        s.save_dictation = mock.Mock()
        s._last_activity = now = time.monotonic()
        s._last_words = now - session_mod.NO_WORDS_CLOSE_S - 1
        self.assertFalse(await s._watch_once(), "thinking of the next sentence takes a while")
        s._last_words = now - session_mod.NO_WORDS_LONG_S - 1
        self.assertTrue(await s._watch_once())
        s.save_dictation.assert_called_once()


class LongTexts(unittest.TestCase):
    def test_in_pieces_the_voice_keeps_up_with(self):
        step = ("Add 20 µL of buffer to each tube, then vortex; spin at 14,000 g for 5 min. " * 12).strip()
        materials = "It needs: " + "; ".join(f"{i} mL of solution number {i}" for i in range(1, 40)) + "."
        for text in (step, materials, "word " * 200):
            pieces = in_breaths(text)
            self.assertLessEqual(max(map(len, pieces)), BREATH_CHARS)
            self.assertEqual(" ".join(" ".join(pieces).split()), " ".join(text.split()), "nothing lost, nothing added")
        self.assertEqual(in_breaths("Keep them frozen."), ["Keep them frozen."])


class TakenBack(unittest.TestCase):
    def test_only_the_question_that_was_not_one(self):
        c = Conversation()
        for q in ("half a question", "a whole question", "another"):
            c.messages += [{"role": "user", "content": q}, {"role": "assistant", "content": f"answer to {q}"}]
        c.take_back("half a question", 0)   # by a connection that had been dead while the rest was said
        self.assertEqual([m["content"] for m in c.messages if m["role"] == "user"], ["a whole question", "another"])
        c.take_back("a whole question", 4)
        self.assertEqual(len(c.messages), 4, "asked before that: a different one")
        c.take_back("never asked", 0)
        self.assertEqual(len(c.messages), 4)


class TheOfferToRunIt(unittest.IsolatedAsyncioTestCase):
    async def test_it_outlives_the_guess_made_during_the_pause(self):
        s = Session(PuckWS(), Recorder(), "test")
        s._protocol_suggested = ("Colony Cracking", time.monotonic())
        s._protocol_suggested_turn = s._turn_no   # (described in the turn just answered)
        first, again = s.command_for("Run it."), s.command_for("Run it.")
        self.assertEqual((first.kind, again.kind, again.label), ("protocol_start", "protocol_start", "Colony Cracking"))
        s.ctx.protocols = types.SimpleNamespace(open=lambda d: None, last_step=lambda *a: None, start=lambda *a: protocols.Run("x", 1))
        with mock.patch.object(protocols, "find", return_value=(None, [])), mock.patch.object(protocols, "all_protocols", return_value=[]):
            [line async for line in s._protocol_start("Colony Cracking")]
        await s.close()


if __name__ == "__main__":
    unittest.main()
