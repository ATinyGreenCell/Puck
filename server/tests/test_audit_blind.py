"""What a full audit found on 2026-12-22, done without a look at any audit before it. Each fault's test failed on the code
of that morning; the ones named "but not..." hold the fixes back, and passed then too."""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import quick
from puck_server import bodies, commands


def kind(text: str) -> tuple:
    cmd = commands.parse(text)
    return (cmd.kind, cmd.text) if cmd is not None else (None, "")


class ItsOwnSensors(unittest.TestCase):
    """"What barometric pressure do your sensors show?" got "I don't have a barometric sensor" (2026-12-21): the
    question reached the model, which had never been told what the watch reads."""

    def test_a_reading_named_as_its_sensors(self):
        for text, what in (("What barometric pressure do your sensors show?", "pressure"),
                           ("What's the pressure on your sensors?", "pressure"),
                           ("What pressure do your sensors read?", "pressure"),
                           ("What pressure are you reading?", "pressure"),
                           ("What does your barometer say?", "pressure"),
                           ("What's the air pressure on your watch sensor right now?", "pressure"),
                           ("What skin temperature do you measure?", "skin_temperature"),
                           ("What heading do you have?", "heading"),
                           ("What does the compass say?", "heading"),
                           ("Tell me the barometric pressure from your sensors.", "pressure")):
            with self.subTest(text):
                self.assertEqual(kind(text), ("sensor", what))

    def test_but_a_pressure_of_theirs_is_not_the_barometer(self):
        for text in ("What pressure do you recommend?", "What pressure do you have for the big autoclave?",
                     "What's the pressure on the espresso machine?", "What pressure does the autoclave read?",
                     "What's the pressure on the helium tank's sensor?", "What temperature do you have for Taq?",
                     "What does a barometer measure?", "What pressure do you have in your notes?"):
            with self.subTest(text):
                self.assertNotEqual(kind(text)[0], "sensor")

    def test_the_model_knows_what_the_watch_reads(self):
        watch = bodies.Body(kind="watch", model="Pixel Watch 4", sensors=("heart_rate", "steps", "pressure", "light"))
        line = bodies.prompt_line(watch)
        self.assertIn("air pressure", line)
        self.assertIn("never say you have no", line)
        self.assertNotIn("skin temperature", line, "only what this watch said it has")
        self.assertNotIn("air pressure", bodies.prompt_line(bodies.Body()))


class SpeakingSoftly(unittest.TestCase):
    """"Can you whisper?" got "No, I can't change how I speak." (2026-12-21), from a Puck with a volume."""

    def test_it_turns_itself_down(self):
        for text in ("Speak softly.", "Talk quietly, please.", "Can you speak more softly?",
                     "Lower your voice.", "Keep your voice down.", "Keep it down.", "Could you talk a bit more quietly?"):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual(getattr(cmd, "kind", None), "volume")
                self.assertTrue(cmd.change)
                self.assertLess(cmd.level, 0)

    def test_and_a_whisper_is_a_whisper(self):   # (whisper.py; for three days it was a lower volume)
        for text in ("Can you whisper?", "Whisper."):
            self.assertEqual(commands.parse(text), commands.Command("whisper_on"))

    def test_but_not_what_is_only_talked_about(self):
        for text in ("What's a whisper?", "Whisper is a speech recognizer.", "Keep it down to 4 degrees.",
                     "Speak to me about softly rolling plates.", "Lower the voltage.", "Keep the temperature down."):
            with self.subTest(text):
                self.assertNotEqual(kind(text)[0], "volume")


