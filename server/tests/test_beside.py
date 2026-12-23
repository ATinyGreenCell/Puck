"""A number may only be spoken beside the words that stood beside it (beside.py, 2026-12-18).

The rule these exist for: the presence check (tiiny_brain.a_number_nobody_gave) asks whether a number
is in what the model was shown. It cannot ask whether the number was attached to the right thing, and
on 2026-12-18 that is exactly what went wrong with a real lab entry.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import beside

# The entry as Puck wrote it down, 2026-12-18 11:48, word for word.
ETHANOL = ("So my water reads 1.005 grams in 1 milliliter, and then the, uh, older wet ethanol is "
           "0.819 grams in 1 milliliter, and the freshly cracked one is 0.807 grams per 1 milliliter.")


class TheRealOne(unittest.TestCase):
    """What Puck actually said when asked to summarise that entry."""

    SAID = ("Water content read 1.005 grams per milliliter in the older sample and 0.807 in the "
            "freshly cracked one.")

    def test_it_is_caught(self):
        why = beside.moved_a_number(self.SAID, ETHANOL)
        self.assertTrue(why, "the water reference was spoken as the older sample's reading")
        self.assertIn("1.005", why)
        self.assertIn("older", why)

    def test_the_log_names_the_reading_a_person_would_recognise(self):
        """Not the "1 milliliter" that happens to share the clause: the 0.819 it belongs to."""
        self.assertIn("0.819", beside.moved_a_number(self.SAID, ETHANOL))

    def test_the_guard_says_so_once(self):
        with self.assertLogs("puck_server.beside", "WARNING") as logs:
            self.assertTrue(beside.says_it_of_the_wrong_thing(self.SAID, ETHANOL))
        self.assertEqual(len(logs.output), 1)
        self.assertFalse(beside.says_it_of_the_wrong_thing("Your water read 1.005 grams per milliliter.",
                                                           ETHANOL))


class Moved(unittest.TestCase):
    """A reading put on another reading's words."""

    def one(self, said):
        return beside.moved_a_number(said, ETHANOL)

    def test_two_readings_swapped(self):
        self.assertTrue(self.one("The freshly cracked one is 0.819 grams per milliliter."))
        self.assertTrue(self.one("The older wet ethanol is 0.807 grams per milliliter."))

    def test_the_water_reference_put_on_a_sample(self):
        self.assertTrue(self.one("The older ethanol read 1.005 grams per milliliter."))

    def test_a_sample_reading_put_on_the_water(self):
        self.assertTrue(self.one("Your water reads 0.807 grams per milliliter."))


class LeftAlone(unittest.TestCase):
    """Everything an honest answer is allowed to do. A check that refuses these is worse than none:
    two patterns over the model's free text were built and reverted on 2026-12-18 for being too eager."""

    def one(self, said):
        return beside.moved_a_number(said, ETHANOL)

    def test_each_reading_with_its_own_words(self):
        for said in ("Your water read 1.005 grams per milliliter.",
                     "The older wet ethanol is 0.819 grams per milliliter.",
                     "The freshly cracked one is 0.807 grams per milliliter."):
            with self.subTest(said):
                self.assertFalse(self.one(said))

    def test_all_three_in_one_sentence(self):
        self.assertFalse(self.one("Your water read 1.005, the older ethanol 0.819 and the fresh one 0.807."))

    def test_a_paraphrase_that_keeps_one_word(self):
        """"the older sample" for "older wet ethanol": it shares "older" with the right reading."""
        self.assertFalse(self.one("The older sample came in at 0.819 grams per milliliter."))

    def test_words_the_note_never_used(self):
        """The model may find its own way to say it. Only taking another reading's words is caught."""
        self.assertFalse(self.one("The fresh bottle measured 0.807 grams per milliliter on your balance."))
        self.assertFalse(self.one("That first bottle sat at 0.819 grams per milliliter."))

    def test_a_sentence_with_no_numbers(self):
        self.assertFalse(self.one("You compared a freshly cracked bottle against an older one."))

    def test_a_number_that_is_not_in_the_source_at_all(self):
        """Not this check's business: the presence check already refuses it."""
        self.assertFalse(self.one("Your notes say 2200 psi."))

    def test_nothing_to_compare_against(self):
        self.assertFalse(beside.moved_a_number("Your notes say 50 micrograms per milliliter.", ""))
        self.assertFalse(beside.moved_a_number("", ETHANOL))

    def test_one_reading_in_the_source_cannot_be_confused(self):
        self.assertFalse(beside.moved_a_number("Your notes say 1100 psi on the short column.",
                                               "Tonight: short column, 1100 psi, lysate."))


