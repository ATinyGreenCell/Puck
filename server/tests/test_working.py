"""The working the model writes in front of an answer, gone over by Puck (working.py, 2026-12-31): "3 plates × 6 wells ×
2 ml = 36 ml; 36 × 1.1 = 39.6 ml". A right answer was held back because its number stood nowhere but there, and a wrong
sum in it would have been believed."""

import unittest
from datetime import datetime
from unittest import mock

import quick
from test_brain import FakeBridge, chunk

from aiohttp import web
from aiohttp.test_utils import TestServer
import types

from puck_server import convert, counting, everyday, handback, quickparse, sums, third, tiiny_brain, working
from puck_server.brain import Conversation
from puck_server.tiiny_brain import CANT_GUESS, TiinyBrain


def steps(text, question=""):
    return [(s.value, s.unit) for s in working.read(text, question).steps]


class Reading(unittest.TestCase):
    def test_what_the_box_has_really_written(self):
        """(every one of these is from the box, 2026-12-31)"""
        for text, question, came_to in (
                ("3 plates × 6 wells × 2 ml = 36 ml; 36 × 1.1 = 39.6 ml", "2 ml three six", [(36, "mL"), (39.6, "mL")]),
                ("24 - 5 - 7 = 12; quarter of 12 = 3; 12 - 3 = 9.", "24 5 7", [(12, ""), (3, ""), (9, "")]),
                ("30 / 12 = 2.5, round up to 3 runs, 3 × 50 = 150 min = 2 h 30 min", "", [(2.5, ""), (150, "")]),
                ("50 / 10 = 5 microliters needed, 10 is double", "", [(5, "uL")]),
                ("10x in 50 µl total needs 50/10 = 5 µl; they used 10, double.", "", [(5, "uL")]),
                ("10 × 5 × 2 = 100", "", [(100, "")]),
                ("2 * 4^3 = 2 * 64 = 128", "", [(128, "")]),
                ("0.8 L = 800 ml; 6 × 35 = 210; 800 − 210 − 40 = 550", "", [(800, "mL"), (210, ""), (550, "")]),
                ("8.4 / 7 = 1.2 per bag; half = 0.6", "8.4 7", [(1.2, ""), (0.6, "")]),
                ("12.5*1.1=13.75, 13.75*37=508.75", "", [(13.75, ""), (508.75, "")]),
                ("300 / 0.85 = ~352.9 min ≈ 5 h 53 min", "", [(352.9, "")]),
                ("220 * 16 * 60 = 211,200", "", [(211200, "")]),
                ("6 × 48 = 288 ml total; 288 / 15 = 19.2", "", [(288, "mL"), (19.2, "")])):
            done = working.read(text, question)
            self.assertEqual([(s.value, s.unit) for s in done.steps], came_to, text)
            self.assertEqual(done.wrong, [], text)

    def test_times_days_and_words_are_nothing_to_go_over(self):
        for text in ("4:10 + 45 min = 4:55; it's 4:50 now", "8:00 - 7 h = 1:00 AM", "Wednesday + 5 days = Monday",
                     "7 pm - 45 = 6:15", "28 + 5 = 2 Feb", "50 × 3 = 2 h 30", "90 min × 2 = 3 h", "10 µL of 10x in 50 µL total = 2x final",
                     "20-25 mL × 4 = 100 mL", "20 mL = 4 x 5 mL", "50 mL = 50 g", "x = 36", "a box = 96 tips", "", "= 5 =",
                     "1e400 × 2 = 5", "9" * 400 + " × 2 = 5 mL"):
            done = working.read(text)
            self.assertEqual((done.steps, done.wrong), ([], []), text)

    def test_units_are_gone_over_too(self):
        for text, came_to in (("500 mL × 50 mg/L = 25 mg", (25, "mg")), ("5 uL × 2 mg/mL = 10 ug", (10, "ug")),
                              ("2 L + 500 mL = 2500 mL", (2500, "mL")), ("20 uL × 96 = 1.92 mL", (1.92, "mL")),
                              ("0.5 M × 100 mL = 50 mmol", (50, "mmol")), ("1.2 g / 50 mL = 24 mg/mL", (24, "mg/mL")),
                              ("10,000 ug = 10 mg", (10, "mg")), ("70% of 500 mL = 350 mL", (350, "mL")),
                              ("2 ml/well × 18 wells = 36 ml", (36, "mL")), ("100 mL + 10% = 110 mL", (110, "mL"))):
            self.assertEqual(steps(text), [came_to], text)

    def test_a_step_that_doesnt_add_up(self):
        for text, wrong in (("24 - 5 - 7 = 13", [13]), ("24 - 5 - 7 = 13; 13 - 3 = 10", [13, 10]), ("5 uL × 2 mg/mL = 10 mg", [10]),
                            ("500 mL × 50 mg per L = 25,000 mg", [25000]), ("2 L + 500 mL = 502 mL", [502]),
                            ("5 mL / 2 = 3 mL", [3]), ("10,000 ug = 1 mg", [1]), ("24 tubes - 5 = 18 tubes", [18])):
            with self.assertLogs("puck_server.working", "WARNING"):
                done = working.read(text)
            self.assertEqual((done.steps, done.wrong), ([], wrong), text)

    def test_what_cant_be_told_is_neither(self):
        """A density without its unit, bottles made of runs: not a mistake, and no evidence."""
        for text in ("0.79 × 1 L = 790 g", "3 runs of 12 = 35 bottles", "3 plates × 6 wells × 2 = 37 mL"):
            done = working.read(text)
            self.assertEqual((done.steps, done.wrong), ([], []), text)

    def test_the_ways_a_right_one_is_written(self):
        """Each of these held a right answer back, or wasn't read at all (2027-01-01)."""
        for question, text, *came_to in (
                ("", "18 wells at 2 ml = 36 ml", 36), ("", "18 wells of 2 ml = 36 ml", 36), ("", "18 × 2 ml each = 36 ml", 36), ("", "3 × 6 (18 wells) × 2 ml = 36 ml", 36),
                ("", "36 ml + 10% margin = 39.6 ml", 39.6), ("", "36 × 1.1 (10% extra) = 39.6 ml", 39.6), ("", "3 × 6 × 2 ml = 36 ml; with 10% extra = 39.6 ml", 36, 39.6),
                ("", "180/200 = 90%", 90), ("", "85% / 10 = 8.5%", 8.5), ("", "100% - 15% = 85%", 85), ("", "70% / 2 = 35 percent", 35), ("", "12% - 8% = 4%", 4),
                ("", "20% + 5% = 25%", 25), ("", "50% of 30% = 15%", 15), ("", "1.5% × 300 = 4.5", 4.5), ("", "100 - 15% = 85%", 85), ("", "0.3 L × 0.015 g/ml = 4.5 g", 4.5), ("", "300 ml × 1.5 g per 100 ml = 4.5 g", 4.5), ("", "10 mg / 0.025 kg = 400 mg/kg", 400),
                ("", "1/10 of 50 µl = 5 µl", 5), ("", "1:10 of 50 µl = 5 µl", 5), ("", "50 µl × 1x / 10x = 5 µl", 5), ("", "2-3 µl × 10 = 20-30 µl", 20, 30),
                ("", "10 mM × 50 ml = 1000 mM × V"), ("", "10 mM × 50 ml = 1000 mM × 0.5 ml"), ("", "105 min = 1 h 45"), ("", "1 h and 45 min = 105 min"),
                ("", "10^4 × 50 = 5×10^5 cells", 5e5), ("", "5e5 × 4 = 2e6 cells", 2e6), ("", "2 million / 4 = 500,000", 5e5), ("", "1.118 × 10⁻⁵ × 10 × 3000² = 1006 g", 1006),
                ("i count 200,000 cells per ml", "1×10^6 / 2×10^5 = 5 ml", 5), ("5 microliters for 3 tubes", "5 / 3 = 0.00167 ml", 0.00167),
                ("30 cycles of 90 seconds", "30 × 90 / 60 = 45 min", 45),
                ("", "14:10 - 9:40 = 4 h 30 min"), ("", "7:30 - 6:20 = 1h10m"), ("", "21:00 to 9:30 = 12 h 30 min"),
                ("", "3 × 6 × 2 = 36 × 1.1 = 39.6 ml", 36, 39.6), ("", "24-5-7=12-3=9", 12, 9), ("", "24 - 5 - 7 = 12 - 3 = 9", 12, 9), ("", "4 x 5 x 3 = 20 x 3 = 60", 60),
                ("", "30 × 90 = 2700 s, + 5 min = 50 min", 2700), ("", "7.5 / 6 = 1.25 ml, 6 tubes", 1.25), ("", "36 × 1.1 = 39.6, round up to 50", 39.6)):
            done = working.read(text, question)
            self.assertEqual(([s.value for s in done.steps], done.off), (came_to, []), text)

    def test_and_a_wrong_one(self):
        """...and each of these was read past, so that what came of it was said."""
        for question, text in (
                ("", "18 wells at 2 ml = 38 ml"), ("", "36 ml + 10% margin = 46 ml"), ("", "180/200 = 80%"), ("", "85% / 10 = 0.85%"), ("", "100% - 15% = 75%"), ("", "70% / 2 = 30%"), ("", "50% of 30% = 25%"), ("", "1.5% × 300 = 450"),
                ("", "0.3 L × 0.015 g/ml = 45 g"), ("", "2-3 µl × 10 = 20-40 µl"),
                ("", "105 min = 1 h 55"), ("", "10^4 × 50 = 5×10^6 cells"), ("", "1.118e-5 × 10 × 3000^2 = 10062 g"), ("", "14:10 - 9:40 = 5 h 30 min"), ("", "9:40 to 14:10 = 5.5 h"),
                ("", "7:30 - 6:20 = 1h20m"), ("10 mg per kg, and a mouse of 25 grams", "10 mg/kg × 0.025 kg = 0.25 g"),
                ("5 microliters for 3 tubes", "5 / 3 = 1.67 ml"), ("the reaction is 50 microliters", "50 / 10 = 5 ml"),
                ("i count 200,000 cells per ml and need 1,000,000", "1000000 / 200000 = 5 µl"),
                ("30 cycles of 90 seconds", "30 × 90 s = 2700 s = 45 h"), ("30 cycles of 90 seconds", "30 × 90 = 2700 min"), ("at 9:40, for 40 minutes", "9:40 + 40 h = 1:40")):
            with self.assertLogs("puck_server.working", "WARNING"):
                self.assertEqual(len(working.read(text, question).off), 1, text)

    def test_times_of_day_as_it_writes_them(self):
        for text, at in (("11:35 + 1h10m = 12:45", 45), ("11:35 + 1 h and 10 min = 12:45", 45), ("12:00 - (90 + 20) min = 10:10", 610), ("12:00 + 13.5 h = next day 1:30", 90),
                         ("11:00 + 15 min (×3) = 11:45", 705), ("7:30 - 1:15 = 6:15", 375), ("21:40 + 4 h = 1:40 am", 100)):
            done = working.read(text)
            self.assertEqual((done.right_clocks, done.off), ([at], []), text)
        for text in ("11:35 + 1h10m = 12:55", "11:35 + 1 h and 10 min = 12:55", "12:00 - (90 + 20) min = 10:20", "11:00 + 15 min (×3) = 11:15"):
            with self.assertLogs("puck_server.working", "WARNING"):
                self.assertEqual(len(working.read(text).off), 1, text)

    def test_nothing_of_it_takes_long(self):
        for text, question in (("3 × 5 = 15", "1" * 2000), ("9:40 + " + "1" * 1100 + "x = 9:41", "at 9:40"), ("1e5 " * 275 + "= 1", "at 9:40"), ("3 × 5 = 15", "1 h " * 500)):
            with quick.at_most(0.4, f"{text[:20]} {question[:20]}"):
                done = working.read(text, question)
                for said in ("1" * 600, "1 h " * 150, "not enough " * 50):   # (and 600 digits are no number: that can't be rounded)
                    done.says_another(said, datetime(2026, 12, 31, 14, 20))
                    done.contradicts(f"{question} is that enough", said)


