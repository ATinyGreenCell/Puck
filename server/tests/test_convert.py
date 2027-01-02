"""Putting an amount in other units: exact, or not answered at all (convert.py).

Every case here was either really asked (the record of 2026-12-17 to 23) or is the shape of one that
was. The numbers are arithmetic on definitions, so they are checked against the definition and not
against what any model says; the molar masses are the chemistry table's, which elements.py weighs the
same from the formula (test_molar_masses.py).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import convert, molar_masses


class WithinOneKind(unittest.TestCase):
    def test_molar(self):
        self.assertEqual(convert.answer("How many millimolar is 0.15 molar?"), "0.15 molar is 150 millimolar.")
        self.assertEqual(convert.answer("What's 0.5 molar in millimolar?"), "0.5 molar is 500 millimolar.")
        self.assertEqual(convert.answer("Convert 2 micromolar to nanomolar."), "2 micromolar is 2,000 nanomolar.")
        self.assertEqual(convert.answer("What's 250 millimolar in molar?"), "250 millimolar is 0.25 molar.")

    def test_mass_per_volume(self):
        self.assertEqual(convert.answer("What's 50 micrograms per milliliter in milligrams per liter?"),
                         "50 micrograms per milliliter is 50 milligrams per liter.")
        self.assertEqual(convert.answer("How many grams per liter is 2 milligrams per milliliter?"),
                         "2 milligrams per milliliter is 2 grams per liter.")
        self.assertEqual(convert.answer("What's 100 nanograms per microliter in micrograms per milliliter?"),
                         "100 nanograms per microliter is 100 micrograms per milliliter.")

    def test_volume_mass_time_length_and_dna(self):
        self.assertEqual(convert.answer("How many microliters is 2 milliliters?"), "2 milliliters is 2,000 microliters.")
        self.assertEqual(convert.answer("Convert 500 nanograms to micrograms."), "500 nanograms is 0.5 micrograms.")
        self.assertEqual(convert.answer("How many minutes is 1.5 hours?"), "1.5 hours is 90 minutes.")
        self.assertEqual(convert.answer("How long is 90 minutes in hours?"), "90 minutes is 1.5 hours.")
        self.assertEqual(convert.answer("How many kilobases is 4500 base pairs?"), "4,500 base pairs is 4.5 kilobases.")
        self.assertEqual(convert.answer("How wide is 5 millimeters in microns?"), "5 millimeters is 5,000 micrometers.")

    def test_one_of_something_is_said_as_one(self):
        self.assertIn("1 microgram per milliliter is 1 part per million.",
                      convert.answer("How many ppm is 1 microgram per milliliter?"))
        self.assertEqual(convert.answer("How many milliliters is 1 liter?"), "1 liter is 1,000 milliliters.")
        self.assertEqual(convert.answer("How many micromolar is 1 milligram per liter of BAP?"),
                         "1 milligram per liter is 4.44 micromolar, at 225.25 grams per mole.")

    def test_temperature(self):
        self.assertEqual(convert.answer("What's 65 degrees Celsius in Fahrenheit?"),
                         "65 degrees Celsius is 149 degrees Fahrenheit.")
        self.assertEqual(convert.answer("Convert 98.6 F to C."), "98.6 degrees Fahrenheit is 37 degrees Celsius.")
        self.assertEqual(convert.answer("What's 37 degrees Celsius in kelvin?"), "37 degrees Celsius is 310.15 kelvin.")
        self.assertEqual(convert.answer("What's 20 degrees Celsius in Celsius?"), "")


class BelowZero(unittest.TestCase):
    """"What's minus 20 Celsius in Fahrenheit?", said aloud, was 68 degrees: the word in front of the number was left out (2027-01-01)."""

    def test_as_it_is_said(self):
        for asked in ("What's minus 20 celsius in fahrenheit?", "what's minus twenty degrees celsius in fahrenheit", "What is negative 20 C in F?",
                      "what's 20 below zero celsius in fahrenheit", "What's 20 degrees below zero in Fahrenheit?", "What is −20 °C in °F?", "what's -20 C in F",
                      "minus 20 celsius is how much fahrenheit", "How much fahrenheit is minus 20 celsius?"):
            self.assertEqual(convert.answer(asked), "-20 degrees Celsius is -4 degrees Fahrenheit.", asked)
        self.assertEqual(convert.answer("Convert minus 4 Fahrenheit to Celsius."), "-4 degrees Fahrenheit is -20 degrees Celsius.")
        self.assertEqual(convert.answer("What's minus 196 Celsius in kelvin?"), "-196 degrees Celsius is 77.15 kelvin.")

    def test_a_freezer_s_without_its_scale(self):
        self.assertEqual(convert.answer("What's minus 80 in Fahrenheit?"), "-80 degrees Celsius is -112 degrees Fahrenheit.")
        self.assertEqual(convert.answer("How cold is minus 20 in Fahrenheit?"), "-20 degrees Celsius is -4 degrees Fahrenheit.")
        self.assertEqual(convert.answer("What's 98.6 in Celsius?"), "98.6 degrees Fahrenheit is 37 degrees Celsius.")
        self.assertEqual(convert.answer("What's 5 in C?"), "", "that may be anything")

    def test_a_step_is_no_temperature(self):
        for asked in ("What's 5 degrees Celsius warmer in Fahrenheit?", "How much is a difference of 5 degrees Celsius in Fahrenheit?",
                      "What's 5 minus 20 celsius in fahrenheit?", "what's 5-20 celsius in fahrenheit", "What's 2 to 8 Celsius in Fahrenheit?"):
            self.assertEqual(convert.answer(asked), "", asked)

    def test_nothing_is_that_cold(self):
        self.assertEqual(convert.answer("What's minus 300 Celsius in kelvin?"), "Nothing is that cold: it ends at -273.15 degrees Celsius.")
        self.assertEqual(convert.answer("What's minus 273.15 Celsius in kelvin?"), "-273.15 degrees Celsius is 0 kelvin.")


class OnlyAnAmountByItself(unittest.TestCase):
    """"What's 12 times 25 milliliters in liters?" -- "25 milliliters is 0.025 liters.": the sum in front was left out (2027-01-01)."""

    def test_a_sum_isnt_for_here(self):
        for asked in ("What's 12 times 25 milliliters in liters?", "what's half of 3 liters in milliliters", "What's a third of 2 grams in milligrams?",
                      "what's twice 50 milligrams in grams", "What's 24 reactions of 25 microliters in milliliters?", "How many minutes is 2 hours and 15 minutes?",
                      "how many seconds is 1 minute 30 seconds", "What's 2 to 3 milliliters in microliters?", "what's 1 over 4 liters in milliliters",
                      "how many microliters is 1/10 of a milliliter", "What's 90 seconds divided by 3 in minutes?", "what's 10 to the 6 micrograms in grams",
                      "I have 3 tubes with 250 microliters each, how much is that in milliliters?", "a dozen tubes of 1.5 milliliters in liters",
                      "I used 20 of 50 milliliters, what's left in microliters?", "what's 5 minus 3 milliliters in microliters"):
            self.assertEqual(convert.answer(asked), "", asked)

    def test_and_what_isnt_one_still_is(self):
        for asked, said in (
                ("I have 3 tubes here. What's 250 microliters in milliliters?", "250 microliters is 0.25 milliliters."),
                ("what's 2 and a half grams in milligrams", "2.5 grams is 2,500 milligrams."),
                ("how many milliliters are in three quarters of a liter", "0.75 liters is 750 milliliters."),
                ("What's 15 milliliters per tube in microliters?", "15 milliliters is 15,000 microliters."),
                ("What's 2 milligrams in micrograms for my 10x stock?", "2 milligrams is 2,000 micrograms."),
                ("How many kilobases is 4500 base pairs?", "4,500 base pairs is 4.5 kilobases."),
                ("What's 0.1 percent Tween 20 in grams per liter?", "0.1 percent is 1 gram per liter. That reads the percentage as weight in volume, in water."),
                ("What's 2 milligrams per milliliter in millimolar, the molar mass is 182.17?", "2 milligrams per milliliter is 10.98 millimolar, at 182.17 grams per mole.")):
            self.assertEqual(convert.answer(asked), said, asked)


class PartsPerMillion(unittest.TestCase):
    """A part per million of anything dilute in water is a milligram in a litre: the same number, and said so."""

    def test_the_same_number_as_milligrams_per_liter(self):
        said = convert.answer("What's five parts per million in milligrams per liter of 2,4-D?")
        self.assertIn("5 parts per million is 5 milligrams per liter.", said)
        self.assertIn("water-based", said)
        self.assertIn("5 parts per million is 5 micrograms per milliliter.",
                      convert.answer("What's 5 ppm in micrograms per milliliter?"))

    def test_the_other_way_round(self):
        self.assertIn("2 milligrams per liter is 2 parts per million.",
                      convert.answer("How many ppm is 2 milligrams per liter?"))

    def test_parts_per_billion(self):
        self.assertIn("0.5 parts per million is 500 parts per billion.", convert.answer("How many ppb is 0.5 ppm?"))

    def test_not_in_a_solvent_that_isnt_water(self):
        # 1 ppm by weight in ethanol is 0.79 mg/L, and Puck has no density for it: it says nothing rather than
        # the water answer. (They asked about water in dried ethanol on 2026-12-17.)
        self.assertEqual(convert.answer("What's 18 ppm of water in ethanol in milligrams per liter?"), "")

    def test_percent_says_what_it_assumes(self):
        said = convert.answer("What's 1 percent in grams per liter?")
        self.assertIn("1 percent is 10 grams per liter.", said)
        self.assertIn("weight in volume", said)
        self.assertIn("0.5 percent is 5 milligrams per milliliter.",
                      convert.answer("What's 0.5 percent in milligrams per milliliter?"))
        self.assertIn("100 parts per million is 0.01 percent.", convert.answer("What's 100 ppm in percent?"))


class BetweenMolarAndMass(unittest.TestCase):
    """Only with a molar mass: the one they gave, or the chemistry table's. Never one of the model's."""

    def test_from_the_table(self):
        self.assertEqual(convert.answer("What's 20 micromolar of mannitol in micrograms per milliliter?"),
                         "20 micromolar is 3.643 micrograms per milliliter, at 182.17 grams per mole.")
        self.assertEqual(convert.answer("What's 0.5 milligrams per liter of TDZ in micromolar?"),
                         "0.5 milligrams per liter is 2.27 micromolar, at 220.25 grams per mole.")

    def test_from_the_question(self):
        self.assertEqual(convert.answer("What's 1 millimolar in grams per liter, the molar mass is 182.17?"),
                         "1 millimolar is 0.1822 grams per liter, at 182.17 grams per mole.")
        self.assertEqual(convert.answer("How many micromolar is 5 milligrams per liter at 221.04 grams per mole?"),
                         "5 milligrams per liter is 22.62 micromolar, at 221.04 grams per mole.")

    def test_without_one_it_asks(self):
        self.assertEqual(convert.answer("What's 50 micrograms per milliliter in micromolar?"),
                         convert.ASK_FOR_MOLAR_MASS)
        self.assertEqual(convert.answer("What is 5 ppm in molar?"), convert.ASK_FOR_MOLAR_MASS)

    def test_a_reagent_whose_form_is_in_doubt_is_asked_about_by_name(self):
        # A hydrate weighs twice what the anhydrous salt does, so the table's own question is the one to ask here
        # too, not "what is the molar mass?".
        self.assertEqual(convert.answer("What's 1 millimolar of magnesium chloride in grams per liter?"),
                         "Which magnesium chloride is it: hexahydrate or anhydrous? It's on the bottle.")
        self.assertEqual(convert.answer("What's 1 millimolar of EDTA in grams per liter?"),
                         "Which EDTA is it: disodium dihydrate or free acid? It's on the bottle.")
        self.assertIn("I don't have the molar mass of 2,4-D sodium salt",
                      convert.answer("What's 1 millimolar of 2,4-D sodium salt in milligrams per liter?"))


class WhatTheReviewFound(unittest.TestCase):
    """Nine faults an independent review found in this module and the two beside it, 2026-12-25."""

    def test_a_mixed_spelling_of_mass_per_volume(self):
        # "3 nanograms per ul in micrograms per ml" fell back to the bare mass units: "3 nanograms is 0.003
        # micrograms", a thousandfold out, on the conversion a NanoDrop reading needs.
        self.assertEqual(convert.answer("What's 3 nanograms per ul in micrograms per ml?"),
                         "3 nanograms per microliter is 3 micrograms per milliliter.")
        self.assertEqual(convert.answer("Convert 2 milligrams per ml to micrograms per ml."),
                         "2 milligrams per milliliter is 2,000 micrograms per milliliter.")
        self.assertEqual(convert.answer("What's 1 g/L in mg per ml?"),
                         "1 gram per liter is 1 milligram per milliliter.")

    def test_a_molar_mass_is_never_taken_from_somewhere_else_in_the_sentence(self):
        # "I don't know the molecular weight, what's 2 mg/mL in millimolar" was answered "1,000 millimolar, at 2
        # grams per mole", and "at the molecular weight of 2,4-D" took the 2 out of the name.
        for text in ("I don't know the molecular weight, what's 2 mg/mL in millimolar",
                     "without the molecular weight, can you put 2 mg/mL into millimolar",
                     "I forget the molar mass, what is 2 mg/mL in millimolar"):
            self.assertEqual(convert.answer(text), convert.ASK_FOR_MOLAR_MASS, text)
        self.assertEqual(convert.answer("Put 0.5 mg/L into micromolar at the molecular weight of 2,4-D."),
                         "0.5 milligrams per liter is 2.262 micromolar, at 221.04 grams per mole.")

    def test_the_water_note_only_where_it_says_something(self):
        self.assertEqual(convert.answer("What's 5 ppm in ppb?"), "5 parts per million is 5,000 parts per billion.")
        self.assertIn("water-based", convert.answer("What's 5 ppm in mg/L?"))

    def test_one_of_a_thing_that_ends_in_es(self):
        self.assertEqual(convert.answer("What is 2.54 centimeters in inches?"), "2.54 centimeters is 1 inch.")
        self.assertEqual(convert.answer("What's 0.3048 meters in feet?"), "0.3048 meters is 1 foot.")


class NotItsQuestion(unittest.TestCase):
    """What belongs to the calculators, or isn't a conversion at all, is left for them."""

    def test_lab_maths_is_left_to_the_calculators(self):
        for text in ("How much mannitol do I need for half a liter of 0.2 molar?",
                     "How do I make 2 liters of 1X TAE from 10X?",
                     "How many grams of sorbitol to make 0.2 molar in half a liter?",
                     "I need 50 micrograms per milliliter of kanamycin in 500 milliliters, how much stock?",
                     "What's the melting temperature in Celsius of that primer?"):
            self.assertEqual(convert.answer(text), "", text)

    def test_different_kinds_are_not_converted(self):
        for text in ("How many grams is 2 liters?", "What's 5 millimolar in milliliters?",
                     "How many minutes is 3 grams?"):
            self.assertEqual(convert.answer(text), "", text)

    def test_not_a_question_about_units(self):
        for text in ("Set a timer for 20 minutes.", "Note that the gel ran at 120 volts.",
                     "What's the weather like tomorrow?", "How loud is it in here?",
                     "Remember that my tobacco is in tray 4.", "Add 5 milliliters to the flask.",
                     "Turn your volume up to 50 percent."):
            self.assertEqual(convert.answer(text), "", text)

    def test_the_same_unit_twice_is_no_question(self):
        self.assertEqual(convert.answer("What's 5 milliliters in milliliters?"), "")