class HowItReads(unittest.TestCase):
    """The pieces, where a wrong one would make the whole check wrong quietly."""

    def test_a_decimal_is_not_cut_in_half(self):
        """Splitting on every full stop turned "0.819" into "0" and "819", and then no clause had a
        number in it at all and the check passed everything."""
        clauses = beside._clauses(beside._as_read("The fresh one is 0.819 grams per milliliter."))
        self.assertTrue(any(beside._quantities(c) for c in clauses), clauses)

    def test_a_reading_does_not_borrow_the_next_reading_s_words(self):
        """Eight words after "1.005" reach into "the older wet ethanol is 0.819". Clause bounds stop
        that, which is the whole check: "older" has to be found on the other side."""
        read = beside._as_read(ETHANOL)
        bounds = beside._bounds(read)
        beside_each = {(v, c): beside._beside(read, bounds, at) for v, c, at in beside._quantities(read)}
        self.assertEqual(beside_each[(1.005, "g")], {"water"})
        self.assertEqual(beside_each[(0.819, "g")], {"older", "wet", "ethanol"})
        self.assertEqual(beside_each[(0.807, "g")], {"freshly", "cracked"})

    def test_a_strength_worked_out_of_a_mass_in_a_volume_stands_nowhere(self):
        """quickparse gives those start -1, so they have no neighbours and can neither claim a word
        nor lose one."""
        self.assertEqual(beside._beside(beside._as_read(ETHANOL), [(0, 10)], -1), set())

    def test_units_never_tell_two_readings_apart(self):
        """"grams" and "milliliter" stand beside every reading in that note."""
        for word in ("grams", "milliliter", "percent", "the", "reads"):
            self.assertIn(word, beside._SAYS_NOTHING)

    def test_the_source_is_read_once_for_a_whole_answer(self):
        """Reading the source is the whole cost. Per sentence it was 455 ms over 137,000 characters of
        their own talk -- 1.8 s of a four-sentence answer, on the event loop that carries the microphone,
        the voice and a ringing timer (2026-12-18)."""
        read = beside.Reading(ETHANOL)
        self.assertTrue(read.worth_checking)
        # "older" stands beside the 0.819 and the "1 milliliter" of its own clause, and beside nothing
        # in the water's clause: that is what makes the check work.
        self.assertIn((0.819, "g"), read.stands_with["older"])
        self.assertNotIn((1.005, "g"), read.stands_with["older"])
        self.assertIn((1.005, "g"), read.stands_with["water"])
        self.assertTrue(read.moved(TheRealOne.SAID))
        self.assertFalse(read.moved("Your water read 1.005 grams per milliliter."))

    def test_nothing_is_read_at_all_when_there_is_nothing_to_confuse(self):
        for source in ("", "   ", "Tonight: short column, 1100 psi."):
            with self.subTest(source):
                read = beside.Reading(source)
                self.assertFalse(read.worth_checking)
                self.assertEqual(read.stands_with, {})
                self.assertEqual(read.moved("Your notes say 1100 psi."), "")

    def test_too_many_readings_keeps_the_latest_ones(self):
        """A bound, not a tuning: the cost is per reading, and a notebook does not hold hundreds in one
        window. quickparse returns them grouped by kind, so they are cut by where they stand -- cut by
        list order, the ones kept were the strengths that stand nowhere and have no neighbours at all."""
        pad = " ".join(f"{i + 2:d} grams in 1 milliliter," for i in range(300))
        source = f"{pad} So my water reads 1.005 grams in 1 milliliter, and then the older wet " \
                 f"ethanol is 0.819 grams in 1 milliliter."
        self.assertGreater(len(beside._quantities(beside._as_read(source))), beside.MOST_READINGS)
        self.assertTrue(beside.moved_a_number(
            "Water content read 1.005 grams per milliliter in the older sample.", source),
            "the newest readings were cut instead of the oldest")

    def test_a_line_break_ends_a_clause(self):
        """Yesterday's note is not beside today's reading."""
        two_days = "short column, 1100 psi\nlong column, 1500 psi"
        self.assertTrue(beside.moved_a_number("Your notes say the long column was 1100 psi.", two_days))
        self.assertFalse(beside.moved_a_number("Your notes say the long column was 1500 psi.", two_days))


