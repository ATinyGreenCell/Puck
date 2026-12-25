"""Asking after the cultures and the media, through the session: what Puck says, and what it refuses to guess.

Every culture and medium in here is made up (checks/theirs.py).
"""

import sys
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402, F401
from test_audit_blind_asks import FastTalk  # noqa: E402

from puck_server import commands, cultures, notebook, recipes  # noqa: E402
from puck_server.commands import Command  # noqa: E402


def mint(**more):
    return cultures.Culture(name="mint callus", what="mint", medium="MS with BAP", moved="2026-12-06",
                            seen=[cultures.Seen("2026-12-23", "friable, nothing growing on it")], **more)


class Sentences(unittest.TestCase):
    """The words, against a register given to the parser rather than read off the disk."""

    known = [mint(), cultures.Culture(name="basil plate", what="basil", medium="MS with gelrite", moved="2026-12-21")]
    media = [recipes.Recipe(name="wash buffer", batches=[recipes.Batch(day="2026-12-23", volume="1 liter",
                                                                       parts=["sodium citrate at 2.94 grams per liter"])])]

    def test_asking_after_one(self):
        for said, which in (("How's the mint callus?", "the mint callus"),
                            ("How is the mint callus doing?", "the mint callus"),
                            ("So how's the mint getting on?", "the mint"),
                            ("Tell me about the mint callus.", "the mint callus"),
                            ("What's the mint callus on?", "the mint callus")):
            self.assertEqual(cultures.parse(said, self.known), Command("culture_ask", text=which), said)

    def test_asking_when_it_was_last_moved(self):
        for said in ("When did I last move the mint callus on?", "When did I move the basil plate on?",
                     "When did we last subculture the mint callus?"):
            self.assertEqual(cultures.parse(said, self.known).kind, "culture_moved", said)

    def test_the_whole_register_and_what_has_sat_longest(self):
        for said in ("What cultures do I have?", "What have I got in culture?", "What's growing?", "List my cultures."):
            self.assertEqual(cultures.parse(said, self.known), Command("culture_list"), said)
        for said in ("What needs moving on?", "What needs transferring?", "What's been sitting the longest?",
                     "What's due?"):
            self.assertEqual(cultures.parse(said, self.known), Command("culture_due"), said)

    def test_a_question_about_something_that_is_not_a_culture_is_no_command(self):
        """"How's X?" is how they ask after the weather, the Wi-Fi and the printers: only a culture in the register
        makes it a culture's question."""
        for said in ("How's the weather?", "How's the Wi-Fi?", "How's the Prusa?", "How's the oregano?",
                     "How are you?", "How's it going?"):
            self.assertIsNone(cultures.parse(said, self.known), said)

    def test_asking_after_a_medium(self):
        for said in ("What's in my wash buffer?", "What's my wash buffer?", "How do I make the wash buffer?",
                     "What did I put in the wash buffer?", "What's the recipe for the wash buffer?"):
            self.assertEqual(recipes.parse(said, self.media).kind, "recipe_ask", said)
        self.assertEqual(recipes.parse("List my media.", self.media), Command("recipe_list"))

    def test_a_medium_never_made_is_no_command(self):
        for said in ("What's in my coffee?", "What's the recipe for bread?", "What's my name?", "What's the time?"):
            self.assertIsNone(recipes.parse(said, self.media), said)


