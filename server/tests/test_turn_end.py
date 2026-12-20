"""How long a pause on the watch lasts, from the words heard during it (turnend.py, 2026-12-18)."""

import asyncio
import json
import unittest

import numpy as np

import test_realtime
from test_commands import PuckWS
from test_realtime import Recorder, setUpModule, tearDownModule  # noqa: F401 (a fake voice detector)

from puck_server import session as session_mod
from puck_server.audio import Endpointer
from puck_server.session import Session
from puck_server.turnend import finished


class TheWords(unittest.TestCase):
    """Out of the watch's own requests of 14-17 December, as Cohere heard them during the pause."""

    def test_whole_questions_and_requests(self):
        for text in ("How much of each to add in order to get 0.2 molar of each one?", "Red flashlight.", "Go on.",
                     "What would be the best way?", "Can you look online for a protocol?", "Yes.", "Stop.",
                     "And in the meantime, do some reading on that.", "What weights do we already have?",
                     "I think you're mispronouncing milliliter.", "Continue."):
            self.assertEqual(finished(text), "done", text)

    def test_half_sentences(self):
        for text in ("How do I store the", "Set a timer for", "So today we're going to, um", "And then we vortex it,",
                     "With the seeds of a previous generation of", "How much mannitol and", "What's 5 times",
                     "The plates are in my", "It's about -", "So, um.", "Hmm.", "Tell me about the gel, uh"):
            self.assertEqual(finished(text), "more", text)

    def test_a_number_without_its_unit_is_not_finished(self):
        """"Add 0.2." reads as a finished sentence and is not: the unit is on its way (2026-12-18)."""
        for text in ("Add 0.2.", "0.2.", "The pH was 7.", "Take 0.5.", "The OD was 0.6.", "5.", "Make it 120."):
            self.assertEqual(finished(text), "", text)
        for text in ("That is 25 mL.", "It was 37 degrees.", "Set a timer for five minutes.", "Run it at 120 volts."):
            self.assertEqual(finished(text), "done", text)

    def test_an_abbreviation_is_not_a_full_stop(self):
        for text in ("Dilute to 1 mg per mL, i.e.", "Use the NEB buffer no.", "See Fig.", "Buffers, salts, etc.",
                     "The conc.", "e.g."):
            self.assertEqual(finished(text), "", text)

    def test_neither(self):
        for text in ("", "   ", "Okay.", "So.", "Let's see.", "Mannitol", "Mannitol.",
                     # a question mark on half a question: Cohere does that
                     "Would there be a significant need for more plates or changes if, like?",
                     "Should it be equimolar or?", "What sensors do you have access to?",
                     "So today we're going to focus on"):
            self.assertEqual(finished(text), "", text)


class ThePause(unittest.TestCase):
    """The endpointer ends a pause when it is told to, and only that pause."""

    def quiet(self, ep, ms):
        out = None
        for _ in range(round(ms / 32)):
            got = ep.feed(np.zeros(512, np.int16))
            out = out if out is not None else got
        return out

    def loud(self, ep, ms):
        t = np.arange(512) / 16000
        for _ in range(round(ms / 32)):
            got = ep.feed((0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16))
            assert got is None

    def test_sooner_later_and_back_to_the_usual(self):
        test_realtime.setUpModule()
        self.addCleanup(test_realtime.tearDownModule)
        ep = Endpointer(end_silence_ms=1000)
        self.loud(ep, 600)
        self.assertIsNone(self.quiet(ep, 300))
        ep.end_this_pause_after(0.6)
        self.assertIsNotNone(self.quiet(ep, 320), "a finished question ends at 0.6 s")
        self.assertAlmostEqual(ep.ended_after_s, 0.61, delta=0.05)

        self.loud(ep, 600)
        self.assertIsNone(self.quiet(ep, 300))
        ep.end_this_pause_after(1.5)
        self.assertIsNone(self.quiet(ep, 900), "half a sentence: not at the usual second")
        self.assertIsNotNone(self.quiet(ep, 320))
        self.assertAlmostEqual(ep.ended_after_s, 1.5, delta=0.05)

        self.loud(ep, 600)
        self.assertIsNone(self.quiet(ep, 300))
        ep.end_this_pause_after(0.6)
        self.loud(ep, 300)            # ...but they went on: the next pause is judged anew
        self.assertIsNone(self.quiet(ep, 800))
        self.assertIsNotNone(self.quiet(ep, 260))
        self.assertAlmostEqual(ep.ended_after_s, 1.0, delta=0.05)

    def test_one_cut_for_being_too_long_waited_for_no_silence(self):
        """A question that runs past max_ms is cut at a pause and they talk on: the turn must not be told that a
        second of silence was waited for, or a command would skip its moment to go on."""
        test_realtime.setUpModule()
        self.addCleanup(test_realtime.tearDownModule)
        ep = Endpointer(end_silence_ms=1000, max_ms=2000)
        self.loud(ep, 900)
        self.quiet(ep, 300)
        got = None
        for _ in range(40):
            piece = self.feed_loud_once(ep)
            got = piece if got is None and piece is not None else got
        self.assertIsNotNone(got, "it never cut the long one")
        self.assertEqual(ep.ended_after_s, 0.0)
        self.assertTrue(ep.in_speech, "they are still talking")

    def feed_loud_once(self, ep):
        t = np.arange(512) / 16000
        return ep.feed((0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16))

    def test_a_nonsense_length_is_ignored(self):
        test_realtime.setUpModule()
        self.addCleanup(test_realtime.tearDownModule)
        ep = Endpointer(end_silence_ms=1000)
        self.loud(ep, 600)
        for bad in (0.0, -1.0, float("nan")):
            ep.end_this_pause_after(bad)
            self.assertIsNone(ep._end_now, bad)
        ep.end_this_pause_after(1e9)
        self.assertLessEqual(ep._end_now * Endpointer.WINDOW_MS / 1000, 30.1)

    def test_not_outside_speech(self):
        test_realtime.setUpModule()
        self.addCleanup(test_realtime.tearDownModule)
        ep = Endpointer(end_silence_ms=1000)
        ep.end_this_pause_after(0.1)   # nothing said yet: nothing to end
        self.loud(ep, 600)
        self.assertIsNone(self.quiet(ep, 500))