class SetTwentyMinutes(unittest.TestCase):
    def test_the_time_right_behind_set(self):
        for text, seconds, label in (("Set twenty minutes for the gel.", 1200, "gel"), ("Set 5 minutes.", 300, ""),
                                     ("Start ten minutes for the PCR", 600, "pcr"), ("Set half an hour for the digest.", 1800, "digest"),
                                     ("Set an hour and a half for the gel", 5400, "gel"), ("Set 90 seconds please", 90, "")):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((getattr(cmd, "kind", None), getattr(cmd, "seconds", None)), ("timer_set", seconds))
                self.assertEqual(cmd.label.lower(), label)

    def test_but_not_a_machine_s(self):
        for text in ("Set 5 minutes on the centrifuge.", "Set 95 degrees for five minutes.", "Set the centrifuge for 5 minutes.",
                     "Start 5 minutes before the gel ends.", "Set 20 microliters for each tube.", "Start 10 cultures.",
                     "Set 30 seconds for each cycle in the program.", "Set two plates for the gel."):
            with self.subTest(text):
                self.assertNotIn(kind(text)[0], ("timer_set", "timer_ask"))


class TheFixesTogether(unittest.TestCase):
    """What showed only once the fixes of the day stood side by side."""

    def test_what_can_t_be_taken_back_takes_a_clear_yes(self):
        """Two of the questions that came with other fixes, "Do you mean what you said at 2:01 PM? Say yes, and I'll
        delete that." and "Delete the coin flip skill ...? Say yes.", would have taken an "okay" for the yes."""
        from puck_server.session import OFFERED_NOT_GUESSED
        taken_back = {"timer_set", "reminder_set", "reminder_move"}   # (with "Cancel that.", or another time)
        self.assertLessEqual(OFFERED_NOT_GUESSED - taken_back, commands._TAKES_A_CLEAR_YES)
        self.assertEqual(commands.answer_to_offer("Okay.", "reminder_set", "remind you tomorrow at 9 AM to order agar"), "yes")
        self.assertEqual(commands.answer_to_offer("Okay.", "timer_set", "set it for ten minutes"), "yes", "easily taken back")
        for kind, what in (("forget_last", "delete what you said at 2:01 PM"), ("skill_decline", "delete coin_flip")):
            for said, answer in (("Okay.", "unsure"), ("Mhm.", "unsure"), ("Yes, but not that one.", "unsure"), ("Yes.", "yes"),
                                 ("Yes, delete it.", "yes"), ("Delete it.", "yes"), ("No, leave it.", "no"), ("No.", "no")):
                with self.subTest(kind=kind, said=said):
                    self.assertEqual(commands.answer_to_offer(said, kind, what), answer)



class AStutterIsReadOnce(unittest.TestCase):
    def test_no_wording_takes_long_to_be_turned_down(self):
        """A recognizer caught in a loop writes "half an half an half an...", and anything can be typed: the first
        version of "set twenty minutes for the gel" took a minute over a number of thirty digits."""
        for text in ("set " + "1" * 25 + " x", "start " + "half an " * 13 + "x", "set " + "1 minute " * 13 + "x",
                     "what's the pressure on your sensors" + " now" * 80 + " x", "what's the latest in the puck " + "today " * 60 + "x",
                     "speak " + "a bit " * 40 + "softly", "what was " + "been " * 60 + "x"):
            with self.subTest(text[:40]):
                commands.parse("What time is it?")   # (compiled by now)
                with quick.at_most(0.5):
                    commands.parse(text)


class EverySettingIsInTheReadme(unittest.TestCase):
    def test_server_readme_names_each_one(self):
        """The settings file tools/install writes says "server/README.md lists every one": 14 weren't in it."""
        root = Path(__file__).resolve().parents[1]
        read = re.compile(r"""(?:environ(?:\.get\(|\[)|getenv\(|environ\.setdefault\()\s*["'](PUCK_[A-Z_]+)["']""")
        used = {name for f in (root / "src").rglob("*.py") for name in read.findall(f.read_text(encoding="utf-8"))}
        self.assertGreater(len(used), 25)
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertEqual(sorted(n for n in used if not re.search(rf"\b{n}\b", readme)), [])


if __name__ == "__main__":
    unittest.main()