class Through(FastTalk):
    """Through the session, with a notebook of its own."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        cultures.note([mint(), cultures.Culture(name="basil plate", what="basil", medium="MS with gelrite",
                                                moved=(date.today().replace(day=1)).isoformat())], date.today())

    async def test_it_reads_back_their_own_words_and_judges_nothing(self):
        said = await self.say("How's the mint callus?")
        self.assertIn("Mint callus", said)
        self.assertIn("MS with BAP", said)
        self.assertIn("friable, nothing growing on it", said)
        self.assertNotIn("doing well", said)

    async def test_a_culture_it_has_never_heard_of_goes_to_the_model(self):
        """Nothing in the register fits, so it is no command at all and the conversation has it."""
        self.assertIsNone(commands.parse("How's the oregano plate?"))

    async def test_two_of_a_line_are_asked_about_never_picked(self):
        cultures.note([cultures.Culture(name="sage callus from the 1st", what="sage", moved="2026-12-01",
                                        seen=[cultures.Seen("2026-12-01", "just split")]),
                       cultures.Culture(name="sage callus from the 8th", what="sage", moved="2026-12-08",
                                        seen=[cultures.Seen("2026-12-08", "one clump gone slimy")])],
                      date.today())
        said = await self.say("How's the sage callus?")
        self.assertIn("Which one?", said)

    async def test_and_the_answer_to_which_one_is_heard(self):
        """Puck must not ask a question it cannot hear the answer to: these went to the model, which has no
        register, and the question was a dead end (2026-12-25)."""
        cultures.note([cultures.Culture(name="sage callus from the 1st", what="sage", moved="2026-12-01",
                                        seen=[cultures.Seen("2026-12-01", "just split")]),
                       cultures.Culture(name="sage callus from the 8th", what="sage", moved="2026-12-08",
                                        seen=[cultures.Seen("2026-12-08", "one clump gone slimy")])],
                      date.today())
        self.assertIn("Which one?", await self.say("How's the sage callus?"))
        said = await self.say("The one from the 8th.")
        self.assertIn("one clump gone slimy", said)
        self.assertNotIn("just split", said)

    async def test_two_media_of_a_name_are_asked_about_too(self):
        recipes.note(("wash buffer", recipes.Batch(day="2026-12-20", parts=["salts at 4.3 grams per liter"])))
        recipes.note(("wash buffer two", recipes.Batch(day="2026-12-21", parts=["salts at 2.1 grams per liter"])))
        said = await self.say("What's in my wash buffer?")
        self.assertIn("Which one?", said)
        self.assertIn("2.1 grams per liter", await self.say("The wash buffer two."))

    async def test_the_list_says_how_long_each_has_sat(self):
        said = await self.say("What cultures do I have?")
        self.assertIn("Mint callus", said)          # (each line is a spoken sentence, so each begins with a capital)
        self.assertIn("Basil plate", said)
        self.assertIn("days ago", said)

    async def test_a_recipe_is_read_back_in_their_words(self):
        recipes.note(("wash buffer", recipes.Batch(day="2026-12-23", volume="1 liter",
                                                   parts=["sodium citrate at 2.94 grams per liter", "pH 5.8"])))
        said = await self.say("What's in my wash buffer?")
        self.assertIn("sodium citrate at 2.94 grams per liter", said)
        self.assertIn("1 liter", said)

    async def test_with_nothing_written_down_it_says_where_it_would_come_from(self):
        for c in cultures.all():
            cultures.forget(c.name)
        said = await self.say("What cultures do I have?")
        self.assertIn("lab entry", said)

    async def test_adding_to_a_note_puts_it_on_the_same_entry(self):
        await self.say("Note that the first flask went in at nine.")
        said = await self.say("Add to the note that the second went in at half past.")
        self.assertIn("Added to it.", said)
        page = notebook.day_file(datetime.now()).read_text()
        self.assertIn("The first flask went in at nine", page)
        self.assertIn("The second went in at half past", page)

    async def test_adding_with_no_note_of_today_says_so(self):
        said = await self.say("Add to the note that the second went in at half past.")
        self.assertIn("no note from today", said)


class TakingOneOut(FastTalk):
    """"Forget the mint callus." It deletes what they said about a plate, so Puck asks first and "okay" is not a yes."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        cultures.note([mint()], date.today())
        recipes.note(("wash buffer", recipes.Batch(day="2026-12-23", volume="1 liter",
                                                   parts=["sodium citrate at 2.94 grams per liter"])))

    async def test_it_asks_before_it_takes_anything_out(self):
        said = await self.say("Forget the mint callus.")
        self.assertIn("mint callus", said)
        self.assertIn("Say yes", said)
        self.assertEqual([c.name for c in cultures.all()], ["mint callus"])   # still there

    async def test_and_takes_it_out_on_a_yes(self):
        await self.say("Forget the mint callus.")
        said = await self.say("Yes.")
        self.assertIn("out of your cultures", said)
        self.assertEqual(cultures.all(), [])

    async def test_an_okay_is_not_a_yes_for_this(self):
        """commands._TAKES_A_CLEAR_YES: "okay" is what people say while they think, or to somebody else."""
        await self.say("Forget the mint callus.")
        await self.say("Okay.")
        self.assertEqual([c.name for c in cultures.all()], ["mint callus"])

    async def test_a_no_leaves_it_alone(self):
        await self.say("Forget the mint callus.")
        await self.say("No, leave it.")
        self.assertEqual([c.name for c in cultures.all()], ["mint callus"])

    async def test_one_it_does_not_have_is_said_so_not_guessed_at(self):
        self.assertIsNone(commands.parse("Forget the oregano plate."))

    async def test_a_medium_goes_the_same_way(self):
        said = await self.say("Forget the wash buffer.")
        self.assertIn("Say yes", said)
        said = await self.say("Yes.")
        self.assertIn("out of your media", said)
        self.assertEqual(recipes.all(), [])

    async def test_forget_that_is_never_the_registers(self):
        """"Forget that" is about what was just said (forget_last, which needs the conversation to mean anything).
        The registers must not reach out and claim it because something of theirs is in the file."""
        for said in ("Forget that.", "Delete that.", "Forget about that.", "Forget it.", "Remove that one."):
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertFalse(cmd is not None and cmd.kind.startswith(("culture_", "recipe_")), cmd)
        self.assertEqual([c.name for c in cultures.all()], ["mint callus"])


if __name__ == "__main__":
    unittest.main()
