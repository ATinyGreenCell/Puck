"""Working out what they meant when no pattern fits (meant.py), and the lines it must not cross.

The matchers need the model files, so those tests skip without them (the sound matcher never does).
What is checked here whatever is installed is the shape of the thing: that nothing it can return
would act on a guess, that every phrase it offers really works, and that a real command always wins.
"""

import asyncio
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import abilities, commands, meaning, meant, review  # noqa: E402
from puck_server import session as session_mod  # noqa: E402
from puck_server.session import Session  # noqa: E402

import quick  # noqa: E402
from test_session import FakeCtx, FakeWS  # noqa: E402

HAVE_MODEL = meaning.available()
_tmp = tempfile.TemporaryDirectory(prefix="puck-test-")
meaning.FILE = Path(_tmp.name) / "meaning.db"   # (what it works out is kept: not among this machine's own)


class WhatItIsAllowedToDo(unittest.TestCase):
    """The guards, checked from the tables themselves: these hold with or without the model."""

    def test_it_can_never_return_a_timer_or_anything_that_writes(self):
        for kind in meant.NEVER:
            self.assertNotIn(kind, meant.kinds(), f"{kind} could be guessed at")
            self.assertNotIn(kind, meant.TELLS)
            self.assertNotIn(kind, meant.DOES)

    def test_timers_are_in_the_never_list(self):
        """The one thing the user calls mission critical. Spelled out, so a rename is a failure."""
        for kind in ("timer_set", "timer_cancel", "timer_change", "timer_query", "stop", "forget",
                     "note", "note_start", "dictate", "protocol_start", "protocol_next", "paper",
                     "lookup", "lookup_own", "think", "training_start"):
            self.assertIn(kind, meant.NEVER, kind)

    def test_every_kind_is_either_told_or_done_and_never_both(self):
        self.assertEqual(meant.TELLS & meant.DOES, frozenset())
        for kind in meant.kinds():
            self.assertTrue(kind in meant.TELLS or kind in meant.DOES, kind)

    def test_everything_it_offers_really_parses_to_that_command(self):
        """Puck must never offer words that would fail if they said them."""
        for kind, ways in meant.WAYS.items():
            for phrasing, offer in ways:
                self.assertTrue(offer, f"{kind}: {phrasing!r} has nothing to offer")
                cmd = commands.parse(offer)
                self.assertIsNotNone(cmd, f"{offer!r} (for {kind}) parses to nothing")
                self.assertEqual(cmd.kind, kind, f"{offer!r} parses to {cmd.kind}, not {kind}")

    def test_what_only_reports_carries_nothing_that_could_be_wrong(self):
        """A TELLS kind is acted on, so Command(kind) with no arguments has to be the whole thing."""
        for kind in meant.TELLS:
            cmd = commands.Command(kind)
            self.assertEqual((cmd.seconds, cmd.label, cmd.level, cmd.change), (0, "", 0, False), kind)

    def test_every_kind_it_knows_is_one_the_parser_can_make(self):
        made = set()
        for kind in meant.kinds():
            made.add(kind)
        from test_abilities import kinds_the_parser_can_make
        real = kinds_the_parser_can_make()
        self.assertEqual(made - real, set(), "meant.py offers kinds commands.py cannot make")

    def test_puck_says_out_loud_everything_it_can_guess_at(self):
        """A guessable kind that Puck never mentions would be a secret feature."""
        self.assertEqual(set(meant.kinds()) - abilities.all_kinds() - abilities.INTERNAL, set())


