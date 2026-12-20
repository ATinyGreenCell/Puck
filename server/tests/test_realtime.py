"""Realtime-listening edge cases, driven by scripted mic audio through the real Session.

The voice detector is swapped for a loudness test (loud 60 ms frame = speech) so each scenario
is deterministic; everything else (endpointing, speculation, replies, cleanup) is the real code.
"""

import asyncio
import json
import time
import unittest

import numpy as np
import opuslib

from puck_server import audio as audio_mod
from puck_server import session as session_mod
from puck_server.session import GREETINGS, Session

from test_session import FakeCtx, FakeWS

_saved = {}


def setUpModule():
    _saved["session"], _saved["prob"] = audio_mod._silero_session, audio_mod.SileroVad.prob
    audio_mod._silero_session = lambda: None
    audio_mod.SileroVad.prob = lambda self, w: 0.95 if float(np.sqrt(np.mean(w * w))) > 0.02 else 0.0
    _saved["tail"] = session_mod.TAIL_MARGIN_S
    session_mod.TAIL_MARGIN_S = 0.0


def tearDownModule():
    audio_mod._silero_session, audio_mod.SileroVad.prob = _saved["session"], _saved["prob"]
    session_mod.TAIL_MARGIN_S = _saved["tail"]


class Mic:
    """60 ms Opus packets like the puck's uplink: a tone (speech) or silence."""

    def __init__(self):
        self.enc = opuslib.Encoder(16000, 1, opuslib.APPLICATION_VOIP)
        self.n = 0

    def frame(self, loud: bool) -> bytes:
        t = (np.arange(960) + self.n) / 16000
        pcm = (0.3 * np.sin(2 * np.pi * 220 * t) * 32767 if loud else np.zeros(960)).astype(np.int16)
        self.n += 960
        return self.enc.encode(pcm.tobytes(), 960)


class Recorder(FakeCtx):
    """FakeCtx that records what was transcribed and asked."""

    def __init__(self, text="How do I store competent cells?", **kw):
        super().__init__(text=text, **kw)
        self.heard: list[float] = []
        self.asked: list[str] = []
        inner = self.stt.transcribe

        def transcribe(audio):
            self.heard.append(round(len(audio) / 16000, 2))
            return inner(audio)

        self.stt.transcribe = transcribe
        reply = self.brain.reply

        async def counting_reply(convo, text):
            self.asked.append(text)
            async for s in reply(convo, text):
                yield s

        self.brain.reply = counting_reply


class ClosableWS(FakeWS):
    async def close(self):
        self.closed = True


