"""A short question that changes one thing of the last one, told in full (retold.py).   .venv/bin/python tests/run.py test_retold"""
import sys
import unittest
from unittest import mock
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import quick  # noqa: E402
import test_lookup  # noqa: E402

from puck_server import forget, formulas, retold, third  # noqa: E402

PUMP = "i pump 250 mikes a minute how long for 30 mils"
LIGATION = "three to one insert to vector 50 nanograms of a 5 kb vector and the insert is 1 kb"
# The last question, and what is asked next, with the words that then stand in it. None: it can't be told, or is none of these.
CASES = {
    PUMP: (("and at 500", "500 microliters a minute how long for 30 milliliters"), ("what if i pump 500", "500 microliters a minute how long for 30"), ("and at 1 mil a minute", "1 milliliter a minute how long for 30"),
           ("and for 60", "250 microliters a minute how long for 60 milliliters"), ("how about for a liter", "a minute how long for 1 liter"), ("so what about 20 mils", "250 microliters a minute how long for 20 milliliters"),
           ("and i only have 20 mils", "how long for 20 milliliters"), ("and then i go home at 5", None), ("and i had 3 coffees", None), ("and at 500 how long is it", None), ("and when i was 5", None),
           ("and with 5 mils of water", None), ("and i add 5 mils", None), ("and at 37 degrees", None), ("and for 2 hours", None), ("and with 10 percent extra", None), ("and minus 5 mils", None),
           ("set a timer for 20 minutes", None), ("and how do i clean it", None), ("and can you remind me in 2 hours", None), ("500", None), ("no", None), ("and for 30 more", None)),
    LIGATION: (("make it five to one", "5 to 1 insert to vector 50"), ("and with 100 nanograms of vector", "vector 100 nanograms of a 5 kb vector and the insert is 1 kb"), ("and with a 2 kb insert", "a 5 kb vector and the insert is 2 kb"),
               ("what if the insert is 2 kb", "a 5 kb vector and the insert is 2 kb"), ("what about a 3 kb vector", "a 3 kb vector and the insert is 1 kb"), ("and 2 kb", None)),
    "one part perlite to three parts soil for 8 liters how much perlite": (("and for 20 liters", "for 20 liters"), ("and for 20", "for 20 liters"), ("make it 1 to 4", None)),
    "light is 50 micromoles for 16 hours whats the dli": (("and at 100", "100 micromoles for 16 hours"), ("and for 12", "50 micromoles for 12 hours")),
    "25 cycles at 95 for 20 seconds 58 for 20 and 72 for 50 how long without ramps": (("and 35 cycles", "35 cycles at 95"), ("and 35", None)),
    "i count 45 colonies on the ten to the minus five plate and i plated 100 mikes whats the titer": (("and if i had plated 200", "plated 200 microliters"), ("and if there were 60 colonies", "60 colonies"), ("what if it was 60", None)),
    "my rotor has 8.4 centimeters how many rpm for 12000 g": (("and for 4000 g", "for 4000 g"), ("and for 4000", "for 4000 g"), ("and with 10 centimeters", "has 10 centimeters")),
    "i have 240 explants and 8 per plate how many plates": (("and with 10 on each", "240 explants and 10 per plate"), ("and with 300 explants", "300 explants and 8 per plate")),
    "i want 30 grams per liter sucrose in 1.5 liters how much sugar": (("and for 500", "in 500 milliliters"), ("and at 20 grams per liter", "20 grams per liter sucrose in 1.5"), ("and for 2", "in 2 liters"),
                                                                       ("and with 10 percent extra", None), ("and at 3 percent", None), ("and 10 percent more", None),   # (ten percent sucrose, that would be)
                                                                       ("and half that strength", "15 grams per liter sucrose in 1.5"), ("and at twice the concentration", "60 grams per liter"), ("and half that volume", "in 0.75 liters")),
    "12 jars with 60 mils each and 8 grams of agar per liter how much agar": (("and for 24 jars", "24 jars with 60"), ("and for 24", None), ("and for 3 plates", None), ("and with 100 mils in each", "12 jars with 100 milliliters each")),
    "whats the average of 12 15 and 18": (("and the median", "whats the median of 12 15 and 18"), ("what's the standard deviation", "standard deviation of 12"), ("and the median of 3 4 5", None)),
}