class TheGrowthRegulators(unittest.TestCase):
    """The auxins and cytokinins this bench works with, in the chemistry table since 2026-12-25."""

    def test_each_is_known_by_the_names_it_is_called(self):
        for said, mw in (("2,4-D", 221.04), ("two four D", 221.04), ("2,4-dichlorophenoxyacetic acid", 221.04),
                         ("BAP", 225.25), ("6-benzylaminopurine", 225.25), ("benzyladenine", 225.25),
                         ("kinetin", 215.21), ("TDZ", 220.25), ("thidiazuron", 220.25),
                         ("NAA", 186.21), ("naphthaleneacetic acid", 186.21),
                         ("IAA", 175.18), ("indole-3-acetic acid", 175.18),
                         ("IBA", 203.24), ("indole-3-butyric acid", 203.24),
                         ("zeatin", 219.24), ("zeatin riboside", 351.36), ("2iP", 203.24),
                         ("GA3", 346.37), ("gibberellic acid", 346.37), ("abscisic acid", 264.32),
                         ("picloram", 241.46), ("dicamba", 221.04),
                         ("cefotaxime", 477.45), ("glufosinate", 198.16), ("Basta", 198.16)):
            found = molar_masses.lookup(f"how much {said} do I need")
            self.assertIsNotNone(found, said)
            self.assertEqual(found.mw, mw, said)

    def test_the_molar_mass_can_be_asked_for_by_a_name_with_a_digit_in_it(self):
        # "What's the molar mass of 2,4-D?" was refused because the digits looked like a calculation.
        self.assertEqual(molar_masses.describe("What's the molar mass of 2,4-D?"), "2,4-D is 221.04 grams per mole.")
        self.assertEqual(molar_masses.describe("What's the molecular weight of GA3?"),
                         "Gibberellic acid is 346.37 grams per mole.")
        self.assertIsNone(molar_masses.describe("What's the molecular weight of 2 molar Tris?"))

    def test_a_form_the_table_hasnt_got_is_asked_about(self):
        # 2,4-D is here as the free acid; the sodium salt is 243.02, and a bench that has that one must say so.
        found = molar_masses.lookup("25 milligrams of 2,4-D sodium salt")
        self.assertIsNotNone(found)
        self.assertIsNone(found.mw)


class Pressure(unittest.TestCase):
    def test_what_a_gauge_shows(self):
        """Inches of mercury in kilopascal went to a web search, three times out of three (2027-01-01)."""
        for asked, said in (("25 inches of mercury in kilopascal", "25 inches of mercury is 84.66 kilopascals."), ("what's 1 atmosphere in inches of mercury", "1 atmosphere is 29.92 inches of mercury.")):
            self.assertEqual(convert.answer(asked), said, asked)

    def test_a_bar(self):
        self.assertEqual(convert.answer("is the bar 5 meters in length"), "")
        for asked, said in (("30 psi in bar", "30 psi is 2.068 bar."), ("how many psi is 5 bar", "5 bar is 72.52 psi.")):
            self.assertEqual(convert.answer(asked), said, asked)


if __name__ == "__main__":
    unittest.main()