class Realtime(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ws = ClosableWS()
        self.mic = Mic()

    def session(self, ctx) -> Session:
        s = Session(self.ws, ctx, "test")
        s.listening = True
        return s

    async def feed(self, s, ms, loud, realtime=True):
        for _ in range(round(ms / 60)):
            await s.handle_audio(self.mic.frame(loud))
            if realtime:
                await asyncio.sleep(0.06)

    async def settle(self, s, timeout=5.0):
        for _ in range(int(timeout / 0.05)):
            if not s.busy:
                return
            await asyncio.sleep(0.05)
        self.fail("session still busy")

    def stt_messages(self):
        return [o["text"] for _, k, o in self.ws.sent if k == "json" and o.get("type") == "stt"]

    async def test_abort_right_behind_the_question_does_not_leave_it_deaf(self):
        ctx = Recorder()
        s = self.session(ctx)
        await self.feed(s, 600, True, realtime=False)
        await self.feed(s, 600, False, realtime=False)  # ends the question: a reply is started...
        self.assertTrue(s.busy)
        await s.handle_text(json.dumps({"type": "abort"}))  # ...and aborted before it ran
        await asyncio.sleep(0)
        self.assertFalse(s.busy, "deaf: every later question would be ignored")
        await self.feed(s, 600, True)
        await self.feed(s, 700, False)
        await self.settle(s)
        self.assertEqual(len(self.stt_messages()), 1, "the next question must be answered")

    async def test_question_said_over_the_greeting_is_kept_whole(self):
        ctx = Recorder()
        s = self.session(ctx)
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "hi puck"}))
        self.assertTrue(s.busy)  # greeting
        await self.feed(s, 1500, True, realtime=False)
        await self.feed(s, 600, False, realtime=False)
        await self.settle(s)
        self.assertTrue(ctx.heard and ctx.heard[-1] >= 1.5, f"question cut short: heard {ctx.heard}")
        self.assertEqual(len(self.stt_messages()), 1)

    async def test_greeting_leaking_into_the_mic_is_not_answered(self):
        ctx = Recorder(text=GREETINGS[0])
        s = self.session(ctx)
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "hi puck"}))
        await self.feed(s, 900, True, realtime=False)
        await self.feed(s, 600, False, realtime=False)
        await self.settle(s)
        self.assertEqual(self.stt_messages(), [])
        self.assertEqual(ctx.asked, [])

    async def test_a_cough_while_thinking_does_not_restart_the_reply(self):
        ctx = Recorder(delay=0.4)  # the brain takes a while: we're "thinking"
        s = self.session(ctx)
        await self.feed(s, 600, True)
        await self.feed(s, 600, False)
        self.assertTrue(s.busy)
        await self.feed(s, 120, True)   # a cough: well under MIN_CONTINUATION_S of speech
        await self.feed(s, 600, False)
        await self.settle(s)
        self.assertEqual(len(ctx.asked), 1, f"the brain was asked again: {ctx.asked}")
        self.assertEqual(len(self.stt_messages()), 1)

    async def test_talking_on_after_a_pause_the_box_reads_ahead_again(self):
        """Every pause makes a guess at the answer, whose prompt takes the place of what was read ahead: a 21 s
        question with three pauses in it had its first words after 2.9 s (2026-12-17)."""
        ctx = Recorder(delay=1.5)
        warmed = []
        ctx.warm_brain = warmed.append
        s = self.session(ctx)
        await self.feed(s, 900, True)
        await self.feed(s, 400, False)
        self.assertIsNotNone(s._spec.prepared)
        await self.feed(s, 180, True)
        self.assertEqual(warmed, [], "a cough, so far")
        await self.feed(s, 600, True)
        self.assertEqual(len(warmed), 1)
        self.assertEqual(warmed[0].messages, [], "without the half question")
        await self.feed(s, 900, True)
        self.assertEqual(len(warmed), 1, "once for each pause")
        await s.close()

    async def test_carrying_on_after_a_pause_is_answered_as_one_question(self):
        ctx = Recorder(delay=1.5)  # still thinking when they carry on
        s = self.session(ctx)
        await self.feed(s, 600, True)
        await self.feed(s, 600, False)
        self.assertTrue(s.busy)
        await self.feed(s, 600, True)   # they carry on with the question
        await self.feed(s, 700, False)
        await self.settle(s)
        await asyncio.sleep(0.1)
        await self.settle(s)
        self.assertGreaterEqual(ctx.heard[-1], 1.4, f"not merged: heard {ctx.heard}")
        self.assertEqual(self.stt_messages()[-1:], [ctx.asked[-1]])

    async def test_the_reply_made_during_a_pause_never_sees_the_call(self):
        """ "Hey Buck, can you hear me?" -> "It's Puck, not Buck. Loud and clear." (2026-12-18 13:04). The turn
        answered "can you hear me?", as it should; but the reply it played had been made during the pause,
        from the transcript as it came."""
        ctx = Recorder(text="Hey Buck, can you hear me?")
        s = self.session(ctx)
        await self.feed(s, 900, True)
        await self.feed(s, 400, False)
        self.assertIsNotNone(s._spec.prepared, "this is about the reply made during the pause")
        await self.feed(s, 600, False)
        await self.settle(s)
        self.assertEqual(ctx.asked, ["can you hear me?"])
        self.assertEqual(self.stt_messages(), ["can you hear me?"])
        self.assertEqual([m["content"] for m in ctx.convo.messages if m["role"] == "user"], ["can you hear me?"])

    async def test_a_bare_call_reaches_the_model_spelled_right(self):
        for heard in ("Hey Buck.", "A buck.", "Hey Bug."):
            ctx = Recorder(text=heard)
            s = self.session(ctx)
            await self.feed(s, 900, True, realtime=False)
            await self.feed(s, 1200, False, realtime=False)
            await self.settle(s)
            self.assertEqual(ctx.asked, ["Hey Puck."], heard)

    async def test_talking_on_takes_back_the_half_question_that_began_with_the_call(self):
        """The conversation had the transcript as it came and was asked to take back the words without the
        call: nothing matched, so the half question stayed in it for the rest of the day."""
        ctx = Recorder(text="Hey Buck, how do I store competent cells?", delay=1.5)
        s = self.session(ctx)
        await self.feed(s, 900, True)
        await self.feed(s, 700, False)
        self.assertTrue(s.busy)
        await self.feed(s, 600, True)   # they carry on with the question
        await self.feed(s, 700, False)
        await self.settle(s, 15)
        await asyncio.sleep(0.1)
        await self.settle(s, 15)
        asked = [m["content"] for m in ctx.convo.messages if m["role"] == "user"]
        self.assertEqual(asked, ["how do I store competent cells?"], "the half question is still in the conversation")

    async def watch(self, ctx) -> Session:
        s = self.session(ctx)
        await s.handle_text(json.dumps({"type": "hello", "audio_params": {}, "body": {"kind": "watch"}}))
        return s

    def stops(self):
        return [o for _, k, o in self.ws.sent if k == "json" and o.get("type") == "tts" and o.get("state") == "stop"]

    async def test_the_watch_waits_out_a_pause_the_puck_would_answer(self):
        ctx = Recorder()
        inner = ctx.stt.transcribe
        # Half of it during the pause (turnend.py: a whole question would end the pause sooner, test_turn_end.py)
        ctx.stt.transcribe = lambda audio: inner(audio) if len(audio) > 1.5 * 16000 else "How do I store the"
        s = await self.watch(ctx)
        await self.feed(s, 600, True)
        await self.feed(s, 780, False)   # longer than the puck waits
        self.assertFalse(s.busy, "cut off in a pause for thought")
        await self.feed(s, 600, True)
        await self.feed(s, 1200, False)
        await self.settle(s)
        self.assertEqual(len(self.stt_messages()), 1)
        self.assertGreaterEqual(ctx.heard[-1], 1.9, f"not heard whole: {ctx.heard}")
        await s.close()

    async def test_the_watch_is_told_to_listen_on_when_they_carry_on(self):
        ctx = Recorder(delay=2.5)  # still thinking when they carry on
        s = await self.watch(ctx)
        await self.feed(s, 600, True)
        await self.feed(s, 1200, False)
        self.assertTrue(s.busy)
        await self.feed(s, 600, True)
        self.assertEqual([o.get("listening") for o in self.stops()], [True])
        await self.feed(s, 1200, False)
        await self.settle(s, 15)
        self.assertGreaterEqual(ctx.heard[-1], 1.4, f"not merged: heard {ctx.heard}")
        self.assertNotIn("listening", self.stops()[-1], "after the answer its microphone goes off")
        await s.close()

    async def test_a_long_question_on_the_watch_is_not_cut_at_15_s(self):
        ctx = Recorder()
        s = await self.watch(ctx)
        await self.feed(s, 24000, True, realtime=False)
        self.assertFalse(s.busy)
        await self.feed(s, 1200, False, realtime=False)
        await self.settle(s)
        self.assertGreaterEqual(ctx.heard[-1], 24.0)
        await s.close()

    async def test_a_fresh_listen_start_or_abort_forgets_a_half_question(self):
        ctx = Recorder()
        s = self.session(ctx)
        for message in ({"type": "listen", "state": "start", "mode": "realtime"}, {"type": "abort"}):
            s._carry, s._carry_since = np.zeros(16000, np.float32), 0.0
            await s.handle_text(json.dumps(message))
            self.assertIsNone(s._carry, message)
        await self.feed(s, 1200, False)
        await asyncio.sleep(0.1)
        self.assertEqual(ctx.heard, [], "a stale half-question was answered")

    async def test_listen_stop_answers_the_whole_paused_question(self):
        ctx = Recorder()
        s = self.session(ctx)
        s._carry = np.zeros(16000, np.float32)  # first half (1 s) of a paused question
        s._carry_since = time.monotonic()
        await self.feed(s, 600, True, realtime=False)  # second half, still in progress
        await s.handle_text(json.dumps({"type": "listen", "state": "stop"}))
        await self.settle(s)
        self.assertEqual(len(ctx.heard), 1)
        self.assertGreater(ctx.heard[0], 1.5, "the halves must be answered together")

    async def test_a_click_does_not_leave_a_reply_running(self):
        ctx = Recorder()
        s = self.session(ctx)
        await self.feed(s, 180, True)    # too short to be a question...
        await self.feed(s, 400, False)   # ...but long enough a pause to start speculating
        await self.feed(s, 400, False)
        await asyncio.sleep(0.2)
        self.assertIsNone(s._spec)
        self.assertEqual(ctx.convo.messages, [], "a phantom turn was written to history")

    async def test_disconnect_stops_speculative_work(self):
        ctx = Recorder(delay=0.3)
        s = self.session(ctx)
        await self.feed(s, 600, True)
        await self.feed(s, 300, False)   # pause: speculation running
        self.assertIsNotNone(s._spec)
        await s.close()
        await asyncio.sleep(0.5)
        self.assertEqual(ctx.convo.messages, [], "a phantom turn was written to history")

    async def test_session_ends_when_nothing_is_said(self):
        saved = session_mod.FOLLOW_UP_WINDOW_S
        session_mod.FOLLOW_UP_WINDOW_S = 0.5
        try:
            s = self.session(Recorder())
            await s.handle_text(json.dumps({"type": "hello", "audio_params": {}}))
            await asyncio.sleep(2.2)
            self.assertTrue(self.ws.closed, "the puck would stay in listening mode for good")
        finally:
            session_mod.FOLLOW_UP_WINDOW_S = saved
            await s.close()

    async def test_malformed_messages_are_ignored(self):
        s = self.session(Recorder())
        await s.handle_text("[" * 100000)
        await s.handle_text(json.dumps({"type": "mcp", "payload": {"id": [1, 2]}}))
        await s.handle_text(json.dumps({"type": "mcp", "payload": "x"}))
        self.assertFalse(s.busy)

    async def test_debug_reboot_request_is_sent_once(self):
        ctx = Recorder()
        ctx.reboot_to_update = True
        s = self.session(ctx)
        for _ in range(2):
            await s.handle_text(json.dumps({"type": "hello", "audio_params": {}}))
        reboots = [o for _, k, o in self.ws.sent if k == "json" and o.get("type") == "system"]
        self.assertEqual(len(reboots), 1)
        await s.close()


