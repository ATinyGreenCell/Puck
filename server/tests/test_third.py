"""Two of them make the third: an amount, its strength and a volume; grams, moles and grams per mole; so much, how fast and how long (third.py).

"I need 30 picomoles of primer from a 10 micromolar tube, how much do I take?" got "You need a dilution first. I can't work that one out exactly, so I
won't guess." from the real model, and 30 milliliters at 250 microliters a minute nothing at all two times out of three (2027-01-01)."""
import unittest

from puck_server import formulas, third


class TwoMakeTheThird(unittest.TestCase):
    def right(self, *cases):
        for asked, want in cases:
            with self.subTest(asked):
                self.assertEqual(formulas.answer(asked), want)

    def test_how_much_liquid_that_is_in(self):
        self.right(("i need 30 picomoles of primer from a 10 micromolar tube how much do i take", "3 microliters."),
                   ("i have 18 nanomoles of oligo how much water for 100 micromolar", "180 microliters."),
                   ("i need 750 nanograms and my prep is 0.3 micrograms per microliter how many microliters", "2.5 microliters."),
                   ("i need half a microgram at 125 nanograms per microliter how much is that", "4 microliters."),
                   ("i need 3 micrograms of plasmid at 400 nanograms per mike for the digest how much is that", "7.5 microliters."),
                   ("i need 10 micrograms and it's at 2 milligrams a mil how much do i take", "5 microliters."),
                   ("my dna is at 250 nanograms per microliter how much for 1 microgram", "4 microliters."),
                   ("enzyme is 20 units per mike i need 10 units how much", "0.5 microliters."),
                   ("enzyme is 20 units per mike i need 5 units how much", "0.25 microliters. That's under half a microliter, so an intermediate dilution would pipette more accurately."),
                   ("i have 400 thousand cells per mil and want 2 million how many mils", "5 milliliters."),
                   ("the vial has 5 milligrams and i want 10 milligrams per mil how much water", "500 microliters."),
                   ("40 milligrams of protein per mil and i need 2 milligrams per tube how many mikes is a tube", "50 microliters."),
                   ("how much of a 320 nanogram per microliter prep is half a microgram", "1.56 microliters."))

    def test_how_much_is_in_it(self):
        self.right(("how many moles is 250 microliters of 4 millimolar", "1 micromole."), ("how many millimoles are in 5 mils of 200 millimolar", "1 millimole."),
                   ("how many picomoles are in 3 mikes of 10 micromolar", "30 picomoles."), ("my prep is 180 nanograms per mike in 50 mikes how much dna do i have", "9 micrograms."),
                   ("4.43 grams of ms per liter how much for 3 liters", "13.29 grams."), ("8 grams of agar per liter how much for 650 mils", "5.2 grams."),
                   ("i want 30 grams per liter sucrose in 1.5 liters how much sugar", "45 grams."), ("i load 20 microliters of a 2 milligram per mil lysate how much protein is that", "40 micrograms."),
                   ("How many milligrams of ampicillin for 100 mL at 100 µg/mL?", "10 milligrams."))

    def test_how_strong_that_is(self):
        self.right(("i've got 12 milligrams of crude protein in 4 mils whats that per mil", "3 milligrams per milliliter."), ("i've 2 million cells in 5 mils how many per mil", "400,000 per milliliter."),
                   ("What's the concentration of 10 mg of BSA in 5 mL?", "2 milligrams per milliliter."), ("i dissolved 6 grams of agar in 400 milliliters what percent gel is that", "1.5 percent."),
                   ("quarter of a gram of agarose in 50 mils what percent", "0.5 percent."), ("3 milligrams in 250 mils what percent is that", "0.0012 percent."))

    def test_grams_and_moles(self):
        self.right(("how many micrograms is 20 picomoles of a 20 kilodalton protein", "0.4 micrograms."), ("how many nanomoles is 5 micrograms of a 25 kilodalton protein", "0.2 nanomoles."),
                   ("how many nanomoles is 40 micrograms at 20000 grams per mole", "2 nanomoles."), ("how many kilodaltons is it if 5 micrograms is 100 picomoles", "50 kilodaltons."),
                   ("how many grams is 0.25 moles of nacl", "14.61 grams, at 58.44 grams per mole for sodium chloride."),
                   ("how many millimoles is 5 grams of sodium chloride", "85.56 millimoles, at 58.44 grams per mole for sodium chloride."),
                   ("how many moles in 5 grams of agarose", ""))   # (whose molar mass nobody has)

    def test_so_much_how_fast_and_how_long(self):
        self.right(("i pump 250 mikes a minute how long for 30 mils", "2 hours."), ("the printer does 60 millimeters a second how long for 18 meters", "5 minutes."),
                   ("how long does it take to fill a 2 liter bottle at 400 mils a minute", "5 minutes."), ("i do 12 plates an hour how long for 90 plates", "7 hours 30 minutes."),
                   ("we use 3 liters a week how long will 21 liters last", "7 weeks."), ("we use 3 liters a week how long will 20 liters last", "6.67 weeks."), ("it grows 2 centimeters a day, how long for 30 centimeters", "15 days."),
                   ("at 2 mils a minute how much is that in 25 minutes", "50 milliliters."), ("i take 3 samples a day how many in 2 weeks", "42 samples."),
                   ("the shaker does 220 turns a minute, how many turns overnight if that's 16 hours", "211,200 turns."), ("i want 30 mils in 2 hours what flow rate", "250 microliters a minute."),
                   ("i want 30 mils in 2 hours how much per hour", "15 milliliters an hour."), ("i drive 60 miles an hour how long for 150 miles", "2 hours 30 minutes."))

    def test_a_third_number_or_another_sum_is_the_models(self):
        """Every number in it has to have its place; and nothing is left open."""
        for asked in ("i need 30 picomoles from a 10 micromolar stock into a 25 mike reaction how much do i take", "i have 50 milligrams per mil kan how much for 300 mils",
                      "my dna is at 250 nanograms per microliter and i have 30 microliters is that enough for 5 micrograms", "i have 2 micrograms at 500 nanograms per microliter how much is left",
                      "how much water for 5 milligrams to get 10 millimolar", "how many grams of tris for 500 mils at 1 molar", "what's the concentration of 5 grams of nacl in 100 mils",
                      "10 milligrams in 5 mils and 20 milligrams in 10 mils which is stronger", "at 3 grams per liter how much for 12 plates of 25 mils",
                      "i pump 250 mikes a minute how long for 30 mils and how much does that cost", "the gel runs at 100 volts an hour how long for 3", "cells double every 20 minutes how many in 3 hours",
                      "i feed them 5 mils twice a week how much in a month", "the fridge warms 2 degrees an hour how long until 10 degrees", "i started the pump at 2 15 it runs 3 mils a minute and the bottle has 400 mils when is it empty",
                      "Remember that the enzyme is 20 units per microliter.", "I added 5 units of it.", "how much dna do i need", "3 mils a minute"):
            with self.subTest(asked):
                self.assertEqual(third.answer(asked), "")


if __name__ == "__main__":
    unittest.main()
