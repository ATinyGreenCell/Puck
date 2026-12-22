"""A dictated lab entry: every word of it arrives, its end is understood, and one cut off by a call goes on.

The first real entry (2026-12-17) lost six seconds of speech in three places and said nothing about it, Puck was deaf
after "Go ahead, I'm writing" until it was tapped, and a call in the middle of one left no way back into it."""

import asyncio
import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

import test_realtime
from test_commands import PuckWS
from test_realtime import Recorder, setUpModule, tearDownModule  # noqa: F401 (a fake voice detector)

from puck_server import audio as audio_mod
from puck_server import audio_archive, commands, dictation, notebook
from puck_server import session as session_mod
from puck_server.dictation import join
from puck_server.session import GO_ON_OFFER, Session

GO_AHEAD = "Go ahead, I'm writing. Say end entry when you're done."


class Entry(unittest.IsolatedAsyncioTestCase):
    """What they say is a list: (words, seconds of speech, seconds of silence after it). The recognizer hears the words
    whose sound it is given, however the sound was cut, so that a word lost on the way is missing in the notebook."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        for target, name, value in ((notebook, "NOTEBOOK_DIR", d / "notebook"), (dictation, "STATE_FILE", d / "left.json"),
                                    (dictation, "DRAFT_FILE", d / "draft.json"), (audio_archive, "ARCHIVE_DIR", d / "audio"),
                                    (session_mod, "GO_ON_OFFER_AFTER_S", 0.3)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.takes = 0.0   # seconds to transcribe a second of sound
        self.connect()

    def connect(self, watch=True, timers=None):
        self.ctx = Recorder(text="")
        self.words: list[str] = []
        self.ctx.stt.transcribe = self.hear

        async def run_blocking(fn, *a):
            if fn is self.ctx.stt.transcribe:
                await asyncio.sleep(self.takes * len(a[0]) / 16000)
            return fn(*a)
        self.ctx.run_blocking = run_blocking
        self.ws = PuckWS(timers=timers)
        self.s = s = Session(self.ws, self.ctx, "test")
        self.ws.session, s.listening, self.mic = s, True, test_realtime.Mic()
        if watch:
            s.body = session_mod.bodies.Body(kind="watch")
            s.endpointer = session_mod.Endpointer(end_silence_ms=session_mod.WATCH_END_SILENCE_MS,
                                                  max_ms=session_mod.WATCH_MAX_UTTERANCE_MS)
        self.addAsyncCleanup(s.close)
        return s

    # Every sample of a word carries its number in its last digits, so what is heard says exactly which words arrived.
    LOUD, STEP = 0.3, 1e-4

    def hear(self, audio):
        loud = np.abs(audio)
        numbers = np.where(loud > 0.2, np.round((loud - self.LOUD) / self.STEP), -1).astype(int)
        runs = numbers[np.flatnonzero(np.diff(numbers, prepend=-2))]
        return " ".join(self.words[n] for n in runs if n >= 0)

    async def sound(self, seconds, word=None, pace=0.0):
        level = 0.0 if word is None else self.LOUD + self.STEP * word
        pcm = np.round(level * 32768 * np.where(np.arange(960) % 2, 1, -1)).astype(np.int16)
        for _ in range(round(seconds / 0.06)):
            with mock.patch.object(self.s.opus_in, "decode", lambda data: pcm):
                await self.s.handle_audio(b"x")
            await asyncio.sleep(pace)

    async def say(self, *said, pause=1.2, pace=0.0):
        """Each is one word (or a sentence the recognizer hears as one sound), 0.6 s long, with a short gap after it."""
        for words in said:
            if words not in self.words:
                self.words.append(words)
            await self.sound(0.6, self.words.index(words), pace)
            await self.sound(0.12, None, pace)
        await self.sound(pause, None, pace)
        await self.settle()

    async def settle(self):
        for _ in range(600):
            writer = self.s._writer
            if not self.s.busy and (writer is None or writer.done()) and not (self.s._dictation and self.s._dictation.waiting):
                await asyncio.sleep(0.01)
                if not self.s.busy:
                    return
            await asyncio.sleep(0.01)
        self.fail("still at it")

    async def tell(self, **m):
        await self.s.handle_text(json.dumps(m))

    def of(self, kind):
        return [o for _, k, o in self.ws.sent if k == "json" and o.get("type") == kind]

    def spoken(self):
        return [o["text"] for o in self.of("tts") if o.get("state") == "sentence_start"]

    def notes(self):
        return [o["state"] for o in self.of("note")]

    def written(self):
        return "".join(p.read_text() for p in sorted((Path(self.tmp.name) / "notebook").glob("*/*.md")))

    def entries(self):
        return [e.partition("\n")[2].strip() for e in self.written().split("\n## ")[1:]]


class AnAlertInTheMiddle(Entry):
    async def test_its_own_words_are_not_the_entry_s_and_the_entry_goes_on(self):
        """The decision, 2026-12-21: a printer alert said over a lab entry (machines/alerts.py, Session.alert) -- what
        the microphone hears of it is Puck's voice, not the entry's, and the entry goes on after it."""
        self.s._dictation = dictation.Dictation(self.s._transcribe)
        await self.say("first part")
        said = self.ctx.synthesize

        async def longer(text):   # (a second and a half of the alert's voice)
            return np.zeros(int(24000 * 1.5), np.int16)
        self.ctx.synthesize = longer
        await self.s.alert(["The Prusa needs you."])
        await asyncio.sleep(0.3)
        self.words.append("the prusa needs you")   # (its own voice, in the microphone)
        await self.sound(0.6, self.words.index("the prusa needs you"))
        await self.sound(0.12)
        await self.settle()
        self.ctx.synthesize = said
        await self.say("second part")
        self.assertIn("The Prusa needs you.", self.spoken())
        self.assertEqual(self.s._dictation.text.lower().replace(".", "").split(), ["first", "part", "second", "part"])


class NothingIsLost(Entry):
    async def test_talking_on_for_minutes(self):
        """A minute in one go used to lose what was said while it was being transcribed."""
        self.s._dictation = dictation.Dictation(self.s._transcribe)
        self.takes = 0.02       # at the pace below: 2 to 3 s for a minute of speech, as on the bench
        said = [f"word{i}" for i in range(90)]
        self.words = said[:]
        for i, w in enumerate(said):
            await self.sound(1.2, i, pace=0.06 * 0.02 / 0.045)
            await self.sound(0.12, None)
        await self.sound(1.2)
        await self.settle()
        self.assertGreater(self.s._dictation.parts, 3)
        self.assertEqual(self.s._dictation.text.lower().replace(".", "").split(), said)

    async def test_the_words_right_after_a_pause(self):
        """They go on just as the piece before is being transcribed: its end used to clear what had been heard by then."""
        self.s._dictation = dictation.Dictation(self.s._transcribe)
        self.takes = 0.15
        for word in ("one", "two", "three", "four"):
            self.words.append(word)
            await self.sound(1.0, self.words.index(word), pace=0.002)
            await self.sound(1.02, None, pace=0.002)
        await self.sound(1.2)
        await self.settle()
        self.assertEqual(self.s._dictation.text, "one two three four")

    async def test_a_piece_the_recognizer_fails_on_leaves_a_mark(self):
        await self.say("Start a lab entry.")
        await self.say("First.")
        hear, self.ctx.stt.transcribe = self.ctx.stt.transcribe, mock.Mock(side_effect=RuntimeError("the card is gone"))
        with self.assertLogs("puck_server.session", "ERROR"), mock.patch.object(audio_archive, "ENABLED", True):
            await self.say("Second.")
        self.ctx.stt.transcribe = hear
        await self.say("Third.")
        await self.say("End entry.")
        self.assertRegex(self.entries()[0], r"^First\. \[\d s here could not be written down: recording \d{4}-\d\d-\d\d/\S+\.wav\] Third\.$")

    async def test_the_connection_goes_and_there_is_no_time(self):
        await self.say("Start a lab entry.")
        await self.say("First.")
        self.takes = 3.0
        self.words.append("Second.")
        await self.sound(0.9, 1 + 1)
        with mock.patch.object(session_mod, "ENTRY_CUT_OFF_S", 0.1), mock.patch.object(audio_archive, "ENABLED", True):
            await self.s.close()
        self.assertRegex(self.entries()[0], r"^First\. \[1 s here could not be written down: recording \S+\.wav\]$")
        self.assertEqual(len(list((Path(self.tmp.name) / "audio").rglob("*.wav"))), 1)


    async def test_no_time_for_the_seam_is_no_reason_to_lose_the_words(self):
        await self.say("Start a lab entry.")
        await self.say("First.")

        async def never(audio):
            await asyncio.sleep(60)
        self.s._dictation._hear = never
        self.words.append("Second.")
        await self.sound(0.9, 2)
        with mock.patch.object(session_mod, "ENTRY_CUT_OFF_S", 0.3):
            await self.s.close()
        self.assertEqual(self.entries(), ["First. Second."])

    async def test_a_seam_heard_too_late_leaves_the_word_about_what_is_missing(self):
        async def late(audio):
            entry.gap(4, "recording 2026-12-17/140000.wav")   # time had run out: the next piece is noted as not written
            return "First. Second."
        entry = dictation.Dictation(late)
        for text in ("First.", "Second."):
            await entry.add(text, np.zeros(1600, np.float32))
        self.assertEqual(entry.text, "First. Second. [4 s here could not be written down: recording 2026-12-17/140000.wav]")

    async def test_nor_is_a_sentence_the_parser_trips_over(self):
        await self.say("Start a lab entry.")
        with mock.patch.object(commands, "split_dictation_end", side_effect=IndexError), self.assertLogs("puck_server.session", "ERROR"):
            await self.say("First.")
        await self.say("End entry.")
        self.assertEqual(self.entries(), ["First."])


class LongSpeechIsCutAtAPause(unittest.TestCase):
    def cut(self, quiet_at, total=20.0, most=15000):
        """What an endpointer makes of steady speech with short pauses at these moments."""
        ep = audio_mod.Endpointer(max_ms=most)
        t = np.arange(int(total * 16000))
        x = np.round(0.3 * 32767 * np.sign(np.sin(t * 0.3) + 1e-9)).astype(np.int16)
        for at, s in quiet_at:
            x[int(at * 16000):int((at + s) * 16000)] = 0
        out = []
        for i in range(0, len(x), 960):
            if (utt := ep.feed(x[i:i + 960])) is not None:
                out.append(utt)
        out.append(ep.flush())
        return [len(u) / 16000 for u in out if u is not None]

    def test_at_its_longest_pause_not_in_the_middle_of_a_word(self):
        """ "2.5 grams per liter" in a recipe, cut after "2", was heard as "2.5. 5 grams"."""
        first, rest = self.cut([(3.0, 0.4), (11.0, 0.35), (13.5, 0.15)])
        self.assertAlmostEqual(first, 11.17, delta=0.1)   # (not the one at 3 s: too much would have to wait)
        self.assertAlmostEqual(first + rest, 20.0, delta=0.1)

    def test_every_second_of_it_is_in_one_piece_or_the_next(self):
        for pauses in ([], [(12.0, 0.2)], [(9.9, 0.1), (14.95, 0.3)], [(i + 0.5, 0.1) for i in range(45)]):
            pieces = self.cut(pauses, total=45.0)
            self.assertAlmostEqual(sum(pieces), 45.0, delta=0.1, msg=str(pauses))
            self.assertLessEqual(max(pieces), 15.1)

    def test_its_last_word_counts_however_short(self):
        self.assertEqual(len(self.cut([], total=0.2)), 0, "a cough")
        ep = audio_mod.Endpointer(max_ms=3000)
        loud = np.full(512, 9000, np.int16)
        pieces = [u for _ in range(94) if (u := ep.feed(loud)) is not None]
        self.assertEqual(len(pieces), 1)
        self.assertIsNotNone(ep.flush())


class Seams(unittest.TestCase):
    def test_as_the_recognizer_writes_it_when_it_hears_both_sides(self):
        for before, after, heard, joined in (
                ("So today we're going to focus on", "Plating some of the orchids",
                 "we're going to focus on plating some of the orchids", "So today we're going to focus on plating some of the orchids"),
                ("I took the plates.", "Out of the incubator.", "I took the plates out of the incubator.", "I took the plates out of the incubator."),
                ("It ran well.", "Plate 4 had ten.", "It ran well. Plate 4 had ten.", "It ran well. Plate 4 had ten."),
                ("that goes to", "Agrobacterium LBA4404.", "that goes to Agrobacterium LBA4404.", "that goes to Agrobacterium LBA4404."),
                ("gelrite 2.5 grams.", "Per liter, and then", "gelrite 2.5 grams per liter, and then", "gelrite 2.5 grams per liter, and then")):
            self.assertEqual(join(before, after, heard), joined)

    def test_never_a_word_or_a_number(self):
        self.assertEqual(join("at 2.5", "Grams per liter", "at 25 grams per liter"), "at 2.5 grams per liter")
        self.assertEqual(join("add 10", "MS salts", "add 10 ms salts now"), "add 10 MS salts")
        self.assertEqual(join("the media, and", "Been sitting", "something else entirely"), "the media, and been sitting")
        self.assertEqual(join("I spoke to", "Dave about it", ""), "I spoke to Dave about it")
        self.assertEqual(join("so then", "I left it", ""), "so then I left it")
        self.assertEqual((join("", "First."), join("Last.", "")), ("First.", "Last."))


class ItsEnd(Entry):
    async def test_said(self):
        await self.say("Start a lab entry.")
        await self.say("The gel ran at 120 volts.", "Plate 3 had no colonies.")
        self.takes = 0.3   # what is still in line when they say so belongs to it
        await self.say("Plate 4 had ten.", pause=1.1)
        await self.say("End test entry.")
        self.assertEqual(self.spoken(), [GO_AHEAD, "Saved to your notebook."])
        self.assertEqual(self.entries(), ["The gel ran at 120 volts. Plate 3 had no colonies. Plate 4 had ten."])
        self.assertEqual(self.notes(), ["open", "saved"])
        self.assertEqual(self.ctx.asked, [])
        self.assertIsNone(dictation.left_off(), "it was finished")
        self.assertFalse(dictation.DRAFT_FILE.exists())

    async def test_done_in_the_middle_of_a_sentence_is_a_word_like_any_other(self):
        await self.say("Start a lab entry.")
        await self.say("and the digest is")
        await self.say("done.")
        await self.say("Plates are in.")
        await self.say("Done.")
        self.assertEqual(self.entries(), ["and the digest is done. Plates are in."])

    async def test_tapped(self):
        """The entry stayed open after a tap, and their next question went into the notebook."""
        await self.say("Start a lab entry.")
        await self.say("First.")
        self.words.append("Second.")
        await self.sound(0.6, 2)
        await self.tell(type="listen", state="stop")     # in the middle of the sentence
        await asyncio.sleep(0.02)
        await self.settle()
        self.assertEqual(self.entries(), ["First. Second."])
        self.assertEqual(self.spoken()[-1], "Saved to your notebook.")
        self.assertNotIn("listening", self.of("tts")[-1])
        await self.tell(type="listen", state="start")
        await self.say("How do I store competent cells?")
        self.assertEqual(self.ctx.asked, ["How do I store competent cells?"])
        self.assertEqual(self.entries(), ["First. Second."])

    async def test_said_and_tapped_at_once(self):
        await self.say("Start a lab entry.")
        await self.say("First.")
        self.takes = 0.1
        self.words.append("End entry.")
        await self.sound(0.8, 2)
        await self.sound(1.1)
        await self.tell(type="listen", state="stop")
        t = time.monotonic()
        await asyncio.sleep(0.3)
        await self.settle()
        self.assertLess(time.monotonic() - t, 3, "one waited for the other")
        self.assertEqual((self.entries(), self.spoken()[1:]), (["First."], ["Saved to your notebook."]))

    async def test_a_tap_that_hushes_puck_does_not_stop_the_saving(self):
        await self.say("Start a lab entry.")
        self.takes = 0.5
        self.words.append("First.")
        await self.sound(0.9, 1)
        await self.tell(type="listen", state="stop")
        await asyncio.sleep(0.1)
        self.assertTrue(self.s.busy)
        await self.tell(type="abort", reason="user")
        await asyncio.sleep(1.2)
        self.assertEqual(self.entries(), ["First."])

    async def test_nothing_said(self):
        await self.say("Start a lab entry.")
        await self.tell(type="listen", state="stop")
        await asyncio.sleep(0.02)
        await self.settle()
        self.assertEqual((self.spoken()[-1], self.entries()), ("Nothing to save.", []))

    async def test_left_lying_it_is_saved_and_the_screen_says_so(self):
        await self.say("Start a lab entry.")
        await self.say("First.")
        self.s._last_activity = time.monotonic() - session_mod.DICTATION_IDLE_S - 1
        self.assertTrue(await self.s._watch_once())
        self.assertEqual((self.entries(), self.notes()[-1], self.spoken()), (["First."], "saved", [GO_AHEAD]))
        self.assertIsNone(dictation.left_off(), "they had finished, and forgot to say so: no question about it later")


class WhoseTurnItIs(Entry):
    async def test_the_watch_listens_again_by_itself_after_go_ahead(self):
        """It said "Go ahead, I'm writing", went to standby, and was deaf until they tapped."""
        await self.say("Start a lab entry.")
        self.assertTrue(self.of("tts")[-1].get("listening"))
        self.assertEqual(self.notes(), ["open"])
        await self.say("First.")
        self.assertEqual(self.of("stt")[-1]["text"], "First.")   # what was written, on the screen

    async def test_but_not_after_an_ordinary_answer(self):
        await self.say("How do I store competent cells?")
        self.assertEqual(self.of("tts")[-1]["state"], "stop")
        self.assertNotIn("listening", self.of("tts")[-1], "it answered a video playing nearby")

    async def test_timers_and_what_is_said_around_them(self):
        await self.say("Start a lab entry.")
        await self.say("First.")
        await self.say("Set a timer.")
        self.assertEqual(self.spoken()[-1], "For how long?")
        self.assertTrue(self.of("tts")[-1].get("listening"))
        await self.say("Ten minutes.")
        self.assertEqual([t["remaining"] for t in self.ws.timers], [600])
        await self.say("Second.")
        self.words.append("Set a timer for 5 minutes.")
        await self.sound(0.9, self.words.index("Set a timer for 5 minutes."))
        await self.tell(type="listen", state="stop")   # "that was all": the timer, and the entry
        await asyncio.sleep(0.02)
        await self.settle()
        self.assertEqual([t["remaining"] for t in self.ws.timers], [600, 300])
        self.assertEqual((self.entries(), self.spoken()[-1]), (["First. Second."], "Saved to your notebook."))


class CutOff(Entry):
    async def cut_off(self, *said):
        """A call comes while they dictate: the watch says abort and hangs up."""
        await self.say("Start a lab entry.")
        for words in said:
            await self.say(words)
        self.words.append("with the third bottle")
        await self.sound(0.9, len(self.words) - 1)
        await self.tell(type="abort", reason="out of sight")
        await self.s.close()

    async def back(self, quiet_s=0.6):
        self.connect()
        await self.tell(type="hello", body={"kind": "watch", "model": "test"})
        await self.tell(type="listen", state="start", mode="auto")
        await asyncio.sleep(quiet_s)
        await self.settle()

    async def test_the_sentence_they_were_in_is_saved(self):
        await self.cut_off("I poured plates one and two.")
        self.assertEqual(self.entries(), ["I poured plates one and two. with the third bottle"])

    async def test_puck_asks_and_they_go_on(self):
        await self.cut_off("I poured plates one and two.")
        await self.back()
        self.assertEqual((self.notes(), self.spoken()), (["left"], [GO_ON_OFFER]))
        self.assertTrue(self.of("tts")[-1].get("listening"), "the question would go unheard")
        await self.say("Yes please.")
        self.assertIn("with the third bottle", self.spoken()[-2])   # where they were
        self.assertEqual(self.spoken()[-1], "Go ahead.")
        self.assertTrue(self.of("tts")[-1].get("listening"))
        await self.say("Then plates three and four.")
        await self.say("End entry.")
        self.assertEqual(self.entries(), ["I poured plates one and two. with the third bottle\n\nThen plates three and four."])
        self.assertIsNone(dictation.left_off())
        await self.back()
        self.assertEqual(self.spoken(), [], "it is finished")

    async def test_in_the_same_breath(self):
        await self.cut_off("I poured plates one and two.")
        await self.back()
        await self.say("Yes, and then I poured plates three and four.")
        self.assertEqual(self.spoken(), [GO_ON_OFFER], "they are talking already")
        await self.say("End entry.")
        self.assertTrue(self.entries()[0].endswith("\n\nAnd then I poured plates three and four."), self.entries())

    async def test_no_and_it_is_not_asked_again(self):
        await self.cut_off("I poured plates one and two.")
        await self.back()
        await self.say("Not now.")
        self.assertEqual((self.spoken()[-1], self.notes()[-1]), ("Okay. It's in your notebook as it is.", "none"))
        await self.back()
        self.assertEqual(self.spoken(), [])

    async def test_asked_only_once_even_unanswered(self):
        await self.cut_off("I poured plates one and two.")
        await self.back()
        await self.s.close()
        await self.back()
        self.assertEqual((self.spoken(), self.notes()), ([], ["left"]))   # the watch's button is still there

    async def test_what_they_came_for_goes_first(self):
        await self.cut_off("I poured plates one and two.")
        self.connect()
        await self.tell(type="listen", state="start", mode="auto")
        await self.say("How do I store competent cells?", pace=0.01)
        await asyncio.sleep(0.5)
        await self.settle()
        self.assertNotIn(GO_ON_OFFER, self.spoken())
        self.assertEqual(self.ctx.asked, ["How do I store competent cells?"])

    async def test_the_button_on_the_watch_asks_nothing(self):
        await self.cut_off("I poured plates one and two.")
        self.connect()
        await self.tell(type="listen", state="start", mode="auto", note="go on")
        await self.say("Then plates three and four.")
        await self.tell(type="listen", state="stop")
        await asyncio.sleep(0.02)
        await self.settle()
        self.assertEqual(self.spoken(), ["Saved to your notebook."])
        self.assertEqual(len(self.entries()), 1)
        self.assertTrue(self.entries()[0].endswith("\n\nThen plates three and four."))

    async def test_where_were_we(self):
        """Only while nothing else has been talked about: after a long answer, "go on" means the answer."""
        await self.cut_off("I poured plates one and two.")
        convo = self.ctx.convo
        s = self.connect()
        self.ctx.convo = s.conversation = convo
        for said in ("Where were we?", "Go on.", "Let's pick up where we left off."):
            self.assertEqual(s.command_for(said).kind, "note_go_on", said)
        convo.messages += [{"role": "user", "content": "Why is my gel smiling?"}, {"role": "assistant", "content": "Heat."}]
        self.assertNotEqual(getattr(s.command_for("Go on."), "kind", None), "note_go_on")
        self.assertEqual(s.command_for("Go on with the lab note.").kind, "note_go_on")

    async def test_a_note_made_since_is_not_run_together_with_it(self):
        await self.cut_off("I poured plates one and two.")
        notebook.add_entry("The OD was 0.6.", datetime.now().replace(hour=23, minute=59))
        self.connect()
        await self.tell(type="listen", state="start", note="go on")
        await self.say("Then plates three and four.")
        await self.say("End entry.")
        self.assertEqual(len(self.entries()), 3)
        self.assertRegex(self.entries()[2], r"^\(More on \d\d:\d\d\.\) Then plates three and four\.$")

    async def test_cut_off_again_before_a_word(self):
        await self.cut_off("I poured plates one and two.")
        await self.back()
        await self.say("Yes.")
        await self.s.close()
        await self.back()
        self.assertEqual(self.spoken(), [GO_ON_OFFER])
        self.assertEqual(len(self.entries()), 1)

    async def test_long_ago_is_not_brought_up(self):
        await self.cut_off("I poured plates one and two.")
        left = dictation.left_off()
        left.at -= dictation.GO_ON_WITHIN_S + 1
        left.keep()
        await self.back()
        self.assertEqual((self.spoken(), self.notes()), ([], []))

    async def test_todays_last_entry_whenever_they_ask(self):
        await self.say("Start a lab entry.")
        await self.say("First.")
        await self.say("End entry.")
        await self.say("Go on with the lab entry.")
        self.assertEqual(self.spoken()[-2:], ["The last I have is: First.", "Go ahead."])
        await self.say("Second.")
        await self.say("End entry.")
        self.assertEqual(self.entries(), ["First.\n\nSecond."])

    async def test_none_to_go_on_with(self):
        await self.say("Continue the lab entry.")
        self.assertIn("Say start a lab entry", " ".join(self.spoken()))


    async def test_after_the_wifi_went_the_old_connection_lets_go_only_now(self):
        """Nobody had hung up: the server learns that the old connection is dead when the new one comes."""
        await self.say("Start a lab entry.")
        await self.say("I poured plates one and two.")
        self.words.append("with the third bottle")
        await self.sound(0.9, 2)
        old, self.takes = self.s, 0.5
        words = self.words
        self.connect()
        self.words = words
        closing = asyncio.create_task(old.close())     # (app.voice_channel)
        await self.tell(type="hello", body={"kind": "watch", "model": "test"})
        await self.tell(type="listen", state="start", mode="auto", note="go on")
        await self.say("Then plates three and four.")
        await closing
        await self.say("End entry.")
        self.assertEqual(self.entries(), ["I poured plates one and two. with the third bottle\n\nThen plates three and four."])

    async def test_and_the_button_comes_as_soon_as_it_is_known(self):
        self.connect()
        await self.tell(type="hello", body={"kind": "watch", "model": "test"})
        await asyncio.sleep(0.2)
        self.assertEqual(self.notes(), [], "not 'none' yet: it may be a moment too early to say")
        dictation.Left("First.", time.time(), "x", "13:57").keep()
        await asyncio.sleep(1.0)
        self.assertEqual(self.notes(), ["left"])


class TheServerWentDown(Entry):
    async def test_what_was_written_by_then_is_in_the_notebook(self):
        await self.say("Start a lab entry.")
        await self.say("First.")
        await self.say("Second.")
        self.assertEqual(self.entries(), [])
        dictation.recover()    # (as at the next start; nobody had closed anything)
        self.assertEqual(self.entries(), ["First. Second."])
        self.assertEqual(dictation.left_off().text, "First. Second.")
        dictation.recover()
        self.assertEqual(len(self.entries()), 1, "once")

    async def test_rubbish_there_stops_nothing(self):
        for rubbish in ("", "[]", '{"text": 3}', '{"text": "a", "at": 1e300}'):
            dictation.DRAFT_FILE.write_text(rubbish)
            dictation.STATE_FILE.write_text(rubbish)
            dictation.recover()
            self.assertIsNone(dictation.left_off())
        self.assertEqual(self.entries(), [])


class Phrases(unittest.TestCase):
    def test_starting_one_as_it_was_really_said(self):
        said = "Okay, let's try recording a, a lab entry as a bit of a catch up for this week and what I'm going to do today."
        cmd = commands.parse(said)
        self.assertEqual((cmd.kind, cmd.text), ("note_start", "As a bit of a catch up for this week and what I'm going to do today."))
        for said in ("How do I record a lab entry?", "What should I write in a lab entry?", "Do the notes say anything about agarose?"):
            self.assertNotEqual(getattr(commands.parse(said), "kind", None), "note_start", said)

    def test_the_end_of_a_note_is_a_place_too(self):
        self.assertEqual(commands.split_dictation_end("The map goes at the end of this note.")[1], False)
        self.assertEqual(commands.split_dictation_end("I poured the plates. End test entry."), ("I poured the plates.", True))
        self.assertEqual(commands.split_dictation_end("Then I turned it on, end entry."), ("Then I turned it on", True))
        for said in ("End the reaction with EDTA.", "Save the gel image.", "And the notes say so.", "Stop the reaction."):
            self.assertFalse(commands.is_dictation_end(said), said)


if __name__ == "__main__":
    unittest.main()
