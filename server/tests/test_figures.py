"""Numbers that don't look like one, and words that change a sum as a number would (figures.py).   .venv/bin/python tests/run.py test_figures

Every answer here was worked out by hand. Before, Puck's calculators read past these words: "2 liters into two dozen tubes" was a liter each (2027-01-01)."""
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
import test_lookup  # noqa: E402

from puck_server import everyday, figures  # noqa: E402

LEFT = "The model said this."
NOW = datetime(2027, 1, 1, 15, 30)


class InFigures(unittest.TestCase):
    def test_what_is_a_number(self):
        for said, read in (
                ("2 liters into 2 dozen tubes", "2 liters into 24 tubes"), ("half a dozen plates", "6 plates"), ("1.5 dozen jars", "18 jars"), ("a dozen of the tubes", "12 the tubes"), ("a couple of tubes", "2 tubes"),
                ("a pair of rotors", "2 rotors"), ("in an hour and 20 minutes", "in 80 minutes"), ("2 hours 15 minutes and 30 seconds", "8130 seconds"), ("2 hours and a quarter", "2.25 hours"),
                ("four and three quarters hours", "4.75 hours"), ("in half an hour", "in 0.5 hours"), ("three quarters of an hour", "0.75 hours"), ("how much in an hour", "how much in 1 hour"),
                ("a gram and 200 milligrams in 30 ml", "1.2 grams in 30 ml"), ("a liter and 200 milliliters", "1.2 liters"), ("a quarter of 450 ml", "112.5 ml"), ("two thirds of 600 grams", "two thirds of 600 grams")):
            self.assertEqual(figures.in_figures(said), read, said)

    def test_what_only_looks_like_one(self):
        for said in ("dozens of tubes", "a couple of hundred plates", "a pair of primers", "a pair of gloves", "20 minutes and 2 hours later", "an hour and 20 minutes after that", "at half past 3", "in an hour or 2", "an hour ago",
                     "mix 2 grams and 200 milligrams", "200 milligrams and 2 grams", "2 grams and 200 milliliters", "a quarter of 5 to 10 ml", "half of 20 percent", "a dish and a half"):
            self.assertEqual(figures.in_figures(said), said, said)

    def test_hard_input_takes_no_time(self):
        for text in ("a dozen " * 60, "2 hours and " * 50, "a gram and 200 milligrams " * 30, "a quarter of " * 60 + "5", "1" * 400, "how much and how " * 40):
            with quick.at_most(0.05, text[:30]):
                figures.left_over(figures.in_figures(text[:600]))


class LeftOver(unittest.TestCase):
    def test_what_is_as_good_as_a_number(self):
        for rest in ("for both digests", "in triplicate", "i did it twice", "and add as much buffer", "and an equal volume of glycerol", "a few tubes", "several of them", "double that", "a third of it", "for the whole plate",
                     "the same amount of water", "then i poured half off", "and topped it up", "i spilled some", "for all of them", "per kilo", "every day", "a week", "how much do i take and how much water", "12 plates"):
            self.assertTrue(figures.left_over(rest), rest)

    def test_what_changes_nothing(self):
        for rest in ("how much do i take", "for a double digest", "of double stranded dna", "a base pair of it", "of my double distilled water", "please", "in a tube", "for the plate", "sorry how much is that", "what is that in all"):
            self.assertFalse(figures.left_over(rest), rest)

    def test_rates_where_the_formula_has_them(self):
        self.assertFalse(figures.left_over("per square meter a day", rates=False))
        self.assertTrue(figures.left_over("per square meter a day for both shelves", rates=False))


