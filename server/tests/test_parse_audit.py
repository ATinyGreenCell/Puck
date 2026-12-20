"""What an audit of what was understood found (2026-12-17): wrong amounts, timers nobody asked for, and timers
that were asked for and not set. Every line here was wrong before."""

import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from puck_server import commands, labcalc, molar_masses, notebook, protocols, quickparse, todo, weather
from puck_server.text import speakable, voice_text


def answer(question):
    found = quickparse.detect(question)
    return labcalc.sentence(found[0], labcalc.run_tool(*found)) if found else None


class Amounts(unittest.TestCase):
    def test_what_is_worked_out(self):
        for question, said in (
                ("Make 10 mL of point oh five percent SDS from 10 percent", "50 microliters of stock, plus 9.95 milliliters"),
                ("How much NaCl for 100 mL of point oh five molar?", "292 milligrams"),
                ("I have 500 mL of LB, how much 50 mg/mL kanamycin do I add for 50 µg/mL?", "Add 501 microliters of stock"),
                ("How do I make a liter of 1X TAE from 50X?", "20 milliliters of stock, plus 980"),
                ("Make one liter and a half of 1X TAE from 50X", "30 milliliters of stock"),
                ("How much agarose for 50 mL of a 1% gel?", "500 milligrams"),
                ("How much sucrose for 1 liter at 3 per cent?", "30 grams"),
                ("Dilute 0.1 mM primer to 100 µM in 50 µL", "nothing to dilute"),
                ("I have 20 µL of 100 µM primer, dilute to 10 µM", "180 microliters of diluent")):
            with self.subTest(question):
                self.assertIn(said, answer(question) or "")

    def test_what_is_not_guessed(self):
        for question in ("How much 1 M IPTG do I add to 500 mL of culture?", "How many microliters of 1 M DTT do I need for 10 mL?",
                         "I have a 5 M NaCl solution. How much for 100 mL?", "How much 10X MS for 1 liter of half strength medium?",
                         "Bring 5 liters of media to 1X with a 10X stock", "How much ethanol for 50 mL of 70%?"):
            with self.subTest(question):
                self.assertIsNone(answer(question))

    def test_what_counts_as_a_strength(self):
        for text, has in (("30 g of sugar per liter", (30.0, "g/L")), ("TDZ at 0.5 mg L-1", (0.5, "mg/L")),
                          ("2 mg·L⁻¹ of BAP", (2.0, "mg/L")), ("25 milligrams in 500 milliliters", (0.05, "mg/mL")),
                          ("half a milligram per milliliter", (0.5, "mg/mL")), ("**50** mg/mL", (50.0, "mg/mL")),
                          ("5 mcg/mL", (5.0, "ug/mL")), ("down to 18 ppm", (18.0, "ppm")),
                          ("about 8.2 parts per million", (8.2, "ppm"))):
            with self.subTest(text):
                self.assertIn(has, quickparse.lab_quantities(text))
        self.assertEqual(quickparse.written_quantities("20, 30 and 40 g/L"), {(20.0, "g/L"), (30.0, "g/L"), (40.0, "g/L")})
        self.assertNotIn((2019.0, "mg/L"), quickparse.written_quantities("since 2019 and 100 mg/L"))
        for clock in ("Most close at 9 PM.", "It's 4:37 PM", "at 9 p.m. tonight", "open until 10 pm"):
            self.assertEqual(quickparse.lab_quantities(clock), set(), clock)
        self.assertEqual(quickparse.lab_quantities("9 pM of probe"), {(9.0, "pM")})


