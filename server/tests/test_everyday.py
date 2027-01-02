"""What is asked between two experiments (everyday.py).   .venv/bin/python tests/run.py test_everyday"""
import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402,F401
from puck_server import convert, everyday, formulas, quickparse, times  # noqa: E402
from puck_server.brain import Conversation  # noqa: E402
from puck_server.tiiny_brain import TiinyBrain  # noqa: E402

NOW = datetime(2027, 1, 1, 15, 30)


class Said(unittest.TestCase):
    def said(self, works_out, *pairs):
        for asked, want in pairs:
            self.assertEqual(works_out(asked), want, asked)


class HowLongSince(Said):
    """A plant from October 1 was "17 weeks" old, one time in three. It was 13 (the real model, 2027-01-01)."""

    def test_until_now(self):
        self.said(lambda t: everyday.since(t, NOW),
                  ("how many weeks old is a plant from october 1", "13 weeks and 1 day, since October 1st."), ("How many days since December 15th?", "17 days, since December 15th."),
                  ("how old are my seedlings if I sowed them on november 3", "59 days, 8 weeks and 3 days, since November 3rd."), ("how many months since june 1", "7 months, since June 1st."),
                  ("how long ago was december 20", "12 days, since December 20th."), ("how many days since october 1 2025", "457 days, since October 1st, 2025."),
                  ("how many days from december 28 to now", "4 days, since December 28th."), ("how many weeks has it been since October 1st?", "13 weeks and 1 day, since October 1st."))

    def test_from_now_on(self):
        self.said(lambda t: everyday.since(t, NOW),
                  ("How many days until January 15th?", "14 days, until January 15th."), ("how long until february 14", "44 days, 6 weeks and 2 days, until February 14th."),
                  ("how many days until christmas", "358 days, until December 25th, 2027."), ("how many weeks until january 5", "4 days, until January 5th."),
                  ("how many days is it from today to january 20", "19 days, until January 20th."), ("how many days between today and march 1", "59 days, until March 1st."))

    def test_between_two(self):
        self.said(lambda t: everyday.since(t, NOW),
                  ("how many weeks from october 1 to december 24", "12 weeks, from October 1st to December 24th."), ("how many days between october 1 and december 24", "84 days, from October 1st to December 24th."),
                  ("how old will they be on february 1 if i sowed them on november 3", "90 days, 12 weeks and 6 days, from November 3rd to February 1st."))

    def test_what_is_left_to_others(self):
        self.said(lambda t: everyday.since(t, NOW), *((asked, "") for asked in (
            "how many days since friday", "how many weeks old is a plant from october 1 if it germinated in five days", "how long has the gel been running since 3", "how many days before january 20 do i have to start",
            "how many days after october 1 did i sow on october 20", "how long until 5 pm on january 3", "how old is the universe", "how many working days until january 15", "how many passages since october 1",
            "how many times a week since october 1", "i sowed them on october 1", "how many days until january 1", "how many plates from october 1", "remind me on january 15 how many days are left")))

    def test_at_any_time_of_the_year(self):
        """The days are those of the calendar, whatever today is, also over a February 29."""
        from datetime import date, timedelta
        for n in range(0, 1500, 7):
            now = datetime(2027, 1, 1, 23, 59) + timedelta(days=n)
            then = now.date() - timedelta(days=100)
            self.assertTrue(everyday.since(f"how many days since {then:%B} {then.day}", now).startswith("100 days, since"), now)
            ahead = now.date() + timedelta(days=100)
            self.assertTrue(everyday.since(f"how many days until {ahead:%B} {ahead.day}", now).startswith("100 days, until"), now)
        self.assertEqual(everyday._in_months(date(2027, 10, 31), date(2027, 11, 30)), "30 days")