class Asked(quick.Case):
    async def asked(self, *pairs):
        for asked, answer in pairs:
            with self.subTest(asked):
                await test_lookup.Lookups.start(self, *([[LEFT]] * 3))
                turns, answers = asked.split(" // "), answer.split(" // ")
                self.assertEqual([" ".join(await test_lookup.Lookups.ask(self, turn)) for turn in turns], answers)

    async def test_a_dozen_and_a_couple(self):
        await self.asked(("2 L into two dozen tubes how much each", "83.3 milliliters each."), ("a dozen bottles of 510 mils and i pour 20 mils a plate how many plates", "306."),
                         ("i need 2 micrograms for both digests and my prep is 400 nanograms per mike how much", LEFT), ("i need 2 micrograms and my prep is 400 nanograms per mike how much", "5 microliters."))

    async def test_how_long_in_two_parts(self):
        await self.asked(("5 mils a minute how much in an hour and 20 minutes", "400 milliliters."), ("i pump 250 mikes a minute for 2 hours and a quarter how much is that", "33.75 milliliters."),
                         ("at 5 mils a minute how much is that in half an hour", "150 milliliters."), ("at two hundred and fifty mikes a minute how much is that in four and three quarters hours", "71.25 milliliters."),
                         ("i want 30 mils in 2 hours how much per minute", "250 microliters a minute."), ("so how long for 7 and a half micrograms at 4 milligrams per hour", "6.75 seconds."))

    async def test_how_much_in_two_parts(self):
        await self.asked(("i have a gram and 200 milligrams in 30 mils how strong is that", "40 milligrams per milliliter."), ("how much agar for a liter and 200 mils at 8 grams per liter", "9.6 grams."),
                         ("i dissolved a gram and 250 milligrams in 320 ml what's the concentration", "3.91 milligrams per milliliter."))

    async def test_what_changes_the_sum_goes_to_the_model(self):
        await self.asked(("i dose 10 milligrams per kilo from a 2 milligram per mil solution how much do i inject", LEFT), ("i have 12 milligrams of protein in 4 mils and add as much buffer how strong is that", LEFT),
                         ("i have 12 milligrams of protein in 4 mils how strong is that", "3 milligrams per milliliter."), ("each plant gets 12.5 mils at 2 grams per liter how much is that in total", LEFT),
                         ("i dissolve thirty milligrams of bsa in three milliliters and add an equal volume of glycerol what's the concentration", LEFT), ("what's 15 percent of 240 twice", LEFT), ("what's 15 percent of 240 please", "36."),
                         ("i need 2 micrograms and my prep is 400 nanograms per mike how much do i take and how much water", LEFT), ("i put 5 grams of sodium chloride diluted 1 to 10 in 500 mils what molarity is that", LEFT))

    async def test_the_same_sums_said_in_other_ways(self):
        """Of 198 ordinary questions that went to the model 142 are answered here by now: each of these was left for one small word (2027-01-01)."""
        await self.asked(
            ("enzyme is 0.2 units a microliter i need 12 units how much", "60 microliters."), ("my dreamtaq is 1.8 units a mike how much for 0.9 units", "0.5 microliters."), ("how much dna is in 12 mils at 0.5 µg per microliter", "6 milligrams."),
            ("my cells are at 10 million per milliliter i need 1 million how much do i take", "100 microliters."), ("i have 100 thousand protoplasts per ml and want 200 thousand how many mils", "2 milliliters."),
            ("i need 0.2µg of plasmid and it's at 50 nanograms a mike how many microliters is that", "4 microliters."), ("i dissolved 80 milligrams in 2 ml what percentage is that", "4 percent."), ("how many percent is 125 milligrams in a liter", "0.0125 percent."),
            ("100 colonies from 50 mikes of a 1 to 1000000 what's the titer", "2 billion per milliliter, undiluted."), ("i plated 250 mikes of a 100000 fold dilution and got 50 colonies how many cfu per mil", "20 million per milliliter, undiluted."),
            ("100 colonies from a nanogram of plasmid i plated 100 mikes out of 500 what's the efficiency", "500,000 per microgram."), ("i transformed 5ng in 1000 mikes and plated 100 mikes and got 100 colonies what's the efficiency", "200,000 per microgram."),
            ("i transformed ten nanograms and plated 50 of 1000 microliters and got 100 colonies what's the efficiency", "200,000 per microgram."),
            ("i need 50 mils of agro resuspended at od 0.5 and it's at od 2 how much do i spin", "Spin down 12.5 milliliters, and take the cells up in 50 milliliters."), ("i need od 1 in 2 mils from an agro at 2 how much do i add", "Use 1 milliliter of the culture, plus 1 milliliter of medium."),
            ("how much od 2 starter do i put in 100 ml for od 0.5", "Use 25 milliliters of the culture, plus 75 milliliters of medium."), ("i have 50 mils of cells at od 3 and want it at 0.3 how much medium do i add", "Add 450 milliliters of medium, for 500 milliliters in all."),
            ("2.5 mikes of 100 milligrams per ml made up to fifty microliters what is it", "5 milligrams per milliliter."), ("i put 0.5ul of 20 milligrams per mL in a 500 mike reaction what's the final concentration", "20 micrograms per milliliter."),
            ("i put 20 µL of buffer on 20 ul of 95 millimolar how strong is it now", "47.5 millimolar."), ("if i add 50 milliliters of 10 milligrams per milliliter to 50 mils of 20 mg per mil what is it then", "15 milligrams per milliliter."),
            ("i need 108 tubes and a rack has 50 how many racks do i need", "3, since 2 are 8 short."), ("i have a liter and 200 mils for 30 plates how much each", "40 milliliters each."), ("i have a kilo and 200 grams of bsa in 600 liters how strong is that", "2 milligrams per milliliter."))

    async def test_and_what_is_still_no_sum_of_two(self):
        await self.asked(("i have 20 samples and a ladder and a gel has 15 lanes how many gels", LEFT), ("i transformed 1 ng in 50 mikes of cells and plated 100 mikes and got 50 colonies what's the efficiency", LEFT),
                         ("my cells are at 10 million per milliliter i need 1 million for each of 6 wells how much do i take", LEFT), ("my dreamtaq is 5 units a mike and i need 10 units for both tubes how much", LEFT))

    async def test_what_a_rotor_has_no_place_for(self):
        await self.asked(("i have two rotors 8 and 15 centimeters what rpm for 5000 g", LEFT), ("what rpm is 5000 g in a 15 centimeter rotor", "About 5,460 rpm."))

    async def test_what_comes_apart(self):
        await self.asked(("how many millimoles of nitrogen are in 5 grams of ammonium nitrate", "124.9 millimoles, at 80.04 grams per mole for ammonium nitrate, with two in each."),
                         ("how many millimoles of chloride are in 5 grams of calcium chloride dihydrate", "68.02 millimoles, at 147.01 grams per mole for calcium chloride dihydrate, with two in each."),
                         ("how many millimoles of chloride are in 500 mils of 100 millimolar calcium chloride", "100 millimoles."), ("how many millimoles of water in 5 grams of calcium chloride dihydrate", LEFT),
                         ("how many picomoles of monomer is 20 micrograms of a 40 kilodalton dimer", LEFT), ("how many picomoles is 20 micrograms of a 40 kilodalton protein", "500 picomoles."))

    async def test_what_is_in_whole_plates(self):
        # (20 milliliters go on each of them: there is no 26th, of 510)
        await self.asked(("i need 20 mils per plate and have 510 mils how many plates", "25, with 10 milliliters left over."), ("i need 8 explants per plate and have 245 how many plates", "30, with 5 left over."),
                         ("i have 245 explants and put 8 on each plate how many plates do i need", "31, since 30 are 5 short."))

    async def test_cells_taken_up_at_an_od(self):
        await self.asked(("50 mils at od 0.6, resuspend at od 10, how much buffer", "Take the cells up in 3 milliliters."), ("i spun ten ml at od zero point four what volume do i need for od 4", "Take the cells up in 1 milliliter."),
                         ("i spin down 50 mils of od 0.6 and want od four how much do i resuspend in", "Take the cells up in 7.5 milliliters."),
                         ("i want to resuspend in 50 mils at od 10 from a culture at 0.6 how much do i spin down", "Spin down 833 milliliters, and take the cells up in 50 milliliters."),
                         ("i want od 0.1 from an overnight at 4 in 50 mils how much do i add", "Use 1.25 milliliters of the culture, plus 48.8 milliliters of medium."))

    async def test_diluted_again_and_again(self):
        await self.asked(("i do 5 serial dilutions of 1 to 4 what's the final dilution", "1 to 1,024."))

    def test_a_day_so_long_from_another(self):
        for asked, want in (("what day is 90 days from december 31", "Wednesday, March 31st."), ("what day is 21 weeks from february 6th", "Saturday, July 3rd.")):
            self.assertEqual(everyday.on_what_day(asked, NOW), want, asked)

    async def test_what_follows_a_titer_or_a_mix(self):
        titer, mix = "i plated 100 mikes of a 1 to 1000 dilution and got 248 colonies how many per mil", "i mix 10 mils of 2 molar salt with 50 mils of water how strong is that"
        await self.asked((f"{titer} // and in 50 mils", "2.48 million per milliliter, undiluted. // 124 million in 50 milliliters."), (f"{titer} // and with 50 mikes", "2.48 million per milliliter, undiluted. // For 50 microliters: 4.96 million per milliliter, undiluted."),
                         (f"{mix} // and another 250 mils of water", "0.333 molar. // For 300 milliliters of water in all: 64.5 millimolar."), (f"{mix} // and with 100 mils of water", "0.333 molar. // For 100 milliliters: 0.182 molar."))

    async def test_which_of_them_changes(self):
        await self.asked(("i want four hundred fifty micrograms from a fifty milligrams per ml tube how much // and at 0.75", "9 microliters. // For 0.75 milligrams per ml: 600 microliters."),
                         ("how long for sixty milliliters at 125 microliters a minute // what if it's 80 mikes // and for 30 mils", "8 hours. // For 80 microliters a minute: 12 hours 30 minutes. // For 30 milliliters: 6 hours 15 minutes."),
                         ("i pump 200 mils a minute how long for 1,200 mils // and at point five", "6 minutes. // For 0.5 milliliters a minute: 40 hours."),
                         ("what rpm is 5000 g in a 15 centimeter rotor // and for 10000", "About 5,460 rpm. // For 10000 g: about 7,720 rpm."), ("what rpm is 5000 g in a 15 centimeter rotor // and it was plate 10", f"About 5,460 rpm. // {LEFT}"))


if __name__ == "__main__":
    unittest.main()
