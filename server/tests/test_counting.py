"""Counting, as it comes up between two plates (counting.py), and the wordings of "how many plates" (everyday.py). Each of these went to the model (2027-01-01)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
import test_figures  # noqa: E402

from puck_server import commands  # noqa: E402

LEFT = test_figures.LEFT


class AsTheyAreAsked(quick.Case):
    asked = test_figures.Asked.asked

    async def test_what_percent_of_them(self):
        await self.asked(
            ("2 of my 40 plants died what percent survived", "95 percent, 38 of the 40."), ("i sowed 96 and 48 germinated what's my germination rate", "50 percent."), ("16 of 64 seeds came up what percent is that", "25 percent."),
            ("i sowed 24 seeds and 18 didn't come up what percentage came up", "25 percent, 6 of the 24."), ("36 out of 48 explants regenerated what percentage", "75 percent."), ("3 of my 60 jars are contaminated what percentage is clean", "95 percent, 57 of the 60."),
            ("12 of the 40 didn't survive what percent died", "30 percent."), ("what percent is 45 of 60", "75 percent."), ("15 out of 60 as a percentage", "25 percent."))

    async def test_but_not_of_something_else(self):
        await self.asked(("3 of 40 colonies are blue what percentage is white", LEFT), ("3 of 40 colonies are blue what percentage is blue", "7.5 percent."), ("48 of 60 germinated what percent survived", LEFT), ("i plated 100 and got 20 and 5 were contaminated what percent is clean", LEFT), ("2 of 3 trays had 40 of 60 seeds come up what percent is that", LEFT),
                         ("20 of the 50 tubes are 1.5 ml what percent is that", LEFT), ("70 of 60 seeds came up what percent is that", LEFT), ("5 of 40 plants died and then 3 more what percent survived", LEFT))

    async def test_is_that_enough(self):
        await self.asked(
            ("18 plates at 25 mils and i have 425 mils is that enough", "No, it takes 450 milliliters, 25 milliliters more than you have."), ("is 950 mils enough for 19 plates at 50 mils each", "Just enough: it takes all 950 milliliters."),
            ("i've got 230 mils of agar is that enough for 11 plates of 20 mils", "Yes, it takes 220 milliliters, so 10 milliliters are left over."), ("is 2 liters enough for 90 plates at 25 mils", "No, it takes 2.25 liters, 250 milliliters more than you have."),
            ("do i have enough agar for 14 plates of 12 ml with 150 ml in the bottle", "No, it takes 168 milliliters, 18 milliliters more than you have."))
        await self.asked(("do i have enough agarose for six 50 ml gels at 1.5 percent if there's 5 grams in the jar", LEFT), ("i have 425 mils and already used 50 is that enough for 15 plates at 25 mils", LEFT),
                         ("is 100 mils of 10x enough for 3 gels at 50 mils", LEFT), ("is 425 mils enough for 15 plates at 25 mils with 10 percent extra", LEFT))

    async def test_doubling_every_month(self):
        await self.asked(
            ("i start with 5 shoots and they triple every month how many after 4 months", "405 shoots."), ("i have 10 shoots that double every 4 weeks how many in 12 weeks", "80 shoots."), ("2 million cells double every 30 minutes how many after 3 hours", "128 million cells."),
            ("i start with 2 shoots and they double every month how many after 1 year", "8,192 shoots."))
        await self.asked(("i start with 5 shoots and they double every month but i lose 2 a month how many after 3 months", LEFT), ("i start with 5 shoots and they double every month how many after 10 weeks", LEFT),
                         ("i start with 3 explants with 5 shoots each and they double every month how many after 2 months", LEFT), ("10 shoots double every 4 weeks how many after 6 weeks", LEFT))

    async def test_how_many_are_left(self):
        await self.asked(
            ("froze 50 plates took out 10 and then 7 how many have i got", "33 plates."), ("i had 50 tips used 9 on monday and 11 today how many are left", "30 tips."), ("froze 24 tubes, used 5 on monday and 7 on tuesday. how many have i got", "12 tubes."),
            ("i had 100 plates threw out 3 and used 40 how many are left", "57 plates."))
        await self.asked(("i made 48 aliquots and gave away 10 then put 5 back how many are left", LEFT), ("i have 24 tubes and used 6 each day how many are left", LEFT), ("i had 50 tubes used 9 and 11 are empty how many are left", LEFT),
                         ("i had 20 tubes and used 25 how many are left", LEFT), ("i had 2 boxes of 50 tubes and used 9 how many are left", LEFT), ("i had 50 tubes used 9 and made 10 more how many are left", LEFT))

    async def test_how_many_plates(self):
        await self.asked(
            ("i have 12 bottles of 750 mils and pour 30 mils a plate how many plates", "300."), ("i have a couple of 250 mil bottles and pour 30 mils a plate how many plates do i get", "16, with 20 milliliters left over."),
            ("how many 25 mil plates from two dozen 750 mil bottles", "720."), ("how many wells do i get out of 460 mils at 25 mils each", "18, with 10 milliliters left over."), ("i need 20 mils for each plate and i have 550 how many plates can i do", "27, with 10 milliliters left over."),
            ("i've got 510 mils and want 20 in each plate how many plates will that do", "25, with 10 milliliters left over."), ("how many plates do i need for 510 mils at 20 mils each", "26, since 25 are 10 milliliters short."),
            ("how many plates does it take to hold 323 samples with 25 in each", "13, since 12 are 23 short."), ("i have 424 seedlings to store and 100 fit in a tray how many trays do i need", "5, since 4 are 24 short."),
            ("i have 100 seedlings and 24 fit in a tray how many full trays is that", "4, with 4 left over."))
        await self.asked(("i have 3 250 mil bottles how many 500 mil bottles is that", LEFT), ("i have 20 tubes of 50 mils and 3 bottles of 500 how many", LEFT), ("i have 2 bottles of 500 mils and 3 bottles of 250 and pour 25 mils a plate how many plates", LEFT))

    async def test_with_something_to_spare(self):
        await self.asked(("how much for 20 tubes at 2 mikes with 5 percent extra", "42 microliters, with 5 percent extra."), ("how much for 25 plates at 30 mils with 10 percent extra", "825 milliliters, with 10 percent extra."))

    async def test_how_much_is_left(self):
        """"No timers running.", three times out of three, to the first one (2027-01-01)."""
        await self.asked(("how much is left if i take 250 mikes 6 times from a 2 mil tube", "500 microliters."), ("i have 2 liters of agar and already poured 30 plates at 25 mils how much is left", "1.25 liters."),
                         ("i have 3 mils of enzyme and i use 5 mikes per reaction for 96 reactions how much is left", "2.52 milliliters."), ("i have a 25 gram jar and took out 3.5 grams how much is left", "21.5 grams."),
                         ("i had 500 mils and used 120 mils twice how much is left", "260 milliliters."), ("i have 1 liter and poured 40 plates at 25 mils how much is left", "Nothing: that is all of it."),
                         ("i have 1 liter and poured 50 plates at 25 mils how much is left", "Nothing: that takes 1.25 liters, 250 milliliters more than there is."), ("i took 200 mikes from a 1.5 mil tube how much is left", "1.3 milliliters."))
        await self.asked(*((asked, LEFT) for asked in ("how much is left in the bottle if i take 3 mils", "how much is left of 50 mils after 12", "i have 500 mils and use 20 mils a day how much is left after a week", "i had 500 mils used half of it how much is left",
                                                       "i had 50 mils lost 3 mils and added 10 mils how much is left", "i have 10 mils at 5 molar and take 2 mils how much is left")))
        for timers in ("how much is left", "how much is left on the timer", "how much time is left", "how much is left on the gel", "how much longer"):
            self.assertEqual(commands.parse(timers), commands.Command("timer_query"), timers)

    async def test_one_in_ten_is_tenfold(self):
        """"No, one in ten is a tenfold dilution.", said the model, three times out of three."""
        await self.asked(("is one in ten the same as tenfold", "Yes, both are 1 in 10."), ("is 1 to 50 the same as 2 percent", "Yes, both are 1 in 50."), ("is a 1:100 dilution the same as 1 percent", "Yes, both are 1 in 100."),
                         ("is 1 to 20 the same as 2 percent", "No, 1 to 20 is 5 percent, and the other one 2 percent."), ("is one to four the same as fivefold", LEFT), ("is 5 x the same as 5 percent", LEFT))

    async def test_how_often(self):
        await self.asked(("i change the medium every 3 days how often is that in 4 weeks", "About 9 times."), ("i water them every 2 days how many times is that in 2 weeks", "7 times."), ("i feed them every 6 hours how many times in 2 days", "8 times."),
                         ("i subculture every 4 weeks how often is that in a year", "About 13 times."), ("how often do i have to change the medium", LEFT), ("every 3 days i take 2 samples how many times in 4 weeks", LEFT))

    async def test_what_they_call_it(self):
        await self.asked(("when i say mike what do i mean", "A mike is a microliter: a thousand of them are a milliliter."), ("What's a mil?", "A mil is a milliliter: a thousand of them are a liter."), ("who is mike", LEFT), ("what is mike doing", LEFT))

    async def test_what_one_of_them_costs(self):
        """8.40 worked out, "eight dollars and forty cents" said: taken for another number, and held back (the real model, 2027-01-01)."""
        await self.asked(("the kit costs 420 dollars for 50 preps whats that per prep", "8 dollars and 40 cents each."), ("the kit is $420 for 50 preps, how much is that per prep?", "8 dollars and 40 cents each."),
                         ("a kit for 50 preps costs 420 dollars how much is one prep", "8 dollars and 40 cents each."), ("a bag of 500 plates is 110 dollars what is one plate", "22 cents each."), ("i paid 89 dollars for 1000 tubes whats that per tube", "8.9 cents each."),
                         ("3 cakes for 12 dollars how much is one", "4 dollars each."), ("split 128 dollars between 4 people", "32 dollars each."), ("split 128 dollars 4 ways", "32 dollars each."), ("split 100 dollars 3 ways", "About 33 dollars and 33 cents each."),
                         ("divide 90 euros by 4 people", "22 euros and 50 cents each."), ("we share 75 dollars among 3 labs how much does each pay", "25 dollars each."))

    async def test_what_so_many_cost(self):
        await self.asked(("3 boxes of tips at 45.90 each what does that cost", "137.70."), ("what do 3 boxes of tips cost at 45.90 each", "137.70."), ("12 plates at 3 dollars each how much is that", "36 dollars."),
                         ("6 bottles at 12 dollars and 50 cents each what's that in all", "75 dollars."), ("4 kits for 99 dollars each how much do i pay", "396 dollars."))

    async def test_a_price_with_something_else_in_it_is_left(self):
        await self.asked(*((asked, LEFT) for asked in ("3 boxes of 10 tips at 45.90 each what does that cost", "2 boxes of 10 tips for 45 dollars what is one", "a box of 10 kits for 50 preps is 100 dollars what is one prep", "the kit costs 420 dollars for 50 preps whats that for 8 preps",
                                                       "the kit costs 420 dollars plus 30 shipping for 50 preps whats that per prep", "split 128 dollars between 4 people and me", "24 tubes at 1.5 each how much is that", "the gel costs 2 dollars and runs 40 minutes how long is that each",
                                                       "i need 12 dollars for 3 plates at 25 mils how much is that each", "5 dollars for 3 tubes and 4 for 2 plates whats each")))

    async def test_copies_after_so_many_cycles(self):
        """"I can't work that one out exactly, so I won't guess.", with 2^30 = 1,073,741,824 worked out and "about one billion copies" said (2027-01-01)."""
        await self.asked(("30 cycles perfect doubling how many copies from one", "About 1.07 billion, if every cycle doubles them."), ("how many copies do i get from 100 copies after 25 cycles", "About 3.36 billion, if every cycle doubles them."),
                         ("10 cycles from 5 copies how many copies", "5,120, if every cycle doubles them."), ("20 cycles from a single template how many molecules", "About 1.05 million, if every cycle doubles them."),
                         ("how many copies after 35 cycles starting from 10 copies at 90 percent efficiency", "About 57.1 billion, at 90 percent efficiency."),
                         ("30 cycles at 90 percent efficiency from 100 copies how many is that", "About 23 billion, at 90 percent efficiency."))   # (the real model: 100 times 0.9^30, "about four copies")
        await self.asked(*((asked, LEFT) for asked in ("how many copies after 30 cycles from 1 nanogram of a 3 kb plasmid", "how many cycles to get a billion copies from one", "how many copies in 30 cycles")))

    async def test_powers_of_ten(self):
        await self.asked(("i want 1 times ten to the 6 cells and i have 8 times ten to the 5 per mil how much do i take", "1.25 milliliters."), ("i want 5e5 cells and have 2e6 per ml how much do i take", "250 microliters."),
                         ("i have 5 times 10 to the 7 cells in 10 mils how many per mil", "5 million per milliliter."))


if __name__ == "__main__":
    unittest.main()
