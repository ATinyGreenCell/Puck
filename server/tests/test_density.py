"""A weighed millilitre of ethanol, read back as a strength: the question of 2026-12-17, 19:27.

They asked "How much ethanol if the 1 milliliter mark reads 0.818 grams?" Nothing here could answer it,
the model worked it out, and the guard on numbers withheld what it said.
"""

import unittest

from puck_server import density, quickparse

THEIRS = "How much ethanol if the 1 milliliter mark reads 0.818 grams?"


class TheTable(unittest.TestCase):
    def test_every_whole_percent_and_falling(self):
        self.assertEqual(len(density.BY_WEIGHT), 101)
        for i in range(100):
            self.assertGreater(density.BY_WEIGHT[i], density.BY_WEIGHT[i + 1], f"{i} percent")

    def test_the_ends_and_a_few_known_rows(self):
        """Water, pure ethanol, and rows quoted on other tables (Engineering Toolbox gives 818 and 789
        kilograms per cubic metre at 90 and 100 percent)."""
        for percent, value in ((0, 0.99823), (10, 0.98187), (50, 0.91384), (70, 0.86766),
                               (90, 0.81797), (95, 0.80424), (100, 0.78934)):
            self.assertEqual(density.BY_WEIGHT[percent], value, f"{percent} percent")


class Reading(unittest.TestCase):
    def test_what_they_weighed(self):
        by_weight, by_volume = density.strength(0.818)
        self.assertAlmostEqual(by_weight, 90.0, places=1)
        self.assertAlmostEqual(by_volume, 93.3, places=1)

    def test_the_ends(self):
        self.assertEqual(density.strength(density.PURE)[0], 100.0)
        self.assertEqual(density.strength(density.WATER), (0.0, 0.0))
        self.assertIsNone(density.strength(0.5))
        self.assertIsNone(density.strength(1.5))

    def test_there_and_back(self):
        for percent in (0, 12.5, 50, 89.99, 95, 100):
            there = density.density_of(percent)
            self.assertAlmostEqual(density.strength(there)[0], percent, places=2, msg=f"{percent} percent")
        self.assertEqual(density.density_of(95), 0.80424)
        self.assertIsNone(density.density_of(101))

    def test_by_volume_is_more_than_by_weight(self):
        """Ethanol is lighter than water, so the share by volume is the larger number."""
        for d in (0.99, 0.95, 0.9, 0.85, 0.8):
            by_weight, by_volume = density.strength(d)
            self.assertGreater(by_volume, by_weight, d)


class Asked(unittest.TestCase):
    def says(self, text, *wanted):
        said = density.answer(text)
        self.assertIsNotNone(said, text)
        for want in wanted:
            self.assertIn(want, said, text)
        return said

    def test_however_they_put_it(self):
        for said in (THEIRS, "How much ethanol if 1 ml weighs 0.818 grams?",
                     "What percent ethanol is 0.818 grams per ml?",
                     "My ethanol is 0.818 grams per milliliter, how much ethanol is that?",
                     "10 milliliters of ethanol weighs 8.18 grams, what percent is it?",
                     "1 ml of ethanol weighed 0.818 grams, what percent is it?",
                     "818 micrograms per microlitre of ethanol, what percent?",
                     "0.818 kg per litre of ethanol, what percent?",
                     "0.818 grams per cc of ethanol, what percent?"):
            with self.subTest(said):
                self.says(said, "about 90 percent ethanol by weight", "about 93 percent")

    def test_it_says_what_it_assumed_and_in_which_degrees(self):
        self.says(THEIRS, "if that's ethanol and water", "20 degrees Celsius")

    def test_the_other_way_round(self):
        self.says("What should 95 percent ethanol weigh per milliliter?", "0.804 grams per milliliter")
        self.says("What's the density of pure ethanol?", "0.789 grams per milliliter")
        self.says("What's the density of absolute ethanol?", "0.789")

    def test_nothing_fits_it(self):
        self.assertEqual(density.answer("What percent ethanol is 0.70 grams per ml?"), density.LIGHTER_THAN_ETHANOL)
        self.assertEqual(density.answer("What percent ethanol is 1.2 grams per ml?"), density.HEAVIER_THAN_WATER)

    def test_other_questions_are_left_alone(self):
        for said in ("How much ethanol do I need for 50 ml of 70 percent?",   # a dilution: quickparse's
                     "How much mannitol for half a liter of 0.2 molar?",
                     "What's the molar mass of ethanol?",
                     "Note that the ethanol arrived today.",
                     "How much does a liter of water weigh?",
                     "Set a timer for five minutes.",
                     "Is 70 percent ethanol enough to sterilize the flow hood?"):
            with self.subTest(said):
                self.assertIsNone(density.answer(said))

    def test_the_question_they_asked_is_not_one_of_the_others(self):
        """It went to the model because no calculator here claimed it."""
        self.assertIsNone(quickparse.detect(THEIRS))
        self.assertIsNone(quickparse.form_question(THEIRS))


