"""What a replay of eight days of recorded conversations showed, each kept from coming back.

The replay put every sentence back through today's code, in order, with the box's own model and real searches, and
every answer was read. What it found was mostly not mishearing: it was questions Puck could answer exactly and handed
to a language model instead. A question about parts per million was looked up on the web; asked to go over a division
it had just done, Puck said "I made a mistake" and worked out a different question's numbers; "What are the ranges of
these four hormones?" came back as "It depends on the species" with no number in it; and a bare "Go on." after "There's
more, say go on" was taken for a question of its own and answered out of the notebook, with an entry from
another day.

The chemistry table had the salts and sugars of a molecular lab and not one plant growth regulator, so every question
about an auxin or a cytokinin ended in "What's the molecular weight? It's on the bottle." -- and a reagent with a
number in its name ("2,4-D") made the calculation unreadable, so it went to the model, which is told never to do lab
maths.

The sentences here are written for this file; nothing said at the bench is quoted.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import commands, convert, molar_masses, own, quickparse


def parsed(text: str) -> str:
    cmd = commands.parse(text)
    return cmd.kind if cmd is not None else "model"


class ItMeasuresThat(unittest.TestCase):
    """Asked for a level in decibels, Puck sent it to the model, which says it has no microphone."""

    def test_the_room(self):
        for text in ("Can you read the decibel level in here?", "What are the decibels in this room?",
                     "Read me the sound level.", "Check the decibels.", "What's the dB in here?",
                     "How many decibels is it in here?", "Tell me the noise level."):
            self.assertEqual(parsed(text), "noise", text)

    def test_their_own_voice(self):
        for text in ("How many decibels am I at?", "What's my level?",
                     "How loud's my voice?", "How loud's my voice coming through?"):
            self.assertEqual(parsed(text), "speech_level", text)

    def test_an_adjective_owns_nothing_so_its_s_is_an_is(self):
        """A recognizer writes "how loud is" as "how loud's"; a noun's "'s" is still a possessive."""
        self.assertEqual(commands._clean("how loud's it in here"), "how loud is it in here")
        self.assertEqual(commands._clean("how far's the shaker"), "how far is the shaker")
        self.assertEqual(commands._clean("the puck's volume"), "the puck's volume")

    def test_and_what_is_somebody_elses_is_still_theirs(self):
        for text in ("How loud is the centrifuge?", "What's the noise coming from the hood?",
                     "How many decibels does the autoclave make?"):
            self.assertEqual(parsed(text), "model", text)


class AskingForTheRest(unittest.TestCase):
    """"Go on." was searched for in their notebook, word for word, and answered with another day's entry."""

    def test_a_continuation_names_no_subject(self):
        for text in ("Go on.", "Keep going.", "Carry on.", "What else?", "Go ahead.", "Tell me more."):
            self.assertFalse(own.says_what_about(text), text)

    def test_but_more_about_something_does(self):
        self.assertTrue(own.says_what_about("Tell me more about the silica."))
        self.assertEqual(own.subject("Tell me more about the silica."), "silica")


class ARangeIsANumber(unittest.TestCase):
    """"What's the range for these two?" was answered "It depends on the species", with no number and nowhere to
    look for one: the answer had its numbers dropped, and the sentence that says so was never reached."""

    def test_ranges_ratios_and_levels(self):
        for text in ("What's the range for TDZ and NAA?", "What ratio of auxin to cytokinin?",
                     "What level of spectinomycin for selection?", "What molarity should the stock be?"):
            self.assertTrue(commands.asks_a_number(text), text)

    def test_and_what_is_not_a_question_about_numbers(self):
        for text in ("What's the weather like?", "What did I note yesterday?", "Who wrote that paper?"):
            self.assertFalse(commands.asks_a_number(text), text)


class AskedToCheckItself(unittest.TestCase):
    """"Double check that." after a division it had worked out: "I made a mistake. Let me redo that properly." """

    def test_it_knows_when_it_is_being_asked(self):
        for text in ("Double check that.", "Double check that answer.", "Are you sure?", "Is that right?",
                     "Are you quite sure that is correct?", "Check your math.", "Can you double check that for me?"):
            self.assertTrue(quickparse.asks_to_check(text), text)

    def test_and_when_it_is_not(self):
        for text in ("Are you sure about the silica concentration?", "Double check the melting point.",
                     "Is that right for a liter?", "Are you sure you can do that?", "Check my notes."):
            self.assertFalse(quickparse.asks_to_check(text), text)