class NotesAsTheyAreWritten(unittest.TestCase):
    """Bench notes, what may be said of each, and what would be a mix-up. Until 2026-12-22 the second reading behind an
    "and" stood with its own word alone: "The selection plates have 300 mg/L timentin." was held back, with "100 mg/L
    kanamycin and 300 mg/L timentin" in the note (a rehearsal with the real model). And two samples told apart by a
    number were one to it: "QR17 was 95 ng/µL" went by, where the 95 was QR18's."""

    RIGHT = {
        "Moved the explants to selection with 100 mg/L kanamycin and 300 mg/L timentin.": (
            "Your notes say the selection plates have 300 mg/L timentin.",
            "The selection has 300 milligrams per liter of timentin.",
            "The selection plates have 100 mg/L kanamycin and 300 mg/L timentin."),
        "Poured selection medium with 100 mg/L kanamycin, 300 mg/L timentin and 2 mg/L BAP.": (
            "The selection medium has 2 mg/L BAP.", "The selection medium has 300 mg/L timentin."),
        "Loaded 5 µL ladder and 10 µL sample on the gel.": (
            "You loaded 10 µL of sample.", "You loaded 5 µL of ladder."),
        "Digested 2 µg of pUC19 with 1 µL EcoRI and 1.5 µL HindIII.": ("You digested it with 1.5 µL of HindIII.",),
        "Weighed 5 g NaCl. 3 g KCl. 1 g MgCl2.": ("You weighed 3 g of KCl.", "You weighed 1 g of MgCl2."),
        "Diluted the primers to 10 µM and the probe to 5 µM.": ("You diluted the probe to 5 µM.",),
        "Added 2 µL DNA to the tube, then 18 µL water and 5 µL dye.": (
            "You added 18 µL of water to the DNA.", "You added 5 µL of dye."),
        "Set up the ligation with 3 µL insert, 1 µL vector and 13 µL water.": (
            "You used 13 µL of water in the ligation.", "The ligation had 1 µL of vector."),
        "QR17 was 212 ng/µL and QR18 was 95 ng/µL.": ("QR17 was 212 ng/µL.", "Your QR18 prep was at 95 ng/µL."),
        "Plate 3 got 5 mL and plate 4 got 10 mL.": ("Plate 3 got 5 mL.", "Plate 4 got 10 mL."),
        "Infiltrated benthamiana with GV3101 at OD 0.5 and EHA105 at OD 0.8.": (
            "You infiltrated benthamiana with EHA105 at OD 0.8.", "The benthamiana got GV3101 at an OD of 0.5."),
        "Resuspended QR17 to OD600 0.4 and p19 to OD600 0.1, then mixed 5 mL of each.": (
            "QR17 was at an OD of 0.4.", "You resuspended p19 to an OD600 of 0.1.", "You mixed 5 mL of each."),
    }
    MIXED_UP = {
        "Moved the explants to selection with 100 mg/L kanamycin and 300 mg/L timentin.": (
            "The selection plates have 300 mg/L kanamycin.", "The timentin is at 100 mg/L."),
        "Poured selection medium with 100 mg/L kanamycin, 300 mg/L timentin and 2 mg/L BAP.": (
            "The selection medium has 2 mg/L kanamycin.", "The BAP is at 300 mg/L."),
        "Loaded 5 µL ladder and 10 µL sample on the gel.": (
            "You loaded 10 µL of ladder.", "You loaded 5 µL of sample."),
        "Mixed 5 mL of 1 M Tris with 45 mL water.": ("You used 45 mL of Tris.",),
        "Set up the ligation with 3 µL insert, 1 µL vector and 13 µL water.": (
            "The ligation had 3 µL of vector.", "You used 13 µL of insert."),
        "QR17 was 212 ng/µL and QR18 was 95 ng/µL.": ("QR17 was 95 ng/µL.", "QR18 came in at 212 ng/µL."),
        "QR seventeen was 212 ng/µL and QR eighteen was 95 ng/µL.": ("QR17 was 95 ng/µL.",),
        "Plate 3 got 5 mL and plate 4 got 10 mL.": ("Plate 3 got 10 mL.", "You gave 5 mL to plate 4."),
        "Infiltrated benthamiana with GV3101 at OD 0.5 and EHA105 at OD 0.8.": (
            "GV3101 was at OD 0.8.", "You infiltrated EHA105 at OD 0.5."),
        "Resuspended QR17 to OD600 0.4 and p19 to OD600 0.1, then mixed 5 mL of each.": (
            "QR17 was at an OD of 0.1.", "You resuspended p19 to OD 0.4."),
        "The first prep gave 212 ng/µL and the second gave 95 ng/µL.": ("The second gave 212 ng/µL.",),
        # what comes before a reading with nothing behind it is its own word, not the row's
        "Moved 3 plates to kan 100 mg/L and 4 plates to hyg 25 mg/L.": ("The kan plates have 25 mg/L.",),
        # and what has a verb or a place of its own is no second item
        "The old ladder took 5 µL and 10 µL went to the new one.": ("The old ladder took 10 µL.",),
        "Gave the old plate 5 µL IPTG and 10 µL IPTG to the new one.": ("The old plate got 10 µL.",),
        "Sterilized the seeds in 20 mL and rinsed them in 50 mL water.": ("You sterilized them in 50 mL.",),
    }

    def test_what_a_note_says_may_be_said(self):
        for note, right in self.RIGHT.items():
            for said in right:
                with self.subTest(said, note=note):
                    self.assertEqual(beside.moved_a_number(said, note), "")

    def test_and_a_mix_up_may_not(self):
        for note, wrong in self.MIXED_UP.items():
            for said in wrong:
                with self.subTest(said, note=note):
                    self.assertNotEqual(beside.moved_a_number(said, note), "")