class HowItSounds(unittest.TestCase):
    """The mishearing matcher: no model needed."""

    def test_a_misheard_command(self):
        for said, kind in (("Tim the screen.", "screen_brightness"),
                           ("increase might gain to maximum.", "mic_gain"),
                           ("Cane voice guitars.", "voice_set"),
                           ("comes back to normal voice.", "voice_set"),
                           ("Check your WiFi stream.", "wifi"),
                           ("What model are you venting?", "about")):
            got = meant.guess(said)
            self.assertIsNotNone(got, f"{said!r} was not understood at all")
            self.assertEqual(got[0], kind, said)
            self.assertEqual(got[1], "sound", said)

    def test_the_direction_comes_from_what_they_said(self):
        """"light off" offered as "flashlight on" would be the opposite of what was asked."""
        for said, offer in (("light off", "flashlight off"), ("put your flashlight off", "flashlight off"),
                            ("be more blunt", "turn your honesty up"),
                            ("be funnier", "turn your humor up"),
                            ("be more serious", "turn your humor down"),
                            ("quieter please", "quieter"), ("Tim the screen.", "dim the screen")):
            got = meant.guess(said)
            self.assertIsNotNone(got, said)
            self.assertEqual(got[3], offer, said)

    def test_and_it_may_stand_before_the_name_or_behind_it(self):
        """"Off, blackout mode." was asked back as blackout mode, and "Flashlight, enough." would have been as flashlight on."""
        for said, kind, offer in (("Off, blackout mode.", "screen_mode", "back to normal colours"), ("Off. Blackout.", "screen_mode", "back to normal colours"),
                                  ("On, blackout mode.", "screen_mode", "blackout mode"), ("Off, please, red flashlight.", "flashlight", "flashlight off"),
                                  ("Oh, off, whisper mode.", "whisper_on", "whisper mode off"), ("No, off, whisper mode.", "whisper_on", "whisper mode off"), ("Off off, whisper mode.", "whisper_on", "whisper mode off"),
                                  ("I want it off, whisper mode.", "whisper_on", "whisper mode off"), ("Oh, off, blackout mode.", "screen_mode", "back to normal colours"),
                                  ("Off, whisper mode.", "whisper_on", "whisper mode off"), ("Flashlight, enough.", "flashlight", "flashlight off"),
                                  ("Flashlight, now stop.", "flashlight", "flashlight off"), ("Come on, flashlight.", "flashlight", "flashlight on"),
                                  ("Come on, turn the flashlight off.", "flashlight", "flashlight off"), ("Hold on, no flashlight.", "flashlight", "flashlight off"),
                                  ("It's so dark in here, the flashlight.", "flashlight", "flashlight on"),
                                  # (off is something else there)
                                  ("We turned the lights off, blackout mode please.", "screen_mode", "blackout mode"), ("Watch out, whisper mode.", "whisper_on", "whisper mode"),
                                  ("Turn it off, blackout mode.", "screen_mode", "back to normal colours")):
            self.assertEqual(meant._offer_for(said, kind), offer, said)

    def test_two_kinds_that_sound_alike_are_refused(self):
        """"what business ID are you on" sounds as much like the firmware question as the network
        one, so Puck asks rather than answering the wrong one."""
        got = meant.guess("what business I D are you on?")
        self.assertTrue(got is None or got[1] != "sound")

    def test_something_too_short_to_tell_apart(self):
        self.assertEqual(meant._sounds_like("a book", ["what can you do"])[0], 0.0)

    def test_voiced_and_unvoiced_fold_together(self):
        self.assertEqual(meant._sounds("dim the screen"), meant._sounds("Tim the screen"))
        self.assertEqual(meant._sounds("a pock"), meant._sounds("a bock"))
        self.assertEqual(meant._sounds("puck"), "")   # the wake word itself is dropped


class WhatItLeavesAlone(unittest.TestCase):
    def test_the_bench_is_never_guessed_at(self):
        for said in ("is the hood working", "what's in the buffer", "how's the gel looking",
                     "is the incubator at thirty", "what's the plasmid concentration",
                     "are the leaves plasmolysed", "how's the tomato callus doing",
                     "what temperature is the water bath", "is the centrifuge balanced"):
            self.assertIsNone(meant.guess(said), said)

    def test_asking_puck_to_talk_is_for_the_model(self):
        for said in ("say something in this voice", "demo your voice", "read something back to me",
                     "describe something in this voice", "tell me something about the universe"):
            self.assertIsNone(meant.guess(said), said)

    def test_nothing_about_puck_at_all(self):
        for said in ("what's the capital of France", "how does a rainbow form",
                     "tell me about photosynthesis", "what's dark matter"):
            self.assertIsNone(meant.guess(said), said)

    def test_an_order_has_to_be_short_and_about_what_puck_does(self):
        self.assertIsNone(meant.guess("talk to the technician about the order we put in last week"))

    def test_nothing_at_all(self):
        for said in ("", " ", "a", "uh"):
            self.assertIsNone(meant.guess(said), repr(said))


