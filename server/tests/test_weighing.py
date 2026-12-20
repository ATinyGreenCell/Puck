"""Weighing questions spread over several reagents or turns: the conversation of 2026-12-17, 13:22 to 13:25."""

import unittest

from puck_server import bodies, commands, quickparse, tiiny_brain, weighing
from puck_server.text import voice_text

BOTH = "Weigh out 18.2 grams of mannitol and 18.2 grams of sorbitol, using 182.17 grams per mole for both."
TALK = [{"role": "user", "content": "Wasn't there one that said 0.2 molar mannitol and 0.2 molar sorbitol?"},
        {"role": "assistant", "content": "I don't have a record of that."},
        {"role": "user", "content": "Can you look up online for that concentration?"},
        {"role": "assistant", "content": "Yes, that combination is used as an osmoticum."}]
EACH = "How much of each to add in order to get 0.2 molar of each one?"


def talk(*turns: str) -> list[dict]:
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": t} for i, t in enumerate(turns)]


class WhatHappened(unittest.TestCase):
    def test_both_in_one_sentence(self):
        said = ("How much mannitol and sorbitol, respectively, do I have to add to half a liter of volume to make "
                "0.2 molar concentration of each?")
        self.assertIsNone(quickparse.detect(said))
        self.assertEqual(weighing.answer(said, []), BOTH)

    def test_each_one_then_half_a_liter(self):
        self.assertEqual(weighing.answer(EACH, TALK), weighing.VOLUME_ASK)
        for asked in (weighing.VOLUME_ASK, "What final volume are you making?"):
            for said in ("Half a liter.", "500 milliliters", "500 mL, please"):
                with self.subTest(asked=asked, said=said):
                    self.assertEqual(weighing.answer(said, TALK + talk(EACH, asked)), BOTH)
        self.assertIn("36.4 grams of mannitol", weighing.answer("A liter.", TALK + talk(EACH, weighing.VOLUME_ASK)))

    def test_one_that_said_is_no_dilution(self):
        for said in (TALK[0]["content"], "Is there a paper that used 10 millimolar and 50 millimolar?"):
            self.assertTrue(tiiny_brain._SOMEONE_SAID.search(said), said)
        for said in ("Dilute 10 millimolar to 1 millimolar", "How much 5 molar stock for 50 mL of 1 molar?"):
            self.assertFalse(tiiny_brain._SOMEONE_SAID.search(said), said)


class Reading(unittest.TestCase):
    def test_one_reagent_is_still_quickparse(self):
        tool, args = quickparse.detect("How much mannitol do I need for half a liter of 0.2 molar?")
        self.assertEqual((tool, args["molecular_weight"]), ("mass_for_solution", 182.17))

    def test_different_weights_and_strengths(self):
        self.assertEqual(weighing.answer("How much sodium chloride and potassium chloride for 1 liter of 0.1 molar each?", []),
                         "Weigh out 5.84 grams of sodium chloride and 7.46 grams of potassium chloride, using 58.44 and 74.55 grams per mole.")
        said = weighing.answer("How much do I weigh for 0.2 molar mannitol and 0.1 molar sorbitol in 500 mL?", [])
        self.assertIn("18.2 grams of mannitol and 9.11 grams of sorbitol", said)

    def test_two_forms_get_both_amounts(self):
        said = weighing.answer("How much mannitol and glucose for 1 liter of 0.1 molar each?", [])
        self.assertIn("18 grams of glucose anhydrous or 19.8 grams of glucose monohydrate", said)

    def test_it(self):
        before = talk("What's mannitol for?", "An osmoticum.")
        self.assertIn("18.2 grams of mannitol", weighing.answer("How much of it for 500 mL of 0.2 molar?", before))
        self.assertIsNone(weighing.answer("How much of it for 500 mL of 0.2 molar?", TALK), "which of the two?")

    def test_not_in_the_table_asks_for_its_weight(self):
        said = "How much raffinose do I need for 500 mL of 0.2 molar?"
        self.assertEqual(weighing.answer(said, []), weighing.MW_ASK)
        tool, args = quickparse.followup(said, [(weighing.MW_ASK, "504.42")])
        self.assertEqual((tool, args["molecular_weight"]), ("mass_for_solution", 504.42))

    def test_left_alone(self):
        for said in ("How much mannitol and sorbitol for half a liter of 0.2 molar?",   # each, or together?
                     "How much water for 500 mL of 0.2 molar?", "How much of my 1 molar mannitol stock for 500 mL of 0.2 molar?",
                     "How much mannitol and sorbitol for plasmolysis buffer?", "Half a liter.", "What's each one for?",
                     "How much of each for 0.2 molar in 5 tubes of 10 mL?", "I added 0.2 molar of each one.",
                     "Dilute each to 0.2 molar in 500 mL, how much?"):
            with self.subTest(said=said):
                self.assertIsNone(weighing.answer(said, []))
        self.assertIsNone(weighing.answer(EACH, []), "nothing named: each of what?")
        self.assertIsNone(weighing.answer("Half a liter.", talk("Set up a gel", "What volume do you want to make?")))
        self.assertIsNone(weighing.answer("Set a timer for 5 minutes", TALK + talk(EACH, weighing.VOLUME_ASK)))


