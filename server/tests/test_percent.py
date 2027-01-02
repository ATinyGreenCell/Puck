"""Which of the model's percentages may be said (percent.py).   .venv/bin/python tests/run.py test_percent"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from puck_server import percent, sums  # noqa: E402

# What they asked, a sum that is right for it, and one that isn't: right arithmetic both of them.
CASES = [
    # all of them, as they said it
    ("45 of 60 seeds came up, what percentage is that?", "45 / 60", "15 / 60"),
    ("45 of 100 seeds came up, what percent", "45 / 100", "55 / 100"),
    ("i sowed 200 seeds and 20 didn't come up, what's my germination rate", "(200 - 20) / 200", "20 / 200"),
    ("i sowed 200 seeds and 20 didn't come up, what's my germination rate", "1 - 20 / 200", "20 / 220"),
    ("i got 97 colonies from 132 tubes, what percent is that", "97 / 132", None),
    ("60 seeds and 45 came up what percent is that", "45 / 60", "45 / 105"),
    ("60 seeds and only 45 of them came up what percent is that", "45 / 60", "45 / 105"),
    ("80 seeds on 4 plates and 68 came up whats the germination rate", "68 / 80", "4 / 80"),
    ("80 seeds on 4 plates and 12 did not come up whats the germination rate", "(80 - 12) / 80", "12 / 80"),
    ("i have 24 plants in 3 trays and 18 are rooted what percentage", "18 / 24", "3 / 24"),
    ("3 in 20 plates are contaminated what percent is that", "3 / 20", "17 / 20"),
    ("48 plants, 12 of them green, what percent", "12 / 48", "12 / 60"),
    ("i have 48 plants and 12 are green what percent is that", "12 / 48", "12 / 60"),
    ("we had 20 plates and 3 are contaminated what percent is that", "3 / 20", "3 / 23"),
    ("3 of 20 plates are contaminated, what percent is clean", "17 / 20", "3 / 20"),
    ("3 of 20 plates are contaminated, what percent is that", "3 / 20", "17 / 20"),
    ("i picked 96 colonies and got 12 positives what percent is that", "12 / 96", "12 / 108"),
    ("the plate lost 2 of its 25 grams overnight what percent is that", "2 / 25", "2 / 27"),
    ("3 of 40 colonies are blue what percentage is white", "37 / 40", None),
    ("3 of 40 colonies are blue what percentage is blue", "3 / 40", "37 / 40"),
    ("3 of 40 colonies are blue what percentage is that", "3 / 40", "37 / 40"),
    ("12 of 48 flowered what percentage is flowering", "12 / 48", "36 / 48"),
    ("a gram of agarose in 50 mils what percent is that", "1 / 50", "1 / 5"),
    ("quarter of a gram of agarose in 50 mils what percent", "0.25 / 50", "4 / 50"),
    ("i lost 8 out of my 40 plants what percent survived", "(40 - 8) / 40", "8 / 40"),
    ("i used 3 of my 300 milliliters, what percent is that", "3 / 300", None),
    ("i used 20 of my 50 milliliters, what percent is left", "(50 - 20) / 50", "20 / 50"),
    ("i used 20 of my 50 milliliters, what percent is gone", "20 / 50", "(50 - 20) / 50"),
    ("i weighed 1.2 grams fresh and 0.15 dry what percent is dry weight", "0.15 / 1.2", "(1.2 - 0.15) / 1.2"),
    ("the fresh weight was 1.2 grams and it lost 1.05 grams when it dried what's the dry weight in percent", "(1.2 - 1.05) / 1.2", "1.05 / 1.2"),
    ("fresh weight 2 grams dry weight 0.3 grams whats the water content in percent", "(2 - 0.3) / 2", "0.3 / 2"),
    ("i started with 500 nanograms and got 320 back what's my recovery in percent", "320 / 500", "320 / 820"),
    ("i started with 500 nanograms of plasmid and eluted 320 nanograms of dna what's my yield", "320 / 500", "320 / 820"),
    ("i recovered 3.5 micrograms from 5 what percent yield", "3.5 / 5", "3.5 / 8.5"),
    ("i loaded 20 microliters and 5 leaked out what percent leaked", "5 / 20", "5 / 25"),
    ("i have 200 milliliters of media and 50 milliliters of it is gone, what percent is left", "150 / 200", "50 / 200"),
    ("i plated 300 cells and got 240 colonies whats my plating efficiency", "240 / 300", "300 / 540"),
    ("out of 384 wells 15 had crystals what percentage is that", "15 / 384", "15 / 399"),
    ("of my 24 explants 18 rooted what percent rooted", "18 / 24", "6 / 24"),
    ("18 of my 24 explants rooted what percent didn't", "6 / 24", "18 / 24"),
    ("there were 250 larvae and 40 died what percent survived", "210 / 250", "40 / 250"),
    ("i had 5 milliliters and lost 1 what percent is left", "4 / 5", "1 / 5"),
    ("2 of 3 minipreps worked what percentage", "2 / 3", "1 / 3"),
    ("one in eight seedlings is an albino what percent is that", "1 / 8", "1 / 9"),
    ("what percent of 120 milliliters is 30 milliliters", "30 / 120", "30 / 150"),
    # the parts together
    ("27 colonies are blue and 73 are white, percent blue?", "27 / 100", "27 / 73"),
    ("i've got 27 blue and 81 white colonies what percentage is blue", "27 / 108", "27 / 81"),
    ("180 live cells and 20 dead what is the viability", "180 / 200", "20 / 200"),
    ("20 blue and 180 clear cells, trypan blue, viability in percent", "180 / 200", "20 / 180"),
    ("45 seeds came up and 15 didn't what percentage came up", "45 / (45 + 15)", "15 / 45"),
    ("45 seeds came up and 15 didn't what percentage came up", "45 / 60", "15 / 60"),
    ("45 came up, 15 not, what percent germinated", "45 / 60", "15 / 45"),
    ("8 plants died and 32 are fine how many percent did i lose", "8 / 40", "8 / 32"),
    ("8 plants died and 32 are fine how many percent did i lose", "8 / (8 + 32)", "32 / 40"),
    ("32 are fine and 8 died how many percent did i lose", "8 / 40", "8 / 32"),
    ("i have 12 green ones and 36 white ones what percent is green", "12 / 48", "12 / 36"),
    ("i have 36 white ones and 12 green ones what percent is green", "12 / 48", "12 / 36"),
    ("36 green and 12 white what percent is white", "12 / 48", "12 / 36"),
    ("i got 84 negatives and 12 positives what percent is positive", "12 / 96", "12 / 84"),
    ("3 plates are contaminated and 17 are clean what percent is contaminated", "3 / 20", "3 / 17"),
    ("i've got 30 mils of glycerol and 70 mils of lb what percent glycerol is that", "30 / (30 + 70)", "30 / 70"),
    ("i have 20 mils of dmso and 80 mils of media what percent dmso is that", "20 / 100", "20 / 80"),
    ("i have 5 mils of bleach and 45 mils of pbs in there what percentage bleach is it", "5 / 50", "5 / 45"),
    ("i combined 30 mils of glycerol with 70 mils of culture what percent is that", "30 / 100", "30 / 70"),
    ("10 mils of serum per 90 mils of dmem what percent serum is that", "10 / 100", "10 / 90"),
    ("i mixed 50 ml of ethanol with 100 ml of water, what percent is that", "50 / 150", "50 / 100"),
    ("5 grams of sucrose in 95 grams of water, what percent is that", "5 / 100", "5 / 95"),
    ("i weighed 95 grams of sand and 5 grams of agar what percent is agar", "5 / 100", "5 / 95"),
    # asked for the one part, and the other was said
    ("3 of my 20 plates are contaminated what percent isn't", "(20 - 3) / 20", "3 / 20"),
    ("8 of my 40 plants died what percent didn't", "32 / 40", "8 / 40"),
    ("8 of my 40 plants died what percent did not die", "32 / 40", "8 / 40"),
    ("6 of 24 tubes leaked what percent didn't leak", "18 / 24", "6 / 24"),
    ("what percent is left if i used 20 of my 50 mils", "30 / 50", "20 / 50"),
    ("what percent of my 384 wells are empty if 96 are used", "(384 - 96) / 384", "96 / 384"),
    ("how much percent survived if 40 of 250 died", "(250 - 40) / 250", "40 / 250"),
    ("what percent came up if 12 of my 48 didn't", "36 / 48", "12 / 48"),
    ("what's my germination rate if i sowed 200 and 20 didn't come up", "180 / 200", "20 / 200"),
    ("18 wells have growth and 6 don't what percent grew", "18 / 24", "6 / 24"),
    ("5 of my 40 pcrs failed what percent worked", "35 / 40", "5 / 40"),
    ("i started with 2.5 grams of leaf and it dried to 0.5 grams what percent water was in it", "(2.5 - 0.5) / 2.5", "0.5 / 2.5"),
    ("i have 32 healthy plants and 8 died what percent did i lose", "8 / 40", "8 / 32"),
    ("out of 48 minipreps 42 were fine what percent is no good", "6 / 48", "42 / 48"),
    ("14 of the 56 explants browned what percent stayed green", "42 / 56", "14 / 56"),
    ("the tray has 72 cells and 54 have a seedling what percent is empty", "18 / 72", "54 / 72"),
    ("i had 40 plants and now i have 34 what percent did i lose", "6 / 40", "34 / 40"),
    ("i counted 150 blue and 50 clear cells with trypan what percent is viable", "50 / 200", "150 / 200"),
    # by all of them, and not by the others
    ("i put 70 mils lb and 30 mils glycerol in there what percent glycerol is that", "30 / 100", "30 / 70"),
    ("45 of 60 seeds came up what percent is that", "45 / 60", "45 / (45 + 60)"),
    ("i have 36 white ones and 12 green what percent is green", "12 / 48", "12 / 36"),
    ("i have 10 red 20 blue and 30 green ones what percent is red", "10 / 60", "10 / 50"),
    ("i have 10 red 20 blue and 30 green ones what percent is red", "10 / (10 + 20 + 30)", "10 / (20 + 30)"),
    ("i have 10 red 20 blue and 30 green ones what percent is red", "10 / 60", "10 / 30"),
    ("3 red 4 blue and 5 green what percent is green", "5 / 12", "5 / (3 + 4)"),
    ("10 mils of glycerol and 10 mils of lb what percent glycerol is that", "10 / (10 + 10)", None),
    ("i have 3 trays of 12 seedlings and 6 died what percent did i lose", "6 / 36", "6 / 12"),
    ("i plated 3 plates with 50 seeds each and 120 came up what percent is that", "120 / (3 * 50)", "120 / 50 / 100"),
    ("i had 200 seeds 120 came up and 30 of those died what percent of the seedlings died", "30 / 120", "30 / 200"),
    ("i plated 200 cells and got 80 white and 20 blue colonies what percent of the colonies is blue", "20 / (80 + 20)", "20 / 200"),
    ("i plated 200 cells and got 80 white and 20 blue colonies what percent of the colonies is blue", "20 / 100", "(80 + 20) / 200"),
    # ...in other words, and in two units
    ("i found 12 mutants in 300 plants what percent is that", "12 / 300", None),
    ("200 colonies with 14 blue ones what percent", "14 / 200", None),
    ("i expected 8 milligrams and got 6 what's my yield", "6 / 8", None),
    ("i have 3 fresh plates and 5 old ones what percent is fresh", "3 / (3 + 5)", "3 / 5"),
    ("i loaded 100 nanograms and got 30 back what percent is that", "30 / 100", None),
    ("i got 320 nanograms back out of half a microgram what percent is that", "320 / 500", "320 / 0.5 / 1000000"),
    ("i got 320 nanograms back out of half a microgram what percent is that", "0.32 / 0.5", None),
    ("i dissolved 5 grams of sucrose in 80 mils and topped it up to 100 mils what percent is that", "5 / 100", "5 / 80"),
    # grams in milliliters
    ("i added 3 grams to 250 mils what percent is that", "3 / 250", "3 / 25"),
    ("three grams in a quarter liter what percent is that", "3 / 250", "3 / 0.25 / 100"),
    ("3 milligrams in 250 mils what percent is that", "0.003 / 250", "3 / 250"),
    ("what percent is half a gram of agarose in 50 mils", "0.5 / 50", "50 / 0.5 / 100"),
    # and where it can't be told
    ("my ethanol has a density of 0.818, what percent is it?", None, "0.786 / 0.818"),
    ("45 seeds came up, what percentage is that?", None, "45 / 60"),
    ("60 of 45 seeds came up, what percentage is that?", None, "60 / 45"),
]


def says(asked: str, made: str, before: str = "") -> bool:
    """...whether the percentage that the sum comes to is vouched for, written in each of the ways there are."""
    ways = [f"({made}) * 100", f"(({made}) * 100)", f"round((({made}) * 100), 1)", f"100 * ({made})"]
    ways = [w for w in ways if sums.evaluate(w)]   # (0.0012 percent, in one place, is none)
    found = {bool(percent.vouched([sums.evaluate(w)], [w], asked, f"{asked}\n{before}")) for w in ways}
    assert len(found) == 1, (asked, made, found)
    return found.pop()


# What has changed, of what it was before; and neither of what it is now nor the whole of it (2027-01-01: no such answer was said at all).
CHANGES = [
    ("my mouse went from 20 grams to 23 what percent did it gain", "(23 - 20) / 20", "20 / 23"),
    ("colonies went from 40 to 50 what percent more is that", "(50 - 40) / 40", "(50 - 40) / 50"),
    ("my yield went from 40 micrograms to 50 micrograms how many percent more is that", "(50 - 40) / 40", "(50 - 40) / 50"),
    ("my yield went from 40 micrograms to 50 micrograms how many percent more is that", "10 / 40", "50 / 40"),
    ("i had 40 colonies and now i have 30 how many percent less is that", "(40 - 30) / 40", "(40 - 30) / 30"),
    ("i had 40 colonies and now i have 30 how many percent less is that", "50 / 40 - 1", "30 / 40"),
    ("is 50 more than 40 by how many percent", "(50 - 40) / 40", "(50 - 40) / 50"),
    ("the od was 0.4 yesterday and is 0.6 today how many percent more is that", "0.2 / 0.4", "0.2 / 0.6"),
    ("whats the increase 12 to 15 in percent", "(15 - 12) / 12", "12 / 15"),
    ("in 3 weeks the callus went from 200 milligrams to 500 milligrams what percent increase is that", "300 / 200", "500 / 200"),
    ("we reduced the sugar from 30 grams to 20 grams by how many percent", "10 / 30", "20 / 30"),
    ("i used 3 grams instead of 4 grams what percent less is that", "(4 - 3) / 4", "(4 - 3) / 3"),
    ("the callus went from 500 milligrams to 2 grams what percent increase is that", None, "(500 - 2) / 500"),
]


class OfWhatItWas(unittest.TestCase):
    def test_what_is_right_is_said_and_nothing_else(self):
        for asked, right, wrong in CHANGES:
            with self.subTest(asked=asked):
                if right and "50 / 40 - 1" not in right:
                    self.assertTrue(says(asked, right), right)
                self.assertFalse(says(asked, wrong), wrong)

    def test_what_somebody_lost_is_no_change(self):
        self.assertTrue(says("i started with 50 and lost 20 what percent did i lose", "20 / 50"))
        self.assertFalse(says("i started with 50 and lost 20 what percent did i lose", "30 / 50"))


class OfAllOfThem(unittest.TestCase):
    def test_what_is_right_is_said(self):
        for asked, right, _ in CASES:
            if right:
                with self.subTest(asked=asked, made=right):
                    self.assertTrue(says(asked, right))

    def test_what_is_not_is_not(self):
        for asked, _, wrong in CASES:
            if wrong:
                with self.subTest(asked=asked, made=wrong):
                    self.assertFalse(says(asked, wrong))

    def test_with_what_they_said_before(self):
        self.assertTrue(says("45 of them came up, what percentage is that?", "45 / 60", "i sowed 60 seeds on monday"))
        self.assertFalse(says("45 of them came up, what percentage is that?", "45 / 105", "i sowed 60 seeds on monday"))

    def test_several_together(self):
        asked = "45 of 60 came up on monday's plate and 20 of 30 on the other, what percent is that altogether"
        self.assertTrue(says(asked, "(45 + 20) / (60 + 30)"))
        self.assertTrue(says(asked, "45 / 60"))

    def test_a_long_list_takes_no_time(self):
        import time
        asked = " and ".join(f"{n} on plate {n + 500}" for n in range(100, 180)) + ", what percent is that"
        began = time.monotonic()
        says(asked, "100 / 200")
        self.assertLess(time.monotonic() - began, 1.5)


if __name__ == "__main__":
    unittest.main()