class OnTheWatch(unittest.IsolatedAsyncioTestCase):
    def session(self, words, watch=True):
        self.ws = PuckWS()
        self.ctx = Recorder(text=words)
        self.s = s = Session(self.ws, self.ctx, "test")
        self.ws.session, s.listening, self.mic = s, True, test_realtime.Mic()
        if watch:
            s.body = session_mod.bodies.Body(kind="watch")
            s.endpointer = session_mod.Endpointer(end_silence_ms=session_mod.WATCH_END_SILENCE_MS)
        self.addAsyncCleanup(s.close)
        return s

    async def feed(self, ms, loud):
        for _ in range(round(ms / 60)):
            await self.s.handle_audio(self.mic.frame(loud))
            await asyncio.sleep(0.06)

    def answered(self):
        return any(k == "json" and o.get("type") == "stt" for _, k, o in self.ws.sent)

    async def silence_until_answered(self, most_ms):
        for n in range(round(most_ms / 60)):
            await self.feed(60, False)
            if self.answered():
                return (n + 1) * 60
        return None

    async def test_a_whole_question_is_answered_sooner(self):
        self.session("How do I store competent cells?")
        await self.feed(900, True)
        waited = await self.silence_until_answered(1500)
        self.assertIsNotNone(waited)
        self.assertLess(waited, 900, "it waited the whole second")
        self.assertAlmostEqual(self.s._endpoint_s, 0.6, delta=0.07)

    async def test_half_a_sentence_gets_longer(self):
        self.session("How do I store the")
        await self.feed(900, True)
        await self.feed(1200, False)
        self.assertFalse(self.answered(), "a breath after 'the' ended the question")
        waited = await self.silence_until_answered(900)
        self.assertIsNotNone(waited)
        self.assertAlmostEqual(self.s._endpoint_s, 1.5, delta=0.07)

    async def test_talk_that_goes_on_and_on_keeps_the_second(self):
        self.session("And that is what I did today.")
        await self.feed(10_500, True)
        await self.feed(800, False)
        self.assertFalse(self.answered(), "a long talk lost its usual second")
        self.assertIsNotNone(await self.silence_until_answered(900))

    async def test_the_puck_is_left_as_it_was(self):
        self.session("How do I store the", watch=False)
        await self.feed(900, True)
        waited = await self.silence_until_answered(1500)
        self.assertIsNotNone(waited)
        self.assertLess(waited, 800)
        self.assertAlmostEqual(self.s._endpoint_s, 0.54, delta=0.05)

    async def test_a_lab_entry_keeps_its_own_pauses(self):
        """Dictation keeps every sound and pauses as it likes. A guess from before it started must never shorten
        one of its pauses: a lost word in a bench note is a wrong recipe.

        The endpointer has to be IN SPEECH for this to test anything -- the first version of this test fed no
        speech, so it passed with the guard deleted (an audit found that, 2026-12-18)."""
        async def hear(audio):
            return ""
        for dictating in (False, True):   # the same words, with and without a lab entry open
            s = self.session("The gel ran at 120 volts.")
            await self.feed(900, True)    # ...so it is in speech, as it is while they dictate
            self.assertTrue(s.endpointer.in_speech, "the endpointer heard nothing: this would test nothing")
            if dictating:
                s._dictation = session_mod.dictation.Dictation(hear)
            s._judge_the_pause("The gel ran at 120 volts.", s.endpointer.speech_version, 2.0)
            if dictating:
                self.assertIsNone(s.endpointer._end_now, "a lab entry's pause was shortened")
            else:
                self.assertIsNotNone(s.endpointer._end_now, "nothing was shortened: this tests nothing")

    async def test_a_timer_still_waits_for_its_label(self):
        """A finished sentence ends the pause sooner, but a command that changes something still gives it the same
        moment to go on: "Set a timer for five minutes." ... "for the gel" is one timer with its name."""
        ctx_words = ["Set a timer for five minutes."]
        self.session(ctx_words[0])

        def transcribe(audio):
            return "Set a timer for five minutes for the gel." if len(audio) > 2.2 * 16000 else ctx_words[0]
        self.ctx.stt.transcribe = transcribe
        await self.feed(1200, True)
        await self.feed(1000, False)   # 0.6 s ends the pause, and the timer waits on for its label
        await self.feed(700, True)
        await self.feed(2000, False)
        for _ in range(200):
            if not self.s.busy:
                break
            await asyncio.sleep(0.02)
        self.assertEqual([(t["remaining"], t.get("label")) for t in self.ws.timers], [(300, "gel")])


if __name__ == "__main__":
    unittest.main()
