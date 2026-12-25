"""The culture register: what is taken from an entry, what is refused, and how it is said.

Every entry in here is made up. None of it is anything the scientist said (checks/theirs.py), and the plants are not
the ones on this bench.
"""

import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from puck_server import cultures, notebook


ENTRY = (
    "So I moved the mint callus on today. It had been on MS with BAP since December the 6th, and it looks friable, "
    "two clean shoots at the base. Then the basil plate from December 11th, which has put on a lot of surface since "
    "the weekend. The thyme seed I sowed three weeks ago is about a third up."
)


class Reading(unittest.TestCase):
    """What the box's model says an entry holds, against what the entry really holds."""

    on = date(2026, 12, 23)

    def read(self, rows):
        return cultures.read(ENTRY, {"cultures": rows}, self.on)

    def test_a_culture_it_quotes_is_registered_with_what_it_is_on(self):
        got = self.read([{"name": "the mint callus", "what": "mint", "medium": "MS with BAP",
                          "moved": "today", "said": "it looks friable, two clean shoots at the base"}])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].name, "mint callus")          # ("the" is not part of a name)
        self.assertEqual(got[0].what, "mint")
        self.assertEqual(got[0].medium, "MS with BAP")
        self.assertEqual(got[0].moved, "2026-12-23")
        self.assertEqual(got[0].seen[0].said, "it looks friable, two clean shoots at the base")

    def test_a_day_in_the_entry_is_read_as_the_day_it_was(self):
        got = self.read([{"name": "the basil plate", "what": "basil", "medium": "",
                          "moved": "December 11th", "said": "has put on a lot of surface since the weekend"}])
        self.assertEqual(got[0].moved, "2026-12-11")

    def test_so_many_weeks_ago_is_counted_back_from_the_entry(self):
        got = self.read([{"name": "the thyme seed", "what": "thyme", "medium": "", "moved": "three weeks ago",
                          "said": "is about a third up"}])
        self.assertEqual(got[0].moved, "2026-12-02")

    def test_words_the_entry_does_not_hold_are_dropped(self):
        """The one guard that matters: a culture Puck made up is worse than one it missed."""
        got = self.read([{"name": "the mint callus", "what": "mint", "medium": "",
                          "moved": "", "said": "the callus is doing very well and should be ready to move on"}])
        self.assertEqual(got[0].seen, [])        # it never said that
        self.assertEqual(got[0].name, "mint callus")

    def test_a_culture_the_entry_never_mentions_is_refused(self):
        self.assertEqual(self.read([{"name": "the oregano plate", "what": "oregano", "medium": "MS",
                                     "moved": "today", "said": "growing well"}]), [])

    def test_a_day_ahead_of_the_entry_is_not_believed(self):
        got = self.read([{"name": "the mint callus", "what": "", "medium": "", "moved": "2027-03-04", "said": ""}])
        self.assertEqual(got[0].moved, "")

    def test_the_hums_it_was_dictated_with_do_not_stop_a_quote(self):
        said = "So I, uh, moved the sage on today. Um, it looks friable, two shoots at the base."
        got = cultures.read(said, {"cultures": [{"name": "the sage", "what": "sage", "medium": "", "moved": "today",
                                                 "said": "it looks friable, two shoots at the base"}]}, self.on)
        self.assertEqual(got[0].seen[0].said, "it looks friable, two shoots at the base")

    def test_nothing_sensible_back_from_the_box_is_nothing_registered(self):
        for listed in (None, {}, {"cultures": None}, {"cultures": [None, 3, "mint"]}, {"cultures": [{}]}):
            self.assertEqual(cultures.read(ENTRY, listed, self.on), [], listed)

    def test_the_same_name_twice_is_one_culture(self):
        got = self.read([{"name": "the mint callus", "what": "mint", "medium": "", "moved": "", "said": ""},
                         {"name": "the mint callus", "what": "", "medium": "MS with BAP", "moved": "", "said": ""}])
        self.assertEqual(len(got), 1)

    def test_an_entry_about_no_living_thing_never_goes_to_the_box(self):
        self.assertFalse(cultures.spoken_of("I weighed out 5.4 grams of salts and brought it up to a liter."))
        self.assertTrue(cultures.spoken_of("I replated the callus onto fresh medium."))