class PercentOf(Said):
    """A tip of 18 percent on 64 dollars was a dollar off, one time in three (the real model, 2027-01-01)."""

    def test_of_a_number(self):
        self.said(everyday.percent_of,
                  ("whats 15 percent of 240", "36."), ("What's 7.5% of 1,250?", "93.75."), ("what is 15 percent of 240 milliliters", "36 milliliters."), ("how much is 3 percent of 2 grams", "60 milligrams."),
                  ("what is 5 percent of a liter", "50 milliliters."), ("what's 20 percent of 50 plants", "10 plants."), ("what's 10 percent of 50 micromolar", "5 micromolar."), ("15 percent of 2 hours", "18 minutes."),
                  ("what's 10 percent of a 500 mil bottle", "50 milliliters."), ("what's 20 percent of 45 dollars", "9 dollars."))

    def test_more_and_less(self):
        self.said(everyday.percent_of,
                  ("what's 20 percent off 80 dollars", "64 dollars."), ("80 dollars with 20 percent off", "64 dollars."), ("add 10 percent to 300 milliliters", "330 milliliters."),
                  ("what's 10 percent more than 45", "49.5."), ("240 plus 15 percent", "276."))

    def test_a_tip(self):
        self.said(everyday.percent_of,
                  ("18 percent tip on 64 dollars", "11 dollars and 52 cents, so 75 dollars and 52 cents in all."), ("what's an 18% tip on $64", "11 dollars and 52 cents, so 75 dollars and 52 cents in all."),
                  ("20 percent tip on 45 dollars and 50 cents", "9 dollars and 10 cents, so 54 dollars and 60 cents in all."))

    def test_what_is_left_to_others(self):
        """A percentage is a strength at the bench, and somebody else's sum."""
        self.said(everyday.percent_of, *((asked, "") for asked in (
            "what's 0.5 percent of 200 ml agarose", "what's 70 percent ethanol", "add 10 percent fbs to 500 milliliters", "what's 20 percent glycerol in 50 mils", "make 100 mils of 15 percent glycerol from 50 percent",
            "i used 20 percent of my 500 mils how much is left", "15 percent tip on 80 dollars split between 4 people", "use a 10 percent tip with 5 mils", "what's 20 percent of my tips", "what's 5 percent of 30 degrees",
            "45 of 60 came up what percent is that", "my gel is 1 percent of 50 mils with 2 dyes", "what percent of 240 is 36")))


class Filament(Said):
    """"3,353 meters", of a kilo of PLA, one time in three: it is 335 (the real model, 2027-01-01)."""

    def test_both_ways(self):
        self.said(everyday.filament,
                  ("filament is 1.75 millimeters how many meters in a kilo of pla at 1.24", "About 335 meters of PLA, at 1.75 millimeters."), ("how long is a 1 kilo spool of pla", "About 335 meters of PLA, at 1.75 millimeters."),
                  ("how many meters of petg are in 250 grams", "About 81.8 meters of PETG, at 1.75 millimeters."), ("how many grams is 12 meters of pla", "About 35.8 grams of PLA, at 1.75 millimeters."),
                  ("how heavy is 30 meters of abs", "About 75 grams of ABS, at 1.75 millimeters."), ("how many meters of 2.85 pla in a kilo", "About 126 meters of PLA, at 2.85 millimeters."))

    def test_what_is_left_to_others(self):
        self.said(everyday.filament, *((asked, "") for asked in (
            "how many meters are left on the spool", "how long does a kilo of pla last", "how long is the print with 20 grams of pla", "a spool is 1 kilo and the part is 37 grams how many parts",
            "how many meters of pla for 3 parts of 20 grams", "how long to print 30 grams of petg", "how many meters of pla or petg in a kilo")))


