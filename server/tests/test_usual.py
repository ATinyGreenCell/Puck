"""What Puck learns from their answers (usual.py): one small file of theirs, and what counts in it."""

import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import quick  # noqa: E402

from puck_server import commands, entrycheck, notebook, times, usual  # noqa: E402

D = [date(2026, 12, d) for d in range(20, 28)]


def amount(text):
    (place,) = entrycheck.places(text)
    return place.amount


class File(quick.Case):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        there = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(tmp.name) / "notebook")
        there.start()
        self.addCleanup(there.stop)

    def lines(self):
        return [x for x in usual.path().read_text().splitlines() if x.startswith("-")]


class WhatIsLearned(File):
    def test_a_day_at_a_time(self):
        self.assertTrue(usual.learn("MS salts", "4.26 grams per liter", D[0]))
        self.assertEqual(usual.path().read_text().splitlines()[0], "# Your usual")
        self.assertFalse(usual.learn("the MS salts", "4.26 grams per liter", D[0]), "known since this morning")
        self.assertEqual(self.lines(), ["- MS salts: 4.26 grams per liter (2026-12-20)"])
        self.assertEqual(usual.known().of("MS salts"), [(amount("4.26 grams per liter"), False)])
        self.assertTrue(usual.learn("ms salts", "4.26 grams per liter", D[2]))
        self.assertEqual(self.lines(), ["- MS salts: 4.26 grams per liter (2026-12-20, 2026-12-22)"])
        self.assertEqual(usual.known().of("the MS salts"), [(amount("4.26 grams per liter"), True)])
        for d in D[3:]:
            usual.learn("MS salts", "4.26 grams per liter", d)
        self.assertEqual(self.lines(), ["- MS salts: 4.26 grams per liter (2026-12-24, 2026-12-25, 2026-12-26, 2026-12-27)"])

    def test_two_things_of_one_name_or_nearly(self):
        usual.learn("agarose", "1 percent", D[0])
        usual.learn("agarose", "1.5 percent", D[0])
        usual.learn("MS salts", "4.33 grams per liter", D[0])
        usual.learn("MS salts with vitamins", "3.26 grams per liter", D[0])
        self.assertEqual([a.value for a, _ in usual.known().of("agarose")], [1, 1.5])
        self.assertEqual([a.value for a, _ in usual.known().of("MS salts")], [4.33], "with vitamins it is another powder")
        self.assertEqual(usual.known().of(""), [])
        self.assertEqual(usual.known().of("kanamycin"), [])

    def test_every_amount_comes_back_as_it_was(self):
        for text in ("3.26 grams per liter", "50 mg/mL", "25 micrograms per mL", "100 mg per liter", "0.8 percent", "50x", "1 molar", "10 millimolar",
                     "0.5 micromolar", "85 ng per µL", "1 gram per liter", "1000 grams per liter", "20 nanomolar"):
            with self.subTest(text):
                a = amount(text)
                usual.made(f"thing {text}", a, D[0])
                ((back, _),) = usual.known().of(f"thing {text}")
                self.assertTrue(entrycheck.same(a, back), (a, back))

    def test_what_they_write_themselves(self):
        usual.path().parent.mkdir(parents=True)
        usual.path().write_text("My own title\n\nSome words of mine: and more.\n- sucrose: 30 g/L\n* agar : 8 grams per liter  \n- a line of mine\n\n")
        self.assertEqual(usual.known().of("sucrose"), [(amount("30 grams per liter"), True)], "no day: it holds at once")
        self.assertEqual(usual.known().of("agar"), [(amount("8 grams per liter"), True)])
        self.assertFalse(usual.learn("agar", "8 grams per liter", D[0]))
        usual.learn("sucrose", "20 grams per liter", D[0])
        self.assertEqual(usual.path().read_text(), "My own title\n\nSome words of mine: and more.\n- sucrose: 30 g/L\n* agar : 8 grams per liter  \n"
                                                   "- a line of mine\n\n- sucrose: 20 grams per liter (2026-12-20)\n")

    def test_the_oldest_makes_room_and_never_one_of_theirs(self):
        usual.path().parent.mkdir(parents=True)
        usual.path().write_text("- mine: 1 percent\n")
        with mock.patch.object(usual, "MOST_LINES", 3):
            for i, name in enumerate(("salts", "sugar", "agar", "yeast")):
                usual.learn(name, "1 percent", D[i])
        self.assertEqual([x.split(":")[0] for x in self.lines()], ["- mine", "- sugar", "- agar", "- yeast"])

    def test_taken_back_or_out(self):
        for d in D[:2]:
            usual.learn("MS salts", "4.26 grams per liter", d)
        usual.learn("agar", "8 grams per liter", D[1])
        usual.not_so("MS salts", "4.26 grams per liter", D[1])
        usual.not_so("MS salts", "9 grams per liter", D[0])
        self.assertEqual(self.lines(), ["- MS salts: 4.26 grams per liter (2026-12-20)", "- agar: 8 grams per liter (2026-12-21)"])
        usual.not_so("agar", "8 grams per liter", D[1])
        self.assertEqual(self.lines(), ["- MS salts: 4.26 grams per liter (2026-12-20)"])
        self.assertEqual((usual.unlearn("agar"), usual.unlearn("the MS salts"), self.lines()), (0, 1, []))

    def test_a_file_that_cannot_be_written_stops_nothing(self):
        with mock.patch.object(notebook, "write_list", side_effect=OSError("full")), self.assertLogs("puck_server.usual", "WARNING") as log:
            usual.made("MS salts", amount("4.26 grams per liter"), D[0])
        self.assertNotIn("MS salts", str(log.output))

    def test_read_again_when_it_has_changed(self):
        usual.learn("agar", "8 grams per liter", D[0])
        self.assertIs(usual.known(), usual.known())
        usual.path().write_text("- agar: 9 grams per liter\n")
        self.assertEqual([a.value for a, _ in usual.known().of("agar")], [9])
        usual.path().unlink()
        self.assertEqual(usual.known().of("agar"), [])