class LongEntries(unittest.TestCase):
    """What a bench evening of six or seven hundred words does to the box's model, and what was done about it."""

    def test_a_long_entry_is_cut_at_its_sentences(self):
        one = "I moved the mint on. " * 60                    # 300 words
        pieces = cultures.in_pieces(one)
        self.assertGreater(len(pieces), 1)
        self.assertLessEqual(len(pieces), cultures.MOST_PIECES)
        for p in pieces:
            self.assertLessEqual(len(p.split()), cultures.IN_ONE_GO + 10, p[:40])
        self.assertTrue(all(p.strip() for p in pieces))

    def test_a_short_entry_is_one_piece(self):
        said = "I moved the mint callus on today. It looks friable."
        self.assertEqual(cultures.in_pieces(said), [said])
        self.assertEqual(cultures.in_pieces(""), [])
        self.assertEqual(cultures.in_pieces("   "), [])

    def test_a_sentence_longer_than_a_piece_is_still_a_piece(self):
        one = "I moved " + "the mint and the basil and the sage " * 40 + "on today."
        self.assertEqual(len(cultures.in_pieces(one)), 1)

    def test_what_the_model_may_write_grows_with_the_entry(self):
        """A fixed allowance cut the JSON off mid-answer on a long entry, which parses as nothing at all."""
        self.assertLess(cultures.cultures_most("a short one"), cultures.cultures_most(" ".join(["word"] * 400)))
        self.assertLessEqual(cultures.cultures_most(" ".join(["word"] * 5000)), cultures.CULTURES_LONGEST)

    def test_pieces_are_put_back_together_as_one_list(self):
        first = [cultures.Culture(name="mint callus", what="mint", seen=[cultures.Seen("2026-12-23", "green")])]
        later = [cultures.Culture(name="mint callus", medium="fresh MS with BAP", moved="2026-12-23",
                                  seen=[cultures.Seen("2026-12-23", "friable")]),
                 cultures.Culture(name="basil plate", what="basil")]
        got = cultures.together(first, later)
        self.assertEqual([c.name for c in got], ["mint callus", "basil plate"])
        self.assertEqual(got[0].medium, "fresh MS with BAP")
        self.assertEqual([s.said for s in got[0].seen], ["green", "friable"])

    def test_said_shorter_the_second_time_it_is_the_same_plate(self):
        got = cultures.together([cultures.Culture(name="plate marked D", what="may be the marjoram")],
                                [cultures.Culture(name="plate D", what="marjoram",
                                                  seen=[cultures.Seen("2026-12-23", "every seed up")])])
        self.assertEqual([c.name for c in got], ["plate marked D"])
        self.assertEqual(got[0].what, "marjoram")
        self.assertEqual([s.said for s in got[0].seen], ["every seed up"])

    def test_but_a_bare_name_that_two_plates_answer_to_is_left_apart(self):
        got = cultures.together([cultures.Culture(name="sage callus from the 6th", what="sage"),
                                 cultures.Culture(name="sage callus from the 20th", what="sage")],
                                [cultures.Culture(name="sage callus",
                                                  seen=[cultures.Seen("2026-12-23", "one clump slimy")])])
        self.assertEqual(len(got), 3)
        self.assertEqual([len(c.seen) for c in got], [0, 0, 1])

    def test_a_name_they_correct_themselves_on_takes_the_later_word(self):
        """They name a plate, guess at what it is, and put themselves right a sentence later."""
        got = cultures.together([cultures.Culture(name="plate D", what="may be the marjoram")],
                                [cultures.Culture(name="plate D", what="marjoram")])
        self.assertEqual(got[0].what, "marjoram")


