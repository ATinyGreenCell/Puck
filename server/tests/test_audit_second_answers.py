"""What a second look at this change found, pinned so it stays fixed (an audit of the audit, 2026-12-22).

Every class is one finding, named for what must hold. Puck is whole here but for its ears and its voice: the box, the
search service and their files are scripted (the harness of test_audit_blind_answers), and the notebook is in a
temporary folder.
"""

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from test_audit_blind_answers import _Puck

from puck_server import claims, own, quickparse, setpoints, sums
from puck_server.lookup import Page


# ---- 1. a source that isn't on the pages is cut out whole, or the sentence goes ------------------------------

class ASourceThatIsNotTherePutsNoHalfSentenceIntoTheAir(_Puck):
    """"According to Smith et al., agarose beads of 90 micrometers work best." had its source taken out as far as
    the pattern knew it, and "Et al., agarose beads of 90 micrometers work best." was spoken."""

    BEADS = Page("protocols.io", "Pull-down",
                 "Agarose beads of 90 micrometers bind 5 milligrams of protein. Spin them down at 500 g.")

    async def said(self, wrote: str) -> str:
        await self.puck("SEARCH: agarose bead size", wrote, pages=[self.BEADS])
        return await self.typed("What size of agarose beads do people use?")

    async def test_the_whole_citation_goes_with_the_name(self):
        for wrote in ("According to Table 2, beads of 90 micrometers work best.",
                      "According to Sigma's product page for agarose, the beads are 90 micrometers.",
                      "According to the Addgene plasmid repository, beads of 90 micrometers work best.",
                      "According to Bio-Rad's T100/96 manual, use beads of 90 micrometers.",
                      "According to Bio-Rad, which makes the column, the usual size is 90 micrometers."):
            with self.subTest(wrote):
                said = await self.said(wrote)
                self.assertIn("90 micrometers", said)
                for stump in ("Et al", "2, beads", "Product page", "Plasmid repository", "/96 manual", "Which makes"):
                    self.assertNotIn(stump, said)
                self.assertRegex(said.replace("Searching online. ", ""), r"^[A-Z]")

    async def test_and_a_study_nobody_mentioned_still_takes_the_sentence_with_it(self):
        for wrote in ("According to Smith et al., agarose beads of 90 micrometers work best.",
                      "According to Smith et al. (2019), beads of 90 micrometers work best.",
                      "According to Smith et al. 2019, beads of 90 micrometers work best."):
            with self.subTest(wrote):
                self.assertNotIn("90", await self.said(wrote))

    async def test_but_a_source_the_pages_have_is_still_named(self):
        wrote = "According to protocols.io, beads of 90 micrometers work best."
        self.assertEqual(await self.said(wrote), f"Searching online. {wrote}")


# ---- 2. the box fails while their notes are being read ------------------------------------------------------

class AFailureWhileReadingTheirNotesLeavesTheAnswerBeforeItAlone(_Puck):
    """The model said it had no record, Puck looked through their notebook, and the box failed on that second
    question: the apology was written over the answer to the question before it."""

    @staticmethod
    def gone(messages):
        """The box goes away: the request for the answer out of their notes gets no answer at all."""
        raise RuntimeError("the bridge is gone")

    async def test_the_earlier_answer_is_still_in_the_conversation(self):
        first = "Heat shock them at 42 degrees Celsius for 45 seconds."
        await self.puck(first, "I don't have a record of that.", self.gone)
        self.day("## 09:12\nPut the pLZ3 plates in the 28 degree incubator.\n")
        self.assertEqual(await self.typed("How long do I heat shock DH5 alpha?"), first)
        await self.typed("Where did the pLZ3 plates go?")
        self.assertIn(first, [m["content"] for m in self.ctx.convo.messages])


# ---- 3. a temperature their note writes bare -----------------------------------------------------------------

