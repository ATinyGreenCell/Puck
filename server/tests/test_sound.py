"""Puck's own sound by voice: the volume, the microphone's gain, and calibrating it for the room."""

import json
import types
import unittest
from unittest import mock

import numpy as np

import test_realtime
from test_realtime import Recorder, setUpModule, tearDownModule  # noqa: F401 (a fake voice detector)

from puck_server import commands, miccheck
from puck_server import session as session_mod
from puck_server.config import Settings
from puck_server.miccheck import MicCheck


def kind(text):
    c = commands.parse(text)
    return c and (c.kind, c.level, c.change)


class Asking(unittest.TestCase):
    def test_volume(self):
        for text, level, change in [
            ("Turn the volume up.", 15, True), ("Turn the volume down a little.", -8, True), ("Louder!", 15, True),
            ("Can you speak a bit louder please?", 8, True), ("Speak up.", 15, True), ("You're too loud.", -15, True),
            ("You're way too quiet", 30, True), ("I can't hear you.", 15, True),
            ("Set your volume to 50 percent.", 50, False), ("Volume fifty", 50, False), ("Volume seven", 70, False),
            ("Set the volume to ten percent", 10, False), ("Turn the volume up to 80", 80, False),
            ("Max volume", 100, False), ("Half volume please", 50, False), ("Volume 250", 100, False)]:
            with self.subTest(text):
                self.assertEqual(kind(text), ("volume", level, change))
        self.assertEqual(kind("What's your volume?")[0], "volume_ask")

    def test_microphone(self):
        for text, level, change in [
            ("Turn your mic up.", 1, True), ("Turn down the mic gain", -1, True), ("Mike gain up", 1, True),
            ("Make your microphone less sensitive.", -1, True), ("Set the mic gain to 30 decibels", 30, False),
            ("Set the mic gain to thirty three", 33, False)]:
            with self.subTest(text):
                self.assertEqual(kind(text), ("mic_gain", level, change))
        self.assertEqual(kind("What's the mic gain?")[0], "mic_gain_ask")
        for text in ("Calibrate your microphone.", "Calibrate the mic for noisy environments", "Calibrate for the hood",
                     "Hey Puck, can you calibrate your mic for this room?", "Mic check.",
                     # 2026-12-18, on the watch: the model got both, and made up what to say
                     "Calibrate my mic.", "Let's do a mic gain check.", "Check my microphone.", "Do a mic test"):
            with self.subTest(text):
                self.assertEqual(kind(text)[0], "mic_calibrate")

    def test_lab_talk_is_not_about_the_speaker(self):
        for text in ("Volume 50 microliters", "Reduce the volume to 50 microliters.", "Lower the volume of the sample",
                     "Reduce the volume", "What volume do I need?", "What's the volume?", "Calibrate the pipette.",
                     "Calibrate the pH meter.", "Turn down the heat.", "Turn it off.", "Make it ten.",
                     "Is the centrifuge too loud?", "How sensitive is this assay?",
                     # about the centrifuge or the experiment, not about Puck
                     "Turn it down", "Turn it up", "Turn it down a little", "Crank it up", "Bring it down",
                     "Start over", "Let's start over", "I need to start over", "Start fresh",
                     "Search the freezer for the glycerol stocks", "Find out who booked the confocal"):
            with self.subTest(text):
                self.assertIsNone(commands.parse(text))
        self.assertEqual(kind("Be quiet.")[0], "stop")
        self.assertEqual(kind("Set the volume to 10"), ("volume", 100, False), "out of ten: the loudest")
        self.assertEqual(kind("Volume 9"), ("volume", 90, False), "out of ten")
        for text in ("Mic 2", "Mic gain 10", "Set the mic gain to 50"):  # a mishearing, not 24 dB
            self.assertEqual(kind(text)[0], "mic_gain_range", text)
        self.assertEqual(kind("Turn off the timer.")[0], "timer_cancel")


class HowLoudTheyAre(unittest.TestCase):
    """ "How loud is my voice?" is about them, not about Puck's speaker. Asked three times on 2026-12-18 it
    was answered "My volume is at 73 percent" each time, the last after "No, how loud is MY voice?"."""

    def test_as_it_was_asked(self):
        for text in ("How loud is my voice?", "No, how loud is my voice?", "What's the loudness of my voice currently?",
                     "How loud am I?", "How loud am I talking right now?", "How loudly do you hear me?",
                     "Hey Puck, how loud is my voice?", "Am I speaking loudly enough?", "What's my voice level?",
                     "How quiet am I?", "How loud do I sound to you?",
                     "Am I too loud?", "Am I talking too quietly?"):
            with self.subTest(text):
                self.assertEqual(kind(text)[0], "speech_level")

    def test_pucks_own_volume_is_still_its_own(self):
        for text in ("What's your volume?", "How loud are you?", "How loud are you set?"):
            with self.subTest(text):
                self.assertEqual(kind(text)[0], "volume_ask")

    def test_what_is_not_about_their_voice(self):
        self.assertEqual(kind("How loud is it in here?")[0], "noise")
        for text in ("How loud was that?", "How loud is the centrifuge?", "How loud should I talk to the cells?",
                     "Can you hear me?", "How loud is my shaker?", "What's my voice like?", "How loud am I allowed to be?",
                     "Am I loud enough to scare the mice?"):
            with self.subTest(text):
                self.assertIsNone(commands.parse(text))