class InTheFile(unittest.TestCase):
    """The register is the markdown file, and theirs to change."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.was, notebook.NOTEBOOK_DIR = notebook.NOTEBOOK_DIR, Path(self.tmp.name)
        self.addCleanup(lambda: setattr(notebook, "NOTEBOOK_DIR", self.was))

    def test_what_is_written_is_read_back_the_same(self):
        c = cultures.Culture(name="mint callus", what="mint", medium="MS with BAP", moved="2026-12-06",
                             names=["the mint"], seen=[cultures.Seen("2026-12-23", "friable, nothing growing on it")])
        cultures.note([c], date(2026, 12, 23))
        back = cultures.all()
        self.assertEqual(len(back), 1)
        self.assertEqual((back[0].name, back[0].what, back[0].medium, back[0].moved), ("mint callus", "mint", "MS with BAP", "2026-12-06"))
        self.assertEqual(back[0].names, ["the mint"])
        self.assertEqual(back[0].seen, [cultures.Seen("2026-12-23", "friable, nothing growing on it")])

    def test_a_second_entry_adds_to_the_culture_it_already_knows(self):
        cultures.note([cultures.Culture(name="mint callus", what="mint", medium="MS with BAP", moved="2026-12-06",
                                        seen=[cultures.Seen("2026-12-20", "green")])], date(2026, 12, 20))
        cultures.note([cultures.Culture(name="the mint", what="", medium="fresh MS with BAP", moved="2026-12-23",
                                        seen=[cultures.Seen("2026-12-23", "friable now")])], date(2026, 12, 23))
        known = cultures.all()
        self.assertEqual(len(known), 1)
        self.assertEqual(known[0].medium, "fresh MS with BAP")
        self.assertEqual(known[0].moved, "2026-12-23")
        self.assertEqual([s.said for s in known[0].seen], ["green", "friable now"])
        self.assertIn("the mint", known[0].names)

    def test_the_same_thing_said_twice_in_a_day_is_kept_once(self):
        for _ in range(2):
            cultures.note([cultures.Culture(name="mint callus", seen=[cultures.Seen("2026-12-23", "friable")])],
                          date(2026, 12, 23))
        self.assertEqual(len(cultures.all()[0].seen), 1)

    def test_a_name_that_fits_two_cultures_is_put_on_neither(self):
        """Two plates of one line, told apart only by where they came in the telling: a note on the wrong one is a lie
        about an experiment, so it goes on neither and Puck asks."""
        cultures.note([cultures.Culture(name="mint callus from the 6th", what="mint", moved="2026-12-06"),
                       cultures.Culture(name="mint callus from the 20th", what="mint", moved="2026-12-20")],
                      date(2026, 12, 20))
        unsure = cultures.note([cultures.Culture(name="mint callus", what="mint",
                                                 seen=[cultures.Seen("2026-12-23", "dividing")])], date(2026, 12, 23))
        self.assertEqual([c.name for c in unsure], ["mint callus"])
        self.assertEqual([len(c.seen) for c in cultures.all()], [0, 0])

    def test_two_plates_of_one_line_stay_two(self):
        """They were made one, and the second one's day was written onto the first one's record, because a name that
        did not fit fell back to what the culture was -- and every plate of a line is the same thing by that measure."""
        cultures.note([cultures.Culture(name="mint callus from the 6th", what="mint", moved="2026-12-06"),
                       cultures.Culture(name="mint callus from the 20th", what="mint", moved="2026-12-20")],
                      date(2026, 12, 20))
        known = cultures.all()
        self.assertEqual(sorted(c.name for c in known), ["mint callus from the 20th", "mint callus from the 6th"])
        self.assertEqual(sorted(c.moved for c in known), ["2026-12-06", "2026-12-20"])
        self.assertEqual([c.names for c in known], [[], []])

    def test_what_they_write_in_it_themselves_is_read(self):
        notebook.write_list(cultures.path(), ["# Cultures", "", "## basil plate", "- what: basil",
                                              "- on: MS with gelrite", "- moved on: 2026-12-11",
                                              "- 2026-12-12: two shoots"])
        known = cultures.all()
        self.assertEqual(known[0].what, "basil")
        self.assertEqual(known[0].days_since(date(2026, 12, 25)), 14)

    def test_a_file_full_of_nonsense_is_no_answer_that_fails(self):
        notebook.write_list(cultures.path(), ["not a register at all", "## ", "- what:", "- moved on: never"])
        self.assertEqual([c.name for c in cultures.all()], [])

    def test_one_can_be_taken_out(self):
        cultures.note([cultures.Culture(name="mint callus"), cultures.Culture(name="basil plate")], date(2026, 12, 23))
        self.assertTrue(cultures.forget("mint callus"))
        self.assertEqual([c.name for c in cultures.all()], ["basil plate"])
        self.assertFalse(cultures.forget("mint callus"))


class WhatIsKept(unittest.TestCase):
    """What the register must not do to what it already holds, or to what they wrote in it."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.was, notebook.NOTEBOOK_DIR = notebook.NOTEBOOK_DIR, Path(self.tmp.name)
        self.addCleanup(lambda: setattr(notebook, "NOTEBOOK_DIR", self.was))

    def test_their_own_lines_survive_a_write(self):
        """The file is theirs, and its header says to change it: a rebuild from the fields Puck understands threw
        away a note of their own, a heading of their own, and a culture written in a plainer shape."""
        notebook.write_list(cultures.path(), [
            "# My cultures", "", "Mine, not Puck's: the sage lines all came off one seed lot.", "",
            "## sage callus A", "- what: sage", "- moved on: 2026-12-06",
            "  the stock plant is the one by the window, NOT the roadside cutting",
            "- 2026-12-07: clean", "", "## To split next", "sage callus A is the one I care about.", ""])
        cultures.note([cultures.Culture(name="basil plate", what="basil", moved="2026-12-20")], date(2026, 12, 20))
        page = cultures.path().read_text()
        for mine in ("Mine, not Puck's: the sage lines all came off one seed lot.",
                     "the stock plant is the one by the window, NOT the roadside cutting",
                     "## To split next", "sage callus A is the one I care about."):
            self.assertIn(mine, page, mine)
        self.assertIn("## basil plate", page)

    def test_their_own_observations_are_not_dropped_to_pucks_cap(self):
        lines = ["# Cultures", "", "## sage callus", "- what: sage"]
        lines += [f"- 2026-11-{day:02d}: looked at it" for day in range(1, 21)]
        notebook.write_list(cultures.path(), lines)
        cultures.note([cultures.Culture(name="basil plate", what="basil")], date(2026, 12, 20))
        sage = [c for c in cultures.all() if c.name == "sage callus"][0]
        self.assertEqual(len(sage.seen), 20)

    def test_a_day_is_never_moved_backwards(self):
        """"I moved it on today; it had been on MS with BAP since the 6th" -- a model quoting the second clause is faithful
        and wrong about the last move, and that is the number "what needs moving on" is read off."""
        cultures.note([cultures.Culture(name="sage callus", moved="2026-12-22")], date(2026, 12, 22))
        cultures.note([cultures.Culture(name="sage callus", moved="2026-12-08")], date(2026, 12, 23))
        self.assertEqual(cultures.all()[0].moved, "2026-12-22")

    def test_the_same_thing_said_at_more_length_replaces_it(self):
        cultures.note([cultures.Culture(name="sage callus", seen=[cultures.Seen("2026-12-23", "four jars, all clean")])],
                      date(2026, 12, 23))
        cultures.note([cultures.Culture(name="sage callus",
                                        seen=[cultures.Seen("2026-12-23", "four jars, all clean, growing away")])],
                      date(2026, 12, 23))
        self.assertEqual([s.said for s in cultures.all()[0].seen], ["four jars, all clean, growing away"])

    def test_which_plate_a_mention_lands_on_is_not_the_models_list_order(self):
        """Matched against the list as it grew, a bare name listed after a specific one of the same entry was pinned
        to that plate, and nothing was reported as unsure."""
        one = cultures.Culture(name="sage callus from the 6th", what="sage", moved="2026-12-06")
        both = cultures.Culture(name="sage callus", what="sage", seen=[cultures.Seen("2026-12-23", "one clump slimy")])
        unsure = cultures.note([one, both], date(2026, 12, 23))
        names = sorted(c.name for c in cultures.all())
        self.assertEqual(names, ["sage callus", "sage callus from the 6th"])
        self.assertEqual([c.seen for c in cultures.all() if c.name == "sage callus from the 6th"], [[]])
        self.assertEqual(unsure, [])

    def test_two_headings_of_one_name_do_not_swallow_every_mention(self):
        notebook.write_list(cultures.path(), ["# Cultures", "", "## borage callus", "- what: borage", "",
                                              "## borage callus", "- what: borage", ""])
        unsure = cultures.note([cultures.Culture(name="borage callus",
                                                 seen=[cultures.Seen("2026-12-23", "dividing")])], date(2026, 12, 23))
        self.assertEqual(unsure, [])
        self.assertEqual([len(c.seen) for c in cultures.all()], [1, 0])


