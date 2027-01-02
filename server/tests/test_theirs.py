"""What follows from their own numbers, with the units they gave them (theirs.py), and the plainer reading of a question (figures.plainer).   .venv/bin/python tests/run.py test_theirs

The sums are those of the real model, on questions that Puck left to it. It had 97 of them right, and Puck said 54 and held back 43 (2027-01-01)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
import test_lookup  # noqa: E402
import test_working  # noqa: E402

from puck_server import figures, quickparse  # noqa: E402
from puck_server.theirs import Theirs  # noqa: E402

CANT_GUESS = test_working.CANT_GUESS
BLOTS = "The antibody is 0.5 mg/ml and each of 4 blots takes 10 micrograms. How many microliters do I take out?"
TENTH = "how much protein is in a tenth of 2 and a half mikes at zero point three milligrams a mil"


class Follows(unittest.TestCase):
    def each(self, want, *rows):
        for asked, made_of, *said in rows:
            self.assertIs(Theirs(asked).follows(tuple(said), made_of), want, (asked, made_of, said))

    def test_what_their_numbers_come_to(self):
        self.each(True,
                  ("i put a microgram of extract into 1200 microliters what is that per milliliter", "round(1 / 1.2, 2)", 0.83, "ug/mL"), ("i have a liter and three hundred mils for 24 plates how much each", "round(1300 / 24, 0)", 54, "mL"),
                  ("i have a kilo and 100 grams of bsa in 600 liters how strong is that", "1100 / 600 * 0.1", 0.18, "%"), ("i use 8 mils an hour at 0.5 micrograms a milliliter how much protein is that in a week", "(8 * 0.5) * 24 * 7", 672, "ug"),
                  ("how much od 1.8 agro do i put in a mil for od 0.05", "0.05 / 1.8", 28, "uL"), ("my cells are at 10 million per milliliter i need 1 million how much do i take", "1000000 / 10000000", 100, "uL"),
                  ("enzyme is 5000 units a milliliter and i need 60 units", "60 / 5000", 12, "uL"), ("i need 450 micrograms and my prep is ten micrograms per µL how much do i take in triplicate", "3 * (450 / 10)", 135, "uL"),
                  ("i have 25 ug of protein in 0.75 mikes and then add just as much water how strong is that", "25 / 1.5", 16.7, "ug/uL"), ("i use 75 microliters an hour for 2 weeks how much is that", "75 * 24 * 14", 25.2, "mL"),
                  ("the dose is 10 milligrams per kilo and the mouse weighs 25 grams how much", "10 * 0.025", 0.25, "mg"), (TENTH, "0.25 * 0.3", 75, "ng"), (BLOTS, "4 * 10 / 0.5", 80, "uL"))

    def test_a_thousand_times_as_much(self):
        self.each(False, (TENTH, "0.25 * 0.0003 * 1000000", 75, "pg"), ("i dissolved 100 grams in 1200 liters what percentage is that", "round(100 / 1200 * 100, 1)", 8.3, "%"),
                  ("i put 10 microliters of buffer on 20 mikes of 50M how strong is it now", "round(50 * 20 / 30, 0)", 33, "uM"), ("the dose is 10 milligrams per kilo and the mouse weighs 25 grams how much", "10 * 0.025", 0.25, "g"),
                  ("How much kanamycin stock do I add to 500 milliliters?", "500 / 1000", 0.5, "mL"))

    def test_what_cant_be_told(self):
        """A number nobody gave, a unit that doesn't come out, one day for a week, and so much for four blots that is a quarter of it."""
        self.each(None, ("I have 25 milligrams of kanamycin, is that enough for 40 milliliters?", "40 * 0.05", 2, "mg"), ("I have 25 milligrams of kanamycin, is that enough for 40 milliliters?", "40 * 0.025", 1, "mg"),
                  ("i use 8 mils an hour at 0.5 micrograms a milliliter how much protein is that in a week", "(8 * 0.5) * 24", 96, "ug"), (BLOTS, "10 / 4 / 0.5", 5, "uL"), ("i have a liter and 200 mils for 30 plates how much each", "1.2 * 30", 36, "L"),
                  ("how much does it weigh", "3 * 4", 12, "g"), ("i need 20 mils at 5", "20 * 5", 100, "psi"))

    def test_every_number_of_theirs_is_used(self):
        for asked, working, want in (
                ("how much od three overnight do i put in 100 milliliters for od 0.4", "0.4 / 1.0 = 0.4; 0.4 * 100 = 40", False), ("how much od three overnight do i put in 100 milliliters for od 0.4", "0.4 / 3 * 100 = 13.3", True),
                ("i need 450 micrograms and my prep is ten micrograms per µL how much do i take in triplicate", "450 / 10 = 45 µL", False), ("i have a liter and three hundred mils for 24 plates how much each", "1300 / 24 = 54.2", True),
                ("i dissolve 20 milligrams of bsa in 10 mL and add the same amount of water what's the concentration", "20 mg / 20 mL = 1", True), (TENTH, "0.25 × 0.3 = 75 ng", True), ("i have 20 mg in 5 mL and lost some of it how much is in 1 mL", "20 / 5 = 4", False)):
            self.assertIs(Theirs(asked).all_of_them(working), want, (asked, working))

    def test_hard_input_takes_no_time(self):
        for asked in ("5 mg and " * 60, "a mil of 3 mils of " * 30, "1 2 3 4 5 6 7 8 9 10 11 12 " * 10, "ten to the 6 cells per mil and " * 15):
            with quick.at_most(0.3, asked[:30]):
                Theirs(asked).follows((5, "mL"), "1 * 2 * 3 * 4 * 5 * 6 / 7")