class InFull(unittest.TestCase):
    def test_what_takes_the_place_of_what(self):
        for last, asked in CASES.items():
            for text, want in asked:
                told, _ = retold.in_full(text, last)
                if want is None:
                    self.assertEqual(told, "", (last, text))
                else:
                    self.assertIn(want, told, (last, text))

    def test_one_more_or_less_in_a_row_of_numbers(self):
        """"Add a 23", and "and the median?" was that of the three there were before (the real model, two times of three, 2027-01-01)."""
        row, plates, ods = "what is the average of 12 15 and 18", "4 plates have 31 28 35 and 30 colonies whats the average", "what's the standard deviation of 4 6 and 8"
        for said, last, want in (("add a 23", row, "what is the average of 12, 15, 18 and 23"), ("and with a 23", row, "what is the average of 12, 15, 18 and 23"), ("and 23 too", row, "what is the average of 12, 15, 18 and 23"),
                                 ("without the 12", row, "what is the average of 15 and 18"), ("no the last one was 21", row, "what is the average of 12, 15 and 21"), ("what if the 18 was a 21", row, "what is the average of 12, 15 and 21"),
                                 ("i also have a 12", plates, "5 plates have 31, 28, 35, 30 and 12 colonies whats the average"), ("minus the 31", plates, "3 plates have 28, 35 and 30 colonies whats the average"),
                                 ("i forgot to add 9", "i weighed 1.02 0.98 and 1.06 grams whats the mean", "i weighed 1.02, 0.98, 1.06 and 9 grams whats the mean"), ("add a 23", ods, "what's the standard deviation of 4, 6, 8 and 23")):
            self.assertEqual(retold.in_full(said, last)[0], want, said)
        for said, last in (("add a 23", "how many plates for 180 samples at 96 per plate"), ("and 23", row), ("23", row), ("add 23 to my timer", row), ("add 23 minutes", row), ("add a 23 to my list", row),
                           ("without the 99", row), ("the second one was wrong", row), ("the 7 was a 9", row), ("add a 23 and a 24", row), ("without the 6", "what's the average of 6 6 and 8")):
            self.assertEqual(retold.in_full(said, last), ("", ""), said)

    def test_hard_input_takes_no_time(self):
        for text in ("and " * 20, "and for " + "1" * 80, "what about " + "5 to 1 " * 11, "and for 1" + " of it" * 13):
            with quick.at_most(0.05, text[:30]):
                retold.in_full(text, (PUMP + " and 5 to 1") * 4)
        self.assertEqual(retold.in_full("and at 500", PUMP * 9), ("", ""))