@unittest.skipUnless(HAVE_MODEL, "the meaning model isn't installed here")
class WhatItMeans(unittest.TestCase):
    """The rewording matcher. Needs models/embeddinggemma-300m."""

    @classmethod
    def setUpClass(cls):
        meaning.learn(meant._all_phrasings())

    def test_reworded_questions_about_itself(self):
        for said, kind in (("What processes are you currently running?", "health"),
                           ("How much space do you have left?", "health"),
                           ("What onboard sensors do you currently have?", "about"),
                           ("Where are you and what sensors do you have access to?", "about"),
                           ("What firmware do you do you currently run?", "about_firmware"),
                           ("How much power are you currently drawing?", "battery"),
                           ("What's the strength of the Wi Fi signal?", "wifi"),
                           ("Talk slowly.", "voice_speed")):
            got = meant.guess(said)
            self.assertIsNotNone(got, f"{said!r} was not understood at all")
            self.assertEqual(got[0], kind, f"{said!r} -> {got}")

    def test_their_voice_is_never_answered_with_pucks_volume(self):
        """ "How loud is my voice?" scored 0.68 for Puck's own volume and was answered with it three times in a
        day (2026-12-18). Worded in ways the parser doesn't take, it is still about them or it is nothing."""
        for said in ("How strong is my voice coming through?", "What's the loudness of my speech like?",
                     "Tell me how loudly you are hearing me.", "Is my voice loud?", "How's the level of my voice?",
                     "Is my voice too quiet?", "How loud should I be?"):
            self.assertIsNone(commands.parse(said), f"{said!r} parses now: use a sentence that doesn't")
            got = meant.guess(said, on_watch=True)
            self.assertNotEqual(got and got[0], "volume_ask", f"{said!r} -> {got}")
            self.assertIn(got and got[0], ("speech_level", None), f"{said!r} -> {got}")

    def test_how_loud_they_should_be_is_not_pucks_volume_either(self):
        """The same mistake from the other side, found the same night: 0.73 for Puck's own volume."""
        for said in ("How loud should I be?", "How loud do I have to talk?", "Can I talk more quietly?"):
            got = meant.guess(said, on_watch=True)
            self.assertIn(got and got[0], ("speech_level", None), f"{said!r} -> {got}")
        self.assertEqual(meant.guess("How loud should I be?", on_watch=True)[0], "speech_level")

    def test_can_you_hear_me_wants_a_yes_not_a_measurement(self):
        """It is how people say hello to a microphone. The model's "Loud and clear" answers it; decibels don't."""
        for said in ("Can you hear me?", "Can you hear me now?", "Do you hear me?", "Are you hearing me?",
                     "What about now? Can you hear me from this distance?", "Hello, can you hear me?",
                     "How about now, can you hear me?", "What do you hear when I talk?", "How's my voice?"):
            self.assertIsNone(commands.parse(said), said)
            self.assertIsNone(meant.guess(said, on_watch=True), said)

    def test_and_pucks_volume_is_never_answered_with_their_voice(self):
        for said in ("What is your loudness set to at the moment?", "How loud is your speaker turned up?",
                     "What is the volume you are speaking at?"):
            self.assertIsNone(commands.parse(said), f"{said!r} parses now: use a sentence that doesn't")
            got = meant.guess(said, on_watch=True)
            self.assertNotEqual(got and got[0], "speech_level", f"{said!r} -> {got}")

    def test_an_i_in_the_sentence_does_not_make_it_about_them(self):
        """Found in review of the fix itself: "can I", "do I", "am I" made any sentence the asker's, so eleven of
        sixteen ways of asking for Puck's own volume in the first person were answered in the asker's decibels."""
        for said in ("Can I ask what your volume is?", "I'm wondering how loud you are set.",
                     "What volume am I hearing you at?", "Can I check your volume level?", "How loud did I set you?",
                     "What volume do I have you at?", "How loud do I have you set?",
                     "I am asking how loud your speaker is.", "Should I be able to hear you at this volume?"):
            self.assertIsNone(commands.parse(said), f"{said!r} parses now: use a sentence that doesn't")
            got = meant.guess(said, on_watch=True)
            self.assertEqual(got and got[0], "volume_ask", f"{said!r} -> {got}")

    def test_a_question_that_only_begins_like_one_about_puck_is_still_about_them(self):
        """Found in the review of the fix above: "have you" and "how loud are you" were taken for Puck's own
        sound wherever they stood, so "Have you measured how loud I am?" and "How loud are you hearing me?"
        went back to "My volume is at 73 percent"."""
        for said in ("How loud are you hearing me?", "Have you measured how loud I am?",
                     "Have you got a reading of how loud my voice is?", "Have you any idea how loud I am?",
                     "How loud is Puck hearing my voice?", "Have you noticed how loud I'm talking?"):
            self.assertIsNone(commands.parse(said), f"{said!r} parses now: use a sentence that doesn't")
            got = meant.guess(said, on_watch=True)
            self.assertNotEqual(got and got[0], "volume_ask", f"{said!r} -> {got}")
        self.assertEqual(meant.guess("Have you measured how loud I am?", on_watch=True)[0], "speech_level")

    def test_and_my_volume_is_the_watchs_which_is_pucks(self):
        """...and "how loud is my ..." claimed anything of theirs, the speaker on their wrist included."""
        for said in ("How loud is my volume?", "How loud is my speaker?", "How loud is my speaker set?", "How loud are my speakers?"):
            self.assertIsNone(commands.parse(said), f"{said!r} parses now: use a sentence that doesn't")
            got = meant.guess(said, on_watch=True)
            self.assertEqual(got and got[0], "volume_ask", f"{said!r} -> {got}")

    def test_my_voice_misheard_is_still_not_pucks_volume(self):
        for said in ("How loud is my boys?", "Hello, how loud is my boys?", "How loud is my noise?", "How loud his my voice?"):
            got = meant.guess(said, on_watch=True)
            self.assertNotEqual(got and got[0], "volume_ask", f"{said!r} -> {got}")

    def test_a_tie_is_no_answer(self):
        """Close between two kinds: Puck says nothing rather than pick one."""
        self.assertIsNone(meant.guess("How much do you know about the current container "
                                      "that you're in right now?"))

    def test_the_model_being_gone_is_not_a_failure(self):
        """Without the files, the sound matcher carries on and meaning simply finds nothing."""
        was, meaning._broken = meaning._broken, True
        try:
            self.assertIsNone(meant.guess("Where are you and what sensors do you have access to?"))
            self.assertIsNotNone(meant.guess("Tim the screen."))   # still misheard, still caught
        finally:
            meaning._broken = was