class WhatItHasnt(unittest.TestCase):
    """A number in the answer that is neither theirs nor the working's: thirteen tubes, behind 24 - 5 - 7 = 12 (2027-01-01)."""

    def another(self, text, said, asked=""):
        return working.read(text, asked).says_another(said, datetime(2026, 12, 31, 14, 20))

    def test_what_stands_there_in_other_words(self):
        for text, *answers in (
                ("35 × 3 = 105 min", "An hour and forty-five minutes.", "An hour and three quarters.", "One and three quarter hours."),
                ("35 × 2.5 = 87.5 min", "An hour and twenty-seven and a half minutes."),
                ("9 × 10 = 90 min", "An hour and a half.", "One and a half hours."), ("9 × 5 = 45 min", "Three quarters of an hour."), ("3 × 10 = 30 min", "Half an hour."),
                ("48 × 30 = 1440 min", "A day."),
                ("5e5 × 4 = 2e6 cells", "Two million cells.", "2 million."), ("5e5 × 5 = 2.5e6", "Two and a half million cells."),
                ("5e5 × 1 = 5e5", "Half a million."), ("15 × 100 = 1500", "Fifteen hundred cells."),
                ("31 / 12 = 2.6", "Three of them.", "About two and a half."), ("9 / 12 = 0.75", "Three quarters of them."),
                ("45 / 60 = 0.75", "75 percent, so 25 didn't."), ("297 × 1 = 297", "About 300 cells."), ("24 - 5 - 7 = 12", "Twelve: you began with 24."),
                ("9:40 + 40 min = 10:20", "It's done at 10:20, then keep it at 4.", "In four hours."), ("37 × 1.8 + 32 = 98.6", "About ninety-nine degrees."),
                ("-80 × 1.8 + 32 = −112", "It's a hundred and twelve below zero.", "Minus 112 degrees."),
                ("36 × 1.1 = 39.6 ml", "39.6 milliliters, or 3.6 more than without."), ("3 × 5 = 15 min", "Fifteen minutes, at 37 degrees.")):
            for said in answers:
                self.assertFalse(self.another(text, said), f"{text}: {said}")

    def test_and_another_one(self):
        for text, said in (("24 - 5 - 7 = 12", "You have thirteen tubes left."), ("35 × 3 = 105 min", "Just under two hours."), ("35 × 2.5 = 87.5 min", "An hour and seventeen minutes."),
                           ("3 × 50 = 150 min", "An hour and a half."),
                           ("300 × 1 = 300", "You need 301."), ("45 / 60 = 0.75", "65 percent."), ("37 °C × 1.8 + 32 = 98.6", "108.6 degrees."),
                           ("-80 × 1.8 + 32 = -112", "112 degrees Fahrenheit."),
                           ("10^4 × 50 = 5×10^5", "Five million cells."), ("2:10 + 20 min = 2:30", "Nine in the morning.")):
            self.assertTrue(self.another(text, said), f"{text}: {said}")
        self.assertFalse(self.another("about twelve of them", "Thirteen."), "there is no sum in it")


class Behind(unittest.TestCase):
    """What stands behind a number in the answer: a sum of what they gave."""

    def behind(self, text, question, sentence):
        return working.read(text, question).behind(sentence)

    def test_a_result_is_what_it_was_made_of(self):
        text, question = "3 × 6 × 2 ml = 36 ml; 36 × 1.1 = 39.6 ml", "2 ml in three six-well plates plus ten percent"
        self.assertEqual(self.behind(text, question, "Make 39.6 milliliters."), [(39.6, "(3 * 6 * 2) * 1.1")])
        self.assertEqual(self.behind(text, question, "That is 0.0396 liters."), [(0.0396, "(((3 * 6 * 2) * 1.1) * 0.001)")])
        self.assertEqual(self.behind(text, question, "Weigh 39.6 milligrams."), [], "another kind of amount")
        self.assertEqual(self.behind(text, question, "Make 41 milliliters."), [])

    def test_rounded_as_people_do(self):
        text, question = "12.5 × 37 = 462.5; 462.5 × 1.1 = 508.75", "37 tubes, 12.5 microliters, 10 percent extra"
        [(value, made)] = self.behind(text, question, "About 509 microliters.")
        self.assertEqual((value, sums.evaluate(made)), (509, 509))
        [(value, made)] = self.behind("17 × 23.5 = 399.5", "17 plates at 23.5 ml", "Four hundred milliliters.")
        self.assertEqual((value, sums.evaluate(made)), (400, 400))
        # Two and a half percent off at most, and then only if it says that it is about that
        self.assertTrue(self.behind("36 × 1.1 = 39.6 mL", "36", "About 40 milliliters."))
        self.assertFalse(self.behind("36 × 1.1 = 39.6 mL", "36", "Make 40 milliliters."))
        self.assertFalse(self.behind("412 × 1 = 412 mL", "412", "About 400 milliliters."))
        # (what the box once said of 399.5)
        self.assertFalse(self.behind("17 × 23.5 = 399.5", "17 plates at 23.5 ml", "Four hundred and three and a half milliliters."))

    def test_what_is_short_or_left(self):
        text, question = "14 × 12 = 168 ml needed; 150 is short.", "does 150 ml of medium do for 14 deep dishes at 12 ml?"
        self.assertEqual(self.behind(text, question, "No, you're about eighteen milliliters short."), [(18, "(14 * 12) - (150)")])
        self.assertEqual(self.behind(text, question, "No, you're 17 milliliters short."), [])
        self.assertEqual(self.behind(text, question, "Add 18 milliliters of agar."), [], "nothing says what 18 is")

    def test_one_result_less_another(self):
        text, question = "96 * 100 = 9600 µL, 24 * 500 = 12000 µL", "a 96 well plate with 100 microliters a well or a 24 well plate with 500"
        self.assertEqual([v for v, _ in self.behind(text, question, "The 24-well plate, by 2.4 milliliters.")], [2.4])
        self.assertEqual(self.behind(text, question, "The 24-well plate, by 2.6 milliliters."), [])

    def test_too_long_a_sum_vouches_for_nothing(self):
        """sums.made_of has none for one that long, and a sum made of nothing would count as made of nothing wrong."""
        text = "; ".join(f"{n} × 3 = {n * 3} ml" for n in (3 ** k for k in range(1, 40)))
        for step in working.read(text, "3").steps:
            self.assertIsNotNone(sums.made_of(step.made_of))


class GoingOn(unittest.TestCase):
    """What a step that begins with a sign goes on from."""

    def test_from_what_the_last_one_came_to_or_from_where_it_began(self):
        for text in ("16 + 2 = 18 reactions, plus 1 extra = 19", "4 pm + 16 h = 8 am; + 2 h = 10 am", "4 pm + 16 h = 8 am; + 18 h = 10 am",
                     "5:15 pm + 16 h = 9:15 am; + 18 h = 11:15 am", "200 + 20 = 220 ml, + 40 = 240 ml"):
            self.assertEqual(working.read(text, "").off, [], text)
        self.assertEqual(working.read("4 pm + 16 h = 8 am; + 18 h = 11 am", "").off, ["8 am + 18 h = 11 am"])
        for text in ("-80 × 1.8 = -144; -144 + 32 = -112", "−80 × 1.8 = −144; −144 + 32 = −112", "-80 × 1.8 + 32 = -112\n-80 × 1.8 + 32 = -112"):   # (a minus of its own, 2027-01-01)
            self.assertEqual((working.read(text, "").steps[-1].value, working.read(text, "").off), (-112, []), text)
        self.assertEqual(len(working.read("-80 × 1.8 = -144; -144 + 32 = -102", "").off), 1)
        self.assertEqual(working.read("200 + 20 = 220 ml, + 40 = 250 ml", "").off, ["220 mL + 40 = 250 ml"])


class WhereItBegins(unittest.TestCase):
    """"Its twenty to one in the afternoon and the timer says 13 hours 30 left": it began at 13:00."""
    now = datetime(2026, 12, 31, 11, 20)

    def elsewhere(self, text, said):
        return working.read(text, said).begins_elsewhere(self.now, said)

    def test_at_a_time_that_is_none_of_theirs(self):
        said = "its twenty to one in the afternoon and the timer says 13 hours 30 left. when does it finish"
        self.assertEqual(self.elsewhere("13:00 + 13 h 30 min = 2:30 am", said), ("13:00", "12:40"))
        self.assertIsNone(self.elsewhere("12:40 pm + 13 h 30 min = 2:10 am", said))

    def test_at_one_that_is(self):
        for text, said in (("2:30 + 45 min = 3:15", "spin started half past two, 45 min"),
                           ("6 pm - 2 h 40 min = 3:20 pm", "i need it by 6 in the evening and it takes 2 h 40"),
                           ("8:45 + 20 h = 4:45", "it went in at quarter to 9 this morning, 20 hours"),
                           ("23:50 + 30 min = 00:20", "It's ten to midnight on new year's eve. When does a 30 minute incubation end?"),
                           ("11:22 + 90 min = 12:52", "a 90 min spin from now, will I make the 4 pm seminar"),
                           ("9:00 + 90 min = 10:30", "how long is 90 min"),   # (they gave none)
                           ("2:10 + 1 h 27 min = 3:37", "the gel went on at ten past two\nwill 1 h 27 make the 4 pm seminar")):
            self.assertIsNone(self.elsewhere(text, said), said)

    def test_at_one_that_puck_has_told_them(self):
        """"One o'clock.", and then "and at 1.6?": what goes on from one o'clock is right, and was asked for again (2027-01-01)."""
        asked = "od was 0.2 at 10 and 0.4 at 11 30 whats my doubling time\nwhen will it be at 0.8\nand at 1.6"
        its = working.read("1:00 + 90 min = 2:30", asked)
        for told in ("One o'clock.", "1 hour 30 minutes.\nAt 1:00 p.m."):
            self.assertIsNone(its.begins_elsewhere(self.now, asked, told))
        for told in ("", "1 hour 30 minutes.", "Three o'clock."):   # (and "0.4 at 11 30 whats": typed without a mark, 11:30 is theirs)
            self.assertEqual(its.begins_elsewhere(self.now, asked, told), ("1:00", "10:00 or 11:30"), told)

    def test_a_time_that_is_typed_without_a_mark(self):
        for said, at in (("0.4 at 11 30 whats my doubling time", [690]), ("at 4 30 it was 0.5", [270]), ("i did 3 at 10 20 more at noon", [0]), ("it is at 30 35 percent", []), ("heat it at 8 15 minutes", []),
                         ("at 11 30 cells are left", []), ("from 9 15 to 11 45", [555, 705]), ("run it at 5 10 times", [])):
            self.assertEqual(working._their_clocks(said), at, said)

    def test_numbers_that_are_no_time(self):
        for said in ("five to ten minutes at 65", "ten to twelve plates", "a quarter to a half", "twenty to one hundred", "5 to 10 of them"):
            self.assertIsNone(self.elsewhere("9:00 + 10 min = 9:10", said), said)