class About(unittest.TestCase):
    def test_what_it_runs_on_is_not_made_up(self):
        for text in ("What voice model are you using?", "What reasoning model are you using?", "Which AI model do you use?",
                     "What's your voice model?", "What are you running on?"):
            with self.subTest(text):
                self.assertEqual(commands.parse(text), commands.Command("about"))
        for text in ("What mouse model are they using?", "What model organism do you use?", "What model is this?"):
            with self.subTest(text):
                self.assertIsNone(commands.parse(text))
        # (one sentence for every body, since one prompt serves them all: no ESP32 on the watch, 2026-12-21)
        self.assertEqual(Settings.load().about, "I'm Puck: I live on your Tiiny box, and talk to you through your watch or "
                         "the puck on your bench. I think with Qwen 4, the 35B A3B model on your Tiiny box, hear with "
                         "Cohere Transcribe, and speak with Kokoro.")

    def test_asked_other_ways(self):
        # Said to Puck on 2026-12-13; each went to the model, which made something up.
        for text in ("What uh large language model are you running?", "Lawrence language model are you running?",
                     "What are you currently running on?", "What microcontroller are you currently running?",
                     "Who made you?", "Who are you?", "What model are you?", "What hardware are you running?"):
            with self.subTest(text):
                self.assertEqual(commands.parse(text), commands.Command("about"))
        for text in ("Who are you talking to?", "What are you doing?", "What chip is in the plate reader?",
                     "What device is this?", "What hardware is this?"):  # may be about anything on the bench
            with self.subTest(text):
                self.assertIsNone(commands.parse(text))

    def test_the_model_is_named_whole(self):
        from puck_server.config import spoken_model
        self.assertEqual(spoken_model("tiiny/Qwen/Qwen3.6-35B-A3B"), "Qwen 3.6, the 35B A3B model")
        self.assertEqual(spoken_model("tiiny/Qwen/Qwen4-35B-A3B"), "Qwen 4, the 35B A3B model")
        self.assertEqual(spoken_model("orcarouter/Qwen4-35B-A3B-Uncensored"), "Qwen 4, the 35B A3B Uncensored model")
        self.assertEqual(spoken_model("tiiny/google/gemma-4-31B-it"), "gemma 4, the 31B model")
        self.assertEqual(spoken_model("Qwen3.6-35B-A3B-Turbo"), "Qwen 3.6, the 35B A3B Turbo model")

    def test_the_model_knows_what_it_runs_on(self):
        from puck_server.tiiny_brain import TiinyBrain
        brain = TiinyBrain(Settings.load())
        self.assertIn('the whole truth is: "I\'m Puck: I live on your Tiiny box', brain.system)
        self.assertNotIn("ESP32", brain.system)
        self.assertIn("Qwen 4, the 35B A3B model", brain.system)
        self.assertEqual(brain.system, brain.system, "the same all day: the box's prompt cache keeps hitting")


class Memory(unittest.TestCase):
    """"How much of your context window is left?" went to the timers: "No timers running"."""

    def test_asked(self):
        for text in ("How much of your context window is remaining?", "How much context do you have left?",
                     "How full is your memory?", "How much of its context window is remaining?",
                     "How much memory do you have left?", "Is your memory full?", "What's your context window?",
                     "Hey Puck, how much of your context is used?"):
            with self.subTest(text):
                self.assertEqual(commands.parse(text), commands.Command("memory"))

    def test_the_timers_still_answer_theirs(self):
        for text in ("How much time is remaining?", "How much time is left on my timer?", "How long until the PCR is done?",
                     "How many minutes are left?", "How much of the incubation is left?", "How much is left?",
                     "How long is left on the gel?"):
            with self.subTest(text):
                self.assertEqual(commands.parse(text).kind, "timer_query")
        for text in ("How much ethanol is left?", "How much buffer do we have left?"):
            with self.subTest(text):
                self.assertIsNone(commands.parse(text))
        # ...and "what do you remember about X" is a search of what it remembers, not the ring (2026-12-16).
        self.assertEqual(commands.parse("What do you remember about the plasmid?").kind, "lookup_own")

    def test_reset(self):
        # "Clear memory." went to the model ("I can't clear memory").
        for text in ("Clear memory.", "Clear current memory.", "Fresh start.", "Reset your context window.",
                     "Wipe your memory.", "Clear the conversation history.", "Forget everything we talked about.",
                     "New conversation."):
            with self.subTest(text):
                self.assertEqual(commands.parse(text), commands.Command("forget"))
        for text in ("Clear the bench.", "Reset the timer.", "Delete the note.", "What's a fresh start in Arabidopsis?",
                     "Start over.", "Let's start over.", "Start from scratch."):  # lab talk, about the experiment
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertFalse(cmd is not None and cmd.kind == "forget", cmd)

    def test_the_model_knows_how_to_reset(self):
        from puck_server.tiiny_brain import TiinyBrain
        self.assertIn('forgotten by saying "fresh start"', TiinyBrain(Settings.load()).system)

    def test_how_full(self):
        from puck_server.brain import Conversation
        c = Conversation()
        self.assertEqual((c.fullness(), c.forget_in()), (0.0, 0.0))
        for i in range(3):
            c.messages += [{"role": "user", "content": f"question {i}"}, {"role": "assistant", "content": "answer"}]
        self.assertEqual(c.fullness(), 0.25, "half the word-for-word window")
        for i in range(30):
            c.messages += [{"role": "user", "content": "x" * 120}, {"role": "assistant", "content": "y" * 200}]
        self.assertEqual(c.fullness(), 1.0, "a recap would leave out the middle")
        c.touch()
        self.assertAlmostEqual(c.forget_in(), 24 * 3600, delta=2)



