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

from puck_server import handback, sums, tiiny_brain, working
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

    async def ask(self, text, *pieces, reason="stop"):
        self.bridge.lines = [*(chunk(p) for p in pieces), chunk("", True, reason)]
        return [str(s) async for s in self.brain.reply(self.convo, text)]

    async def test_the_working_is_never_said_and_its_number_is(self):
        said = await self.ask("i want 2 ml in every well of three six-well plates plus ten percent spare, how much medium do i make",
                              "THI", "NK: 3 × 6 × 2 ml = 36 ml", ", 36 × 1.1 = 39.6 ml", "\n", "Make 39.6 ", "milliliters.")
        self.assertEqual(said, ["Make 39.6 milliliters."])
        self.assertEqual(self.convo.messages[-1]["content"], "Make 39.6 milliliters.", "nor is it in the conversation")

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

    async def test_without_the_note_nothing_is_hidden(self):
        self.convo.briefing = ""
        self.assertEqual(await self.ask("what do I write on the board", "THINK: big letters"), ["THINK: big letters"])


if __name__ == "__main__":
    unittest.main()