class TimesOfDay(unittest.TestCase):
    """Nothing guarded a time in an answer: "around twenty-two minutes past three", after a working that came to 3:37:30."""

    def off(self, text, *said, question=""):
        done = working.read(text, question)
        return [s for s in said if done.tells_another_time(s)]

    def test_another_time_than_it_came_to(self):
        cycles = "35 × 2.5 = 87.5 min = 1 h 27 min 30 s, 2:10 + 1 h 27 min 30 s = 3:37:30"
        self.assertEqual(self.off(cycles, "Around twenty-two minutes past three.", "At half past three.", "At 4:37."),
                         ["Around twenty-two minutes past three.", "At half past three.", "At 4:37."])
        self.assertEqual(self.off(cycles, "At 3:37.", "At three thirty-eight.", "Around twenty to four.", "Just before twenty to four.",
                                  "At twenty-two minutes to four.", "You began at ten past two, so at 3:37.", "In an hour and a half."), [])

    def test_the_same_time_in_other_words(self):
        for text, said in (("8:00 - 7 h = 1:00 AM", "Start it at 1 a.m."), ("23:50 + 30 min = 00:20", "At twenty past midnight."),
                           ("23:50 + 30 min = 00:20", "At twelve twenty, on January first."), ("6:00 + 16 h = 22:00", "Until ten at night."),
                           ("7 pm - 45 min = 6:15", "Leave at quarter past six."), ("14:10 + 87.5 min = 15:37:30", "At 3:37 p.m."),
                           ("11:50 AM + 20 min = 12:10 PM", "At ten past noon."), ("4:10 + 45 min = 4:55; it's 4:50 now", "Almost, five more minutes.")):
            self.assertEqual(self.off(text, said), [], text)

    def test_it_says_the_one_that_was_worked_out(self):
        """The sum is right, and the clock is read wrong, a second time too: Puck knows what it came to."""
        cycles = "35 × 2.5 = 87.5 min; 14:10 + 87.5 min = 15:37.5"
        for text, said, right in ((cycles, "At twenty-five past three.", "At 3:37."), (cycles.replace("7.5 min =", "7.5 ="), "At twenty-five past three.", "At 3:37."),
                                  ("2:10 + 1:27:30 = 3:37:30", "It finishes at twenty-five to four, at half past three.", "At 3:37."),
                                  ("2:10 + 1:27 = 3:37", "It finishes at twenty-five past three.", "It finishes at 3:37."),
                                  (cycles, "It'll be done around 3:22, so get lunch.", "It'll be done around 3:37, so get lunch."),
                                  ("8:00 - 7 h = 1:00 AM", "Start it at 2 a.m., not later.", "Start it at 1:00, not later."),
                                  ("8:00 - 7 h = 1:00 AM", "Start it at 2 a.m.", "Start it at 1:00."), ("23:50 + 30 min = 00:20", "At ten past midnight.", "At 12:20."),
                                  ("8:00 - 7 = 1:00", "Start it by two.", "Start it by 1:00."), ("9:00 + 2 h 15 min + 45 min = 12:00", "At eleven.", "At 12:00.")):
            with self.assertLogs("puck_server.working", "WARNING"):
                self.assertEqual(working.read(text).on_time(said), right)

    def test_a_time_of_day_in_words_and_what_a_length_is_for(self):
        """The model writes "noon minus 35 min", and then "twenty-five to twelve", twice (2026-12-31)."""
        for text, at in (("noon minus 35 min = 11:25", 685), ("4:00 minus 25 min walk = 3:35 latest to leave.", 215), ("7:30 PM minus 75 min = 6:15 PM", 375),
                         ("noon minus 1 hour drying minus 40 min pouring = 10:20", 620), ("4:15 - 10 min walk = 4:05; 4:05 - 45 min for slides = 3:20", 200),
                         ("11:20 plus 40 min = noon", 0), ("5:00 - 0:35 = 4:25", 265)):
            got = working.read(text)
            self.assertEqual((got.right_clocks[-1:], got.off), ([at], []), text)
        with self.assertLogs("puck_server.working", "WARNING"):
            self.assertEqual(working.read("noon minus 35 min = 11:25").on_time("Start at twenty-five to twelve."), "Start at 11:25.")
        with self.assertLogs("puck_server.working", "WARNING"):
            self.assertEqual(len(working.read("noon minus 35 min packing = 11:35").off), 1)

    def test_so_many_times_so_long_on_the_clock(self):
        """"11:52 + 15 + 3×5 = 12:37" was believed, and said (2026-12-31): the rinses are over at 12:22."""
        for text, at in (("11:52 + 15 + 3×5 = 12:22", 22), ("11:52 + 15 min + 3 rinses × 5 min = 12:22", 22), ("11:52 + (15 + 3 * 5) = 12:22", 22),
                         ("8:00 + 2 + 30 = 10:30", 630), ("2:10 + 35 × 2.5 = 3:37", 217), ("9:00 - 3 x 20 min = 8:00", 480)):
            got = working.read(text)
            self.assertEqual((got.right_clocks, got.off), ([at], []), text)
        for text in ("11:52 + 15 + 3×5 = 12:37", "2:10 + 1 h 27 = 3:22", "8:00 + 2 + 30 = 10:45", "11:52 + 15 min + 3 rinses × 5 min = 12:37"):
            with self.assertLogs("puck_server.working", "WARNING"):
                self.assertEqual(len(working.read(text).off), 1, text)

    def test_the_times_of_day_they_give(self):
        """"The imager is booked from 5 on" had no time in it, and a working that began at 5:00 was asked for twice."""
        for text, *clocks in (("it's 1 pm, the imager is booked from 5 on. latest i can start the gel?", 60, 300), ("It's five now, and the bus goes at 6.", 300, 360),
                              ("booked from five onwards", 300), ("I can only start after 4", 240), ("it has been running since 2, so when is it done", 120),
                              ("they open from 9 to 5.", 540, 300), ("the delivery comes between 2 and 4, and I must leave", 120, 240), ("its 3 already", 180), ("It's now four and the run ends at 5:30", 240, 330),
                              ("it's twenty past one now and the bus goes at 6", 80, 360), ("It's half past five right now", 330),
                              ("it is five", 300), ("It's twenty to one", 760 % 720), ("since half past two", 150), ("it's 1:30", 90)):
            self.assertEqual(working._their_clocks(text), clocks, text)
        for text in ("from 5 to 10 minutes", "after 5 minutes", "before 3 rounds", "it's 5 ml now", "from 5 on each plate", "it's 4 plates", "since 2 plates died",
                     "between 2 and 4 ml", "I have 6 now", "from 5 on ice", "it's 4.5 ml"):
            self.assertEqual(working._their_clocks(text), [], text)

    def test_the_lengths_they_give(self):
        for text, *minutes in (("the timer says 13 hours 30 left on the print", 810), ("shaker incubation is 2h25", 145), ("2 h 25 min", 145), ("13 h 30 left", 810),
                               ("the timer says 13:30 left", 810), ("half an hour", 30), ("an hour and a quarter", 75), ("40 minutes, and drying an hour", 40, 60),
                               ("three and a half hours", 210), ("90 min", 90), ("2.5 h", 150), ("13 hours and 30 minutes left", 810), ("5 hours 20% faster", 300),
                               ("1h", 60), ("it's 1:30", ), ("20 ml in 5 tubes", )):
            self.assertEqual(working._lengths_in(text), minutes, text)

    def test_a_time_that_their_own_numbers_make_is_not_put_right(self):
        """To leave at 5:20 was right, and Puck said 5:25: when they would be there if they left now (2026-12-31)."""
        shop = "It's a quarter to five, the shop closes at six, and it takes me 40 minutes to get there. When do I have to leave at the latest?"
        done = working.read("4:45 + 40 min = 5:25; shop closes at 6, so 35 min buffer.", shop)
        self.assertEqual(done.on_time("Leave by 5:20 at the latest."), "Leave by 5:20 at the latest.")
        self.assertEqual(done.at_odds("Leave by 5:20 at the latest."), ("5:25", "5:20"))
        self.assertIsNone(done.at_odds("Leave by 5:25."))
        with self.assertLogs("puck_server.working", "WARNING"):   # (nothing they said makes that)
            self.assertEqual(done.on_time("Leave by 5:35."), "Leave by 5:25.")
        both = "Pouring takes 40 minutes, drying an hour and a quarter, and the plates go in at noon. When do I start?"
        self.assertEqual(working.read("12:00 - 40 min = 11:20", both).at_odds("Start at five past ten."), ("11:20", "10:05"))   # (both together)

    def test_but_not_what_it_isnt_sure_of(self):
        for text, said in ((cycles := "2:10 + 1 h 27 min 30 s = 3:37:30", "From ten past two to 3:25."), (cycles, "Around twenty to four."), (cycles, "In an hour and a half."),
                           ("it began at 2:10, so = 3:37", "At 3:22."), ("16 * 2 = 32", "At 3:22.")):
            self.assertEqual(working.read(text).on_time(said), said)

    def test_a_length_of_time(self):
        """In any unit the numbers alone may be meant in: 300 ml at 0.85 ml a minute are 353 minutes, and 5.9 hours."""
        for text in ("300 / 0.85 = 353 min = 5 h 53 min", "300 ml / 0.85 ml/min = 353 min", "300 / 0.85 = 5.9 h", "3 × 50 min = 150 min = 2.5 h",
                     "5000 / 385 = 12.99 days", "60 days × 24 = 1440 h", "2 weeks = 14 days", "5h 53m = 353 min", "1 h 30 min + 45 min = 2 h 15 min",
                     "65 cm × 60 days = 3900 cm = 39 m", "half of 3 h = 1.5 h", "24 h / 40 min = 36 doublings", "step 2 = 5 min", "10-15 min = 12 min"):
            self.assertEqual(working.read(text).off, [], text)
        for text, off in (("300 / 0.85 = 255 min = 4 h 15 min", "300 / 0.85 = 255 min"), ("353 min = 6 h 53 min", "353 min = 6 h 53 min"),
                          ("5000 / 385 = 11.5 days", "5000 / 385 = 11.5 days"), ("1 h 30 min + 45 min = 2 h 45 min", "1 h 30 min + 45 min = 2 h 45 min")):
            with self.assertLogs("puck_server.working", "WARNING"):
                self.assertEqual(working.read(text).off, [off])

    def test_from_one_to_another_is_no_sum(self):
        self.assertEqual(working.read("10-15 ml = 12 ml").off, [])
        with self.assertLogs("puck_server.working", "WARNING"):
            self.assertEqual(working.read("3*81=243; 243-212=35 free spots").off, ["243-212 = 35 free spots"])

    def test_it_goes_on_from_the_last_result(self):
        """"16 + 2 = 18 reactions, plus 1 extra = 19" was taken for a sum of its own, 1 = 19, and the right answer held back."""
        for text, values in (("16 + 2 = 18 reactions, plus 1 extra = 19. 19 × 20 µL = 380 µL.", [18, 19, 380]),
                             ("16 + 2 = 18 reactions, 18 × 20 = 360 µl, + 10% = 396 µl", [18, 360, 396]), ("24 - 5 = 19, - 7 = 12", [19, 12]),
                             ("24 - 5 = 19, minus 7 = 12, times 2 = 24", [19, 12, 24]), ("18 × 20 = 360 µl, × 1.1 = 396 µl", [360, 396])):
            got = working.read(text)
            self.assertEqual(([s.value for s in got.steps], got.off), (values, []), text)
        self.assertEqual(working.read("16 + 2 = 18, plus 1 = 19").steps[-1].made_of, "(16 + 2) + 1")
        self.assertEqual(working.read("2:10 + 60 min = 3:10, + 27 min = 3:37").right_clocks, [190, 217])

    def test_and_what_doesnt_add_up_is_named(self):
        for text, off in (("16 + 2 = 18 reactions, plus 1 extra = 20. 20 × 20 µL = 400 µL.", "18 plus 1 extra = 20"),
                          ("10x at 1/50 = 10 µL. Correct.", "10x at 1/50 = 10 µL"), ("2:10 + 60 min = 3:10, + 27 min = 3:22", "3:10 + 27 min = 3:22")):
            with self.assertLogs("puck_server.working", "WARNING"):
                self.assertEqual(working.read(text).off[0], off)

    def test_a_time_that_doesnt_add_up(self):
        with self.assertLogs("puck_server.working", "WARNING"):
            self.assertEqual(self.off("9:20 + 2 h = 11:30", "It stops at half past eleven."), ["It stops at half past eleven."])

    def test_a_time_beside_a_working_without_any(self):
        self.assertEqual(self.off("16 * 2 = 32", "Come back at half past three."), [])


async def _each(*pieces):
    for piece in pieces:
        yield "text", piece
    yield "done", "stop"