class RightAsItIs(File):
    def test_only_just_that(self):
        said, made = amount("1 percent"), amount("1.8 percent")
        usual.right_as_it_is("agarose", said, made, D[0])
        self.assertEqual(self.lines(), ["- agarose: 1 percent, made as 1.8 percent, is right (2026-12-20)"])
        known = usual.known()
        self.assertTrue(known.is_right("the agarose", said, made.size * 1.02))
        self.assertFalse(known.is_right("agarose", said, made.size * 1.3))
        self.assertFalse(known.is_right("agarose", amount("2 percent"), made.size))
        self.assertFalse(known.is_right("agar", said, made.size))
        self.assertEqual(known.of("agarose"), [], "and nothing about how strong it usually is")


class TheHour(File):
    WED = datetime(2026, 12, 23, 14, 0)

    def at(self, text):
        (when,) = times.every(text, self.WED)
        return when.at.time()

    def test_after_the_second_time(self):
        self.assertEqual(self.at("tomorrow"), time(9))
        usual.hour_changed(time(10), D[0])
        self.assertEqual(self.at("tomorrow"), time(9), "once may be for that one alone")
        usual.hour_changed(time(10), D[1])
        self.assertEqual((self.at("tomorrow"), self.at("on Friday")), (time(10), time(10)))
        self.assertEqual((self.at("tomorrow morning"), self.at("tomorrow at eight"), self.at("tomorrow afternoon")), (time(9), time(8), time(14)))
        usual.hour_changed(time(7, 30), D[2])
        self.assertEqual(self.at("tomorrow"), time(10))
        usual.hour_changed(time(7, 30), D[3])
        self.assertEqual(self.at("tomorrow"), time(7, 30), "the one it was last")

    def test_by_hand(self):
        usual.path().parent.mkdir(parents=True)
        for written, hour in (("1 PM", time(13)), ("12 am", time(0)), ("12:15 p.m.", time(12, 15)), ("8:30 AM", time(8, 30)),
                              ("25 PM", time(9)), ("early", time(9))):
            with self.subTest(written):
                usual.path().write_text(f"- reminders: {written}\n")
                self.assertEqual(self.at("tomorrow"), hour)


class Reminders(File):
    def test_not_wanted_twice(self):
        usual.reminder_wanted("check the plates", False, D[0])
        self.assertFalse(usual.known().wants_no_reminder("check the plates"))
        usual.reminder_wanted("check the plates", False, D[1])
        self.assertTrue(usual.known().wants_no_reminder("check my plates"))
        self.assertFalse(usual.known().wants_no_reminder("pour the plates"))
        usual.reminder_wanted("check the plates", True, D[2])
        self.assertFalse(usual.known().wants_no_reminder("check the plates"))