class Moles(unittest.TestCase):
    """13:34 and 13:35 the same day: "mole" for molar, and the molar mass read out to it."""

    def test_mole_solution_is_molar(self):
        for said in ("How many grams of sorbitol to make 0.2 mole solution in half a liter?",
                     "How many grams of sorbitol for half a liter at 0.2 moles per liter?"):
            with self.subTest(said=said):
                self.assertIsNone(quickparse.detect(said))
                self.assertEqual(weighing.answer(said, []), "Weigh out 18.2 grams of sorbitol, using 182.17 grams per mole.")

    def test_moles_in_a_volume_is_said_both_ways(self):
        said = "The molar mass for mannitol is 182.17. How much do I need for 0.2 moles in half a liter?"
        self.assertEqual(weighing.answer(said, []),
                         "For 0.2 molar: weigh out 18.2 grams of mannitol, using 182.17 grams per mole. "
                         "If you mean 0.2 moles in all, 36.4 grams.")
        self.assertIn("If you mean 5 millimoles in all, 911 milligrams.",
                      weighing.answer("How much sorbitol for 5 millimoles in 100 mL?", []))

    def test_their_own_molar_mass(self):
        self.assertEqual(weighing.answer("The molar mass is 504.42. How much do I need for 500 mL of 0.2 molar?", []),
                         "Weigh out 50.4 grams, using 504.42 grams per mole.")
        self.assertIn("19.8 grams of glucose, using 198.17", weighing.answer(
            "The molar mass of glucose is 198.17, how much for 1 liter of 0.1 molar?", []))


class AroundIt(unittest.TestCase):
    def test_light_and_sensors(self):
        for said in ("What's the current light intensity?", "What's the light intensity in this room?", "What's the lux reading?",
                     "Tell me the light level on my bench."):
            cmd = commands.parse(said)
            self.assertEqual((cmd and cmd.kind, cmd and cmd.text), ("instrument", "light"), said)
        for said in ("What sensors do you have access to currently on the watch?", "What sensors do you have?",
                     "Which instruments can you use?", "What sensors are on the watch?"):
            cmd = commands.parse(said)
            self.assertEqual(cmd and cmd.kind, "sensors", said)
        for said in ("What light intensity do orchids need?", "What sensors do plants have for light?", "What's the light intensity for callus?"):
            self.assertIsNone(commands.parse(said), said)

    def test_sensors_said(self):
        watch = bodies.Body(kind="watch", sensors=("heart_rate", "steps", "activity"))
        self.assertIn("heart rate, steps, whether you're active, light in lux", bodies.say_sensors(watch))
        self.assertNotIn("heart rate", bodies.say_sensors(bodies.Body()))

    def test_milliliter_is_said_with_a_long_i(self):
        self.assertEqual(voice_text("60 milligrams per milliliter in 5 milliliters. Milliliters"),
                         "60 milligrams per millilitre in 5 millilitres. Millilitres")


class ItsOwnStockLines(unittest.TestCase):
    """The model copying Puck's own offer out of the conversation (2026-12-17, 13:49)."""

    def test_the_offer_is_not_repeated(self):
        for said in ("There's more.", "There is more!", "Say go on, and I'll continue.",
                     "Say go on and I will continue.", "Say search online, and I'll look there."):
            self.assertTrue(tiiny_brain._UNWANTED.search(said.strip()), said)

    def test_a_real_sentence_that_starts_the_same_is_kept(self):
        for said in ("There's more to it than the buffer.", "There's more sorbitol than mannitol in that recipe.",
                     "Say go on when the gel is ready."):
            self.assertIsNone(tiiny_brain._UNWANTED.search(said.strip()), said)


class OurOwnSums(unittest.TestCase):
    def test_what_follows_from_what_they_said(self):
        ours = weighing.worked_out(["0.2 molar mannitol", "Half a liter."])
        same = lambda q: any(quickparse.same_quantity(q, w) for w in ours)  # noqa: E731
        for right in ((18.2, "g"), (18.22, "g"), (0.1, "mol"), (100.0, "mmol"), (182.17, "gmol")):
            self.assertTrue(same(right), right)
        for wrong in ((36.4, "g"), (1.82, "g"), (18.2, "mg"), (0.2, "mol"), (19.0, "g")):
            self.assertFalse(same(wrong), wrong)

    def test_nothing_from_nothing(self):
        self.assertEqual(weighing.worked_out(["How long do I soak it?"]), set())


if __name__ == "__main__":
    unittest.main()