class Gain(unittest.TestCase):
    def speech(self, level_db, seconds=2.0):
        """Syllables: loud and quiet stretches, the loud ones at level_db RMS."""
        t = np.arange(int(16000 * seconds)) / 16000
        return (np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 3 * t) > 0) * 10 ** (level_db / 20) * 2 ** 0.5).astype(np.float32)

    def check(self, gain, noise_db):
        c = MicCheck(gain)
        room = np.random.default_rng(1).normal(0, 10 ** (noise_db / 20), 16000).astype(np.float32)
        done = [c.hear_room(room) for _ in range(6)]
        self.assertEqual(done, [False] * 5 + [True])
        self.assertAlmostEqual(c.noise_db, noise_db, delta=0.5)
        return c

    def test_speech_lands_where_it_should(self):
        for level, gain, expected in [(-13, 360, 360),   # right already
                                      (-25, 300, 375),   # too quiet: up, as far as it goes
                                      (-22, 270, 360), (-4, 360, 270)]:
            with self.subTest(level=level, gain=gain):
                self.assertEqual(self.check(gain, -60).best_gain(self.speech(level))[0], expected)

    def test_clipping_comes_down_far_enough_to_see(self):
        loud = np.clip(self.speech(3), -1, 1)
        self.assertEqual(self.check(360, -50).best_gain(loud)[0], 270)

    def test_says_when_the_noise_is_the_problem(self):
        for noise, words in ((-50, "I hear you clearly"), (-28, "over the noise"), (-18, "almost as loud as you")):
            gain, above = self.check(360, noise).best_gain(self.speech(-13))
            with self.subTest(noise):
                self.assertIn(words, miccheck.result(360, gain, above))

    def test_steps(self):
        self.assertEqual([miccheck.step(g, True) for g in (240, 330, 375)], [270, 345, 375])
        self.assertEqual([miccheck.step(g, False) for g in (240, 345, 375)], [240, 330, 360])
        self.assertEqual(miccheck.nearest(310), 300)
        self.assertEqual(miccheck.spoken(345), "34.5 decibels")


