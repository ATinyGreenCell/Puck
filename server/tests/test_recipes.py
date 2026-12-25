"""The recipes taken from lab entries: what stands up, what is refused, and the one word it says by itself.

Every entry in here is made up. None of it is anything the scientist said (checks/theirs.py).
"""

import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from puck_server import notebook, recipes


ENTRY = (
    "Okay, so I'm making up the wash buffer. Sodium citrate at 2.94 grams per liter, into 1 liter of water, and then "
    "the pH comes up to 5.6 with one molar sodium hydroxide. No agar in this one and no sugar either. Then I set it "
    "with gelrite at 3 grams per liter."
)


def part(what, how_much=""):
    return {"what": what, "how_much": how_much}


class Reading(unittest.TestCase):

    on = date(2026, 12, 25)

    def read(self, **row):
        return recipes.read(ENTRY, {"name": "the wash buffer", "volume": "1 liter",
                                    "ph": "5.6 with one molar sodium hydroxide",
                                    "parts": [part("sodium citrate", "2.94 grams per liter")], **row}, self.on)

    def test_a_recipe_it_quotes_is_kept_in_their_words(self):
        name, batch = self.read()
        self.assertEqual(name, "wash buffer")                       # ("the" is not part of the name)
        self.assertEqual(batch.volume, "1 liter")
        self.assertEqual(batch.day, "2026-12-25")
        self.assertIn("sodium citrate at 2.94 grams per liter", batch.parts)
        self.assertIn("pH 5.6 with one molar sodium hydroxide", batch.parts)

    def test_what_the_entry_does_not_say_is_dropped(self):
        name, batch = self.read(parts=[part("sodium citrate", "2.94 grams per liter"),
                                       part("sucrose", "30 grams per liter")])
        self.assertEqual(batch.parts, ["sodium citrate at 2.94 grams per liter",
                                       "pH 5.6 with one molar sodium hydroxide"])

    def test_the_two_halves_of_a_part_are_held_against_the_entry_apart(self):
        """The model writes what it is and how much as one phrase of its own; each half stands in the entry, the
        phrase does not. Held against it whole, most of a real medium was thrown away (2026-12-25)."""
        _, batch = self.read(parts=[part("sodium citrate", "2.94 grams per liter")])
        self.assertIn("sodium citrate at 2.94 grams per liter", batch.parts)

    def test_a_part_whose_name_the_entry_does_not_hold_is_dropped_whole(self):
        _, batch = self.read(parts=[part("sucrose", "2.94 grams per liter")])
        self.assertEqual(batch.parts, ["pH 5.6 with one molar sodium hydroxide"])

    def test_a_part_with_no_amount_is_still_a_part(self):
        _, batch = self.read(parts=[part("gelrite")])
        self.assertIn("gelrite", batch.parts)

    def test_a_medium_the_entry_never_names_is_refused(self):
        self.assertIsNone(self.read(name="the rooting medium"))
        self.assertIsNone(self.read(name=""))

    def test_nothing_sensible_back_from_the_box_is_no_recipe(self):
        for listed in (None, {}, {"name": "the wash buffer"}, {"name": "the wash buffer", "parts": "citrate"},
                       {"name": "the wash buffer", "parts": [None, 3, "citrate", {}]}):
            self.assertIsNone(recipes.read(ENTRY, listed, self.on), listed)

    def test_an_entry_that_makes_nothing_never_goes_to_the_box(self):
        self.assertFalse(recipes.making("I replated the callus onto fresh medium and it looks friable."))
        self.assertTrue(recipes.making("I'm making up a liter of the buffer and adjusting the pH."))

    def test_what_it_was_set_with_is_read_out_of_their_words(self):
        _, batch = self.read(parts=[part("sodium citrate", "2.94 grams per liter"),
                                    part("gelrite", "3 grams per liter")])
        self.assertEqual(batch.gel(), "gelrite")

    def test_a_part_they_say_they_left_out_is_written_as_none_of_it(self):
        """The model answers "agar" with "none" for an entry that says none of it went in. Put together
        as "agar, none" that read as a batch set with agar, so the next batch was told it disagreed with one -- the
        opposite of what the entry says, and the very mistake this file exists to catch (2026-12-25)."""
        for none in ("none", "No", "not added", "0", "n/a", "left out"):
            _, batch = self.read(parts=[part("agar", none)])
            self.assertIn("no agar", batch.parts, none)
            self.assertEqual(batch.gel(), "", none)

    def test_not_adding_agar_is_not_setting_it_with_agar(self):
        """A part that says there was none of it once made a batch set with it, and the next one disagreed."""
        self.assertEqual(recipes.Batch(day="2026-12-25", parts=["no agar in this one and no sugar either"]).gel(), "")