class ATemperatureTheNoteWritesWithoutItsUnitIsStillTheirs(_Puck):
    """A notebook writes "in the -80" and "1 hour at 37 in SOC". Those were no temperatures to the check, so the
    answer that spelled them out -- "They're in the minus 80 degree freezer" -- was held back as a number the note
    doesn't have, and they heard that Puck isn't sure of the exact number."""

    NOTE = ("## 13:00\nTransformed DH5a: 42 C for 45 seconds, 2 minutes on ice, 1 hour at 37 in SOC.\n"
            "Competent cells are in the -80.\n")

    def test_the_source_reads_its_own_bare_numbers(self):
        set_to = setpoints.Setpoints(self.NOTE)
        for said in ("They're in the minus 80 degree freezer.", "Store them at minus 80 degrees Celsius.",
                     "In the -80 °C freezer.", "An hour at 37 degrees Celsius in SOC.",
                     "You heat shocked them at 42 degrees for 45 seconds."):
            self.assertEqual(set_to.not_there(said), "", said)

    def test_but_a_temperature_from_nowhere_is_still_held_back(self):
        set_to = setpoints.Setpoints(self.NOTE)
        for said in ("You heat shocked them at 65 degrees Celsius.", "Keep them at minus 150 degrees.",
                     "Recover them at 30 degrees Celsius for an hour."):
            self.assertNotEqual(set_to.not_there(said), "", said)

    async def test_and_the_answer_out_of_their_notes_is_spoken(self):
        wrote = "They're in the minus 80 degree freezer."
        self.day(self.NOTE)
        await self.puck(wrote)
        self.assertEqual(await self.typed("Where in my notes are the competent cells?"),
                         f"Checking your notes. {wrote}")


# ---- 4. two strengths in the same unit are not a conversion ---------------------------------------------------

class TwoStrengthsInOneUnitAreNotAConversion(unittest.TestCase):
    """Comparing two amounts in the same unit was added so that "50 micrograms per milliliter, which is 50
    milligrams per liter" is said. In one unit nothing is converted, so "50 milligrams per liter, twice the usual,
    which is 25 milligrams per liter" was dropped as a wrong one, and the answer with it."""

    def test_the_sentence_is_said(self):
        for said in ("Kanamycin goes in at 50 milligrams per liter, twice the usual, which is 25 milligrams per liter.",
                     "The range is 10 to 50 milligrams per liter, so about 25 milligrams per liter in the middle.",
                     "Use kanamycin at 50 mg per liter and spectinomycin, which is 25 mg per liter.",
                     "Timentin is at 300 mg/L, six times the kanamycin, which is 50 mg/L."):
            self.assertTrue(sums.conversion_checks_out(said), said)

    def test_but_a_wrong_conversion_is_still_caught(self):
        for said in ("Use 50 micrograms per milliliter, which is 5 milligrams per liter.", "50 mg/L, which is 50 mg/mL",
                     "30 grams per 500 mL, which is 30 g per liter.", "That is 540 liters, which is 47.55 gallons.",
                     "2 mL per tube, which is 200 microliters per tube"):
            self.assertFalse(sums.conversion_checks_out(said), said)
        for said in ("Use 50 micrograms per milliliter, which is 50 milligrams per liter.",
                     "30 grams per 500 mL, which is 60 g per liter."):
            self.assertTrue(sums.conversion_checks_out(said), said)


# ---- 5. which line of their bench file is read out ------------------------------------------------------------

class TheLineReadOutIsTheOneTheyAskedAbout(_Puck):
    """Asked how much spectinomycin goes on the plates, with the model's own number held back, Puck read out "MS
    plates: sucrose 30 g/L, agar 8 g/L, pH 5.8." -- the first line sharing a word ("plates"), not the line with
    the spectinomycin in it."""

    BENCH = ("Bench notes\nMS plates: sucrose 30 g/L, agar 8 g/L, pH 5.8.\n"
             "Selection: spectinomycin 25 mg/L on plates.\nPump: short column 1100 psi, 6 cm.\n")

    async def test_the_line_with_what_they_asked_about(self):
        self.bench(self.BENCH)
        await self.puck("Use 50 milligrams per liter.")
        said = await self.typed("How much spectinomycin do I use for the plates?")
        self.assertIn("spectinomycin 25 mg/L", said)
        self.assertNotIn("sucrose", said)

    async def test_and_a_question_whose_words_are_in_one_line_only_is_unchanged(self):
        self.bench(self.BENCH)
        await self.puck("You run it at 1500 psi.")
        self.assertIn("short column 1100 psi", await self.typed("What psi do I run the short column at?"))


# ---- 6. the notebook is read through for a question the model had no record of ---------------------------------