class SaidAboutIt(File):
    SAID = {
        ("usual_list", "", ""): """What have you learned?
            What have you learned from me?
            What did you learn from my corrections?
            What have you learned about how I work?
            Have you learned anything from my answers so far?
            What do I usually use?
            What's my usual?
            What are my usual amounts?
            Puck, read me my usual amounts, please.""",
        ("usual_list", "MS salts", ""): """What's my usual strength for MS salts?
            What is my usual concentration of MS salts?
            How much MS salts do I usually use?
            What concentration of MS salts do we normally use?""",
        ("usual_forget", "MS salts", ""): """Forget what you learned about MS salts.
            Forget my usual MS salts.
            Forget my usual strength for MS salts, please.""",
        ("entry_checks", "", "no questions"): """Stop asking me about my lab entries.
            Don't ask me about my lab entries anymore.
            No more questions about my lab entries.
            Stop asking questions about my notes.
            Please don't ask me about my entries again.""",
        ("entry_checks", "", "no lines"): """Don't put a summary on my lab entries.
            Don't write anything on my lab entries.
            Stop writing things on top of my lab entries.
            Please don't add anything to my notes anymore.
            Stop writing on my lab entries.
            Don't summarize my lab entries.""",
        ("entry_checks", "", "off"): """Stop checking my lab entries.
            Don't check my lab entries anymore.
            Leave my lab entries alone.""",
        ("entry_checks", "", "on"): """Check my lab entries again.
            You can check my lab entries again.
            Ask me about my lab entries again.
            Start asking me about my lab entries.""",
    }
    NOT = """What did you learn about begonias?
        What do you know about me?
        Check my notes for the plasmid prep.
        Check my lab entries for sucrose.
        Forget what you learned about me.
        That isn't my usual.
        The usual, please.
        How long do I usually run the gel?
        What do I usually do on Fridays?
        Don't take notes.
        Read my last note.
        Note that I usually use 5 grams per liter.
        Leave a note on my lab entry."""

    def test_the_sentences(self):
        for (kind, label, text), said in self.SAID.items():
            for line in map(str.strip, said.splitlines()):
                with self.subTest(line):
                    cmd = commands.parse(line)
                    self.assertIsNotNone(cmd)
                    self.assertEqual((cmd.kind, cmd.label, cmd.text), (kind, label, text))
        for line in map(str.strip, self.NOT.splitlines()):
            with self.subTest(line):
                cmd = commands.parse(line)
                self.assertFalse(cmd is not None and cmd.kind in ("usual_list", "usual_forget", "entry_checks"), cmd)

    def test_read_out(self):
        self.assertEqual(usual.known().aloud(), [])
        for d in D[:2]:
            usual.learn("MS salts", "4.26 grams per liter", d)
            usual.hour_changed(time(10), d)
            usual.reminder_wanted("check the plates", False, d)
        usual.learn("agarose", "1 percent", D[0])
        usual.learn("agarose", "1.5 percent", D[0])
        usual.right_as_it_is("agarose", amount("1 percent"), amount("1.8 percent"), D[0])
        self.assertEqual(usual.known().aloud(), [
            "MS salts: 4.26 grams per liter.", "Agarose: 1 percent or 1.5 percent.",
            "Agarose at 1 percent is right when it comes to 1.8 percent.", "Reminders at 10 AM, unless you say otherwise.",
            "No reminder to check the plates."])
        self.assertEqual(usual.known().aloud("salts"), ["MS salts: 4.26 grams per liter."])
        self.assertEqual(usual.known().aloud("reminders"), [])

    def test_switched_off_and_on(self):
        self.assertTrue(usual.known().asks and usual.known().writes)
        for how, asks, writes, says in (
                ("no questions", False, True, "Okay, no more questions about your lab entries. What doesn't add up I'll only write above them."),
                ("no lines", False, False, "Okay, I won't write anything on your lab entries."),
                ("on", True, True, "Okay. I'll check your lab entries, and ask when something doesn't add up."),
                ("no lines", True, False, "Okay, I won't write anything on your lab entries. I'll still ask when something doesn't add up."),
                ("off", False, False, "Okay, I'll leave your lab entries alone."),
                ("on", True, True, "Okay. I'll check your lab entries, and ask when something doesn't add up.")):
            with self.subTest(how):
                self.assertEqual(usual.set_checks(how), says)
                self.assertEqual((usual.known().asks, usual.known().writes), (asks, writes))
        self.assertEqual(self.lines(), [])


if __name__ == "__main__":
    unittest.main()