class HowMany(Said):
    """A kilo of filament for parts of 37 grams: 28, one time out of three, and it is 27 (the real model, 2027-01-01)."""

    def test_from_so_much(self):
        self.said(everyday.how_many,
                  ("a spool is 1 kilo and the part is 37 grams how many parts", "27, with 1 gram left over."), ("i have 3 liters how many 500 mil bottles", "6."),
                  ("i use 3.5 mikes per reaction out of a 200 mike tube how many reactions", "57, with 0.5 microliters left over."), ("each plate gets 25 mils and i have half a liter how many plates", "20."),
                  ("each box takes 250 mils of media and i have 2 liters how many boxes", "8."), ("how many aliquots of 1.5 mils from 50 mils", "33, with 500 microliters left over."),
                  ("how many doses of 250 milligrams in 10 grams", "40."), ("i have 2 tubes of 50 mils how many 5 mil aliquots", "20."), ("a seed is 2.7 milligrams how many seeds in 5 grams", "About 1,850."))

    def test_for_so_much(self):
        self.said(everyday.how_many,
                  ("how many 50 mil tubes for 1.2 liters", "24."), ("how many 50 mil tubes do i need for 1.18 liters", "24, since 23 are 30 milliliters short."), ("how many 10 gram packs to get 75 grams", "8, since 7 are 5 grams short."))

    def test_what_is_left_to_others(self):
        """Something taken out, put in, or counted besides: that is another sum."""
        self.said(everyday.how_many, *((asked, "") for asked in (
            "i added 5 mils to 1 liter how many plates can i pour", "i used 37 grams of a 1 kilo spool how many parts are left", "i have 2 liters and each plate needs 25 mils plus 10 percent how many plates",
            "how many grams in a 500 mil bottle", "i made 3 liters and filled 5 bottles of 500 mils how many bottles are left", "how many 50 mil tubes fit in a 1 liter beaker",
            "the first plate has 20 mils the second 25 mils how many plates", "i have 500 mils how many 20 mil plates and how many 50 mil tubes", "how many 5 mil syringes", "how many times does 5 mils go into 50 mils",
            "i took 2 mils out of the 50 mil tube how many tubes do i need", "how many cells are in 2 mils if there are 5 mils")))


class Purity(Said):
    """"That's a clean ratio, looks like pure DNA.", and never what it is, two times out of three (2027-01-01)."""

    def test_what_it_comes_to(self):
        self.said(everyday.purity,
                  ("a260 is 0.9 and a280 is 0.48 whats the ratio", "1.88, 260 over 280. Pure DNA is about 1.8 and pure RNA about 2."),
                  ("A260 of 1.2 and A230 of 0.9, what's the 260/230 ratio?", "1.33, 260 over 230. Clean is about 2 or more."),
                  ("my a260 is 0.9 a280 0.48 and a230 is 0.41 is it clean", "1.88, 260 over 280 and 2.2, 260 over 230. Pure DNA is about 1.8 and pure RNA about 2."),
                  ("whats a good 260 280 ratio", ""), ("my 260/280 ratio is 1.6 is that pure", ""), ("a260 is 0.9 how much dna is that", ""), ("a260 is 0.9 and a280 is 0.48 diluted 1 to 10 whats the ratio", ""))


class Osmolarity(Said):
    def test_what_it_comes_to(self):
        self.said(everyday.osmolarity,
                  ("whats the osmolarity of 0.2 molar sucrose and 0.2 molar glucose", "400 milliosmoles per liter."), ("what's the osmolarity of 150 millimolar sodium chloride", "About 300 milliosmoles per liter, with every ion counted."),
                  ("what's the osmolarity of 0.25 molar sucrose with 0.25 molar glucose and 2.5 millimolar magnesium chloride", "About 508 milliosmoles per liter, with every ion counted."),
                  ("what osmolarity is 0.5 molar proline", ""), ("what osmolarity is 0.5 molar mannitol with 0.1 molar proline", ""), ("how much mannitol do i need for an osmolarity of 400", ""),
                  ("what's the osmolarity of 0.2 molar mannitol diluted one to two", ""))