class InAnAnswer(quick.Case):
    """The whole way: the box writes its working and an answer, and Puck says what it can stand behind."""

    async def asyncSetUp(self):
        self.bridge = FakeBridge()
        app = web.Application()
        app.router.add_post("/api/chat", self.bridge.chat)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.brain = TiinyBrain(types.SimpleNamespace(tiiny_url=str(self.server.make_url("")), tiiny_model="m"))
        self.addAsyncCleanup(self.brain.close)
        self.convo = Conversation()
        self.convo.briefing = "(the note)"
        # A working may begin at the time it is. (Run at another hour, two of these failed.)
        clock = mock.patch.object(tiiny_brain, "datetime", mock.Mock(wraps=datetime, now=lambda *a: datetime(2026, 12, 31, 17, 20)))
        clock.start()
        self.addCleanup(clock.stop)
        # (What Puck works out itself by now, two things that make a third and the like, is the model's here: this is about the model's working.)
        for its in (mock.patch.object(third, "answer", lambda text: ""), mock.patch.object(counting, "answer", lambda text: ""),
                    mock.patch.multiple(everyday, **dict.fromkeys(("how_many", "how_many_hold", "a_share", "in_all", "middle", "on_what_day"), lambda text: ""))):
            its.start()
            self.addCleanup(its.stop)

    async def ask(self, text, *pieces, reason="stop"):
        self.bridge.lines = [*(chunk(p) for p in pieces), chunk("", True, reason)]
        return [str(s) async for s in self.brain.reply(self.convo, text)]

    async def test_the_working_is_never_said_and_its_number_is(self):
        said = await self.ask("i want 2 ml in every well of three six-well plates plus ten percent spare, how much medium do i make",
                              "THI", "NK: 3 × 6 × 2 ml = 36 ml", ", 36 × 1.1 = 39.6 ml", "\n", "Make 39.6 ", "milliliters.")
        self.assertEqual(said, ["Make 39.6 milliliters."])
        self.assertEqual(self.convo.messages[-1]["content"], "Make 39.6 milliliters.", "nor is it in the conversation")

    async def test_a_tenth_of_what_they_have_in_percent(self):
        """Right, and refused twice over: a percentage divided was no sum that adds up, and nobody had given a ten (2027-01-01)."""
        for question, note, answer in (("stock is 85 percent glycerol i need a tenth of that", "85% / 10 = 8.5%", "8.5 percent glycerol."),
                                       ("my ethanol is 70 percent what's half of that", "70% / 2 = 35%", "35 percent."),
                                       ("i diluted my 70 percent ethanol one to one with water what is it now", "70% / 2 = 35%", "Thirty-five percent."),
                                       ("i have ten mils of 50 percent glycerol and add ten mils of water what percent is that", "50% × 10 / 20 = 25%", "25 percent."),
                                       ("how much isn't protein if 15 percent is", "100% - 15% = 85%", "85 percent isn't.")):
            self.convo.messages.clear()
            self.assertEqual(await self.ask(question, f"THINK: {note}\n", answer), [answer])
        self.convo.messages.clear()
        self.assertNotIn("0.85 percent.", await self.ask("stock is 85 percent glycerol i need a tenth of that", "THINK: 85% / 10 = 0.85%\n", "0.85 percent."))

    async def test_what_the_real_model_had_right(self):
        """Each of these it worked out right, and heard "I can't work that one out exactly" instead (2027-01-01)."""
        for question, note, answer in (
                ("i need 2 micrograms of plasmid at 250 nanograms per microliter how much is that", "2000 / 250 = 8 µL", "Eight microliters."),
                ("i need 2 micrograms of plasmid at 250 nanograms per mike how much is that", "2 µg = 2000 ng; 2000 / 250 = 8 µL", "Eight microliters."),
                ("quarter of a gram of agarose in 50 mils what percent", "0.25 g / 50 mL = 0.005 g/mL = 0.5%", "Half a percent."),
                ("quarter of a gram of agarose in 50 mils what percent", "0.25 / 50 = 0.005, times 100 = 0.5", "Half a percent."),
                ("a gram of agarose in 50 mils what percent is that", "1 g / 50 mL = 20 mg/mL = 2%", "That's two percent."),
                ("my yield went from 40 micrograms to 50 micrograms how many percent more is that", "(50-40)/40 * 100 = 25", "Twenty-five percent more."),
                ("my callus went from half a gram to 2 grams what percent increase is that", "(2-0.5)/0.5 = 3 = 300%", "300 percent."),
                ("the plate lost 2 of its 25 grams overnight what percent is that", "2/25 = 0.08, so 8 percent.", "Eight percent."),
                ("3 of 40 colonies are blue what percentage is white", "37 white out of 40 total. [= 37 / 40 * 100] percent.", "Ninety-two and a half percent."),
                ("if i take 20 microliters of a 50 millimolar stock into 10 mils is that one millimolar", "50 mM * 20 / 10000 = 0.1 mM", "No, that's 0.1 millimolar.")):
            self.convo.messages.clear()
            self.assertEqual(await self.ask(question, f"THINK: {note}\n", answer), [answer], question)
        for question, note, answer in (
                ("a gram of agarose in 50 mils what percent is that", "1 g / 50 mL = 20 mg/mL = 20%", "That's twenty percent."),
                ("my yield went from 40 micrograms to 50 micrograms how many percent more is that", "(50-40)/50 * 100 = 20", "Twenty percent more."),
                ("my yield went from 40 micrograms to 50 micrograms how many percent more is that", "50/40 = 1.25", "125 percent more.")):
            self.convo.messages.clear()
            self.assertNotIn(answer, await self.ask(question, f"THINK: {note}\n", answer), question)

    async def test_moles_of_theirs_are_said(self):
        """No amount in moles was vouched for by a sum: a molar mass out of the model's memory may be in it. In a volume at a strength there is none."""
        for question, note, answer in (("how many millimoles are in 5 mils of 200 millimolar", "5 mL * 200 mM = 1 mmol", "One millimole."),
                                       ("how many millimoles are in 5 mils of 200 millimolar", "5 * 200 = 1000 micromoles = 1 millimole", "One millimole."),
                                       ("how many nanomoles of primer are in 20 microliters of 100 micromolar", "20 * 100 / 1000 = 2", "Two nanomoles.")):
            self.convo.messages.clear()
            self.assertEqual(await self.ask(question, f"THINK: {note}\n", answer), [answer], question)
        # (the table has 58.44 as well, and then it is no number out of a memory)
        self.assertEqual(await self.ask("how many millimoles is 5 grams of sodium chloride", "THINK: 5 / 58.44 = 0.0856 mol = 85.6 mmol\n", "85.6 millimoles."), ["85.6 millimoles."])
        for question, note, answer in (("how many picomoles are in 3 microliters of 10 micromolar", "3 µL * 10 µM = 30 nmol", "Thirty nanomoles."),
                                       ("how many millimoles is 5 grams of sodium chloride", "5 / 36.5 = 0.137 mol = 137 mmol", "137 millimoles."),
                                       ("how many millimoles is 5 grams of magnesium chloride", "5 / 95.21 = 0.0525 mol = 52.5 mmol", "52.5 millimoles.")):
            self.convo.messages.clear()
            self.assertNotIn(answer, await self.ask(question, f"THINK: {note}\n", answer), question)

    async def test_an_amount_of_theirs_that_its_working_leaves_out(self):
        """It took 1 milliliter for their 10, and said yes. Asked once more, and then not said."""
        asked = "i take 20 microliters out of the 50 millimolar stock and top it up to 10 mils in the falcon is that one millimolar"
        wrong, right = ["THINK: 50 mM * 20 µL / 1000 µL = 1 mM\n", "Yes, that's exactly one millimolar."], ["THINK: 50 mM * 20 µL / 10000 µL = 0.1 mM\n", "No, that's 0.1 millimolar."]
        self.assertEqual(await self.in_turn(asked, wrong, right), ["No, that's 0.1 millimolar."])
        self.convo.messages.clear()
        self.assertEqual(await self.in_turn(asked, wrong, wrong), [CANT_GUESS])
        self.convo.messages.clear()
        self.assertEqual(await self.ask("there's 5 mils of 10x in the bottle and i pour 45 mils of water on top is that 1x", "THINK: 10 * 5 / 50 = 1\n", "Yes, that's 1x."), ["Yes, that's 1x."])

    async def test_two_amounts_that_are_not_in_the_same_unit(self):
        """30 milliliters at 250 microliters a minute took "about seven seconds", three times out of three; and the numbers do add up (2027-01-01)."""
        pump, tubes = "i pump 250 mikes a minute how long for 30 mils", "i have one and a half mils and tubes for 50 mikes, how many can i fill"
        for asked, note, wrong, text, right in ((pump, "30 / 250 = 0.12 minutes = 7.2 seconds", "About seven seconds.", "30000 / 250 = 120 minutes", "Two hours."),
                                                (tubes, "1.5 / 50 = 0.03", "You can fill 0.03 tubes.", "1500 / 50 = 30", "Thirty tubes.")):
            self.convo.messages.clear()
            self.assertEqual(await self.in_turn(asked, [f"THINK: {note}\n", wrong], [f"THINK: {text}\n", right]), [right], asked)
            self.assertIn("are not in the same unit", self.bridge.requests[-1]["messages"][-1]["content"])
            self.convo.messages.clear()
            self.assertEqual(await self.in_turn(asked, [f"THINK: {note}\n", wrong], [f"THINK: {note}\n", wrong]), [CANT_GUESS], asked)
            await self.at_once(asked, text, right)
        await self.at_once(pump, "30 / 0.25 = 120 min", "Two hours.")
        await self.at_once(pump, "30 / 250 = 120 min", "Two hours.")   # (in its head: that is what it comes to)
        for note, wrong in (("30000 / 250 = 120 seconds = 2 minutes", "Two minutes."), ("30 / 0.25 = 120 s", "120 seconds.")):   # (so much a minute)
            self.convo.messages.clear()
            self.assertEqual(await self.in_turn(pump, [f"THINK: {note}\n", wrong], ["THINK: 30000 / 250 = 120 minutes\n", "Two hours."]), ["Two hours."], note)
        await self.at_once("it grows 2 centimeters a day, how long for 30 centimeters", "30 / 2 = 15 days", "Fifteen days.")

    async def test_a_dilution_that_its_working_leaves_out(self):
        """"1200 CFU per milliliter", of a one to a thousand. Asked for once more, and then believed: it may not matter."""
        cells, tubes = "i counted 120 cells per mil in the one to a thousand, how many are in my 5 mils of stock", "i made a one to ten and it's 60 mils how many tubes of 3 mils is that"
        self.assertEqual(await self.in_turn(cells, ["THINK: 120 × 5 = 600\n", "600 cells."], ["THINK: 120 × 1000 × 5 = 600000\n", "600,000 cells."]), ["600,000 cells."])
        self.assertIn("leaves out the 1 to 1000 dilution", self.bridge.requests[-1]["messages"][-1]["content"])
        self.convo.messages.clear()
        self.assertEqual(await self.in_turn(tubes, ["THINK: 60 / 3 = 20\n", "Twenty tubes."], ["THINK: 60 / 3 = 20\n", "Twenty tubes."]), ["Twenty tubes."])
        await self.at_once(cells, "120 × 1000 × 5 = 600000", "600,000 cells.")
        blue = "96 cells in 4 big squares after a one to two with trypan blue how many per mil"
        self.convo.messages.clear()
        self.assertEqual(await self.in_turn(blue, ["THINK: 96 / 4 = 24; 24 × 10⁴ = 2.4 × 10⁵ cells/mL\n", "240,000 cells per milliliter."],
                                            ["THINK: 96 / 4 = 24; 24 × 2 × 10⁴ = 4.8 × 10⁵ cells/mL\n", "480,000 cells per milliliter."]), ["480,000 cells per milliliter."])

    async def test_what_the_model_is_shown_has_its_units_in_full(self):
        """A mil was a thousandth of an inch to it, and a mike a micrometer: "35 micrometers", for 0.035 milliliters (2027-01-01)."""
        self.assertEqual(await self.ask("how many mikes are 0.035 mils", "35 micrometers."), [convert.answer("how many microliters are 0.035 milliliters")])
        for asked, shown in (("i pump 250 mikes a minute how long for 30 mils", "i pump 250 microliters a minute how long for 30 milliliters"), ("is a 6 mil plastic sheet enough", "is a 6 mil plastic sheet enough"),
                             ("how do i wash 0.5 mike latex beads", "how do i wash 0.5 mike latex beads"), ("do i add 20 mikes glass milk", "do i add 20 microliters glass milk"), ("does mike have 5 mikes of it", "does mike have 5 microliters of it")):
            self.assertEqual(quickparse.in_full(asked), shown)
            self.convo.messages.clear()
            await self.ask(asked, "Yes.")
            self.assertEqual(self.bridge.requests[-1]["messages"][-1]["content"], shown)
            self.assertEqual(self.convo.messages[-2]["content"], asked, "what they said stays as they said it")

    async def test_about_so_much_is_what_it_was_rounded_from(self):
        """0.5 grams at 1.2 percent are 41.7 milliliters, and "about 42" was held back: that isn't 1.2 percent any more (2027-01-01)."""
        gel = "i want a 1.2 percent gel but i only have 0.5 grams of agarose how many mils can i make"
        await self.at_once(gel, "0.5 g / 1.2 g per 100 mL = 41.7 mL", "About 42 milliliters.")
        await self.instead(gel, "0.5 g / 1.2 g per 100 mL = 41.7 mL", "About 48 milliliters.")

    async def test_a_sum_for_puck_is_not_asked_for_again(self):
        """It was, for its numbers, and what came the second time was a thousand times too much: "About 11,303,946 rpm." (the real model, 2027-01-01)."""
        said = await self.in_turn("how many plates do i get from 480 mils at 22 mils each", ["THINK: volume by volume.\n", "About [= 480 / 22] plates."])
        self.assertEqual(said, ["About 21.82 plates."])
        self.convo.messages.clear()
        self.assertEqual(await self.ask("what rpm is 12000 g with an 8.4 centimeter rotor", "About 11,303,946 rpm."), ["About 11,300 rpm."])
        self.assertEqual(await self.ask("if i put 10 mils of 96 percent sulfuric acid into 90 mils of water is that 9.6 percent", "No."),
                         ["Yes, that's 9.6 percent. Acid into water, slowly, and never the other way round."])

    async def test_its_working_is_nothing_to_search_for(self):
        """Asked for search words it worked the sum out again, and "THINK: 37/40 = 92.5% white" was searched for on the web; and how many in a hundred
        two numbers of theirs are, no page can know (the real model, 2027-01-01)."""
        self.brain.web = types.SimpleNamespace(search=mock.AsyncMock(return_value=[]), close=mock.AsyncMock(), enabled=True)
        asked = "3 of 40 colonies are blue what percentage is that"
        said = await self.in_turn(asked, ["THINK: 37/40 = 92.5%\n", "92.5 percent."])
        self.assertEqual(said, [CANT_GUESS])
        for words, query in ((["THINK: 50 mg/L is usual.\n\n92"], ""), (["THINK: for plates.\n", "SEARCH: kanamycin ", "selection tobacco"], "kanamycin selection tobacco"),
                             (["SEARCH: kanamycin selection"], "kanamycin selection")):
            self.convo.messages[:] = [{"role": "user", "content": "how much kanamycin selection for tobacco"}]
            with self.subTest(words=words), mock.patch.object(self.brain, "_stream", lambda *a, **kw: _each(*words)):
                self.assertEqual(await self.brain._search_words(self.convo), query)
        self.brain.web.search.assert_not_called()

    async def test_what_is_left_of_theirs(self):
        """1.5 percent of 300 milliliters is an amount it may say, and so is what they have less that."""
        for answer in ("Yes, you need four and a half grams, so you have half a gram to spare.", "Yes, you need 4.5 grams, leaving 0.5 grams."):
            self.convo.messages.clear()
            said = await self.ask("do i have enough agarose for six 50 ml gels at 1.5 percent if there's 5 grams in the jar",
                                  "THINK: 6 × 50 ml = 300 ml; 300 × 1.5 / 100 = 4.5 g needed\n", answer)
            self.assertEqual(said, [answer])

    async def test_nor_what_is_left_after_a_strength_out_of_its_memory(self):
        said = await self.ask("I have 25 milligrams of kanamycin, is that enough for 40 milliliters?",
                              "THINK: 40 × 0.05 = 2 mg\n", "Yes, you'll have 23 milligrams left.")
        self.assertNotIn("Yes, you'll have 23 milligrams left.", said)

    async def test_nor_where_some_number_of_their_bench_is_the_same(self):
        """Found by a test that was run where the real notebook could be read: the 50 in the file about the bench, which Puck reads before every answer, vouched for 50 milligrams per liter."""
        with mock.patch("puck_server.lab.read", lambda: "Dye: 10 parts to 50 of sample.\nWe have 50 ml tubes."):
            said = await self.ask("I have 25 milligrams of kanamycin, is that enough for 40 milliliters?", "THINK: 40 × 0.05 = 2 mg\n", "Yes, you'll have 23 milligrams left.")
        self.assertNotIn("Yes, you'll have 23 milligrams left.", said)
        with mock.patch("puck_server.lab.read", lambda: "Kanamycin: 50 mg/L"):
            self.convo.messages.clear()
            said = await self.ask("I have 25 milligrams of kanamycin, is that enough for 40 milliliters?", "THINK: 40 × 0.05 = 2 mg\n", "Yes, you'll have 23 milligrams left.")
        self.assertEqual(said, ["Yes, you'll have 23 milligrams left."])

    async def test_a_strength_out_of_its_memory_is_still_not_said(self):
        for note, answer in (("100 × 0.1 = 10 mg", "Use 10 milligrams."), ("100 mL × 100 mg/L = 10 mg", "Use 10 milligrams.")):
            self.convo.messages.clear()
            said = await self.ask("How much ampicillin for 100 milliliters?", f"THINK: {note}\n{answer}")
            self.assertNotIn(answer, said, note)

    async def test_an_answer_out_of_wrong_working_is_not_said(self):
        said = await self.ask("froze 24 tubes, used 5 on monday and 7 on tuesday. how many have i got",
                              "THINK: 24 - 5 - 7 = 13\nYou have thirteen tubes left.")
        self.assertEqual(said, [CANT_GUESS])

    async def test_a_sum_in_the_answer_made_of_a_result(self):
        said = await self.ask("i want 2 ml in every well of three six-well plates plus ten percent spare, how much medium do i make",
                              "THINK: 3 × 6 × 2 ml = 36 ml\nMake [= 36 * 1.1] milliliters.")
        self.assertEqual(said, ["Make 39.6 milliliters."])

    async def test_a_number_on_the_side_that_nobody_can_vouch_for(self):
        """The answer is complete without it: it stands, and nothing is said about guessing."""
        said = await self.ask("Does a litre of ethanol weigh more than a litre of water?",
                              "No, it's lighter. ", "A litre of it weighs around 789 grams.")
        self.assertEqual(said, ["No, it's lighter."])

    async def in_turn(self, text, *replies):
        """One reply of the box after the other."""
        left = [[*(chunk(p) for p in pieces), chunk("", True, "stop")] for pieces in replies]

        async def next_one(messages, *a, **kw):
            self.bridge.lines = left.pop(0) if left else [chunk("", True, "stop")]
            async for piece in stream(messages, *a, **kw):
                yield piece
        stream, self.brain._stream = self.brain._stream, next_one
        try:
            said = [str(s) async for s in self.brain.reply(self.convo, text)]
        finally:
            self.brain._stream = stream
        self.assertEqual(left, [], "asked for less often than that")
        return said

    async def test_a_clock_read_wrong_is_put_right(self):
        said = await self.ask("35 cycles at two and a half minutes each, started at ten past two, when is it finished",
                              "THINK: 35 × 2.5 = 87.5 min, 2:10 + 87.5 min = 3:37:30\n", "Around twenty-two minutes past three.")
        self.assertEqual(said, ["Around 3:37."])
        self.assertEqual(self.convo.messages[-1]["content"], "Around 3:37.")

    async def test_two_times_that_could_both_be_right_are_worked_out_again(self):
        asked = "It's a quarter to five, the shop closes at six, and it takes me 40 minutes to get there. When do I have to leave?"
        first = "THINK: 4:45 + 40 min = 5:25; shop closes at 6.\n"
        said = await self.in_turn(asked, [first, "Leave by 5:20 at the latest."], ["THINK: 6:00 - 40 min = 5:20\n", "Leave by 5:20 at the latest."])
        self.assertEqual(said, ["Leave by 5:20 at the latest."])
        self.assertEqual(self.bridge.requests[-1]["messages"][-1]["content"],
                         handback.ONE_OF_THEM.format(worked="5:25", said="5:20", think=handback.THINK))
        self.convo.messages.clear()   # (and neither of them, when it can't decide)
        self.assertEqual(await self.in_turn(asked, [first, "Leave by 5:20."], [first, "Leave by 5:20."]), [CANT_GUESS])

    async def test_an_answer_that_isnt_what_it_came_to_is_asked_for_again(self):
        working_line = "THINK: 24 - 5 - 7 = 12 ml\n"
        said = await self.in_turn("I had 24 ml, used 5 ml and 7 ml, how much is left?", [working_line, "You have 13 milliliters left."],
                                  ["12 milliliters."])
        self.assertEqual(said, ["12 milliliters."])
        again = self.bridge.requests[-1]["messages"]
        self.assertEqual([m["content"] for m in again[-2:]], [working_line + "You have 13 milliliters left.", handback.AS_IT_CAME_OUT])
        self.assertNotIn("THINK", " ".join(m["content"] for m in self.convo.messages))

    async def test_a_verdict_behind_a_working_that_is_off_is_worked_out_again(self):
        """There is no number in "Yes, that's exactly right." to hold against anything. It takes 5 microliters."""
        asked = "I put 10 microliters of 10x buffer into a 50 microliter reaction, was that right?"
        first = "THINK: 10x at 1/50 = 10 µL. Correct.\n"
        said = await self.in_turn(asked, [first, "Yes, that's ", "exactly right."],
                                  ["THINK: 50 / 10 = 5 µL; they put 10, so ", "double.\n", "No, that's double strength. ", "You need 5 microliters."])
        self.assertEqual(said, ["No, that's double strength.", "You need 5 microliters."])
        again = [m["content"] for m in self.bridge.requests[-1]["messages"][-2:]]
        self.assertEqual(again, [first + "Yes, that's exactly right.",
                                 handback.WORKED_OUT_AGAIN.format(step="10x at 1/50 = 10 µL", think=handback.THINK)])
        self.assertEqual(self.convo.messages[-1]["content"], "No, that's double strength. You need 5 microliters.")

    async def test_one_that_begins_at_another_time_than_theirs(self):
        """Asked once more, and then believed: it may be right after all."""
        asked = "its twenty to one in the afternoon, the timer says 13 hours 30 left and I go at 4, when does it finish"
        first = "THINK: 13:00 + 13.5 h = 2:30 am\n"
        said = await self.in_turn(asked, [first, "At half past two."], ["THINK: 12:40 pm + 13.5 h = 2:10 am\n", "Ten past two tomorrow morning."])
        self.assertEqual(said, ["Ten past two tomorrow morning."])
        self.assertEqual(self.bridge.requests[-1]["messages"][-1]["content"],
                         handback.BEGINS_ELSEWHERE.format(at="13:00", theirs="4:00 or 12:40", think=handback.THINK))
        self.convo.messages.clear()
        self.assertEqual(await self.in_turn(asked, [first, "At half past two."], [first, "At half past two."]), ["At half past two."])

    async def test_one_that_goes_on_from_what_puck_said(self):
        self.convo.messages += [{"role": "user", "content": "the gel went on at 10 and takes 3 hours when is it over"}, {"role": "assistant", "content": "One o'clock."}]
        self.assertEqual(await self.in_turn("and then 90 minutes of staining, when's that over", ["THINK: 1:00 + 90 min = 2:30\n", "Two thirty."]), ["Two thirty."])

    async def test_and_when_only_the_beginning_is_off_it_is_put_right_at_once(self):
        """One time of day is theirs, and the length is theirs: asked once more it would begin at one again (one time in three)."""
        asked = "its twenty to one in the afternoon and the timer says 13 hours 30 left, when does it finish"
        for first, answer, right in (("13:00 + 13.5 h = 2:30 am", "At half past two in the morning.", "At 2:10."),
                                     ("13:00 + 13:30 = 02:30 next day", "It'll be done at 2:30.", "It'll be done at 2:10."),
                                     ("12:40 + 13.5 h = 2:10 am", "At ten past two.", "At ten past two.")):
            self.convo.messages.clear()
            self.assertEqual(await self.in_turn(asked, [f"THINK: {first}\n", answer]), [right])
        self.convo.messages.clear()   # (a length that isn't theirs: something else is wrong with it)
        again = ["THINK: 12:40 + 13.5 h = 2:10\n", "At ten past two."]
        self.assertEqual(await self.in_turn(asked, ["THINK: 13:00 + 3 h = 16:00\n", "At four."], again), ["At ten past two."])

    async def test_what_a_length_is_made_of_in_brackets(self):
        asked = "put the seeds in the sterilant at 11:52, they get 15 min then three rinses of 5 min each. when am i free"
        self.assertEqual(await self.in_turn(asked, ["THINK: 11:52 + 15 + 3×5 = 12:37\n", "At twelve thirty-seven."],
                                            ["THINK: 11:52 + 15 min = 12:07; 12:07 + 15 min (3×5) = 12:22\n", "At twelve twenty-two."]), ["At twelve twenty-two."])
        for text, right in (("2:10 (start) + 35 min = 2:45", [165.0]), ("11:52 + (15 + 15) min = 12:22", [22.0]), ("9:00 + 20 min (wash) + 1 h (spin) = 10:20", [620.0])):
            self.assertEqual((working.read(text).right_clocks, working.read(text).off), (right, []), text)

    async def test_the_same_wrong_clock_twice(self):
        """It was told that this step is off, and wrote it again: then the calculator's own time counts (2026-12-31)."""
        asked = "The plates have to be dry by noon. Pouring takes 40 minutes and drying an hour. When do I have to start?"
        wrote = "THINK: noon minus 1 hour drying minus 40 minutes pouring = 10:40.\n\n"
        for answer, said in (("At ten forty.", ["At 10:20."]), ("Start pouring at 10:40.", ["Start pouring at 10:20."]), ("You have to begin at ten forty", ["You have to begin at 10:20."])):
            self.convo.messages.clear()
            self.assertEqual(await self.in_turn(asked, [wrote, "At ten forty."], [wrote, answer]), said)
        for wrote, answer in ((wrote, "In an hour or so."), ("THINK: noon - 1 - 40 = 10:40.\n", "At ten forty."),   # (nothing to put right; no unit: no telling)
                              ("THINK: 12:00 - 1 h 40 min = 10:40; 10:40 - 10 min = 10:15.\n", "At a quarter past ten.")):   # (off in two places)
            self.convo.messages.clear()
            self.assertEqual(await self.in_turn(asked, [wrote, answer], [wrote, answer]), [CANT_GUESS], wrote)

    async def test_when_is_answered_with_a_time(self):
        asked = "It's a quarter to five, the shop closes at six, and it takes me 40 minutes to get there. When do I have to leave at the latest?"
        first = "THINK: 6:00 - 40 min = 5:20; it's 4:45 now, so 35 min to spare.\n"
        self.assertEqual(await self.in_turn(asked, [first, "You can leave right now."], ["At 5:20."]), ["At 5:20."])
        self.assertEqual(self.bridge.requests[-1]["messages"][-1]["content"], handback.THE_TIME)
        self.convo.messages.clear()   # (and the new answer is held against the same working)
        self.assertEqual(await self.in_turn(asked, [first, "You can leave right now."], ["At 5:35."]), ["At 5:20."])
        self.convo.messages.clear()
        self.assertEqual(await self.in_turn(asked, [first, "You can leave now, with 35 minutes to spare."], ["By 5:20."]), ["By 5:20."])
        for answer in ("By twenty past five.", "In thirty-five minutes at the latest."):
            self.convo.messages.clear()
            self.assertEqual(await self.in_turn(asked, [first, answer]), [answer])
        self.convo.messages.clear()   # (nobody asks when)
        self.assertEqual(await self.in_turn("It's 4:45 and it takes 40 minutes. Do I make it by six?", ["THINK: 4:45 + 40 min = 5:25\n", "Yes, easily."]), ["Yes, easily."])

    async def test_a_time_they_gave_before_is_theirs(self):
        self.convo.messages += [{"role": "user", "content": "The gel went on at ten past two."}, {"role": "assistant", "content": "Noted."}]
        self.assertEqual(await self.in_turn("If it takes 1 h 27, do I make the 4 pm seminar?", ["THINK: 2:10 + 1 h 27 min = 3:37\n", "Yes, it's done at 3:37."]),
                         ["Yes, it's done at 3:37."])

    async def test_off_twice_is_no_answer(self):
        said = await self.in_turn("I put 10 microliters of 10x buffer into a 50 microliter reaction, was that right?",
                                  ["THINK: 10x at 1/50 = 10 µL. Correct.\n", "Yes, that's exactly right."],
                                  ["THINK: 50 / 10 = 10 µL. Correct.\n", "Yes, that's exactly right."])
        self.assertEqual(said, [CANT_GUESS])

    async def test_only_once(self):
        said = await self.in_turn("I had 24 ml, used 5 ml and 7 ml, how much is left?", ["THINK: 24 - 5 - 7 = 12 ml\n", "13 milliliters."],
                                  ["13 milliliters."])
        self.assertEqual(said, [CANT_GUESS])

    async def test_an_amount_that_isnt_what_it_came_to(self):
        said = await self.in_turn("Sixteen colonies plus two controls, 20 microliter reactions, one extra. How much master mix?",
                                  ["THINK: 16 + 2 + 1 = 19, 19 × 20 µl = 380 µl, add ~10% ≈ 418 µl\n", "About four hundred twenty microliters."],
                                  ["380 microliters."])
        self.assertEqual(said, ["380 microliters."])

    async def test_what_comes_after_the_first_sentence_still_comes(self):
        said = await self.ask("does 150 ml of medium do for 14 deep dishes at 12 ml?", "THINK: 14 × 12 = 168 ml\n", "No, you're 18 ",
                              "milliliters short. Make ", "another batch.")
        self.assertEqual(said, ["No, you're 18 milliliters short.", "Make another batch."])

    async def test_a_strength_out_of_its_memory_is_not_asked_for_again(self):
        """That is looked up, or not said: asking the model once more would only have it said again."""
        with self.assertLogs("puck_server.tiiny_brain", "WARNING"):
            await self.ask("How much ampicillin for 100 milliliters?", "THINK: 100 × 0.1 = 10 mg\nUse 10 milligrams.")
        self.assertNotIn(handback.AS_IT_CAME_OUT, [m["content"] for r in self.bridge.requests for m in r["messages"]])

    async def test_only_the_working_came(self):
        """Asked for the answer then, with the working in front of it: the box has all of it read."""
        self.bridge.lines = [chunk("THINK: 24 - 5 = 19"), chunk("", True, "stop")]
        [s async for s in self.brain.reply(self.convo, "24 tubes, used 5. how many left?")]
        first, second = self.bridge.requests[-2:]
        self.assertEqual(second["messages"][:-2], first["messages"])
        self.assertEqual([m["content"] for m in second["messages"][-2:]], ["THINK: 24 - 5 = 19", handback.AND_THE_ANSWER])

    async def at_once(self, asked, text, *sentences):
        """An answer that is right: said as it is, without asking the box a second time."""
        self.convo.messages.clear()
        self.assertEqual(await self.in_turn(asked, [f"THINK: {text}\n", " ".join(sentences)]), [*sentences], text)

    async def asked_again(self, asked, text, wrong, right, note=handback.AS_IT_CAME_OUT):
        self.convo.messages.clear()
        self.assertEqual(await self.in_turn(asked, [f"THINK: {text}\n", wrong], [right]), [right], text)
        self.assertEqual(self.bridge.requests[-1]["messages"][-1]["content"], note)

    async def instead(self, asked, text, answer, said=CANT_GUESS):
        """What is said when the box gives the same answer twice."""
        self.convo.messages.clear()
        self.assertEqual(await self.ask(asked, f"THINK: {text}\n", answer), [said], text)

    async def test_so_many_out_of_so_many(self):
        """"45 of 60 seeds came up": a sum vouches for no percentage, and the 75 that is right wasn't said (2027-01-01)."""
        seeds = "45 of 60 seeds came up, what percentage is that?"
        for text in ("45/60 = 75%", "45 / 60 × 100 = 75%", "45 / 60 = 0.75 = 75%", "45 / 60 = 0.75", "45 / 60 × 100 = 75"):
            await self.at_once(seeds, text, "75 percent.")
            await self.at_once(seeds, text, "Yes, 75 percent is good.")
        for asked, text, right in (
                ("33 of 48 seeds came up, what percentage is that?", "33 / 48 × 100 = 68.75%", "About 69 percent."),
                ("33 of 48 seeds came up, what percentage is that?", "33 / 48 = 68.75%", "68.75 percent."),
                ("i sowed 200 seeds and 20 didn't come up, what's my germination rate", "(200 - 20) / 200 = 90%", "90 percent."),
                ("i sowed 200 seeds and 20 didn't come up, what's my germination rate", "1 - 20/200 = 90%", "90 percent."),
                ("i got 97 colonies from 132 tubes, what percent is that", "97 / 132 × 100 = 73.5%", "73.5 percent."),
                ("45 of 100 seeds came up, what percent", "45 / 100 = 45%", "45 percent.")):
            await self.at_once(asked, text, right)
        await self.ask("i sowed 60 seeds on monday", "Noted.")
        self.assertEqual(await self.ask("45 of them came up, what percentage is that?", "THINK: 45/60 = 75%\n", "75 percent."), ["75 percent."])

    async def test_so_much_out_of_so_much(self):
        for asked, text, right in (
                ("i weighed 1.2 grams fresh and 0.15 dry what percent is dry weight", "0.15 / 1.2 * 100 = 12.5", "12.5 percent."),
                ("i weighed 1.2 grams fresh and 0.15 grams dry, what percent is that", "0.15 / 1.2 = 12.5%", "12.5 percent."),
                ("i started with 500 nanograms and got 320 back what's my recovery in percent", "320 / 500 × 100 = 64%", "64 percent."),
                ("i started with 480 nanograms and got 312 back what's my recovery", "312 / 480 = 0.65, so 65 percent.", "Sixty-five percent recovery."),
                ("i used 3 of my 300 milliliters, what percent is that", "3 / 300 = 0.01", "1 percent."),
                ("i used 20 of my 50 milliliters, what percent is left", "(50 - 20) / 50 = 60%", "60 percent.")):
            await self.at_once(asked, text, right)
        await self.instead("i started with 480 nanograms and got 312 back what's my recovery", "312 / 480 = 0.65, so 65 percent.", "Fifty-six percent recovery.")
        for asked, text, answer in (   # (a part of what it was mixed with isn't a part of the whole)
                ("i mixed 50 ml of ethanol with 100 ml of water, what percent is that", "50 / 100 = 50%", "50 percent."),
                ("5 grams of sucrose in 95 grams of water, what percent is that", "5 / 95 = 5.3%", "5.3 percent.")):
            await self.instead(asked, text, answer)

    async def test_what_they_need_without_its_unit(self):
        """"I need 130", of a bottle of 250 milliliters: what is short of it was refused (2027-01-01)."""
        half = "half of a 250 milliliter bottle is gone and i need {}, is there enough"
        await self.at_once(half.format(130), "250 / 2 = 125; 125 < 130, so not enough.", "No, you're five milliliters short.")
        await self.at_once(half.format(110), "250 / 2 = 125", "Yes, with 15 milliliters to spare.")
        await self.asked_again(half.format(130), "250 / 2 = 125", "Yes, that's enough.", "No, you're 5 milliliters short.")
        await self.instead(half.format(130), "250 / 2 = 125", "No, you're 15 milliliters short.")

    async def test_but_no_other_percentage(self):
        """What ethanol is by weight isn't one density by the other, and a percentage of things is no more than all of them."""
        for asked, text, answer in (
                ("my ethanol has a density of 0.818, what percent is it?", "0.818 / 0.786 = 104.1%", "104.1 percent."),
                ("60 of 45 seeds came up, what percentage is that?", "60 / 45 = 133%", "133 percent."),
                ("45 seeds came up, what percentage is that?", "45 / 60 = 75%", "75 percent.")):
            await self.instead(asked, text, answer)

    async def test_a_thousandfold_again(self):
        """"2 milligrams a mil" was 2 milligrams, and 1 milliliter: "Take 5 milliliters.", where 5 microliters are right (a third look, 2027-01-01). And a
        strength without its unit, and a unit left out of the working."""
        for asked, right, wrong in (
                ("i need 10 micrograms and it's at 2 milligrams a mil how much do i take", ("10 / 2 = 5 µl", "Take 5 microliters."), ("10 / 2 = 5 ml", "Take 5 milliliters.")),
                ("i need 10 micrograms and it's at 2 milligrams per mil how much do i take", ("10 / 2 = 5 µl", "Take 5 microliters."), ("10 / 2 = 5 ml", "Take 5 milliliters.")),
                ("stock is 50 milligrams per mil and i need 10 milligrams how much is that", ("10 / 50 = 0.2 ml", "0.2 milliliters."), ("10 / 50 = 0.2 µl", "0.2 microliters.")),
                ("i need 20 picomoles of primer and the tube is 10 micromolar how much do i take", ("20 / 10 = 2 µl", "Take 2 microliters."), ("20 / 10 = 2", "Take 2 milliliters.")),
                ("i need 20 picomoles of primer and the tube is 10 micromolar how much do i take", ("20 pmol / 10 µM = 2 µl", "Take 2 microliters."), ("20 pmol / 10 = 2 ml", "Take 2 milliliters.")),
                ("i've 22.5 nanomoles of oligo and want it at 100 micromolar how much water", ("22.5 / 100 × 1000 = 225 µl", "Add 225 microliters."), ("22.5 / 100 × 1000 = 225 ml", "Add 225 milliliters.")),
                ("i have 200000 cells per ml and want a million cells how much is that", ("1000000 / 200000 = 5 ml", "5 milliliters."), ("1000000 / 200000 = 5 µl", "5 microliters.")),
                ("i need 10 units and the enzyme is 20 units a microliter how much", ("10 / 20 = 0.5 µl", "0.5 microliters."), ("10 / 20 = 0.5 ml", "0.5 milliliters.")),
                ("i need 10 units and the enzyme is 20 u per ul how much", ("10 / 20 = 0.5 µl", "0.5 microliters."), ("10 / 20 = 0.5 ml", "0.5 milliliters.")),
                ("i need 2 micrograms of plasmid and mine is at 500", ("2000 / 500 = 4 µl", "4 microliters."), ("2000 / 500 = 4 ml", "4 milliliters.")),
                ("my dna is 250 and i want 1000 nanograms in the digest how much do i put in", ("1000 / 250 = 4 µl", "4 microliters."), ("1000 / 250 = 4", "4 milliliters.")),
                ("dna is at 120 i need 600 nanograms how many microliters", ("600 / 120 = 5 µl", "5 microliters."), ("600 / 120 = 5 ml", "5 milliliters.")),
                ("i need 20 picomoles of primer and it's at 10 how much do i take", ("20 / 10 = 2 µl", "Take 2 microliters."), ("20 / 10 = 2 ml", "Take 2 milliliters.")),
                ("i have a mil and a half for 6 tubes how much in each", ("1500 / 6 = 250 µl", "250 microliters each."), ("1500 / 6 = 250 ml", "250 milliliters each."))):
            self.convo.messages.clear()
            await self.at_once(asked, *right)
            self.convo.messages.clear()
            await self.instead(asked, *wrong)

    async def test_a_time_of_day_is_no_strength(self):
        """"At 1 pm." was one picomolar, which nobody had said: "I couldn't check this." (a third look, 2027-01-01)."""
        for said in ("At 1 pm.", "1 pm.", "It's done at 1 pm.", "At 1 PM.", "At 1:00 pm.", "Around 1 pm.", "At one pm.", "At one p.m.", "It'll be done by 1 pm.", "At one."):
            self.convo.messages.clear()
            await self.at_once("the gel needs 4 hours and it's 9 now when is it done", "9:00 + 4 h = 13:00", said)
        for said in ("You need 1 pm of it.", "That's 1 pM."):
            self.assertTrue(quickparse.lab_quantities(said), said)

    async def test_what_eight_flasks_take_it_may_work_out_in_its_head(self):
        await self.at_once("i have 100 mils of media and 8 flasks of 12 mils is that enough", "100 - 96 = 4 ml", "Yes, 4 milliliters to spare.")

    async def test_so_much_for_each_kilo(self):
        """10 mg per kg was taken for 10 mg that they have: a mouse got 0.25 grams, and the 0.25 milligrams weren't said (2027-01-01)."""
        mouse = "The dose is 10 mg per kg and the mouse weighs 25 grams. How much does it get?"
        for text in ("10 × 0.025 = 0.25 mg", "10 mg/kg × 0.025 kg = 0.25 mg", "25 g = 0.025 kg; 10 × 0.025 = 0.25 mg"):
            await self.at_once(mouse, text, "0.25 milligrams.")
        for text, answer in (("10 × 0.025 = 0.25 g", "0.25 grams."), ("10 × 25 = 250 mg", "250 milligrams.")):
            await self.instead(mouse, text, answer)

    async def test_a_thousand_times_too_much(self):
        """"20 pmol / 10 µM = 2 ml" was right by its numbers, and said: it is 2 microliters (a second review, 2027-01-01)."""
        primer, oligo = "i need 20 picomoles of primer and the tube is 10 micromolar how much do i take", "i've 22.5 nanomoles of oligo and want it at 100 micromolar how much water"
        for asked, text, answer in (
                (primer, "20 pmol / 10 µM = 2 ml", "Take 2 milliliters."), (primer, "20 pmol / 10 uM = 2 ml", "Take 2 milliliters."), (primer, "20 / 10 = 2 ml", "Take 2 milliliters."),
                (oligo, "22.5 nmol / 100 µM = 0.225 µl", "Add 0.225 microliters."), ("i need 500 nanograms and it's at 0.25 micrograms per microliter", "500 / 0.25 = 2000 µl", "2000 microliters."),
                ("i put 5 mils of 10 millimolar into 500 mils of my buffer what strength is that then", "10 × 5 / 500 = 0.1 µM", "0.1 micromolar.")):
            await self.instead(asked, text, answer)
        for asked, text, answer in (
                (primer, "20 pmol / 10 µM = 2 µl", "Take 2 microliters."), (primer, "20 / 10 = 2 µl", "Take 2 microliters."), (oligo, "22.5 nmol / 100 µM = 225 µl", "Add 225 microliters."),
                ("i need 500 nanograms and it's at 250 nanograms per microliter", "500 / 250 = 2 µl", "2 microliters."),
                ("i need 2 micrograms and it's at 500 nanograms per microliter", "2000 / 500 = 4 µl", "4 microliters."),
                ("i need 2 micrograms and it's at 500 nanograms per microliter", "2 / 500 = 0.004 ml", "4 microliters."),
                ("i put 5 mils of 10 millimolar into 500 mils of my buffer what strength is that then", "10 × 5 / 500 = 0.1 mM", "0.1 millimolar.")):
            await self.at_once(asked, text, answer)

    async def test_a_yes_against_its_own_working(self):
        """"Is 2 grams in 50 mils a two percent gel", and "= 4%", and "Yes." (a second review, 2027-01-01). Asked once more; and for a second yes, what
        Puck's own sum came to is said."""
        for asked, text, wrong, right, in_the_end in (
                ("is 2 grams in 50 mils a two percent gel", "2 / 50 = 0.04 = 4%", "Yes, a 2 percent gel.", "No, that's four percent.", "It comes to 4 percent."),
                ("i added 3 grams to 250 mils is that 1.5 percent", "3 / 250 = 0.012 = 1.2%", "Yes, that's 1.5 percent.", "No, that's 1.2 percent.", "It comes to 1.2 percent."),
                ("i pipetted 2000 microliters is that one milliliter", "2000 µl = 2 ml", "Yes, that's one milliliter.", "No, that's two milliliters.", "It comes to 2 milliliters."),
                ("is 25 cycles at 3 minutes an hour", "25 × 3 = 75 min", "Yes, an hour.", "No, that's 75 minutes.", "It comes to 75 minutes.")):
            await self.asked_again(asked, text, wrong, right)
            await self.at_once(asked, text, right)
            await self.instead(asked, text, wrong, in_the_end)
        for asked, text, right in (
                # ("It comes to 2,700." it said of this one, three times out of three, with the answer put right that was right: the real model, 2027-01-01)
                ("is 30 cycles of 90 seconds under an hour", "30 * 90 = 2700 seconds = 45 minutes.", "Yes, that's forty-five minutes."), ("is 30 cycles of 90 seconds under an hour", "30 * 90 = 2700 seconds = 45 minutes.", "Yes."),
                ("are 12 tubes of 1.5 mils more than 15 mils", "12 * 1.5 = 18 ml", "Yes, 18 milliliters."),
                ("i added 3 grams to 200 mils is that 1.5 percent right", "3 / 200 = 0.015 = 1.5%", "Yes, that's 1.5 percent."),
                ("i weighed 0.9 grams of agarose for 60 mils is that one and a half percent", "0.9 / 60 = 0.015", "Yes, that's exactly one and a half percent."),
                ("i added 3 grams to 200 mils is that 1.5 percent right", "200 × 0.015 = 3 g", "Yes, that's 1.5 percent."),
                ("i pipetted 2000 microliters is that two milliliters", "2000 µl = 2 ml", "Yes, two milliliters."),
                ("is 20 cycles at 3 minutes an hour", "20 × 3 = 60 min", "Yes, an hour."),
                ("is it okay to leave 3 tubes of 50 mils out for 2 hours", "3 × 50 = 150 ml", "Yes, that's fine.")):
            await self.at_once(asked, text, right)

    async def test_so_many_of_them_so_much_each(self):
        """"12 plates, 25 ml each = 300 ml": the 25 were held against the 300, and the answer wasn't said (a second review, 2027-01-01)."""
        plates = "i'm pouring twelve plates at twenty five mils is one bottle of five hundred enough"
        await self.at_once(plates, "12 plates, 25 ml each = 300 ml; 500 - 300 = 200 ml left", "Yes, with 200 milliliters to spare.")
        await self.instead(plates, "12 plates, 25 ml each = 250 ml; 500 - 250 = 250 ml left", "Yes, with 250 milliliters to spare.")
        await self.at_once("96 wells with 15 microliters each how much is that", "96 wells, 15 µl each = 1440 µl", "1440 microliters.")
        for text in ("4 bottles, 500 ml each = 2 L", "500 ml each, 4 of them = 2 L"):
            await self.at_once("i've got 4 bottles of 500 mils how much is that", text, "Two liters.")

    async def test_which_half_of_the_day_it_is_by_their_words(self):
        """9:40 tonight and four hours, written as 9:40 + 4 h = 13:40: "in the morning" was taken off, and "in the afternoon" said (2027-01-01)."""
        tonight = "i start the overnight at 9 40 tonight and it needs four hours when is it done"
        await self.at_once(tonight, "9:40 + 4 h = 13:40", "At 1:40 in the morning.")
        await self.instead(tonight, "9:40 + 4 h = 13:40", "At 1:40 in the afternoon.", "At 1:40.")
        await self.at_once("i start it at 9 40 this morning and it needs four hours when is it done", "9:40 + 4 h = 13:40", "At 1:40 in the afternoon.")
        await self.at_once("i start it at ten past eleven tonight for three hours when is it done", "11:10 + 3 h = 14:10", "At ten past two in the morning.")

    async def test_the_weight_of_a_thousand_of_them(self):
        """"0.0027 g × 1000 = 2.7 g" was held against it: times a thousand is from grams to milligrams, where nobody has asked about a thousand (2027-01-01)."""
        for text in ("1.35 g / 500 seeds = 0.0027 g/seed; × 1000 = 2.7 g.", "1.35 / 500 = 0.0027 g per seed; 0.0027 g × 1000 = 2.7 g"):
            await self.at_once("i weigh 500 seeds at 1.35 grams whats the thousand seed weight", text, "2.7 grams.")
        await self.instead("i weigh 500 seeds at 1.35 grams what does one weigh", "1.35 g / 500 seeds = 0.0027 g/seed; × 1000 = 2.7 g.", "2.7 grams.")

    async def test_a_number_with_a_half_in_words(self):
        """"Four hundred twelve and a half milliliters." was 400 and 12.5, and held back two times out of three (the real model, 2027-01-01)."""
        for said in ("Four hundred twelve and a half milliliters.", "Four hundred and twelve and a half milliliters.", "412.5 milliliters.", "Four hundred twelve point five milliliters."):
            await self.at_once("i need 15 plates at 25 mils and 10 percent extra how much medium", "15 * 25 = 375; 375 * 1.1 = 412.5", said)
        await self.instead("i need 15 plates at 25 mils and 10 percent extra how much medium", "15 * 25 = 375; 375 * 1.1 = 412.5", "Three hundred twelve and a half milliliters.")

    async def test_grams_in_milliliters_in_percent(self):
        """A percentage by definition, and refused like any other until 2027-01-01."""
        for asked, text, right in (("i added 3 grams to 250 mils what percent is that", "3 / 250 = 0.012 = 1.2%", "1.2 percent."),
                                   ("what percent is half a gram of agarose in 50 mils", "0.5 / 50 = 0.01", "One percent.")):
            await self.at_once(asked, text, right)
        await self.instead("3 milligrams in 250 mils what percent is that", "3 / 250 = 1.2%", "1.2 percent.")

    async def test_one_part_by_the_other_is_no_percentage(self):
        """"45 came up and 15 didn't": 33 percent would have been said, and the 75 held back (percent.py; a second review, 2027-01-01)."""
        came = "45 seeds came up and 15 didn't what percentage came up"
        await self.instead(came, "15 / 45 = 33%", "33 percent.")
        for text in ("45 / 60 = 75%", "45 / (45 + 15) = 75%"):
            await self.at_once(came, text, "75 percent.")

    async def test_a_number_that_its_working_hasnt_is_asked_for_again(self):
        """Only amounts were held against it. Asked once more; and when it says the same again, what Puck's sum came to is said, if that is so many
        of the very same things ("Four boxes." went out, twice said, behind ceil(400 / 96), 2027-01-01)."""
        for asked, text, wrong, right, in_the_end in (
                ("froze 24 tubes, used 5 on monday and 7 on tuesday. how many have i got", "24 - 5 - 7 = 12", "You have thirteen tubes left.", "You have twelve tubes left.", "You have 12 tubes left."),
                ("35 cycles at 2.5 minutes each, how long is that", "35 × 2.5 = 87.5 min", "An hour and seventeen minutes.", "An hour and twenty-seven minutes.", "1 hour 27 minutes 30 seconds."),
                ("i've 5e5 cells per tube and four tubes, how many cells are that", "5e5 × 4 = 2e6 cells", "Twenty million cells.", "Two million cells.", "2 million cells."),
                ("how many boxes of 96 tips for 400 samples", "[= ceil(400 / 96)] boxes", "Four boxes.", "Five boxes.", "5 boxes."),
                ("how many boxes of 96 tips for 400 samples", "400 / 96 = 4.17 boxes", "You need four boxes.", "Five boxes.", "You need 5 boxes."),
                ("how many boxes of 96 tips for 400 samples", "400 / 96 = 4.17", "Four boxes, with 16 to spare.", "Five boxes.", "5 boxes."),
                ("how many plates can i pour from 400 mils at 30 each", "400 / 30 = 13.3 plates", "You can pour fourteen plates.", "Thirteen plates.", "You can pour 13 plates."),
                ("it's minus 80 in the freezer, what's that in fahrenheit", "-80 × 1.8 + 32 = -112", "112 degrees Fahrenheit.", "Minus 112 degrees Fahrenheit.", "Minus 112 degrees Fahrenheit.")):
            await self.asked_again(asked, text, wrong, right)
            await self.at_once(asked, text, right)
            await self.instead(asked, text, wrong, in_the_end)
        for asked, text, other in (   # (neither it nor its working is to be believed then)
                ("i have 24 tubes and 3 racks", "24 / 3 = 8", "You have nine tubes."), ("what's the mean of 296 93 and 130", "(296 + 93 + 130) / 3 = 173", "The average is 346."),
                ("i have 3 liters and use 150 ml a day, how long does it last", "3000 / 150 = 20 days", "140 days.")):
            await self.instead(asked, text, other, CANT_GUESS)
        for asked, text, other in (   # (but one that stands in its working is none of those, whether Puck could work it out or not. Nor what is made of two of them)
                ("how many cells is that", "500 × 1000 = 500000 cells", "5 times ten to the 5."), ("how many cells is that", "249 / 0.05 = 4980; × 10^6 = 4.98 × 10^9", "About 5 times ten to the nine per milliliter."),
                ("i need 1.5 ug and my prep is 180 ng/ul, how much for a pair of gels", "1500 / 180 = 8.33 µL per gel; pair = 16.67 µL.", "About 8.3 microliters per gel, so 16.7 for the pair."), ("how many racks of 24 for 130 tubes", "130 / 24 = 5.4 racks", "Five racks and ten more tubes."),
                ("how many boxes of 96 tips for 400 samples", "400 / 96 = 4.17 boxes", "Not four boxes.")):
            await self.instead(asked, text, other, other)
        for asked, text, same in (   # (and the same number in other words is the same number: each of these was held back, 2027-01-01)
                ("i do 30 rounds of perfect doubling, how many is that", "2^30 = 1,073,741,824", "About one billion copies."),
                ("i do 30 rounds of perfect doubling, how many is that", "2^30 = 1,073,741,824", "One billion seventy-three million seven hundred forty-one thousand eight hundred twenty-four."),
                ("the kit was 420 and did 50 preps", "420 / 50 = 8.4", "Eight dollars and forty cents."), ("the kit was 420 and did 50 preps", "420 / 50 = 8.40", "It's 8 dollars 40."),
                ("i have agro at 1.5 and i need thirty mils of it at 0.5", "C1V1=C2V2 → 1.5×V1=0.5×30 → V1=10 ml culture, add 20 ml fresh medium.", "Ten milliliters of culture, twenty of fresh medium.")):
            await self.at_once(asked, text, same)
        for asked, text, other in (("i do 30 rounds of perfect doubling, how many is that", "2^30 = 1,073,741,824", "About two billion copies."), ("the kit was 420 and did 50 preps", "420 / 50 = 8.4", "Eight dollars and four cents.")):
            await self.instead(asked, text, other, CANT_GUESS)
        await self.at_once(asked, "-80 × 1.8 = -144; -144 + 32 = -112", right)

    async def test_a_yes_or_a_no_against_its_working_is_asked_for_again(self):
        """"Yes, with 18 milliliters left over.", to somebody who was 18 short, and "Yes, that's right." to twice as much as it takes (2027-01-01)."""
        agar, tips = "i have {} ml of agar and each of 14 plates takes 12 ml, is that enough", "i have 100 tips and 9 plates of 12 samples, is that enough"
        stock = "my stock is 1 M and i want 5 mM in 200 ml, i took {} microliters, is that right"
        for asked, text, wrong, right in (
                (agar.format(150), "14 × 12 = 168 ml", "Yes, with 18 milliliters left over.", "No, you're 18 milliliters short."),
                (agar.format(150), "14 × 12 = 168 ml", "Yes, that's enough.", "No, that isn't enough."),
                ("do i have enough agar for 14 plates of 12 ml with 150 ml in the bottle", "14 × 12 = 168 ml", "Yes, easily.", "No, you're 18 milliliters short."),
                (agar.format(200), "14 × 12 = 168 ml", "No, you're 32 milliliters short.", "Yes, with 32 milliliters left over."),
                (tips, "9 × 12 = 108", "Yes, with 8 tips to spare.", "No, you're 8 tips short."),
                (stock.format(2000), "5 × 200 / 1000 = 1 ml = 1000 µl", "Yes, 2000 microliters is right.", "No, you need 1 milliliter."),
                (stock.format(2000), "5 × 200 / 1000 = 1 ml = 1000 µl", "Yes, that's right.", "No, that's twice as much as you need.")):
            await self.asked_again(asked, text, wrong, right)
            await self.at_once(asked, text, right)
        # ("No, you need 2250 milliliters." was taken for wrong, as "2 L = 2000 mL" stood behind it: the real model, 2027-01-01)
        plates, both = "is 2 liters enough for {} plates at 25 mils", "{} * 25 = {} mL needed; 2 L = 2000 mL."
        for many, comes_to, right in ((90, 2250, "No, you need 2250 milliliters."), (90, 2250, "No, you're short."), (70, 1750, "Yes, that's enough.")):
            await self.at_once(plates.format(many), both.format(many, comes_to), right)
        for many, comes_to, wrong, in_the_end in ((90, 2250, "Yes, that's enough.", "It comes to 2,250 milliliters."), (70, 1750, "No, you're short.", "It comes to 1,750 milliliters.")):
            await self.asked_again(plates.format(many), both.format(many, comes_to), wrong, "It's so.")
            await self.instead(plates.format(many), both.format(many, comes_to), wrong, in_the_end)
        for asked, text, wrong, in_the_end in (
                (agar.format(150), "14 × 12 = 168 ml", "Yes, with 18 milliliters left over.", "It comes to 168 milliliters."),
                (agar.format(200), "14 × 12 = 168 ml", "No, you're 32 milliliters short.", "It comes to 168 milliliters."),
                (tips, "9 × 12 = 108", "Yes, with 8 tips to spare.", "It comes to 108.")):
            await self.instead(asked, text, wrong, in_the_end)
        await self.at_once(stock.format(1000), "5 × 200 / 1000 = 1 ml = 1000 µl", "Yes, that's right.")
        await self.at_once("i have 3 bottles of 50 ml and need 180 ml, is that enough", "3 × 50 = 150 ml", "No, you're 30 milliliters short.")

    async def test_a_volume_that_has_so_much_in_it(self):
        """It goes up with how many there are: a quarter of it was said for four blots, and four times as much held back (2027-01-01)."""
        blots = "The antibody is 0.5 mg/ml and each of 4 blots takes 10 micrograms. How many microliters do I take out?"
        await self.at_once(blots, "4 × 10 = 40 µg; 40 / 0.5 = 80 µl", "Take 80 microliters.")
        await self.instead(blots, "10 / 4 = 2.5 µg; 2.5 / 0.5 = 5 µl", "Take 5 microliters.")

    async def test_it_began_so_long_ago_or_begins_in_a_while(self):
        """The seminar was taken for the start, and a right time moved to it: "At 8:30." (2027-01-01). (It's twenty past five.)"""
        for asked, text, answer in (
                ("I started the gel an hour ago and it needs 90 minutes, the seminar is at 7. When is it done?", "4:20 + 90 min = 5:50", "At ten to six."),
                ("The seminar is at seven. The spin takes 45 minutes and I start it in 20 minutes. When is it done?", "5:40 + 45 min = 6:25", "At twenty-five past six.")):
            await self.at_once(asked, text, answer)

    async def test_a_number_that_is_no_time_stays(self):
        """"It's 10:40 units per microliter.", Puck said of 1.25, and "Keep it at 10:20, not in the freezer." (2027-01-01)"""
        spin = "The spin started at 9:40 and takes 40 minutes. When is it done, and where do I keep the pellet?"
        for asked, text, *sentences in (
                ("50 units in 40 microliters, started at 9:40, for one hour. When is it done, and how many units are that per microliter?",
                 "50 / 40 = 1.25 U/µl; 9:40 + 1 h = 10:40", "It's 1.25 units per microliter.", "It is done at 10:40."),
                ("I have 30 samples for gels with 12 lanes. The first went on at 9:40, for 40 minutes. When is it done, and how many do I need?",
                 "30 / 12 = 2.5; 9:40 + 40 min = 10:20", "You need about 3.", "The first is done at 10:20."),
                ("It started at 9:40 and takes an hour, then I split 7.5 ml into 6 tubes. How much goes in each, and when?",
                 "7.5 / 6 = 1.25 ml; 9:40 + 1 h = 10:40", "Put 1.25 milliliters in each at 10:40."),
                ("Blocking started at 9:40 and takes an hour. When does the antibody go on, and how do I dilute it?", "9:40 + 1 h = 10:40", "At 10:40.", "Use it at 1:50."),
                (spin, "9:40 + 40 min = 10:20", "It's done at 10:20.", "Keep it at 4, not in the freezer."),
                (spin, "9:40 + 40 min = 10:20", "It's done at 10:20, then keep it at 4."),
                (spin, "9:40 + 40 min = 10:20", "It's done at 10:20.", "Lunch is at noon.")):   # (the right one has been said: another is the time of something else)
            self.convo.messages.clear()
            self.assertEqual(await self.ask(asked, f"THINK: {text}\n", " ".join(sentences)), sentences)
        for wrong, right in (("It's done at twenty to eleven.", "It's done at 10:20."), ("At 10.30 the spin is done.", "At 10:20 the spin is done."),
                             ("It's done around 10.30 this morning.", "It's done around 10:20.")):
            await self.instead(spin, "9:40 + 40 min = 10:20", wrong, right)

    async def test_what_a_step_comes_to_that_was_read_past(self):
        """How long it is between two times, a unit that theirs hadn't, powers of ten (2027-01-01)."""
        for asked, text, wrong, came_to, right in (
                ("It ran from 9:40 to ten past two. How long is that?", "14:10 - 9:40 = {}", ("5 h 30 min", "Five and a half hours."), "4 h 30 min", "Four and a half hours."),
                ("I have 5 microliters of enzyme left for 3 tubes, how much does each get?", "5 / 3 = {}", ("1.67 ml", "1.67 milliliters each."), "1.67 µl", "1.67 microliters each."),
                ("i count 200,000 cells per ml and need 1,000,000 cells, how many ml is that", "1000000 / 200000 = {}", ("5 µl", "5 microliters."), "5 ml", "5 milliliters."),
                ("30 cycles of 90 seconds, how long does that take", "30 × 90 s = 2700 s = {}", ("45 h", "45 hours."), "45 min", "45 minutes."),
                ("i've 2 million cells in 4 tubes, how many in each", "2 × 10^6 / 4 = {}", ("5 × 10^6", "Five million cells."), "5 × 10^5", "Half a million cells."),
                ("the rotor radius is 10 cm and i spin at 3000 rpm, what do my tubes feel", "1.118e-5 × 10 × 3000^2 = {}", ("10062 g", "About 10,000 times g."), "1006 g", "About 1,000 times g.")):
            await self.instead(asked, text.format(wrong[0]), wrong[1])
            await self.at_once(asked, text.format(came_to), right)

    async def test_a_time_as_it_is_written(self):
        """"11:35 + 1h10m = 12:55" wasn't read, and said. "(×3)" was an aside, and the right time put out of the way (2027-01-01)."""
        for text in ("11:35 + 1h10m = 12:55", "11:35 + 1 h and 10 min = 12:55"):
            await self.instead("The gel went on at 11:35 and runs an hour and ten minutes. When is it done?", text, "At twelve fifty-five.", "At 12:45.")
        await self.instead("i start at 9:40 and it takes 40 minutes, when is it done", "9:40 + 40 h = 1:40", "At twenty to two.", "At 10:20.")
        await self.at_once("three washes of 15 minutes each from 11, when are they over", "11:00 + 15 min (×3) = 11:45", "At quarter to twelve.")

    async def test_when_it_began_is_not_when_it_ends(self):
        await self.asked_again("The run started at 11:50 and takes 20 minutes. When is it done?", "11:50 + 20 min = 12:10", "At ten to twelve.", "At ten past twelve.", handback.THE_TIME)
        for answer in ("At ten past twelve.", "It started at ten to twelve, so at ten past twelve."):
            await self.at_once("The run started at 11:50 and takes 20 minutes. When is it done?", "11:50 + 20 min = 12:10", answer)
        await self.at_once("it's ten past two and the gel takes 87.5 minutes, when is it finished", "2:10 + 87.5 min = 3:37.5", "At 3:37.")
        await self.instead("it's ten past two and the gel takes 87.5 minutes, when is it finished", "2:10 + 87.5 min = 3:37.5", "At twenty-five to four.", "At 3:37.")

    async def test_the_other_half_of_the_day(self):
        asked = "the gel started at 9:40 pm and takes 4 hours. when is it done"
        await self.instead(asked, "9:40 pm + 4 h = 1:40 am", "At 1:40 in the afternoon.", "At 1:40.")
        await self.at_once(asked, "9:40 pm + 4 h = 1:40 am", "At 1:40 in the morning.")

    async def test_rounded_and_counted_in_the_head(self):
        """Right, and held back: twice 1.67 is 3.33 and not twice 1.7, and nobody had said 18 wells (2027-01-01)."""
        wells = "2 ml in every well of three six-well plates plus ten percent, how much medium do i make"
        enzyme = "I have 5 microliters of enzyme left for 3 tubes, how much does each get?"
        for asked, text, answer in (
                (wells, "3 × 6 × 2 ml = 36 ml; 36 × 1.1 = 39.6 ml", "Make about 40 milliliters."),
                (wells, "18 × 2 × 1.1 = 39.6 ml", "Make 39.6 milliliters."), (wells, "3 × 6 × 2 = 36 × 1.1 = 39.6 ml", "Make 39.6 milliliters."),
                (wells, "18 wells at 2 ml = 36 ml; 36 ml + 10% margin = 39.6 ml", "Make 39.6 milliliters."),
                (enzyme, "5 / 3 = 1.67 µl", "About 1.7 microliters each."), (enzyme, "5 / 3 = 1.7 µl", "1.7 microliters each."),
                ("35 cycles at 3 minutes each, how long is that", "35 × 3 = 105 min = 1 h 45", "An hour and forty-five minutes."),
                ("My stock is ten times too strong. How much of it goes into 250 ml?", "250 / 10 = 25 ml stock + 225 ml diluent.", "25 milliliters of stock, then 225 milliliters of diluent.")):
            await self.at_once(asked, text, answer)
        await self.instead(wells, "3 × 6 × 2 ml = 36 ml; 36 × 1.1 = 39.6 ml", "Make 40 milliliters.")   # (that isn't what it came to)

    async def test_without_the_note_nothing_is_hidden(self):
        self.convo.briefing = ""
        self.assertEqual(await self.ask("what do I write on the board", "THINK: big letters"), ["THINK: big letters"])


if __name__ == "__main__":
    unittest.main()