class ReadingsOfAnotherKind(unittest.TestCase):
    """An amount says nothing against an OD of the same plant. "How much timentin is in the selection plates?" was answered
    "I've left the numbers out": the notes had the tomato at OD 0.4, and the model's sentence had the tomato in it."""

    TWO_DAYS = ("the notebook, 2026-12-02\n## 10:05\n\nStarted the tomato cotyledon transformation with EHA105 carrying "
                "QR17. OD at 0.4, 20 minutes.\n\n## 16:40\n\nMoved the explants to selection with 100 mg/L kanamycin and "
                "300 mg/L timentin.\n\nthe notebook, 2026-12-21\n## 15:20\n\nInfiltrated four benthamiana with GV3101 "
                "QR17 at OD 0.5, two leaves each.")

    def test_a_number_with_its_own_word_is_said(self):
        for said in ("Your notes say the tomato selection plates have 300 milligrams per liter of timentin.",
                     "For the tomato you used 100 mg/L kanamycin.", "The tomato selection has 300 mg/L.",
                     "You used timentin at 300 mg/L for the tomato transformation with EHA105."):
            with self.subTest(said):
                self.assertEqual(beside.moved_a_number(said, self.TWO_DAYS), "")

    def test_on_the_wrong_thing_it_is_not(self):
        for said in ("You infiltrated benthamiana at OD 0.4.", "The tomato was at OD 0.5.",
                     "The selection plates have 300 mg/L kanamycin.", "The benthamiana got 300 mg/L."):
            with self.subTest(said):
                self.assertNotEqual(beside.moved_a_number(said, self.TWO_DAYS), "")

    def test_a_volume_to_make_is_of_whatever_they_were_at(self):
        """"And for a liter?" has no word beside it, and the Tris had stood at 50 mM."""
        asked = "How do I make 500 milliliters of 50 millimolar Tris?\nAnd for a liter?"
        self.assertEqual(beside.moved_a_number("For a liter of 50 millimolar Tris, weigh out 6.06 grams.", asked), "")


if __name__ == "__main__":
    unittest.main()