class Volumes(Said):
    """"1.2 grams of tissue and I add 3 volumes of buffer": "I can't work that one out exactly", three times out of three (2027-01-01)."""

    def test_of_tissue_and_of_a_sample(self):
        self.said(everyday.volumes,
                  ("1.2 grams of tissue and i add 3 volumes of buffer how much", "3.6 milliliters, at 3 milliliters for each gram."), ("how much isopropanol is 0.7 volumes for 500 microliters", "350 microliters."),
                  ("how much is a tenth volume of 3 molar sodium acetate for 400 microliters", "40 microliters."), ("i have 40 microliters of dna and need 2.5 volumes of ethanol how much is that", "100 microliters."))

    def test_what_is_left_to_others(self):
        self.said(everyday.volumes, *((asked, "") for asked in (
            "how much is 3 volumes of water for 2 grams of agar", "what are the volumes for 3 tubes", "i added 3 volumes of buffer to 1.2 grams of tissue and then 2 mils of water how much is it", "how much is 3 volumes",
            "i have 1.2 grams in each of 4 tubes and add 3 volumes of buffer how much")))


class SoManyFromEach(Said):
    """"3 cuts per plant every 2 weeks, how many from 10 plants in 8 weeks": 40, three times out of three (the real model, 2027-01-01)."""

    def test_over_so_long(self):
        self.said(everyday.so_often,
                  ("at 3 cuts per plant every 2 weeks how many cuts from 10 plants in 8 weeks", "120 cuts: 30 every 2 weeks, 4 times."),
                  ("I take 2 cuttings per plant every week, how many cuttings do I get from 12 plants in 6 weeks?", "144 cuttings: 24 a week, 6 times."),
                  ("3 cuts per plant every 2 weeks how many cuts from 10 plants in 5 weeks", ""), ("3 cuts per plant every 2 weeks how many cuts from 10 plants", ""), ("3 cuts per plant every 2 weeks how many weeks for 120 cuts from 10 plants", ""))


class IsItThat(Said):
    """To "is this much psi that many megapascals" the model said no, and ten times as much, two times out of three (the real model, 2027-01-01)."""

    def test_yes_and_no(self):
        self.said(convert.answer,
                  ("is 3000 psi 20.7 megapascals", "Yes, 3,000 psi is 20.68 megapascals."), ("is 3000 psi 206.8 megapascals", "No, 3,000 psi is 20.68 megapascals."), ("is 2 hours 120 minutes", "Yes, 2 hours is 120 minutes."),
                  ("is 100 milliliters 1 liter", "No, 100 milliliters is 0.1 liters."), ("does 1 inch equal 2.54 centimeters", "Yes, 1 inch is 2.54 centimeters."), ("is 3000 psi 20.46 megapascals", "Nearly, 3,000 psi is 20.68 megapascals."),
                  ("is 37 celsius 98.6 fahrenheit", "Yes, 37 degrees Celsius is 98.6 degrees Fahrenheit."), ("is 4 degrees celsius 32 fahrenheit", "No, 4 degrees Celsius is 39.2 degrees Fahrenheit."),
                  ("is minus 80 celsius minus 112 fahrenheit", "Yes, -80 degrees Celsius is -112 degrees Fahrenheit."),
                  ("is a 50 millimolar stock one millimolar", ""), ("is 5 mils 5 grams", ""), ("is 2 hours enough for 20 minutes", ""), ("is 5 foot 11 180 centimeters", ""))

    def test_asked_behind_it(self):
        self.said(convert.answer,
                  ("the filter is 0.2 microns how many nanometers", "0.2 micrometers is 200 nanometers."), ("i have 3 liters how many milliliters is that", "3 liters is 3,000 milliliters."),
                  ("it's 72 fahrenheit how many celsius is that", "72 degrees Fahrenheit is 22.22 degrees Celsius."), ("i have 3 liters how many 500 mil bottles", ""), ("i have 3 liters and use 2 how many milliliters is that", ""))