class Asking(unittest.TestCase):
    """Finding the one they mean, and what has sat longest."""

    def setUp(self):
        self.known = [
            cultures.Culture(name="mint callus", what="mint", medium="MS with BAP", moved="2026-12-06",
                             names=["the mint"], seen=[cultures.Seen("2026-12-23", "friable, nothing growing on it")]),
            cultures.Culture(name="basil plate", what="basil", medium="MS with gelrite", moved="2026-12-21"),
            cultures.Culture(name="thyme seed", what="thyme", moved="2026-12-02"),
        ]

    def test_every_word_they_say_has_to_fit(self):
        self.assertEqual([c.name for c in cultures.find("the mint callus", self.known)], ["mint callus"])
        self.assertEqual([c.name for c in cultures.find("the mint", self.known)], ["mint callus"])
        self.assertEqual([c.name for c in cultures.find("basil", self.known)], ["basil plate"])
        self.assertEqual(cultures.find("the oregano", self.known), [])

    def test_what_has_sat_longest_comes_first(self):
        self.assertEqual([c.name for c in cultures.due(date(2026, 12, 25), self.known)],
                         ["thyme seed", "mint callus", "basil plate"])

    def test_said_out_loud_it_quotes_them_and_judges_nothing(self):
        said = cultures.aloud(self.known[0], date(2026, 12, 25))
        self.assertIn("Mint callus", said)
        self.assertIn("on MS with BAP", said)
        self.assertIn("19 days ago", said)
        self.assertIn("friable, nothing growing on it", said)
        self.assertNotIn("doing well", said)

    def test_a_long_observation_is_cut_short_when_spoken(self):
        """The register keeps every word; an answer at the bench cannot be twenty seconds of them."""
        long = ("it looks friable all over, with two shoots at the base of each of the four, " * 6).strip()
        c = cultures.Culture(name="mint callus", seen=[cultures.Seen("2026-12-25", long)])
        said = cultures.aloud(c, date(2026, 12, 25))
        self.assertLess(len(said), 300)
        self.assertIn("there's more", said)
        self.assertTrue(long.startswith(said.split("you said: ")[1].split(", and there's more")[0][:40]))

    def test_a_short_observation_is_spoken_whole(self):
        c = cultures.Culture(name="mint callus", seen=[cultures.Seen("2026-12-25", "friable, nothing growing on it")])
        said = cultures.aloud(c, date(2026, 12, 25))
        self.assertIn("friable, nothing growing on it", said)
        self.assertNotIn("there's more", said)

    def test_more_than_one_is_asked_about_never_picked(self):
        two = [cultures.Culture(name="mint callus from the 6th", what="mint"),
               cultures.Culture(name="mint callus from the 20th", what="mint")]
        fits = cultures.find("the mint callus", two)
        self.assertEqual(len(fits), 2)
        self.assertIn("Which one?", cultures.which_one(fits))

    def test_a_day_they_name_picks_one_of_several(self):
        two = [cultures.Culture(name="mint callus from the 6th", what="mint", moved="2026-12-06"),
               cultures.Culture(name="mint callus from the 20th", what="mint", moved="2026-12-20")]
        self.assertEqual([c.name for c in cultures.find("the mint callus from December 6th", two)],
                         ["mint callus from the 6th"])