class Plainer(unittest.TestCase):
    def test_what_is_said_more_plainly(self):
        for said, plainly in (
                ("um what day is april 24th 2027", "what day is april 24th 2027"), ("ok so how many nanomoles in a microgram if it's 12 kDa", "how many nanomoles in 1 microgram if it's 12 kda"), ("hey puck a mike of 2X made up to 25 mikes", "1 mike of 2x made up to 25 microliters"),
                ("a milliliter a minute how much in an hour and forty minutes", "1 milliliter a minute how much in 100 minutes"), ("60 nanograms a mike", ""), ("how much is 30 units a mil", ""), ("a gram or two of agar", ""), ("ok", ""), ("weigh 5 grams", "")):
            read = figures.plainer(said)
            self.assertEqual(quickparse.normalize(read), quickparse.normalize(plainly), said)

    def test_thousands_with_the_unit_right_behind(self):
        for said, read in (("2,500ml", "2500ml"), ("in 1,200ng", "in 1200ng"), ("12,345,678", "12345678"), ("1,2000", "1,2000"), ("0,5", "0,5"), ("3,4-dichloro", "3,4-dichloro")):
            self.assertEqual(quickparse.normalize(said), read)


class AskedPlainly(quick.Case):
    """A question that no calculator can read as it was said, and one can once it's put plainly."""

    async def test_they_are_ours_to_answer(self):
        for asked, answer in (
                ("um what weekday is august 9th 2027", "August 9th is a Monday."), ("um i put a gram of bsa into two hundred milliliters what is that per milliliter", "5 milligrams per milliliter."),
                ("ok how many moles of nitrate are in a gram of potassium nitrate", "9.891 millimoles, at 101.1 grams per mole for potassium nitrate."), ("hey puck a milliliter a minute how much in an hour and forty minutes", "100 milliliters."),
                ("i dissolved a nanogram of protein in 400 ul how strong is that", "2.5 nanograms per milliliter."), ("how many meters of filament in a kilo of pla", "About 335 meters of PLA, at 1.75 millimeters.")):
            with self.subTest(asked):
                await test_lookup.Lookups.start(self, *([["The model said this."]] * 3))
                self.assertEqual(" ".join(await test_lookup.Lookups.ask(self, asked)), answer)


class InAnAnswer(quick.Case):
    """What the real model wrote, behind the guard. (Past the calculators: some of these Puck works out itself by now.)"""
    asyncSetUp = test_working.InAnAnswer.asyncSetUp

    async def said(self, asked, working, answer):
        """(what is said when the model always answers that, how often it was asked)"""
        times = []

        async def stream(messages, *a, **kw):
            times.append(messages)
            for piece in (f"THINK: {working}\n", answer):
                yield "text", piece
            yield "done", "stop"
        self.brain._stream = stream
        self.convo.messages.clear()
        return [str(s) async for s in self.brain._chat(self.convo, asked, 0.0)], len(times)

    async def test_right_answers_are_said(self):
        for asked, working, answer in (
                ("i have a liter and three hundred mils for 24 plates how much each", "1300 / 24 = 54.166...", "About 54 milliliters each."), ("so 2 and a half mikes of 20 mg per mil in 500 mikes total how strong is that", "2.5 * 20 = 50 µg in 500 µL → 50/0.5 = 100 µg/mL", "One hundred micrograms per milliliter."),
                ("how much of a 1.2 ug per mil prep is 2 nanograms in duplicate", "2 ng = 0.002 µg; 0.002 / 1.2 = 0.00167 mL = 1.67 µL per tube; duplicate = 3.33 µL total.", "About 1.7 microliters each, so 3.3 microliters total."),
                ("i have a couple of tubes at 1.8 mg per mil with 12.5 microliters in each how much protein is that", "1.8 * 12.5 = 22.5 µg per tube; two tubes = 45 µg total.", "About 22.5 micrograms each, so 45 micrograms total."),
                ("so how much od 1.8 agro do i put in a mil for od 0.05", "0.05 / 1.8 = 0.0278, so about 28 microliters.", "About twenty-eight microliters."), ("how much protein is in a quarter of 2500 mikes at 20 milligrams per mL", "2500/4 = 625 µL; 625 µL × 20 mg/mL = 12.5 mg", "12.5 milligrams."),
                ("so i have a kilo and 100 grams of bsa in 600 liters how strong is that", "1100 g / 600 L = 1.83 g/L ≈ 0.18%", "About 0.18 percent, or roughly 1.8 milligrams per milliliter."),
                ("i need 20ug and my prep is 300 ng/µL how much do i take for a dozen reactions", "20 µg = 20000 ng; 20000 / 300 = 66.7 µL per reaction; 66.7 × 12 = 800 µL total.", "You need 800 microliters total.")):
            with self.subTest(asked):
                self.assertEqual(await self.said(asked, working, answer), ([answer], 1))

    async def test_and_wrong_ones_are_not(self):
        for asked, working, answer in (
                (f"ok {TENTH}", "0.25 µL × 0.3 mg/mL = 0.25 × 0.0003 µg = 0.000075 µg = 75 pg", "About 75 picograms."), ("i put 10 microliters of buffer on 20 mikes of 50M how strong is it now", "50 * 20 / 30 = 33.3", "33.3 micromolar."),
                ("ok i put 0.5ul of 20 milligrams per mL in a five hundred mikes reaction what's the final concentration", "0.2 µg = 200 ng; 200 / 0.6 = 333 µg/mL", "333 micrograms per milliliter.")):
            with self.subTest(asked):
                self.assertEqual((await self.said(asked, working, answer))[0], [CANT_GUESS])


if __name__ == "__main__":
    unittest.main()