class InOtherWords(unittest.IsolatedAsyncioTestCase):
    def test_read_by_the_calculators(self):
        for asked, tool, want in (
                ("1000 x vitamins how much for 3 liters", "dilution", {"stock": 1000.0, "final": 1.0, "volume": 3.0, "volume_unit": "L"}), ("50x tae, how much do I need for a liter?", "dilution", {"stock": 50.0, "volume": 1.0}),
                ("my naa stock is 1 milligram per mil and i want 5 micromolar in a liter", "dilution", {"stock_unit": "mM", "final": 5.0, "final_unit": "uM", "volume": 1.0})):
            its, _ = everyday.in_other_words(asked)
            found = quickparse.detect(its, several=True)
            self.assertEqual((found[0], {k: found[1][k] for k in want}), (tool, want), asked)
        for asked in ("my stock is 1 milligram per mil and i want 5 micromolar in a liter", "my magnesium chloride stock is 1 milligram per mil and i want 5 millimolar in a liter", "1000x vitamins how much is left", "how much naa for 5 micromolar in a liter",
                      "1000x vitamins how much for 3 liters in 6 bottles"):
            self.assertEqual(everyday.in_other_words(asked), ("", ""), asked)

    async def test_as_puck_says_it(self):
        """"I can't turn a strength by weight into one in molar without a molecular weight", with NAA's in Puck's own table (2027-01-01)."""
        brain = TiinyBrain(types.SimpleNamespace(tiiny_url="http://127.0.0.1:9", tiiny_model="m"))
        self.addAsyncCleanup(brain.close)
        for turns in ((("my NAA stock is 1 milligram per mil and I want 5 micromolar in a liter", "At 186.21 grams per mole for NAA, 1 milligram per milliliter is 5.37 millimolar. Use 931 microliters of stock, plus 999 milliliters of diluent."),
                       ("And for 2 liters?", "For 2 liters: use 1.86 milliliters of stock, plus 2 liters of diluent.")),
                      (("my stock is 1 milligram per mil 2 4 d and i want 2 micromolar in a liter", "At 221.04 grams per mole for 2,4-D, 1 milligram per milliliter is 4.52 millimolar. Use 442 microliters of stock, plus 1 liter of diluent."),),
                      (("1000 x vitamins how much for 3 liters", "Taking the final as 1X, use 3 milliliters of stock, plus 3 liters of diluent."), ("and for 500 mils", "For 500 milliliters: taking the final as 1X, use 500 microliters of stock, plus 499 milliliters of diluent.")),
                      (("what's 15 percent of 240", "36."), ("and of 300", "For 300: 45."))):
            convo = Conversation()
            for asked, want in turns:
                self.assertEqual(" ".join([str(s) async for s in brain.reply(convo, asked)]), want, asked)


class AmongTheOthers(unittest.TestCase):
    def test_they_are_asked(self):
        self.assertEqual(formulas.answer("whats 15 percent of 240"), "36.")
        self.assertRegex(formulas.answer("how many days until christmas"), r"^\d+ days?(?:, [\w ]+)?, until December 25th")