class ANoteOlderThanAFortnightIsFoundWhenTheModelHasNoRecord(_Puck):
    """The deeper look through the notebook was added for "a note three weeks old was 'not in your notes'", but the
    look Puck makes when the model says it has no record asks for the notebook alone, and that same flag turned the
    deeper look off."""

    NOTE = "## 11:30\nTransformed the begonia leaf discs with pLZ3, two days in the dark.\n"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for i in range(1, 20):
            self.write(i, "## 09:00\nPicked colonies and ran a gel.\n")

    def write(self, days_ago: int, text: str) -> None:
        day = date.today() - timedelta(days=days_ago)
        (self.root / f"{day:%Y}").mkdir(exist_ok=True)
        (self.root / f"{day:%Y}" / f"{day}.md").write_text(text, encoding="utf-8")

    async def test_the_older_note_is_read(self):
        self.write(21, self.NOTE)
        theirs = own.Own(vault_url=None, notebook_root=self.root)
        self.addAsyncCleanup(theirs.close)
        for where in ("history", "notes"):
            pages = await theirs.search("begonia transformation", vault=False, where=where,
                                        said="how long were the begonias in the dark?")
            self.assertTrue(any("begonia leaf discs" in p.text for p in pages), where)

    async def test_and_their_newest_days_still_come_first(self):
        self.write(1, "## 10:00\nPut the begonias in the dark again, for three days.\n")
        self.write(21, self.NOTE)
        theirs = own.Own(vault_url=None, notebook_root=self.root)
        self.addAsyncCleanup(theirs.close)
        pages = await theirs.search("begonias", vault=False, where="notes", said="how long were the begonias in the dark?")
        self.assertIn("three days", pages[0].text)


# ---- 7. an answer that says what doing something is good for -----------------------------------------------------

class WhatAnActionIsGoodForIsNoClaimThatItWasDone(unittest.TestCase):
    """"Should I stop the digest after an hour?" reads as an order, so the answer was held against it -- and "Yes,
    stopping it after an hour avoids star activity." read as a claim, because only a fixed list of verbs counted as
    telling something of the action, and "avoids" was not on it."""

    def test_it_is_said(self):
        for said in ("Yes, stopping it after an hour avoids star activity.",
                     "Deleting it frees the space,", "Writing it down now saves guessing later.",
                     "Removing the lid dries the plates faster.", "Printing it again costs another 40 minutes.",
                     "Cancelling it now loses the first three samples.", "Logging the OD saves you guessing later.",
                     "Stopping the digest after an hour prevents star activity."):
            self.assertFalse(claims.says_done(said), said)

    def test_nor_is_a_plural_noun_a_verb(self):
        """The first way to mend this took any word in "-s" for one, and let the commonest claims through."""
        for said in ("Added pipette tips to your list.", "Adding PCR tubes to your list now.", "Crossed off gel tips.",
                     "Removed agar plates from your list.", "Deleted all lab notes from yesterday.", "Cancelling gel timers.",
                     "Pausing Prusa prints now.", "Turning off bench lights.", "Saved your gel results.",
                     "Starting the wash steps timer."):
            self.assertTrue(claims.says_done(said), said)

    def test_and_the_to_do_list_is_no_doing(self):
        for said in ("Added milk to your to-do list.", "Adding gel tips and gloves to your to-do list.",
                     "Added fresh plates to your to do list."):
            self.assertTrue(claims.says_done(said), said)

    def test_yes_and_nothing_more_is_one(self):
        """"For the notebook, the miniprep came out at 312" was "Got it.", and nothing was in the notebook (2026-12-31)."""
        for asked in ("For the notebook, the miniprep came out at 312.", "into my notes: tray 3 is contaminated", "Delete that note.",
                      "Can you set a timer for the gel?"):
            for said in ("Got it.", "Sure thing.", "Okay, got it.", "No problem!", "Of course."):
                self.assertTrue(claims.instead(asked) and claims.says_done(said), (asked, said))
        for said in ("Got it, which one?", "Sure, which gel?", "Yes, it does.", "Okay, that sounds like a good plan for it."):
            self.assertFalse(claims.says_done(said), said)
        for asked in ("What do I need for the notebook?", "I ran out of pages in the notebook.", "The gel looks great."):
            self.assertEqual(claims.instead(asked), "", asked)

    def test_but_what_it_claims_it_did_is_still_caught(self):
        for said in ("Starting the print now.", "Setting it now.", "Pausing it now.", "Okay, stopping the print now.",
                     "Turning it up.", "Adding milk to your list.", "Deleted.", "Done.", "It's gone.",
                     "I've paused it.", "Your ten minute timer has started.", "Ten minutes, starting now."):
            self.assertTrue(claims.says_done(said), said)