class TheHormonesOnTheShelf(unittest.TestCase):
    """Not one growth regulator was in the chemistry table, so every one of them was a question back."""

    def test_a_number_in_the_name_is_part_of_the_name(self):
        # "2,4-D" looked like a decimal comma ("0,5"), which Puck refuses to read, and its 2 and 4 looked like
        # numbers the calculation would not use.
        found = quickparse.detect("How much 2,4-D do I weigh for 500 mL of 5 micromolar?", several=True)
        self.assertIsNotNone(found)
        self.assertEqual(found[0], "mass_for_solution")
        self.assertEqual(found[1]["molecular_weight"], 221.04)
        self.assertEqual(molar_masses.name_spans("how much 2,4-d do i weigh"), [(9, 14)])

    def test_but_a_decimal_comma_is_still_unreadable(self):
        self.assertIsNone(quickparse.detect("How much NaCl for 0,5 liters of 1 molar?", several=True))

    def test_what_it_is_dissolved_in_is_not_what_is_weighed(self):
        found = quickparse.detect("How much kinetin do I need for 10 mL of 10 mM in NaOH?", several=True)
        self.assertIsNotNone(found)
        self.assertEqual(found[1]["molecular_weight"], 215.21)

    def test_and_two_solutions_are_still_two(self):
        self.assertIsNone(quickparse.detect("How much Tris for 1 liter of 1 molar in 10 mM EDTA?", several=True))


class TwoReagentsAreStillTwo(unittest.TestCase):
    """The solvent rule dropped whichever reagent was named first and weighed the other, with no question asked:
    1.11 milligrams or 1.08, and nothing in the answer to say which it had chosen (found in review, 2026-12-25)."""

    def test_a_list_of_two_is_asked_about(self):
        for text in ("How much do I weigh for 500 mL of 10 micromolar with kinetin and 2,4-D?",
                     "How much do I weigh for 500 mL of 10 micromolar with 2,4-D and kinetin?",
                     "What do I weigh for 1 L of 1 M in glucose and sodium chloride?"):
            self.assertIsNone(quickparse.detect(text, several=True), text)
            self.assertIn("Which reagent is it", quickparse.form_question(text) or "", text)

    def test_and_what_it_is_dissolved_in_may_have_a_strength_of_its_own(self):
        """"How much 2,4-D for 500 mL of 5 micromolar in 1 M KOH?" was read as a dilution of a stock they have not
        got: "Use 2.5 microliters of stock, plus 500 milliliters of diluent" (found in review, 2026-12-25)."""
        found = quickparse.detect("How much 2,4-D for 500 mL of 5 micromolar in 1 M KOH?", several=True)
        self.assertEqual(found[0], "mass_for_solution")
        self.assertEqual(found[1]["molecular_weight"], 221.04)
        self.assertEqual(found[1]["concentration"], 5.0)
        # ...and a strength that is not a solvent's is still theirs.
        self.assertEqual(quickparse.detect("How do I dilute 1 M Tris to 100 mM in 500 mL?", several=True)[0], "dilution")

    def test_but_the_one_they_asked_for_is_still_weighed(self):
        for text, mw in (("How much kinetin do I need for 10 mL of 10 mM in NaOH?", 215.21),
                         ("How much IPTG for 10 mL of 100 mM in sodium chloride buffer?", 238.3),
                         ("How much sucrose for 100 mL of 1 M dissolved in tris hydrochloride?", 342.3)):
            found = quickparse.detect(text, several=True)
            self.assertIsNotNone(found, text)
            self.assertEqual(found[1]["molecular_weight"], mw, text)


class AnAdjectivesS(unittest.TestCase):
    """Rewriting every "<adjective>'s" as "is" renamed a timer: "the cold's done" became "cold is done"."""

    def test_only_after_how(self):
        self.assertEqual(commands._clean("how loud's my voice"), "how loud is my voice")
        self.assertEqual(commands._clean("long's protocol says 30 minutes"), "long's protocol says 30 minutes")
        self.assertEqual(commands.parse("Set a timer called the cold's done for 10 minutes").label, "cold's done")


class PartsPerMillion(unittest.TestCase):
    """Looked up on the web; and in a trial on the box the model multiplied it by a molar mass."""

    def test_it_is_milligrams_per_liter(self):
        said = convert.answer("What's 5 parts per million in milligrams per liter?")
        self.assertIn("5 parts per million is 5 milligrams per liter.", said)
        self.assertIn("water-based", said)

    def test_and_a_molar_mass_is_asked_for_rather_than_guessed(self):
        self.assertEqual(convert.answer("What's 5 ppm in micromolar?"), convert.ASK_FOR_MOLAR_MASS)


if __name__ == "__main__":
    unittest.main()