class Counted(unittest.TestCase):
    def test_how_many_it_takes(self):
        """"Four boxes.", said the real model, and said it again when it was asked once more (2027-01-01)."""
        for asked, want in (("how many boxes of 96 tips for 400 samples", "5, since 4 are 16 short."), ("how many plates for 180 samples at 96 per plate", "2, since 1 is 84 short."),
                            ("i have 240 explants and 8 per plate how many plates", "30."), ("i have 245 explants and 8 per plate how many plates", "30, with 5 left over."),
                            ("each plate gets 5 leaf discs and i have 130 discs how many plates", "26."), ("how many 96 well plates for 400 samples in triplicate", "1,200 in all, so 13, since 12 are 48 short."),
                            ("how many 8 tube strips for 50 reactions", "7, since 6 are 2 short."), ("how many flats of 72 for 500 seedlings", "7, since 6 are 68 short."), ("How many 96-well plates for 500 samples?", "6, since 5 are 20 short.")):
            with self.subTest(asked):
                self.assertEqual(formulas.answer(asked), want)
        for asked in ("how many gels of 15 wells for 40 samples and a ladder on each", "how many boxes for 500 tips", "how many samples fit in 3 plates of 96", "5 explants per plate and 3 plates per line for 8 lines how many plates",
                      "how many trays for 500 seedlings at 72 per tray and 10 percent extra", "i have 12 seeds per pot and 30 pots how many seeds"):
            with self.subTest(asked):
                self.assertEqual(everyday.how_many_hold(asked), "")

    def test_how_much_is_in_each(self):
        for asked, want in (("i poured 35 plates from a liter how much is in each", "28.6 milliliters each."), ("i have 3 kilos of soil for 40 pots how much each", "75 grams each."),
                            ("if i split 50 milliliters over 8 tubes how much goes in each", "6.25 milliliters each."), ("i have a mil and a half for 6 tubes how much in each", "250 microliters each.")):
            with self.subTest(asked):
                self.assertEqual(formulas.answer(asked), want)
        for asked in ("8.4 grams split over 7 bags, then half of each bag goes in the freezer. how much per bag in the freezer?", "i have 30 mils and take 2 mils out for each of 3 tubes how much is left", "5 plates get 25 mils each how much in all",
                      "the kit costs 420 dollars for 50 preps whats that per prep"):
            with self.subTest(asked):
                self.assertEqual(everyday.a_share(asked), "")

    def test_so_many_with_so_much_in_each(self):
        """The model's right "Four hundred twelve and a half milliliters." was held back, and of the racks it asked how much buffer per tube (2027-01-01)."""
        for asked, want in (("i need 15 plates at 25 mils and 10 percent extra how much medium", "412.5 milliliters, with 10 percent extra."), ("four racks with 24 tubes each at 1.5 mils how much buffer in all", "144 milliliters, for 96 tubes."),
                            ("24 tubes in each of 4 racks 1.5 mils per tube how much buffer", "144 milliliters, for 96 tubes."), ("How much medium do I need for 45 plates at 25 mL each?", "1.125 liters."), ("how many mils of medium do i need for 45 plates at 25 mils", "1,125 milliliters."),
                            ("mastermix for 12 reactions of 20 mikes plus ten percent", "264 microliters, with 10 percent extra."), ("i need 1.1 times 24 reactions of 25 mikes how much mix", "660 microliters, with 10 percent extra."), ("6 tubes of 10 mikes with one extra how much do i need", "70 microliters, with 1 extra."),
                            ("500 micrograms of protein per lane 12 lanes how much protein", "6 milligrams."), ("three six well plates at 2 mils a well how much medium", "36 milliliters, for 18 wells."), ("how much medium for a 96 well plate at 200 mikes per well", "19.2 milliliters, for 96 wells."),
                            ("i have 40 plates and each plate gets 25 mils how much medium", "1 liter."), ("25 mils in each of 15 plates how much medium", "375 milliliters."), ("how much selection medium for 15 plates at 25 mils plus one extra plate", "400 milliliters, with 1 extra."),
                            ("12 plates with 25 mils of agar each how much agar", "300 milliliters."), ("one plate takes 25 mils how much medium for 20 plates", "500 milliliters.")):
            with self.subTest(asked):
                self.assertEqual(formulas.answer(asked), want)
        for asked in (   # another sum, a part of it, or something that is left open
                "15 plates at 25 mils how much agar", "12 reactions of 20 mikes how much enzyme", "how much water for 12 reactions of 20 mikes", "how much buffer for 12 reactions of 20 mikes", "how much loading buffer for 12 samples at 20 mikes", "12 reactions of 20 mikes how much 2x mix",
                "how much medium for 6 well plates at 2 mils a well", "4 racks of 24 tubes 50 mils per rack how much buffer", "15 plates at 25 mils and 3 bottles of 500 how much medium", "15 plates and 3 flasks at 25 mils how much medium", "15 plates at 25 mils with 8 grams of agar per liter how much agar",
                "15 plates at 25 mils plus 2 percent sucrose how much medium", "15 plates at 25 mils with 5 percent more agar how much medium", "12 reactions of 20 mikes with one extra primer how much mix", "how much medium a week for 5 flasks at 50 mils", "how much medium for 12 flasks at 37 degrees 50 mils each",
                "if 15 plates take 375 mils how much medium for 20 plates", "how much medium for 15 plates at 25 mils if half of them are contaminated", "how much medium and how much agar for 15 plates at 25 mils", "12 tubes with 60 mils how much medium", "how much medium for 15 plates at 25 mils each of ms and woody plant",
                "how much buffer do i need for 4 dialysis changes of a 2 mil sample", "how much medium for 10 centimeter plates at 20 mils", "how much medium for each of 15 plates at 25 mils", "15 plates at 25 mils each", "how much medium for 15 to 20 plates at 25 mils", "12 tubes at 2 minutes how much time"):
            with self.subTest(asked):
                self.assertEqual(everyday.in_all(asked), "")

    def test_the_middle_of_them(self):
        for asked, want in (("what is the average of 12 15 and 18", "15."), ("i weighed 1.02 0.98 and 1.06 grams whats the mean", "1.02 grams."), ("median of 4 9 2 7 5", "5."), ("what is the median of 12 and 18", "15."),
                            ("4 plates have 31 28 35 and 30 colonies whats the average", "31 colonies."), ("my ods were 0.45 0.52 and 0.49 what's the average", "0.487."), ("average of 10 percent and 20 percent", "15 percent.")):
            with self.subTest(asked):
                self.assertEqual(formulas.answer(asked), want)
        for asked in ("what's the average of 12 15 18 without the 15", "what's the average of 1 to 10", "what's the average temperature in Rivera", "what's the weighted average of 12 and 18", "3 plates have 31 and 28 colonies whats the average"):
            with self.subTest(asked):
                self.assertEqual(everyday.middle(asked), "")