class PartsPerMillion(unittest.TestCase):
    """Added on 2026-12-17 so a ppm figure is checked against the pages; the audit the same evening found
    what that broke."""

    def test_a_ppm_dilution_is_left_to_the_model(self):
        """It reached labcalc, which works in molar, mass per volume, fold and percent, and was told the
        units weren't caught -- every time it was said."""
        self.assertIsNone(quickparse.parse_dilution("dilute 100 ppm to 18 ppm in 500 mL"))
        self.assertIsNone(quickparse.detect("dilute 100 ppm to 18 ppm in 500 mL"))

    def test_but_an_ordinary_dilution_still_works(self):
        self.assertIsNotNone(quickparse.parse_dilution("dilute 10 millimolar to 1 millimolar in 50 mL"))

    def test_a_part_per_million_is_a_milligram_per_litre(self):
        for a, b in (((1.0, "ppm"), (1.0, "mg/L")), ((115.0, "ppm"), (115.0, "mg/L")),
                     ((1.0, "ppb"), (1.0, "ug/L") if "ug/L" in quickparse._SIZES else (0.001, "mg/L"))):
            with self.subTest(a=a, b=b):
                self.assertTrue(quickparse.same_quantity(a, b), f"{a} vs {b}")
        self.assertFalse(quickparse.same_quantity((1.0, "ppm"), (2.0, "mg/L")))

    def test_the_ways_it_is_written(self):
        for said in ("18 ppm", "18 ppmv", "18 ppmw", "18 parts per million"):
            with self.subTest(said):
                self.assertEqual(quickparse.lab_quantities(said), {(18.0, "ppm")})

    def test_and_it_is_said_as_words(self):
        self.assertEqual(speakable("Dry it to 18 ppm."), "Dry it to 18 parts per million.")
        self.assertIn("parts per billion", speakable("Down to 2 ppb."))


class NothingTakesLongEnoughToStallTheVoice(unittest.TestCase):
    """Parsing runs on the thread that carries the audio. A recognizer makes long runs of digits out of
    noise, and "(\\d+)\\s+...1/4" started again at every one of them: 16,000 digits took 1.1 s a rule, 3.3 s
    in all (2026-12-17). Everything here is generous: the fixed version does each in single milliseconds."""

    def slower_than(self, limit_ms, fn, text):
        best = min(self.once(fn, text) for _ in range(3))
        self.assertLess(best, limit_ms, f"{fn.__name__} took {best:.0f} ms on {len(text)} characters")

    @staticmethod
    def once(fn, text):
        start = time.perf_counter()
        fn(text)
        return (time.perf_counter() - start) * 1000

    def test_noise_that_came_out_as_numbers(self):
        for n in (4000, 16000):
            self.slower_than(200, commands._clean, "1" * n)
            self.slower_than(200, commands.parse, "1" * n)
            self.slower_than(200, commands.is_dictation_end, "1" * n)

    def test_a_long_dictated_piece(self):
        for text in ("So today we are plating the orchids. " * 300, "the the gel ran, " * 600,
                     "um, uh, " * 1000, "Puck, " * 2000, "a, " * 6000):
            self.slower_than(200, commands.is_dictation_end, text)
            self.slower_than(200, commands.split_dictation_end, text)
            self.slower_than(200, commands.parse, text)

    def test_the_fractions_still_read(self):
        self.assertEqual(commands.parse("Set a timer for 2 1/2 minutes").seconds, 150)
        self.assertEqual(commands.parse("Set a timer for 1/4 of an hour").seconds, 900)
        self.assertEqual(commands._clean("2 and 3/4 cups"), "2.75 cups")