class OnThePuck(test_realtime.Realtime):
    for _name in [n for n in dir(test_realtime.Realtime) if n.startswith("test_")]:  # those run over there
        locals()[_name] = None
    del _name

    def puck(self, text="", volume=70, gain=360):
        """A session whose puck answers the audio tools."""
        s = self.session(Recorder(text=text))
        self.state = {"volume": volume, "mic_gain_x10": gain}
        self.calls = []

        async def device_tool(name, arguments, wait_s=None):
            if name == "self.audio.status":
                return "ok", dict(self.state)
            self.calls.append((name, arguments))
            self.state["volume" if "volume" in arguments else "mic_gain_x10"] = next(iter(arguments.values()))
            return "ok", True

        s.device_tool = device_tool
        return s

    async def say(self, s, text):
        return [line async for line in s.run_command(s.command_for(text))]

    async def test_volume_by_voice(self):
        s = self.puck()
        self.assertEqual(await self.say(s, "Louder"), ["Volume 85 percent."])
        self.assertEqual(await self.say(s, "Volume up"), ["Volume 100 percent."])
        self.assertEqual(await self.say(s, "Volume up"), ["That's as loud as I go."])
        self.assertEqual(await self.say(s, "Set the volume to zero"), ["Volume 10 percent."], "never silent")
        self.assertEqual(await self.say(s, "What's your volume?"), ["My volume is at 10 percent."])
        self.assertEqual([a["volume"] for _, a in self.calls], [85, 100, 10])

    @staticmethod
    def spoken_at(dbfs: float, room: float | None = None, seconds: float = 1.8) -> np.ndarray:
        """Something said at that level, as the session keeps it: the speech, and after it the 0.6 s of the
        room that the end of speech was waited for through. room None: nothing after it, as a tap leaves it."""
        said = np.full(int(16000 * seconds), 10 ** (dbfs / 20), np.float32)
        return said if room is None else np.concatenate([said, np.full(int(16000 * 0.6), 10 ** (room / 20), np.float32)])

    def hears(self, s, dbfs: float, room: float | None = None) -> None:
        s._current_utt, s._tail_s = self.spoken_at(dbfs, room), 0.0 if room is None else 0.6

    async def test_how_loud_they_are_is_measured_and_is_not_the_speaker(self):
        s = self.puck(volume=73)
        self.hears(s, -39)                         # as on 2026-12-18 17:51, and ended by a tap: no room to hold it against
        self.assertEqual(await self.say(s, "How loud is my voice?"), ["You came in at minus 39 dBFS."])
        self.hears(s, -39, room=-60)
        self.assertEqual(await self.say(s, "No, how loud is my voice?"),
                         ["You came in at minus 39 dBFS. That's 21 above the room, and I hear you clearly."])
        self.hears(s, -46, room=-60)
        self.assertEqual(await self.say(s, "How loud am I?"),
                         ["You came in at minus 46 dBFS. That's 14 above the room, and I hear you over it."])
        self.hears(s, -54, room=-60)
        self.assertEqual(await self.say(s, "How loud am I?"),
                         ["You came in at minus 54 dBFS. That's only 6 above the room, which is almost as loud as "
                          "you are. Coming closer will help."])
        self.hears(s, -60, room=-60)
        self.assertEqual(await self.say(s, "How loud am I?"),
                         ["You came in at minus 60 dBFS. That's no louder than the room. Coming closer will help."])
        self.assertEqual(self.calls, [], "asking how loud they are changed a setting")
        self.assertEqual(await self.say(s, "What's your volume?"), ["My volume is at 73 percent."], "its own, still")

    async def test_the_room_is_never_their_own_voice(self):
        """Found in review: the room was the quieter fifth of everything heard so far, and after a tap, one
        question in, that is the quieter fifth of the question. In a silent room: "only 6 above the room,
        coming closer will help." With no silence after what they said there is no room to speak of."""
        s = self.puck()
        for level in (-45, -39, -41, -43, -40, -52, -38, -44):    # 2.4 s of nothing but them talking
            s._mic_frames[-level] += 5
        self.hears(s, -39)
        self.assertEqual(await self.say(s, "How loud is my voice?"), ["You came in at minus 39 dBFS."])
        # ...nor is a silence that was not waited through taken for one (a question cut for length ends mid-word)
        s._current_utt, s._tail_s = self.spoken_at(-39, room=-39), 0.0
        self.assertEqual(await self.say(s, "How loud is my voice?"), ["You came in at minus 39 dBFS."])

    async def test_a_microphone_switched_off_is_not_a_quiet_room(self):
        """Seen in the review: a tail of exact zeros is minus 120, so the answer was "That's 81 above the room".
        No room reads that; it is silence a gate made."""
        s = self.puck()
        s._current_utt = np.concatenate([self.spoken_at(-39), np.zeros(int(16000 * 0.6), np.float32)])
        s._tail_s = 0.6
        self.assertEqual(await self.say(s, "How loud is my voice?"), ["You came in at minus 39 dBFS."])

    async def test_the_pauses_in_what_they_said_do_not_count(self):
        """The level while speaking, as the microphone check measures it: half a sentence of silence must not
        make them sound half as loud."""
        s = self.puck()
        s._current_utt = np.concatenate([self.spoken_at(-30, seconds=1.0), np.zeros(8000, np.float32)])
        self.assertEqual(await self.say(s, "How loud is my voice?"), ["You came in at minus 30 dBFS."])

    def test_the_verdicts_are_the_microphone_checks_own(self):
        """One measure and one set of lines for "how well do you hear me", asked for or checked: the same
        distance above the room must never be clear in one and hard in the other."""
        for above, in_the_check, when_asked in ((miccheck.CLEAR_DB, "I hear you clearly.", "and I hear you clearly."),
                                                (miccheck.CLEAR_DB - 0.4, "I hear you over the noise.", "and I hear you over it."),
                                                (miccheck.HARD_DB, "I hear you over the noise.", "and I hear you over it."),
                                                (miccheck.HARD_DB - 0.4, "The room is almost as loud as you are.",
                                                 "which is almost as loud as you are. Coming closer will help.")):
            self.assertTrue(miccheck.result(360, 360, above).startswith(in_the_check), above)
            self.assertTrue(miccheck.above_the_room(above).endswith(when_asked), above)
        # ...nor at the very edge, where the number used to be rounded and the verdict not (the review of this)
        for above in (miccheck.HARD_DB - 0.005, miccheck.HARD_DB):
            self.assertEqual(miccheck.above_the_room(above), "That's 10 above the room, and I hear you over it.")
        for above in (miccheck.CLEAR_DB - 0.005, miccheck.CLEAR_DB):
            self.assertEqual(miccheck.above_the_room(above), "That's 20 above the room, and I hear you clearly.")
        # ...and the number said never belongs to the next verdict up: 9.6 is "only 9", not "only 10"
        self.assertEqual(miccheck.above_the_room(miccheck.HARD_DB - 0.4),
                         "That's only 9 above the room, which is almost as loud as you are. Coming closer will help.")
        self.assertEqual(miccheck.above_the_room(miccheck.CLEAR_DB - 0.4), "That's 19 above the room, and I hear you over it.")

    async def test_on_the_watch_it_is_said_in_decibels(self):
        s = await self.watch(Recorder(text=""))
        self.hears(s, -39)
        self.assertEqual(await self.say(s, "How loud is my voice?"),
                         ["Roughly 63 decibels where I am: an ordinary speaking voice."])
        self.hears(s, -39, room=-60)
        self.assertEqual(await self.say(s, "How loud is my voice?"),
                         ["Roughly 63 decibels where I am: an ordinary speaking voice. "
                          "That's 21 above the room, and I hear you clearly."])
        self.hears(s, -54, room=-60)
        self.assertEqual(await self.say(s, "How loud am I?"),
                         ["Roughly 48 decibels where I am: on the quiet side. That's only 6 above the room, "
                          "which is almost as loud as you are. Coming closer will help."])
        await s.close()

    async def test_asked_how_well_it_hears_them_the_watch_measures_and_the_puck_runs_its_check(self):
        """ "Can you hear me okay?" on the wrist was "I can't check my hearing here yet... ask me on the bench
        puck": the check is of a wake word the watch hasn't got. What they asked can be answered there."""
        for asked in ("How well do you hear me?", "Can you hear me okay?", "How well can you hear me?",
                      "Why can't you hear me?"):
            cmd = commands.parse(asked)
            self.assertEqual((cmd.kind, cmd.text), ("hearing_start", "me"), asked)
            s = await self.watch(Recorder(text=""))
            self.hears(s, -39, room=-60)
            self.assertEqual([line async for line in s.run_command(cmd)],
                             ["Roughly 63 decibels where I am: an ordinary speaking voice. "
                              "That's 21 above the room, and I hear you clearly."], asked)
            await s.close()
        # asked for as a check, it is still the wake word's, and the watch says why it has none to run
        cmd = commands.parse("Test your hearing")
        self.assertEqual((cmd.kind, cmd.text), ("hearing_start", ""))
        s = await self.watch(Recorder(text=""))
        (said,) = [line async for line in s.run_command(cmd)]
        self.assertIn("no wake word on the watch", said)
        await s.close()

    async def test_down_the_real_turn_the_silence_that_ended_it_is_the_room(self):
        """The whole way: what the endpointer hands over ends with the silence it waited through."""
        ctx = Recorder(text="How loud is my voice?")
        s = self.session(ctx)
        said = []
        s.run_command = (lambda run: lambda cmd: self._collect(run(cmd), said))(s.run_command)
        await self.feed(s, 1200, True, realtime=False)
        # a room, not the nothing a switched-off microphone gives: a hum far too quiet to be taken for speech
        for i in range(15):
            t = (np.arange(960) + i * 960) / 16000
            hum = (0.003 * np.sin(2 * np.pi * 120 * t) * 32767).astype(np.int16)
            await s.handle_audio(self.mic.enc.encode(hum.tobytes(), 960))
        await self.settle(s)
        self.assertEqual(len(said), 1, said)
        self.assertRegex(said[0], r"^You came in at minus \d+ dBFS\. That's \d+ above the room, and I hear you clearly\.$")
        self.assertGreaterEqual(s._tail_s, 0.5)

    @staticmethod
    async def _collect(lines, into):
        async for line in lines:
            into.append(str(line))
            yield line

    async def test_nothing_to_measure_is_said_so(self):
        s = self.puck()
        for nothing in (None, np.zeros(1600, np.float32)):
            s._current_utt = nothing
            self.assertEqual(await self.say(s, "How loud is my voice?"), ["I didn't catch enough of that to measure. Ask me again."])

    async def test_on_the_watch_a_mic_check_says_what_does_work_there(self):
        """ "Calibrate my mic." -> "I can't run that myself. Say calibrate your mic to the bench puck" (the model,
        2026-12-18). The gain is the bench puck's; what the wrist can do instead is measure them."""
        s = await self.watch(Recorder(text=""))
        for asked in ("Calibrate my mic.", "Let's do a mic gain check.", "Turn your mic up"):
            (said,) = await self.say(s, asked)
            self.assertIn("microphone gain is fixed", said, asked)
            self.assertIn("how loud your voice is", said, asked)
        self.assertEqual(commands.parse("How loud is my voice?").kind, "speech_level", "what it points to has to work")
        self.assertIsNone(s._mic_check, "nothing was started")
        await s.close()

    async def test_gain_by_voice(self):
        s = self.puck()
        self.assertEqual(await self.say(s, "Turn your mic down"), ["Mic gain 34.5 decibels."])
        self.assertEqual(await self.say(s, "Set the mic gain to 24"), ["Mic gain 24 decibels."])
        self.assertEqual(await self.say(s, "Mic gain down"), ["That's as low as it goes: 24 decibels."])
        self.assertEqual(self.calls, [("self.audio.set_mic_gain", {"gain_x10": 345}), ("self.audio.set_mic_gain", {"gain_x10": 240})])

    def screen_puck(self, tools=True):
        """A session whose puck answers the screen tools as the firmware does: each mode keeps its
        own brightness (blackout starts at 15), clamped to 3-100; the flashlight just switches."""
        s = self.session(Recorder(text=""))
        self.screen = {"mode": "normal", "normal": 75, "blackout": 15, "flashlight": "off"}
        self.calls = []

        async def device_tool(name, arguments, wait_s=None):
            self.calls.append((name, dict(arguments)))
            if not tools:
                return "unknown", "Unknown tool: " + name
            st = self.screen
            if name == "self.screen.brightness":
                level = arguments.get("percent") or st[st["mode"]] + arguments.get("change", 0)
                st[st["mode"]] = max(3, min(100, level))
            elif name == "self.screen.mode":
                st["mode"] = arguments["mode"]
            elif name == "self.screen.flashlight":
                st["flashlight"] = arguments["color"]
                return "ok", True
            return "ok", {"mode": st["mode"], "brightness": st[st["mode"]], "flashlight": st["flashlight"]}

        s.device_tool = device_tool
        return s

    async def test_screen_by_voice(self):
        s = self.screen_puck()
        self.assertEqual(await self.say(s, "Dim the screen"), ["Screen at 55 percent."])
        self.assertEqual(await self.say(s, "A little brighter please"), ["Screen at 65 percent."])
        self.assertEqual(await self.say(s, "Set the brightness to 40 percent"), ["Screen at 40 percent."])
        self.assertEqual(await self.say(s, "Blackout mode"), ["Blackout mode: everything's red now."])
        self.assertEqual(await self.say(s, "Brighter"), ["Blackout at 35 percent."], "blackout keeps its own level")
        self.assertEqual(await self.say(s, "Back to normal"), ["Back to normal colours."])
        self.assertEqual(await self.say(s, "Dim the screen"), ["Screen at 20 percent."], "the normal level was kept")
        self.assertEqual(await self.say(s, "Red flashlight"), ["Red light on."])
        self.assertEqual(await self.say(s, "Flashlight off"), ["Flashlight off."])
        self.assertEqual(await self.say(s, "Brightness 500"), ["Screen brightness goes from 1 to 100 percent."])
        self.assertEqual([c for c in self.calls if c[0] == "self.screen.flashlight"],
                         [("self.screen.flashlight", {"color": "red"}), ("self.screen.flashlight", {"color": "off"})])
        self.assertEqual([c[1] for c in self.calls if c[0] == "self.screen.mode"], [{"mode": "blackout"}, {"mode": "normal"}])

    async def test_a_light_that_came_on_is_not_announced(self):
        """A flashlight need not announce itself (decided 2026-12-19). The light and
        the red screen are their own answers: what was done is kept, and none of it is given a voice."""
        s = self.screen_puck()
        for asked in ("Flashlight on", "Red flashlight", "Flashlight off", "Blackout mode", "Back to normal"):
            (line,) = await self.say(s, asked)
            self.assertIsInstance(line, session_mod.Quietly, f"{asked!r} would be said aloud: {line!r}")
        for asked in ("Dim the screen", "Brightness 500"):   # a number they asked for is still told
            (line,) = await self.say(s, asked)
            self.assertNotIsInstance(line, session_mod.Quietly, asked)

    async def test_but_a_light_that_did_not_come_on_is_said(self):
        s = self.screen_puck(tools=False)
        for asked in ("Flashlight on", "Blackout mode"):
            (line,) = await self.say(s, asked)
            self.assertNotIsInstance(line, session_mod.Quietly, asked)
            self.assertEqual(line, "That comes with my next update.")

    async def test_down_the_whole_reply_nothing_is_voiced_and_it_is_remembered(self):
        """Through the real turn: the tool is called, no sentence and no sound go out, the conversation still has
        what was done, and the turn ends cleanly (the watch's microphone goes off at the stop)."""
        for asked, done in (("Flashlight on.", "Flashlight on."), ("Blackout mode.", "Blackout mode: everything's red now.")):
            self.ws.sent.clear()
            s = self.screen_puck()
            s.ctx.stt.transcribe = lambda audio, _said=asked: _said
            voiced = []
            synthesize = s.ctx.synthesize

            async def heard_it(text, _voiced=voiced, _synthesize=synthesize):
                _voiced.append(text)
                return await _synthesize(text)

            s.ctx.synthesize = heard_it
            with self.assertLogs("puck_server.session", level="INFO") as log:
                s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
                await self.settle(s)
            self.assertEqual(voiced, [], asked)
            self.assertEqual([k for k in self.ws.kinds() if k in ("audio", "tts:sentence_start")], [], asked)
            self.assertEqual([k for k in self.ws.kinds() if k.startswith("tts:")], ["tts:start", "tts:stop"], asked)
            self.assertTrue(any(c[0].startswith("self.screen.") for c in self.calls), "it was not done at all")
            self.assertEqual([m["content"] for m in s.conversation.messages[-2:]], [asked, done],
                             "the model has to know the light is on")
            self.assertIn(f"done without a word: {done}", [r.getMessage() for r in log.records])
            self.assertFalse(s.busy)

    async def test_repeat_that_is_the_last_thing_said_not_the_light(self):
        s = self.screen_puck()
        s.conversation.messages += [{"role": "user", "content": "How long do I spin the tubes?"},
                                    {"role": "assistant", "content": "Ten minutes at 4,000 g."}]
        s.ctx.stt.transcribe = lambda audio: "Flashlight on."
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await self.settle(s)
        self.assertEqual(s.conversation.messages[-1], {"role": "assistant", "content": "Flashlight on.", "quiet": True})
        self.assertEqual([line async for line in s._repeat()], ["Ten minutes at 4,000 g."])
        s.conversation.messages[:] = s.conversation.messages[-2:]      # nothing was ever said aloud
        self.assertEqual([line async for line in s._repeat()], ["I haven't said anything yet."])

    async def test_no_joke_after_something_done_in_silence(self):
        s = self.screen_puck()
        s.ctx.personality = types.SimpleNamespace(quip=lambda kind: "Let there be light.")
        cmd = commands.parse("Flashlight on")
        lines = [line async for line in s._with_quip(cmd, s.run_command(cmd))]
        self.assertEqual(lines, ["Flashlight on."])
        cmd = commands.parse("Dim the screen")
        self.assertEqual([line async for line in s._with_quip(cmd, s.run_command(cmd))][-1], "Let there be light.",
                         "this test proves nothing unless a spoken one does get its joke")

    async def test_screen_on_old_firmware_says_so(self):
        s = self.screen_puck(tools=False)
        for said in ("Dim the screen", "Blackout mode", "Flashlight"):
            with self.subTest(said):
                self.assertEqual(await self.say(s, said), ["That comes with my next update."])

    def test_lab_talk_never_touches_the_screen(self):
        from puck_server import commands
        for said in ("Dim the lights.", "The red light is blinking on the centrifuge.", "Turn on the hood light.",
                     "Is the gel under red light?", "What is red light therapy?", "Normal.", "Is it normal?",
                     "The screen on the plate reader is dim.", "Make it brighter in here.", "Turn off the UV light.",
                     "Blackout curtains.", "Normal saline."):
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertFalse(cmd and cmd.kind.startswith(("screen", "flashlight")), cmd)

    async def test_search_my_notes_reaches_the_notes(self):
        # Every "search my notes" failed: run_command used a `text` it never had (2026-12-10 to 12-13).
        s = self.session(Recorder(text=""))
        asked = []

        async def look_up_own(convo, question, query):
            asked.append((question, query))
            yield "Your notebook says the lettuce is on day 12."

        s.ctx.brain.look_up_own = look_up_own
        said = "Search my notes for the lettuce."
        s._utterance = said
        cmd = s.command_for(said)
        self.assertEqual(cmd.kind, "lookup_own")
        self.assertEqual([line async for line in s.run_command(cmd)], ["Your notebook says the lettuce is on day 12."])
        self.assertEqual(asked, [(said, cmd.text)])

    async def test_memory_by_voice_and_on_the_ring(self):
        s = self.session(Recorder(text=""))
        s.ctx.settings.memory_ring = True
        self.assertEqual(await self.say(s, "How much of your context window is remaining?"),
                         ["My memory is empty: this conversation has only just started."])
        for i in range(3):
            s.conversation.messages += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": "a"}]
        s.conversation.touch()
        (said,) = await self.say(s, "How full is your memory?")
        self.assertTrue(said.startswith("My memory of this conversation is 25 percent full. I keep the last 6 exchanges"), said)
        await s._show_memory()
        await s._show_memory()  # unchanged: sent once
        rings = [m["payload"]["params"] for _, kind, m in self.ws.sent if kind == "json" and m.get("type") == "mcp"]
        self.assertEqual(len(rings), 1)
        self.assertEqual(rings[0]["name"], "self.screen.memory")
        self.assertEqual(rings[0]["arguments"]["used"], 25)
        self.assertAlmostEqual(rings[0]["arguments"]["forget_in_s"], 86400, delta=2)
        s.conversation.messages.clear()
        await s._show_memory()
        rings = [m["payload"]["params"]["arguments"] for _, kind, m in self.ws.sent if kind == "json" and m.get("type") == "mcp"]
        self.assertEqual(rings[-1], {"used": 0, "forget_in_s": 0}, "forgotten: the ring goes")

    async def test_no_ring_when_turned_off(self):
        s = self.session(Recorder(text=""))
        s.ctx.settings.memory_ring = False
        await s._show_memory()
        self.assertFalse([m for _, kind, m in self.ws.sent if kind == "json" and m.get("type") == "mcp"])

    async def test_old_firmware_says_so(self):
        s = self.puck()

        async def unknown(name, arguments, wait_s=None):
            return "unknown", "Unknown tool"
        s.device_tool = unknown
        self.assertEqual(await self.say(s, "Louder"), ["That comes with my next update."])

    async def test_calibrating(self):
        s = self.puck(miccheck.ASK_VOICE[-1], gain=270)
        self.assertEqual(await self.say(s, "Calibrate your mic"), [miccheck.ASK_QUIET])
        quiet = (np.random.default_rng(1).normal(0, 0.001, 960) * 32767).astype(np.int16)  # as the decoder gives it
        s.opus_in.decode = lambda data: quiet
        for _ in range(int((miccheck.QUIET_S + miccheck.SKIP_S) / 0.06) + 2):
            await s.handle_audio(b"")
        self.assertAlmostEqual(s._mic_check.noise_db, -60, delta=1)
        await self.settle(s)
        self.assertEqual(self.said()[-1], miccheck.ASK_VOICE[-1])
        # the sentence is measured, not obeyed
        self.assertEqual(s.command_for("Hey Puck, can you hear me?"), commands.Command("mic_sample"))
        # ...but a timer ringing through the check is still stoppable
        self.assertEqual(s.command_for("Stop the timer").kind, "timer_cancel")
        del s.opus_in.decode
        await self.feed(s, 1200, True)
        await self.feed(s, 900, False)
        await self.settle(s)
        self.assertIn("I hear you clearly.", self.said()[-1])
        self.assertEqual([n for n, _ in self.calls], ["self.audio.set_mic_gain"] if self.calls else [])
        self.assertIsNone(s._mic_check)

    async def measured(self, said):
        """The microphone is being set, and they say this. Puck's answer, and what was kept as a "Hey Puck"."""
        s = self.puck(said, gain=270)
        s._mic_check = MicCheck(270)
        s._mic_check.noise_db = -60.0
        with mock.patch.object(s, "_keep_for_training") as keep:
            await self.feed(s, 1200, True)
            await self.feed(s, 1500, False)
            await self.settle(s)
        return " ".join(self.said()), [c.args[3] for c in keep.call_args_list], s._mic_check is not None

    async def test_calibrating_a_command_is_one(self):
        """"What time is it?" was measured as if it were the sentence asked for: "I hear you clearly.", and no time."""
        said, kept, goes_on = await self.measured("What time is it?")
        self.assertRegex(said, r"^It's \d+:\d\d [AP]M\.$")
        self.assertEqual((kept, goes_on), ([], True))

    async def test_calibrating_whatever_was_heard_of_the_sentence_counts(self):
        for heard, a_hey_puck in (("Hey Puck, can you hear me?", True), ("Hey Buck. Can you hear me okay?", True),
                                  ("Can you hear me okay?", False), ("Happy, can you hear me?", False),
                                  ("Hey Puck.", True), ("One, two, three.", False)):
            with self.subTest(heard):
                said, kept, goes_on = await self.measured(heard)
                self.assertIn("I hear you clearly.", said)
                self.assertEqual((kept, goes_on), ([heard] if a_hey_puck else [], False))

    async def test_background_noise_is_saved_as_it_was(self):
        """It was saved from the decoder's int16 as if it were float: crushed to -1, 0 and 1."""
        s = self.puck()
        s._noise = []
        with mock.patch.object(session_mod.training, "save", return_value="x.wav") as save:
            for _ in range(int(session_mod.NOISE_CAPTURE_S / 0.06) + 1):
                await s.handle_audio(self.mic.frame(True))
        clip = save.call_args.args[1]
        self.assertLess(np.abs(clip).max(), 0.5)  # the mic's tone is 0.3 of full scale
        self.assertGreater(len(np.unique(clip)), 100)
        await self.settle(s)

    async def test_what_the_mic_picked_up_is_logged(self):
        s = self.puck()
        for loud in [False] * 30 + [True] * 5:
            await s.handle_audio(self.mic.frame(loud))
        with self.assertLogs("puck_server.session", "INFO") as logged:
            await s.close()
        self.assertRegex(" ".join(logged.output), r"mic this session: 2 s, room -\d+ dBFS, loudest -1\d dBFS")

    async def test_calibrating_can_be_stopped(self):
        s = self.puck()
        await self.say(s, "Calibrate your mic")
        self.assertEqual(s.command_for("Never mind.").kind, "stop")
        s = self.puck()
        await self.say(s, "Calibrate your mic")
        self.assertIsNotNone(s._mic_check)
        await s.handle_text(json.dumps({"type": "abort"}))
        self.assertIsNone(s._mic_check, "a tap must not leave the mic check running")

    async def test_an_unreadable_volume_is_not_turned_into_a_change(self):
        s = self.puck()
        self.state.pop("volume")
        self.assertEqual(await self.say(s, "Louder"), ["Sorry, I couldn't read my volume."])
        self.assertEqual(self.calls, [])

    def said(self):
        return [o["text"] for _, k, o in self.ws.sent if k == "json" and o.get("state") == "sentence_start"]


if __name__ == "__main__":
    unittest.main()