class ForAllOfThem(unittest.IsolatedAsyncioTestCase):
    """"How much agar for 15 plates of 25 mils at 8 grams per liter?" was "For 25 milliliters: weigh out 200 milligrams." It is poured from one bottle (2027-01-01)."""

    async def said(self, *pairs):
        brain = TiinyBrain(types.SimpleNamespace(tiiny_url="http://127.0.0.1:9", tiiny_model="m"))
        for asked, want in pairs:
            with self.subTest(asked):
                self.assertEqual(" ".join([str(s) async for s in brain.reply(Conversation(), asked)]), want)
        await brain.close()

    async def test_what_goes_into_all_of_it(self):
        await self.said(
            ("how much agar for 15 plates at 25 mils at 8 grams per liter", "For all 15, 375 milliliters: weigh out 3 grams."),
            ("how much agarose for 3 gels of 50 mils at 1 percent", "For all 3, 150 milliliters: weigh out 1.5 grams, taking percent as weight per volume."),
            ("how much kanamycin for 20 plates with 25 mils each at 30 mg per liter from a 100 mg per mil stock", "For all 20, 500 milliliters: use 150 microliters of stock, plus 500 milliliters of diluent."),
            ("how much bap for 15 plates at 25 mils and 10 percent extra at 2 mg per liter from 1 mg per mil",
             "For all 15 and 10 percent extra, 412.5 milliliters: use 825 microliters of stock, plus 412 milliliters of diluent."),
            ("How much 10X buffer for 12 reactions of 20 µL?", "For all 12, 240 microliters: taking the final as 1X, use 24 microliters of stock, plus 216 microliters of diluent."))

    async def test_what_is_made_up_one_by_one_or_asked_of_one(self):
        await self.said(
            ("how much kan per plate for 15 plates at 25 mils at 50 mg per liter from a 50 mg per mil stock", "For 25 milliliters: use 25 microliters of stock, plus 25 milliliters of diluent."),
            ("make 4 bottles of 500 mils of 1x pbs from 10x", "For 500 milliliters: use 50 milliliters of stock, plus 450 milliliters of diluent."),
            ("how much 1 molar tris for 24 tubes at 1.5 mils at 50 millimolar", "For 1.5 milliliters: use 75 microliters of stock, plus 1.43 milliliters of diluent."))

    def test_read_as_one_question(self):
        for asked, want in (("how much kan for 15 plates of 25 mils at 50 mg per liter", ("how much kan for 375 milliliters at 50 mg per liter", "For all 15, 375 milliliters")),
                            ("how much kan for 15 plates and one spare of 25 mils at 50 mg per liter", None), ("how much kan for only 15 plates of 25 mils at 50 mg per liter", None),
                            ("how much kan for each of 15 plates of 25 mils at 50 mg per liter", None), ("how much agar for 500 mils at 8 grams per liter", None)):
            with self.subTest(asked):
                self.assertEqual(everyday.for_all(asked), want)