class Timers(unittest.TestCase):
    def is_(self, said, kind, seconds=0, label=None):
        cmd = commands.parse(said)
        with self.subTest(said):
            self.assertEqual(cmd.kind if cmd else None, kind)
            if seconds:
                self.assertEqual(cmd.seconds, seconds)
            if label is not None:
                self.assertEqual(cmd.label, label)

    def test_asked_for_in_other_words(self):
        for said, seconds, label in (
                ("In 20 minutes remind me to check the gel.", 1200, "check the gel"),
                ("10 minutes from now remind me to flip the plates", 600, "flip the plates"),
                ("Set a reminder for 10 minutes", 600, ""), ("Set a reminder to check the gel in 20 minutes", 1200, "check the gel"),
                ("Remind me again in 5 minutes", 300, ""), ("Remind me about the gel in 10 minutes", 600, "gel"),
                ("Can I have a timer for 5 minutes?", 300, ""), ("We need a timer for ten minutes", 600, ""),
                ("No, set a timer for ten minutes", 600, ""), ("Hello Puck, set a timer for ten minutes", 600, ""),
                ("Forget that and set a timer for 5 minutes", 300, ""), ("Time this for 5 minutes", 300, ""),
                ("Tell me when 10 minutes are up", 600, ""), ("Put on a timer for 5 minutes", 300, ""),
                ("Pop a timer on for 5 minutes", 300, ""), ("Set the timer at 5 minutes", 300, ""),
                ("Set a timer for an hour and three quarters", 6300, ""), ("Set a timer for 3/4 of an hour", 2700, ""),
                ("Set a timer for 1,800 seconds", 1800, ""), ("Set a second timer for five minutes", 300, None),
                ("Gel timer, 30 minutes", 1800, None)):
            self.is_(said, "timer_set", seconds, label)

    def test_never_by_a_remark(self):
        for said in ("The timer rings in 5 minutes", "The timer ends after 10 minutes", "Nobody set a timer for 10 minutes",
                     "He set a timer for 10 minutes", "There's a timer for 10 minutes", "Ignore the timer for 5 minutes",
                     "Run the plates for 20 minutes without a timer", "Get a timer from the drawer", "Put the timer on the shelf",
                     "In 20 minutes we should check the gel", "I have a timer for 10 minutes on the PCR machine",
                     "Set a timer for 5 minutes, never mind"):
            self.is_(said, None)
        for said in ("Is 10 minutes enough?", "How many minutes in an hour?", "It's been 10 minutes", "Spin for 5 minutes", "Five minutes ago"):
            with self.subTest(said):
                self.assertIsNone(commands.parse_lone_duration(said), "the first thing said after the wake word")
        for said in ("For thirty seconds.", "5 minutes for the gel", "Ten minutes please"):
            self.assertIsNotNone(commands.parse_lone_duration(said), said)

    def test_which_of_two(self):
        for said, question in (("Set a timer for 5 minutes, no, 10 minutes", "Is that 5 minutes or 10 minutes?"),
                               ("Set a timer for 10 to 15 minutes", "Is that 10 minutes or 15 minutes?")):
            self.assertEqual(commands.parse(said).text, question)

    def test_one_that_runs_is_not_set_twice(self):
        for said in ("Change the gel timer to 10 minutes", "Reset the timer to 10 minutes", "Pause the timer for 5 minutes"):
            self.is_(said, "timer_extend")

    def test_cancelling(self):
        self.assertIsNone(commands.parse("Cancel all but the gel timer"), "it cancelled the gel timer too")
        self.assertTrue(commands.parse("Cancel all my timers").every)
        self.is_("Stop that horrible alarm", "timer_cancel", label="")
        self.assertIsNone(commands.parse_followup("I need a minute"), "it replaced the timer just set")
        self.assertEqual(commands.parse_followup("No, ten minutes").seconds, 600)

    def test_questions(self):
        for said in ("How many timers are running?", "Is there a timer running?", "How much longer?", "When's the timer done?"):
            self.is_(said, "timer_query")
        self.is_("How many plates are left?", None)