@unittest.skipUnless(HAVE_MODEL, "the meaning model isn't installed here")
class ThroughTheSession(quick.Case):
    """The spoken side, down the real reply path. These exist because a module used in session.py
    without being imported fails only here: every unit test above would still pass."""

    @classmethod
    def setUpClass(cls):
        meaning.learn(meant._all_phrasings())

    def setUp(self):
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0

    def tearDown(self):
        session_mod.TAIL_MARGIN_S = self._tail

    async def turn(self, s, text: str) -> list[str]:
        """One thing said, start to finish. What Puck said back, sentence by sentence."""
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 20)
        return [o["text"] for _, kind, o in s.ws.sent[before:]
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    def session(self, text: str = ""):
        ctx = FakeCtx(text=text)
        s = Session(FakeWS(), ctx, "test")
        self.done = []

        async def device_tool(name, arguments, wait_s=None):
            self.done.append((name, arguments))
            return "ok", {"brightness": 40, "mode": "normal"}

        s.device_tool = device_tool
        return s

    async def test_a_reworded_question_is_answered_from_a_reading(self):
        """"What processes are you running?" used to go to the model, which searched the web."""
        s = self.session()
        said = await self.turn(s, "What processes are you currently running?")
        self.assertTrue(said, "nothing was said at all")
        self.assertNotIn("Keep them frozen.", said)   # the model's scripted reply: not used

    async def test_asked_how_loud_they_are_it_never_says_its_own_volume(self):
        """Down the real reply, by way of the guesser: a sentence the parser does not take."""
        asked = "Is my voice too quiet?"
        self.assertIsNone(commands.parse(asked), "the parser takes this now: use a sentence it doesn't")
        s = self.session()
        with self.assertLogs("puck_server.session", level="INFO") as log:
            said = await self.turn(s, asked)
        self.assertTrue(any("nothing parsed" in r.getMessage() and "speech_level" in r.getMessage() for r in log.records),
                        "it never went through the guesser")
        self.assertEqual(len(said), 1, said)
        self.assertNotIn("volume", said[0].lower())
        self.assertEqual([name for name, _ in self.done], [], "it asked the puck for its settings")

    async def test_a_misheard_change_is_offered_and_not_done(self):
        s = self.session()
        said = await self.turn(s, "Tim the screen.")
        self.assertEqual(said, ["Did you mean: dim the screen? Say yes, and I will."])
        self.assertEqual(self.done, [], "it changed the screen on a guess")

    async def test_and_then_yes_carries_it_out(self):
        s = self.session()
        await self.turn(s, "Tim the screen.")
        said = await self.turn(s, "yes")
        self.assertEqual([name for name, _ in self.done], ["self.screen.brightness"])
        self.assertTrue(any("40 percent" in line for line in said), said)

    async def test_the_nightly_review_can_read_what_this_writes_in_the_log(self):
        """The report is built out of these lines, so both ends are pinned here: change the wording
        in session.py or meant.py and the nightly review goes quiet about the guesses."""
        s = self.session()
        with self.assertLogs("puck_server", level="INFO") as caught:
            await self.turn(s, "Tim the screen.")
            await self.turn(s, "yes")
        said = [r.getMessage() for r in caught.records]
        guessed = [m for line in said if (m := review._GUESSED.match(line))]
        self.assertEqual([(m[2], m[5]) for m in guessed], [("sound", "screen_brightness")],
                         f"review.py couldn't read the guess out of {said}")
        self.assertTrue([line for line in said if review._SOUNDS_LIKE.match(line)],
                        "meant.py's own line, which carries what it sounded like")
        self.assertEqual([m[1] for line in said if (m := review._SAID_YES.match(line))],
                         ["screen_brightness"], "the yes that carried the offer out")

    async def test_anything_else_lets_the_offer_lapse(self):
        """A yes meant for something else, a minute later, must not dim the screen."""
        s = self.session()
        await self.turn(s, "Tim the screen.")
        await self.turn(s, "What time is it?")
        self.assertIsNone(s._meant)
        await self.turn(s, "yes")
        self.assertEqual(self.done, [])

    async def test_no_leaves_it_alone(self):
        s = self.session()
        await self.turn(s, "Tim the screen.")
        await self.turn(s, "no")
        self.assertEqual(self.done, [])

    async def test_a_real_command_still_wins(self):
        s = self.session()
        said = await self.turn(s, "dim the screen")
        self.assertEqual([name for name, _ in self.done], ["self.screen.brightness"])
        self.assertFalse(any("Did you mean" in line for line in said), said)

    async def test_the_bench_still_reaches_the_model(self):
        s = self.session()
        said = await self.turn(s, "Why is my gel smiling?")
        self.assertEqual(said, ["Keep them frozen.", "Thaw on ice."])   # the scripted model reply


if __name__ == "__main__":
    unittest.main()