class InAConversation(quick.Case):
    """Asked of the model as they were said, twenty such conversations went wrong in ten places (2027-01-01)."""

    async def talk(self, *said, model=()):
        await test_lookup.Lookups.start(self, *([[m] for m in model] or [["The model said this."]] * len(said)))
        for asked, answer in zip(said[::2], said[1::2]):
            with self.subTest(asked):
                self.assertEqual(" ".join(await test_lookup.Lookups.ask(self, asked)), answer)

    async def test_goes_to_the_same_calculator(self):
        # "Two hundred fifty nanograms of insert", said the model for five to one
        await self.talk(LIGATION, "Use 30 nanograms of insert for 50 nanograms of vector at 3 to 1.", "make it five to one", "Use 50 nanograms of insert for 50 nanograms of vector at 5 to 1.",
                        "and with a 2 kb insert", "Use 100 nanograms of insert for 50 nanograms of vector at 5 to 1.")
        await self.talk("one part perlite to three parts soil for 8 liters how much perlite", "2 liters of perlite and 6 liters of soil.", "and for 20 liters", "For 20 liters: 5 liters of perlite and 15 liters of soil.",
                        "what about 2", "The model said this.")
        # (with a question in between that has no number of its own)
        await self.talk("my gel has 2 micrograms of a 5 kb plasmid how many copies", "About 370 billion copies.", "and if its 10 kb", "For 10 kb: about 190 billion copies.")
        await self.talk("light is 50 micromoles for 16 hours whats the dli", "2.88 moles per square meter a day.", "and at 100", "For 100 micromoles: 5.76 moles per square meter a day.",
                        "and for 12 hours", "For 12 hours: 4.32 moles per square meter a day.")
        await self.talk("25 cycles at 95 for 20 seconds 58 for 20 and 72 for 50 how long without ramps", "37 minutes 30 seconds, without the ramps.", "and 35 cycles", "For 35 cycles: 52 minutes 30 seconds, without the ramps.")

    async def test_of_a_dilution(self):
        # "Seven milliliters of stock, plus 693 of water", for the absolute ethanol
        await self.talk("i want 1 liter of 70 percent ethanol from 95 percent how much", "Use 737 milliliters of stock, plus 263 milliliters of diluent.",
                        "no make that 500 mils", "For 500 milliliters: use 368 milliliters of stock, plus 132 milliliters of diluent.",
                        "and from 100 percent", "From 100 percent: use 350 milliliters of stock, plus 150 milliliters of diluent.")
        await self.talk("how much agarose for a 1.5 percent gel of 60 mils", "Weigh out 900 milligrams, taking percent as weight per volume.",
                        "what if i make 100 of it", "For 100 milliliters: weigh out 1.5 grams, taking percent as weight per volume.")

    async def test_what_was_diluted_is_told_afterwards(self):
        await self.talk("a260 is 0.5 in a 1 centimeter cuvette how much dna is that", "25 nanograms per microliter, as double-stranded DNA.", "i had diluted it one to ten", "250 nanograms per microliter, as double-stranded DNA.",
                        "i have 40 mikes of it how much is that in total", "10 micrograms.", "and 60 mikes", "For 60 microliters: 15 micrograms.")

    async def test_the_model_gets_it_in_full_and_is_held_to_it(self):
        # ("About three and a half seconds", for a pump at 500 microliters a minute)
        await test_lookup.Lookups.start(self, ["THINK: 30000 / 250 = 120 minutes\n", "Two hours."], ["THINK: 30 / 500 = 0.06 minutes\n", "About three and a half seconds."], ["THINK: 30000 / 500 = 60 minutes\n", "One hour."],
                                        ["THINK: 60000 / 500 = 120 minutes\n", "Two hours."])
        self.convo.briefing = "(the note)"
        itself = mock.patch.object(third, "answer", lambda text: "")   # (the model's, as it was: Puck does this one itself by now, below)
        itself.start()
        self.addCleanup(itself.stop)
        self.assertEqual(await test_lookup.Lookups.ask(self, PUMP), ["Two hours."])
        self.assertEqual(await test_lookup.Lookups.ask(self, "and at 500"), ["One hour."])
        self.assertEqual(test_lookup.Lookups.prompt(self, request=1), "i pump 500 microliters a minute how long for 30 milliliters")
        self.assertEqual(self.convo.messages[-2]["content"], "and at 500")   # (theirs, as they said it)
        self.assertRegex(" ".join(await test_lookup.Lookups.ask(self, "if i start now when is it done")), r"^(?:At|Tomorrow at) [\d:]+ [AP]M\.$|noon")
        self.assertEqual(await test_lookup.Lookups.ask(self, "and for 60"), ["Two hours."])   # (and that one goes on from there)
        self.assertEqual(test_lookup.Lookups.prompt(self), "i pump 500 microliters a minute how long for 60 milliliters")
        # (and what stands in front of it is what they had asked, in full: "how many died then" was worked out of the question before "and if it was 20 percent")
        history = [m["content"] for m in self.bridge.requests[-1]["messages"]]
        self.assertIn("i pump 500 microliters a minute how long for 30 milliliters", history)
        self.assertNotIn("and at 500", history)
        self.assertNotIn("and at 500", [m["content"] for m in self.convo.window(with_found=True)])
        self.assertIn("and at 500", [m["content"] for m in self.convo.window()])   # (what may go to a search engine is their own words, as ever)

    async def test_it_goes_on_from_what_puck_worked_out_itself(self):
        await self.talk(PUMP, "2 hours.", "and at 500", "For 500 microliters a minute: 1 hour.", "and for 60", "For 60 milliliters: 2 hours.")
        await self.talk("i need 30 picomoles of primer from a 10 micromolar tube how much do i take", "3 microliters.", "and for 50 picomoles", "For 50 picomoles: 5 microliters.")
        await self.talk("average of 12 15 and 18", "15.", "add a 23", "17.", "and the median", "16.5.", "without the 12", "18.")
        self.assertEqual([m["content"] for m in self.convo.window(with_found=True)][-2:], ["median of 15, 18 and 23", "18."])
        await self.talk("how many boxes of 96 tips for 400 samples", "5, since 4 are 16 short.", "and for 500", "For 500 samples: 6, since 5 are 20 short.")

    async def test_a_question_deleted_meanwhile_is_kept_nowhere_for_it(self):
        await self.talk("one part perlite to three parts soil for 8 liters how much perlite", "2 liters of perlite and 6 liters of soil.", "and for 20 liters", "For 20 liters: 5 liters of perlite and 15 liters of soil.")
        first = self.convo.messages[0]["content"]
        self.assertEqual(forget._strip(self.convo.messages, [mock.Mock(messages=lambda: {forget._norm(first)}, pairs=[])]), 2)
        self.assertNotIn("parts soil", str(self.convo.messages).lower())