class InTheFile(unittest.TestCase):

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.was, notebook.NOTEBOOK_DIR = notebook.NOTEBOOK_DIR, Path(self.tmp.name)
        self.addCleanup(lambda: setattr(notebook, "NOTEBOOK_DIR", self.was))

    def batch(self, day="2026-12-25", parts=("sodium citrate at 2.94 grams per liter",), volume="1 liter"):
        return recipes.Batch(day=day, volume=volume, parts=[*parts])

    def test_what_is_written_is_read_back_the_same(self):
        recipes.note(("wash buffer", self.batch()))
        back = recipes.all()
        self.assertEqual(len(back), 1)
        self.assertEqual(back[0].name, "wash buffer")
        self.assertEqual(back[0].batches[0].volume, "1 liter")
        self.assertEqual(back[0].batches[0].parts, ["sodium citrate at 2.94 grams per liter"])

    def test_the_newest_batch_of_a_medium_comes_first(self):
        recipes.note(("wash buffer", self.batch(day="2026-12-20")))
        recipes.note(("wash buffer", self.batch(day="2026-12-25")))
        back = recipes.all()
        self.assertEqual(len(back), 1)
        self.assertEqual([b.day for b in back[0].batches], ["2026-12-25", "2026-12-20"])

    def test_a_medium_set_with_something_else_is_worth_a_word(self):
        recipes.note(("wash buffer", self.batch(parts=["set with gelrite at 3 grams per liter"], day="2026-12-20")))
        word = recipes.note(("wash buffer", self.batch(parts=["set with agar at 8.5 grams per liter"], day="2026-12-25")))
        self.assertIn("gelrite", word)
        self.assertIn("the 20th", word)                 # (a day said as a day, never read out as 2026-12-20)
        self.assertNotIn("2026-12-20", word)

    def test_the_same_setting_agent_twice_is_worth_nothing(self):
        recipes.note(("wash buffer", self.batch(parts=["set with gelrite at 3 grams per liter"], day="2026-12-20")))
        self.assertEqual(recipes.note(("wash buffer", self.batch(parts=["set with gelrite at 3 grams per liter"]))), "")

    def test_the_first_batch_of_a_medium_is_worth_nothing(self):
        self.assertEqual(recipes.note(("wash buffer", self.batch(parts=["set with agar at 8.5 grams per liter"]))), "")

    def test_what_they_write_in_it_themselves_is_read(self):
        notebook.write_list(recipes.path(), ["# Recipes", "", "## rooting medium", "- 2026-12-11, 500 mL",
                                             "  - half strength salts", "  - pH 5.7"])
        back = recipes.all()
        self.assertEqual(back[0].name, "rooting medium")
        self.assertEqual(back[0].batches[0].parts, ["half strength salts", "pH 5.7"])

    def test_a_file_full_of_nonsense_is_no_answer_that_fails(self):
        notebook.write_list(recipes.path(), ["not recipes", "## ", "- not a day", "  - a part with no batch"])
        self.assertEqual(recipes.all(), [])

    def test_the_one_they_mean_is_found_by_every_word_of_it(self):
        recipes.note(("wash buffer", self.batch()))
        recipes.note(("rooting medium", self.batch()))
        self.assertEqual([r.name for r in recipes.find("the wash buffer")], ["wash buffer"])
        self.assertEqual([r.name for r in recipes.find("wash")], ["wash buffer"])
        self.assertEqual(recipes.find("the shooting medium"), [])

    def test_one_can_be_taken_out(self):
        recipes.note(("wash buffer", self.batch()))
        self.assertTrue(recipes.forget("wash buffer"))
        self.assertEqual(recipes.all(), [])
        self.assertFalse(recipes.forget("wash buffer"))

    def test_their_own_recipe_is_not_deleted_by_a_write(self):
        """A medium they wrote in a plainer shape has no dated batch, and was dropped from the file altogether --
        heading and all -- at the next entry that made anything."""
        notebook.write_list(recipes.path(), ["# Recipes", "", "Mine: the rooting mix is the one that works.", "",
                                             "## rooting mix", "- half strength salts", "- 1 mg/L of the auxin",
                                             "- pH 5.7", ""])
        recipes.note(("wash buffer", self.batch()))
        page = recipes.path().read_text()
        for mine in ("Mine: the rooting mix is the one that works.", "## rooting mix", "- half strength salts",
                     "- pH 5.7"):
            self.assertIn(mine, page, mine)

    def test_the_newest_batch_is_the_newest_by_its_day(self):
        """A file they kept oldest-first made `differs` compare today's batch with one from weeks before the real
        last, so the one thing this file says unasked named the wrong gelling agent."""
        notebook.write_list(recipes.path(), ["# Recipes", "", "## potting mix",
                                             "- 2026-11-02, 500 mL", "  - set with agar at 8 grams per liter",
                                             "- 2026-12-18, 1 liter", "  - set with gelrite at 3 grams per liter", ""])
        self.assertEqual(recipes.all()[0].last().day, "2026-12-18")
        word = recipes.note(("potting mix", self.batch(parts=["set with gelrite at 3 grams per liter"])))
        self.assertEqual(word, "")                      # (the last time really was gelrite)

    def test_two_batches_of_one_medium_in_a_day_are_two(self):
        recipes.note(("wash buffer", self.batch(volume="1 liter")))
        recipes.note(("wash buffer", self.batch(volume="500 mL")))
        self.assertEqual(sorted(b.volume for b in recipes.all()[0].batches), ["1 liter", "500 mL"])

    def test_a_name_that_fits_two_media_adds_no_third(self):
        recipes.note(("wash buffer", self.batch()))
        recipes.note(("wash buffer two", self.batch()))
        recipes.note(("wash buffer", self.batch(day="2026-12-26")))
        self.assertEqual(sorted(r.name for r in recipes.all()), ["wash buffer", "wash buffer two"])

    def test_the_two_halves_of_a_part_must_stand_together(self):
        """Each half is a true quote; the pairing was the model's. An entry that weighed one thing and later topped
        up a stock gave the register the stock's strength on the thing it never weighed (2026-12-25)."""
        entry = ("Making up a liter of the shooting medium. The salts went in at 4.4 grams per liter. I also put a "
                 "bit of the cytokinin in, I did not weigh it. Separately I topped up the kanamycin, and that one "
                 "is at 50 milligrams per milliliter.")
        got = recipes.read(entry, {"name": "the shooting medium", "volume": "a liter", "ph": "",
                                   "parts": [part("the salts", "4.4 grams per liter"),
                                             part("the cytokinin", "50 milligrams per milliliter")]}, date(2026, 12, 25))
        self.assertIsNotNone(got)
        self.assertIn("the salts at 4.4 grams per liter", got[1].parts)
        self.assertIn("the cytokinin", got[1].parts)
        self.assertNotIn("the cytokinin at 50 milligrams per milliliter", got[1].parts)

    def test_read_back_it_is_their_words_and_the_day(self):
        recipes.note(("wash buffer", self.batch(parts=["sodium citrate at 2.94 grams per liter", "pH 5.8"])))
        said = recipes.aloud(recipes.all()[0])
        self.assertIn("wash buffer, 1 liter", said)
        self.assertNotIn("2026-12-25", said)
        self.assertIn("sodium citrate at 2.94 grams per liter", said)


if __name__ == "__main__":
    unittest.main()