# ---- 8. the model asks for the sequence itself ------------------------------------------------------------------

class ATmIsWorkedOutAlsoWhenTheModelAskedForTheSequence(_Puck):
    """"What's the melting temperature of my forward primer?" "What's the sequence?" "ATGCGTACGTTAGCCATGGA.": the guard on
    Tms looked at the last thing they said alone, and "That's about 54 degrees Celsius." was the model's own."""

    ASKED, PRIMER = "What's the melting temperature of my forward primer?", "ATGCGTACGTTAGCCATGGA"
    MODEL = "That's about 54 degrees Celsius."

    async def test_a_sequence_goes_to_the_calculator(self):
        for answer in (f"{self.PRIMER}.", f"It's {self.PRIMER}.", f"The sequence is {self.PRIMER}, five prime to three prime."):
            with self.subTest(answer):
                await self.puck("What's the sequence?", self.MODEL)
                await self.typed(self.ASKED)
                self.assertIn("a Tm of about 63.9 degrees Celsius for this 20-base primer", await self.typed(answer))
        await self.puck("What's the sequence?", self.MODEL)
        await self.typed(self.ASKED)
        self.assertRegex(await self.typed(f"{self.PRIMER} at 100 millimolar salt."), r"^For 50 millimolar salt.*63\.9")

    async def test_and_so_does_the_next_one(self):
        await self.puck("What's the sequence?", self.MODEL)
        await self.typed(self.ASKED)
        await self.typed(f"{self.PRIMER}.")
        self.assertIn("a Tm of about 59.6 degrees Celsius for this 17-base primer",
                      await self.typed("And the reverse one is GTAAAACGACGGCCAGT."))

    async def test_without_one_no_number_comes_from_the_model(self):
        await self.puck("What's the sequence?", "Which vector is it for?", "The Tm is about 53 degrees Celsius.")
        await self.typed(self.ASKED)
        await self.typed("I don't have it here.")
        self.assertEqual(await self.typed("It's the M13 forward primer."), quickparse.TM_ASK)

    async def test_a_molecular_weight_is_the_tables(self):
        await self.puck("Of which compound?", "It's 205.2 grams per mole.")
        await self.typed("I need the molecular weight.")
        self.assertEqual(await self.typed("Acetosyringone."), "Acetosyringone is 196.2 grams per mole.")

    async def test_but_another_question_is_another_question(self):
        for asks, says in (("Never mind. At what temperature does ethanol boil?", "Ethanol boils at 78 degrees Celsius."),
                           ("Does ATGCGTACGTTAGCCATGGA have an NcoI site?", "Yes, there is one near its end.")):
            with self.subTest(asks):
                await self.puck("What's the sequence?", says)
                await self.typed(self.ASKED)
                self.assertEqual(await self.typed(asks), says)


# ---- 9. a line of a list is no half sentence ---------------------------------------------------------------------

class ALineOfAListDoesNotTakeTheNextLineWithIt(_Puck):
    """A dropped chunk that doesn't end in a full stop is taken for the first half of a sentence, and what follows
    is dropped too. A line of a list ends in no full stop either, so a right line after a wrong one went with it."""

    NOTE = "## 14:20\nShort column: 1100 psi, 6 cm bed height.\nLong column: 1500 psi, 9 cm bed height.\n"

    async def test_the_right_line_after_it_is_said(self):
        self.day(self.NOTE)
        await self.puck("Short column: 1500 psi, 6 cm\nThe long column was at 1500 psi and 9 cm.")
        said = await self.typed("What do my notes say about the short column?")
        self.assertIn("The long column was at 1500 psi and 9 cm.", said)
        self.assertNotIn("Short column: 1500", said)

    async def test_but_the_rest_of_a_half_sentence_still_goes(self):
        self.day(self.NOTE)
        await self.puck("The short column was at 1500 psi, and the buffer was at 30 degrees.")
        said = await self.typed("What do my notes say about the short column?")
        self.assertNotIn("1500", said)
        self.assertNotIn("30 degrees", said)


if __name__ == "__main__":
    unittest.main()