class OtherWords(unittest.TestCase):
    def test_volume_by_so_much(self):
        for said, level, change in (("Volume down ten percent", -10, True), ("Turn your volume up 20 percent", 20, True),
                                    ("Turn the volume down to 10", 10, False), ("Volume 50 percent", 50, False)):
            cmd = commands.parse(said)
            self.assertEqual((cmd.kind, cmd.level, cmd.change), ("volume", level, change), said)

    def test_papers(self):
        self.assertEqual(commands.parse("Could you find me the latest papers on plant protoplast transformation?").text,
                         "plant protoplast transformation")
        for said in ("Get the filter paper", "Grab the paper towels", "Share the paper with Dave", "Take the log of both sides.",
                     "Start a log phase culture", "Wipe everything", "My laptop battery is low", "Are all the plates okay?",
                     "What's the temperature for the heat shock?"):
            self.assertIsNone(commands.parse(said), said)

    def test_protocols(self):
        self.assertEqual(commands.parse("Start the protocol.").kind, "protocol_ask")
        self.assertEqual(commands.parse("Tell me the protocol for colony cracking").kind, "protocol_about")

    def test_the_weekend(self):
        cmd = commands.parse("What's the weather in Paris this weekend?")
        self.assertEqual((cmd.place, cmd.text), ("Paris", "weekend"))
        with mock.patch.object(weather, "day_of", side_effect=weather.NoWeather("asked")) as asked:
            with self.assertRaises(weather.NoWeather):
                weather.say({}, "Paris", when="weekend", now=datetime(2026, 12, 17, 9))
            self.assertEqual(asked.call_args.args[0], "saturday")


class Aloud(unittest.TestCase):
    def test_nothing_is_dropped(self):
        for text, said in (("Keep pCAMBIA1301 at -20 °C.", "minus 20 degrees"), ("between -20 and -80 °C", "minus 80"),
                           ("from 25 to -20 °C", "minus 20"), ("add .5 mL", "0.5"), ("spin <10 seconds", "less than 10"),
                           ("purity >95%", "more than 95"), ("Spin at 14,000 g for a minute.", "times g"),
                           ("5 µL–10 µL", "to 10"), ("55–60 °C", "55 to 60")):
            with self.subTest(text):
                self.assertIn(said, voice_text(speakable(text)))
        self.assertNotIn("times", voice_text(speakable("Weigh out 300 g.")))


class WhateverComes(unittest.TestCase):
    def test_noise_costs_nothing(self):
        for what in ("Puck, " * 60 + "are you there", ", " * 4000, "tris " * 4000, "1" * 8000, "5" + " " * 8000 + "x", "yeah. " * 2000,
                     "mark" + " " * 4000, "word and more words " * 400):
            t = time.monotonic()
            commands.parse(what)
            quickparse.detect(what)
            self.assertLess(time.monotonic() - t, 0.5, what[:30])
        self.assertIsNone(commands.parse_duration_answer("9" * 400))

    def test_a_long_note_is_still_a_note(self):
        said = "Note that " + " ".join(f"plate {i} got {i * 3} microliters of DNA" for i in range(60))
        self.assertEqual(commands.parse(said).kind, "note")

    def test_files_edited_elsewhere(self):
        """One "µ" from an old editor and no protocol could be started or even listed."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "good.md").write_text("# Good\n\n## Steps\n\n### Do it\nAll of it.\n")
            (root / "latin.md").write_bytes("# Latin\n\n## Steps\n\n### Add 5 µL\nOf it.\n".encode("latin-1"))
            (root / "bom.md").write_bytes(b"\xef\xbb\xbf# Bom\n\n## Steps\n\n### Do it\nAll of it.\n")
            self.assertEqual([p.title for p in protocols.all_protocols(root)], ["Bom", "Good", "Latin"])
            with mock.patch.object(notebook, "NOTEBOOK_DIR", root):
                (root / "todo.md").write_bytes(b"\xef\xbb\xbf- [ ] order 5 \xb5L tips\n- [ ] more\n")
                self.assertEqual(len(todo.open_items()), 2)


class Masses(unittest.TestCase):
    def test_a_name_inside_another(self):
        for text in ("ferrous ammonium sulfate", "glycerol phosphate", "glucose oxidase", "sucrose synthase"):
            self.assertIsNone(molar_masses.lookup(f"how much {text} for 1 liter of 1 molar"), text)
        self.assertIsNotNone(molar_masses.lookup("how much ammonium sulfate for 1 liter of 1 molar"))


if __name__ == "__main__":
    unittest.main()