class OnWhatDay(unittest.TestCase):
    """Friday, January 1, 2027, at half past three."""

    def day(self, asked, now=NOW):
        return everyday.on_what_day(asked, now)

    def test_so_long_after_another(self):
        for asked, want in (("if i start a 3 week selection on monday when does it end", "Monday, January 25th."),   # ("It ends on a Monday, three weeks later.", said the model)
                            ("i took the plates out on december 28 and they need 10 days when are they done", "Thursday, January 7th."), ("what date is 21 days from today", "Friday, January 22nd."),
                            ("what date is 3 weeks before february 14", "Sunday, January 24th."), ("what was the date 2 weeks ago", "Friday, December 18th."), ("what day is it in 3 weeks", "Friday, January 22nd."),
                            ("i sowed them yesterday and they need 10 days when do i look", "Sunday, January 10th."), ("i'll sow tomorrow and they need 2 weeks when is that", "Saturday, January 16th."),
                            ("what date is a month from today", "Monday, February 1st."), ("What's the date a week from Monday?", "Monday, January 11th.")):
            with self.subTest(asked):
                self.assertEqual(self.day(asked), want)

    def test_last_monday_or_next_and_which_december(self):
        for asked, want in (("i sowed on monday and they need 10 days when are they up", "Thursday, January 7th."), ("i sow on monday and they need 10 days when are they up", "Thursday, January 14th."),
                            ("when is 6 weeks after december 1", "Tuesday, January 12th."), ("when was 3 weeks before christmas", "Friday, December 4th."), ("on what date is 90 days after october 5", "Sunday, January 3rd."),
                            ("if i sow on november 15 and it takes 10 weeks when is it done", "Monday, January 24th, 2028.")):
            with self.subTest(asked):
                self.assertEqual(self.day(asked), want)

    def test_the_next_of_them(self):
        for asked, want in (("i subcultured on december 18 and do it every 4 weeks when is the next one", "Friday, January 15th."), ("i subculture every 2 weeks and did it on december 1 when's the next one", "Tuesday, January 12th."),
                            ("when do i subculture next if i did it december 18 and it's every 3 weeks", "Friday, January 8th.")):
            with self.subTest(asked):
                self.assertEqual(self.day(asked), want)

    def test_what_is_left_open_is_the_models(self):
        for asked in ("i started 2 weeks ago when is it done", "selection takes 3 weeks when is it done", "i plated on friday when is it ready after 3 days", "i put them in the dark on december 30 for 48 hours when do they come out",
                      "when does the milk expire if i opened it 3 days ago and it keeps 7 days", "when did i sow the seeds 3 weeks ago", "remind me when it's 3 weeks since december 18", "how many weeks is it since december 1",
                      "when i was 3 days into it on monday it smelled", "if it takes 3 weeks and then 2 more when is it done from monday"):
            with self.subTest(asked):
                self.assertEqual(self.day(asked), "")

    def test_at_any_time_of_the_year(self):
        """A day so long after one that is over is never further off than that; and never a year wrong."""
        for start in (datetime(2026, 2, 28, 9), datetime(2026, 12, 31, 23, 59), datetime(2027, 1, 1, 0, 0), datetime(2028, 2, 29, 12), datetime(2027, 6, 30, 15)):
            sown = start - timedelta(days=12)
            its = self.day(f"i sowed on {sown:%B} {sown.day} and they need 20 days when are they up", start)
            due = sown + timedelta(days=20)
            self.assertEqual(its, f"{due:%A}, {due:%B} {times.nth(due.day)}.", start)


if __name__ == "__main__":
    unittest.main()