if __name__ == "__main__":
    unittest.main()


class SaidWithoutAQuestion(unittest.IsolatedAsyncioTestCase):
    """Replies started by the puck or a measurement, not by a question. start() awaits what it is
    given, and these were handed over as async generators: TypeError, "something went wrong", and
    for the battery warning a session left open at low battery (found in the 2026-12-14 audit)."""

    def said(self, ws):
        return [o["text"] for _, k, o in ws.sent
                if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def test_low_battery_warning_is_spoken_and_the_session_ends(self):
        ws = ClosableWS()
        s = Session(ws, FakeCtx(), "test")

        async def device_tool(name, arguments, wait_s=None):
            return ("ok", {"level": 12}) if name == "self.power.status" else ("none", None)

        s.device_tool = device_tool
        await s.handle_text(json.dumps({"type": "listen", "state": "detect",
                                        "text": session_mod.BATTERY_WAKE_TEXT}))
        for _ in range(100):
            if not s.busy:
                break
            await asyncio.sleep(0.05)
        said = " ".join(self.said(ws))
        self.assertIn("12 percent", said)
        self.assertNotIn("went wrong", said)
        self.assertTrue(ws.closed, "the microphone stays open on a flat battery")

    async def test_room_verdict_is_spoken(self):
        ws = ClosableWS()
        s = Session(ws, FakeCtx(), "test")

        async def verdict(clip, saved):
            yield "The room is quiet."

        s._say_room = verdict
        s.start(s._say_lines_of(s._say_room(None, None)))
        for _ in range(100):
            if not s.busy:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(self.said(ws), ["The room is quiet."])
        self.assertFalse(ws.closed)


class WakeClip(unittest.IsolatedAsyncioTestCase):
    """The puck sends the audio that woke it before "detect", while the session isn't listening
    yet. It used to be dropped there, so no wake-word clip was ever kept (2026-12-14 audit)."""

    async def asyncSetUp(self):
        import tempfile
        self.saved = []
        self._orig = (session_mod.training.save, session_mod.audio_archive.ENABLED, session_mod.audio_archive.ARCHIVE_DIR)

        def save(category, audio, label="", heard="", **kw):
            self.saved.append((category, round(len(audio) / 16000, 2), label, heard))
            return session_mod.Path("/dev/null/x.wav")

        session_mod.training.save = save
        session_mod.audio_archive.ENABLED = True
        # (with the archive on, every run of these left a 1.3 s recording of a tone in the real data folder,
        # "How do I store competent cells?" in its index: seven of them on 2026-12-19 alone)
        self._scratch = tempfile.TemporaryDirectory(prefix="puck-test-audio-")
        session_mod.audio_archive.ARCHIVE_DIR = session_mod.Path(self._scratch.name)

    async def asyncTearDown(self):
        session_mod.training.save, session_mod.audio_archive.ENABLED, session_mod.audio_archive.ARCHIVE_DIR = self._orig
        await asyncio.sleep(0.05)   # (the save runs off the loop: let it land in the scratch folder before that goes)
        self._scratch.cleanup()

    async def wake(self, s, mic):
        for _ in range(25):   # 1.5 s of "Hey Puck", as the puck sends it
            await s.handle_audio(mic.frame(True))
        await s.handle_text(json.dumps({"type": "listen", "state": "detect", "text": "hey puck"}))

    async def test_kept_as_a_positive_once_someone_speaks(self):
        ws, mic = ClosableWS(), Mic()
        s = Session(ws, Recorder(), "test")
        await self.wake(s, mic)
        s.listening = True
        while s.busy:
            await asyncio.sleep(0.02)   # the greeting
        for _ in range(12):
            await s.handle_audio(mic.frame(True))
        for _ in range(12):
            await s.handle_audio(mic.frame(False))
        for _ in range(200):
            if self.saved:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(len(self.saved), 1, self.saved)
        category, seconds, label, heard = self.saved[0]
        self.assertEqual((category, label), ("wake_word", "said to wake Puck"))
        self.assertGreaterEqual(seconds, 1.4)

    async def test_a_wake_nobody_followed_is_set_aside(self):
        ws, mic = ClosableWS(), Mic()
        s = Session(ws, Recorder(), "test")
        await self.wake(s, mic)
        await s.close()
        for _ in range(100):
            if self.saved:
                break
            await asyncio.sleep(0.02)
        self.assertEqual([x[2] for x in self.saved], ["check"])