class WhatTheAuditFound(unittest.TestCase):
    """Each of these was answered wrongly, and confidently, on 2026-12-17."""

    def test_a_number_they_took_back(self):
        """"0.9 grams, no wait, 0.818" was answered with the 0.9: 56 percent instead of 90."""
        for said in ("How much ethanol if 1 ml weighs 0.9 grams, no wait, 0.818 grams?",
                     "How much ethanol if the 1 ml mark reads 0.98 grams, I mean 0.818 grams?",
                     "My ethanol: 0.9 grams per ml, sorry, 0.818 grams per ml. What percent is that?",
                     "The ethanol was 0.818 grams per ml yesterday and 0.805 today, how strong is it?"):
            with self.subTest(said):
                self.assertEqual(density.answer(said), density.ONE_NUMBER_ONLY)

    def test_only_ethanol_counts_as_ethanol(self):
        """0.818 of isopropanol and water is about 73 percent isopropanol, and was called 90 percent ethanol."""
        for said in ("My isopropyl alcohol is 0.818 grams per ml, what percent is it?",
                     "My isopropanol is 0.818 grams per ml, what percent is it?",
                     "The methanol is 0.818 grams per ml, what percent is that?",
                     "My ethanol with 10 percent glycerol is 0.85 grams per ml, what percent ethanol?",
                     "The ethanol and sorbitol mix is 0.85 grams per ml, how strong is it?"):
            with self.subTest(said):
                self.assertIsNone(density.answer(said))

    def test_something_being_dissolved_is_not_a_density(self):
        for said in ("How much ethanol do I need to dissolve 0.8 g in 1 ml?",
                     "How much ethanol to dilute 0.8 grams in 1 ml?"):
            with self.subTest(said):
                self.assertIsNone(density.answer(said))

    def test_by_volume_is_answered_by_volume(self):
        """70 percent ethanol in a biology lab is by volume, and it was answered by weight: 0.868, not 0.886."""
        self.assertIn("0.886", density.answer("What's the density of 70 percent ethanol by volume?"))
        self.assertIn("by volume", density.answer("What's the density of 70 percent ethanol by volume?"))
        self.assertIn("0.886", density.answer("What's the density of 70 percent ethanol v/v?"))
        self.assertIn("0.868", density.answer("What's the density of 70 percent ethanol by weight?"))

    def test_an_explicit_percent_beats_the_word_pure(self):
        self.assertIn("0.804", density.answer("What should 95 percent pure ethanol weigh per millilitre?"))

    def test_the_number_every_bottle_prints(self):
        """0.789 is what absolute ethanol says on the label, and it was refused as impossible."""
        self.says_about("What percent ethanol is 0.789 grams per ml?", "100 percent ethanol by weight")

    def says_about(self, text, want):
        said = density.answer(text)
        self.assertIsNotNone(said, text)
        self.assertIn(want, said, text)

    def test_it_never_calls_99_9_percent_pure(self):
        said = density.answer("What percent ethanol is 0.7895 grams per ml?")
        self.assertIn("99.9 percent ethanol by weight", said)

    def test_proof_is_answered_in_proof(self):
        said = density.answer("What proof is 0.818 grams per ml of ethanol?")
        self.assertIn("187 proof", said)

    def test_a_volume_with_a_strength_is_weighed(self):
        said = density.answer("What should 100 ml of 70 percent ethanol weigh?")
        self.assertIn("86.8 grams", said)

    def test_a_reading_taken_at_another_temperature_is_refused(self):
        """0.818 read at 4 °C is nearer 85 percent than 90; the table is 20 °C and nothing else."""
        for said in ("How much ethanol if 1 ml weighs 0.818 grams at 25 degrees?",
                     "At 4 degrees C my ethanol is 0.818 grams per ml, what percent is it?",
                     "On ice my ethanol is 0.818 grams per ml, what percent is it?"):
            with self.subTest(said):
                self.assertIn("20 degrees Celsius", density.answer(said))
                self.assertIn("can't", density.answer(said))
        self.says_about("How much ethanol if 1 ml weighs 0.818 grams at 20 degrees?", "90 percent")

    def test_a_question_that_only_mentions_it_in_passing(self):
        self.assertIsNone(density.answer("Log that the ethanol is 0.818 grams per ml, is that okay?"))
        self.assertIsNone(density.answer("How much ethanol in 900 gal of mash?"))

    def test_by_volume_and_by_weight_agree_with_each_other(self):
        """The two ways round must meet: 70 by volume -> a density -> back to 70 by volume."""
        for by_volume in (10.0, 50.0, 70.0, 95.0):
            by_weight = density.by_volume_to_by_weight(by_volume)
            self.assertAlmostEqual(density.strength(density.density_of(by_weight))[1], by_volume, places=3)