class WhatPuckHasJustSaid(unittest.TestCase):
    def test_so_much_of_it(self):
        for asked, said, want in (("i have 40 mikes of it how much is that in total", "250 nanograms per microliter, as double-stranded DNA.", "10 micrograms."), ("i need 2 micrograms of it how many mikes is that", "250 nanograms per microliter.", "8 microliters."),
                                  ("how many nanomoles are in 50 microliters of that", "20 micromolar.", "1 nanomole."), ("how much do i need for 5 liters of it", "Use 20 milliliters of stock, plus 980 milliliters of diluent.", ""),
                                  ("how much is 5 liters", "2 milligrams per milliliter.", "")):
            self.assertEqual(formulas.of_it(asked, said), want, asked)

    def test_for_so_many(self):
        """"Three milliliters", for six wells at five: the model had taken 100 microliters for each, out of nowhere."""
        cells = "i have 400 thousand cells per mil and want 2 million how many mils"
        for asked, last, said, want in (("and for 6 wells", cells, "You need five milliliters.", "For 6 wells: 30 milliliters, at 5 milliliters each."), ("for all 12 plates", cells, "5 milliliters.", "For 12 plates: 60 milliliters, at 5 milliliters each."),
                                        ("and for 3 bottles", "how much agar for 650 mils at 8 grams per liter", "5.2 grams.", "For 3 bottles: 15.6 grams, at 5.2 grams each."),
                                        ("and for 6 hours", cells, "5 milliliters.", ""), ("and for 6 liters", cells, "5 milliliters.", ""), ("and for 6 wells", "how much for 4 wells", "5 milliliters.", ""), ("and for 6 wells", "how much at 2 mils per well", "5 milliliters.", ""),
                                        ("and for 6 wells", cells, "Use 20 milliliters of stock, plus 980 milliliters of diluent.", ""), ("and for 6 wells", cells, "20 micromolar.", ""), ("and for 6 wells", cells, "I can't work that one out exactly.", "")):
            self.assertEqual(formulas.for_so_many(asked, last, said), want, (asked, said))

    def test_when_it_is_done(self):
        """The model asked Puck for the time, and what came was the time."""
        now = datetime(2027, 1, 1, 14, 31)
        for asked, said, want in (("if i start now when is it done", "Two hours.", "At 4:31 PM."), ("if i start now when is it done", "37 minutes 30 seconds, without the ramps.", "At 3:08 PM."), ("if i start now when is it done", "12 hours.", "Tomorrow at 2:31 AM."),
                                  ("my gel takes 45 minutes when is it done if i start now", "", "At 3:16 PM."), ("when is it done", "Two hours.", ""), ("if i start now when is it done", "1 hour. It doubled 3 times in 3 hours.", ""), ("if i start now when is it done", "45 grams.", "")):
            self.assertEqual(formulas.done_at(asked, said, now), want, (asked, said))


if __name__ == "__main__":
    unittest.main()