class AWeekLastTuesday(unittest.TestCase):
    """The day phrases that count back from another day, not from the entry. "a week last Tuesday" was read as last
    Tuesday -- seven days out, in the one number "what needs moving on" is read off (2026-12-25)."""

    on = date(2026, 12, 25)                 # a Friday

    def day(self, said: str) -> str:
        return cultures._day_gone_by(said, self.on)

    def test_a_week_back_from_the_weekday(self):
        self.assertEqual(self.day("a week last Tuesday"), "2026-12-15")
        self.assertEqual(self.day("a week ago last Tuesday"), "2026-12-15")
        self.assertEqual(self.day("two weeks last Tuesday"), "2026-12-08")
        self.assertEqual(self.day("a fortnight last Tuesday"), "2026-12-08")

    def test_the_weekday_it_lands_on_is_that_weekday(self):
        for said in ("a week last Tuesday", "a week ago last Tuesday", "a fortnight last Tuesday"):
            with self.subTest(said):
                self.assertEqual(date.fromisoformat(self.day(said)).weekday(), 1)

    def test_the_entrys_own_weekday_goes_a_week_further(self):
        """Said on a Friday, "a week last Friday" is not today minus seven."""
        self.assertEqual(self.day("a week last Friday"), "2026-12-11")

    def test_the_plainer_phrases_are_unchanged(self):
        for said, want in (("last Tuesday", "2026-12-22"), ("on Tuesday", "2026-12-22"), ("a week ago", "2026-12-18"),
                           ("two weeks ago", "2026-12-11"), ("three days ago", "2026-12-22"),
                           ("yesterday", "2026-12-24"), ("December 6th", "2026-12-06"), ("the 29th", "2026-11-29")):
            with self.subTest(said):
                self.assertEqual(self.day(said), want)

    def test_a_week_that_names_no_day_is_no_day(self):
        """"the week before last" is a week, not a day: Puck is not to pick one out of it."""
        for said in ("the week before last", "last week", "a couple of weeks back", "earlier in the month"):
            with self.subTest(said):
                self.assertEqual(self.day(said), "")

    def test_the_whole_phrase_is_taken_off_a_mention(self):
        """find() strips the day before matching, so the "week" must not be left behind as a telling word."""
        two = [cultures.Culture(name="fennel plate", what="fennel", moved="2026-12-15"),
               cultures.Culture(name="borage plate", what="borage", moved="2026-12-22")]
        self.assertEqual([c.name for c in cultures.find("the fennel plate a week last Tuesday", two)],
                         ["fennel plate"])


if __name__ == "__main__":
    unittest.main()
