"""Sums the model writes and Puck works out (sums.py, 2026-12-18).

On 2026-12-17 Puck said a crew of three needs "about 810 gallons" of water for three months at a gallon a day (270),
and "540 gallons" at two litres a day (540 litres, about 143 gallons). Nothing checked a number that wasn't in a
lab unit."""

import unittest

import types

from aiohttp import web
from aiohttp.test_utils import TestServer

import quick
from test_brain import FakeBridge, chunk
from test_lookup import FakeWeb

from puck_server import tiiny_brain
from puck_server.brain import Conversation, pop_sentences, pop_speech_chunks
from puck_server.sums import FAILED, conversion_checks_out, evaluate, spoken, work_out, work_out_in


class WorkingItOut(unittest.TestCase):
    def test_sums(self):
        for text, value in (("1 * 3 * 90", 270), ("5.43 / 2", 2.715), ("3 people * 90 days", 270),
                            ("2 liters per day * 3 * 90", 540), ("15% of 240", 36), ("15 percent * 240", 36),
                            ("(2 + 3) * 4", 20), ("2^10", 1024), ("ceil(500 / 96)", 6), ("1,000 * 3", 3000),
                            ("3 x 4", 12), ("3×4", 12), ("12 divided by 4", 3), ("abs(-5)", 5), ("-2 + 0.5", -1.5),
                            ("round(2.567, 1)", 2.6), ("sqrt(16)", 4), ("7 − 2", 5), ("1.5e3 / 3", 500)):
            self.assertAlmostEqual(evaluate(text), value, msg=text)

    def test_a_percentage_on_top_is_a_share_of_what_is_there(self):
        """"24 reactions of 20 microliters plus 10 percent" came to 480.1: a tenth of nothing on top (2026-12-22)."""
        for text, value in (("24 * 20 + 10%", 528), ("12 * 25 plus 10 percent", 330), ("240 - 15%", 204),
                            ("24 * (20 + 10%)", 528), ("ceil(24 * 20 + 10%)", 528), ("480 + (5% + 10%)", 552)):
            self.assertAlmostEqual(evaluate(text), value, msg=text)
        self.assertIsNone(evaluate("10% + 480"))     # a tenth of what?

    def test_but_any_other_percentage_is_what_it_was(self):
        for text, value in (("5% + 10%", 0.15), ("240 * (1 - 15%)", 204), ("240 * (100% - 15%)", 204),
                            ("480 + 10% of 480", 528), ("480 + 480 * 10%", 528), ("500 / 10%", 5000), ("10%", 0.1),
                            ("-10% + 5%", -0.05)):
            self.assertAlmostEqual(evaluate(text), value, msg=text)

    def test_what_is_no_sum(self):
        for text in ("", "three * four", "10 / 0", "9**9**9", "2 ** 1000", "__import__('os').system('ls')",
                     "open('/etc/passwd')", "3 90", "1e400", "lambda: 1", "[1, 2]", "x * 2", "1 if 2 else 3",
                     "(" * 300 + "1" + ")" * 300, "2 ** 64 ** 2", "10 % 0"):
            self.assertIsNone(evaluate(text), text)

    def test_said_as(self):
        for value, said in ((270.0, "270"), (142.6532, "142.7"), (2.715, "2.715"), (1 / 3, "0.3333"),
                            (12345.6, "12,346"), (0.000123456, "0.0001235"), (-2.5, "-2.5"), (0.0, "0"),
                            (1e15, "1,000,000,000,000,000"), (99.99999, "100"), (-0.00001, "-0.00001"),
                            (604800.0, "604,800"), (1022.0, "1,022")):
            self.assertEqual(spoken(value), said, value)

    def test_in_a_sentence(self):
        said = work_out_in("The CDC recommends one gallon per person per day, so for 3 people over 90 days that's "
                           "about [= 1 * 3 * 90] gallons.")
        self.assertTrue(said.endswith("that's about 270 gallons."), said)
        self.assertEqual(work_out_in("That would be [= 2 * 3 * 90] liters for three months."),
                         "That would be 540 liters for three months.")
        self.assertEqual(work_out_in("Two sums: [= 2 + 2] and [=3*3]."), "Two sums: 4 and 9.")
        self.assertIn(FAILED, work_out_in("That's [= three people] gallons."))
        self.assertIn(FAILED, work_out_in("That's about [= 3 * 90"))
        self.assertEqual(work_out_in("No sum [here] at all."), "No sum [here] at all.")


class NeverChangesUnits(unittest.TestCase):
    """An audit found "[= 50 ng to ug]" said as fifty million micrograms and "[= 100 C to F] degrees Celsius" said
    as "212 degrees Celsius" (2026-12-18). A unit beside a number is the one thing a bench assistant must not get
    wrong, so a sum that asks for other units is refused and the sentence is dropped."""

    def test_a_change_of_units_is_refused(self):
        for inside in ("50 ng to ug", "500 nanograms to micrograms", "100 nL to mL", "2 dL to mL", "3 cg to g",
                       "540 liters to gallons", "98.6 F to C", "100 celsius to fahrenheit", "5 km to miles",
                       "150 lb to kg", "90 minutes to hours", "2 * 3 * 90 liters to gallons", "270 gallons in liters",
                       "37 C as K", "1 gal into l"):
            self.assertIsNone(work_out(inside), inside)

    def test_and_the_sentence_goes_rather_than_the_number_being_guessed(self):
        self.assertIn(FAILED, work_out_in("My tube has [= 50 nanograms to micrograms] of DNA."))
        self.assertIn(FAILED, work_out_in("Set it to [= 100 C to F] degrees Celsius."))

    def test_two_units_of_one_kind_in_a_sum_are_refused(self):
        """It strips the words between the numbers, so these would be added as bare numbers: 502, not 2.5."""
        for inside in ("2 liters + 500 ml", "1 kg + 500 g", "2 hours + 30 minutes", "1 gallon + 2 liters",
                       "3 ft + 4 in"):
            self.assertIsNone(work_out(inside), inside)

    def test_but_one_unit_said_several_times_is_fine(self):
        self.assertEqual(work_out("2 liters per day * 3 * 90"), "540")
        self.assertEqual(work_out("3 plates * 25 milliliters"), "75")


class ItsOwnConversions(unittest.TestCase):
    """Cutting the sums' conversions sent the box back to doing them in prose: "...is 540 liters. That's 47.55
    gallons" (it is 142.7). A table here checks what it said -- and never makes a conversion of its own."""

    def test_a_wrong_one_is_caught(self):
        for text in ("For three months that is 540 liters. That's 47.55 gallons.",
                     "That is 90 minutes, i.e. 2 hours.",
                     "The tube has 50 nanograms, that is 50 micrograms.",
                     "That is 2 liters, which is 2000 gallons.",
                     "That is 50 mg/mL, which is 5 g/L.",
                     "It does 60 miles per hour, which is 50 kilometers per hour."):
            self.assertFalse(conversion_checks_out(text), text)

    def test_a_right_one_is_left_alone(self):
        for text in ("That is 540 liters, which is 142.7 gallons.", "That is 540 liters. That's 142.7 gallons.",
                     "Use 200 milliliters, which is 0.2 liters.", "That is 90 minutes, i.e. 1.5 hours.",
                     "The tube has 50 nanograms, that is 0.05 micrograms.",
                     # (was read as 50 mg that are 50 g, 2026-12-22)
                     "That is 50 mg/mL, which is 50 g/L.", "That is 100 ng/µL, which is 100 µg/mL."):
            self.assertTrue(conversion_checks_out(text), text)

    def test_two_different_amounts_are_not_a_conversion(self):
        for text in ("Use 200 milliliters of stock, plus 1.8 liters of diluent.",
                     "Use 200 milliliters of stock, or 1.8 liters of diluent.",
                     "Three people for three months is 270 gallons, or 1022 liters.",
                     "Pour 25 milliliters a plate, which is 12 plates from a liter."):
            self.assertTrue(conversion_checks_out(text), text)


class CountsAndSizes(unittest.TestCase):
    def test_a_size_after_the_sum_is_not_taken_for_the_result(self):
        """"[= 100 / 50] 2 mL tubes" is two 2 mL tubes. Taking the 2 away left "2 mL tubes", a tube size standing
        in for a count (2026-12-18)."""
        for sentence in ("You need [= 100 / 50] 2 mL tubes.", "Use [= 3 * 10] 30 mL aliquots.",
                         "That gives [= 2 * 3] 6 cm dishes.", "Prepare [= 4 / 2] 2 liter flasks."):
            said = work_out_in(sentence)
            self.assertRegex(said, r"\d+ \d", said)
            self.assertNotIn("[", said)

    def test_a_result_the_model_wrote_out_in_words_still_goes(self):
        self.assertEqual(work_out_in("That's [= 17 * 23] three hundred ninety-one."), "That's 391.")
        self.assertEqual(work_out_in("That's [= 15/100 * 240] thirty-six."), "That's 36.")

    def test_a_number_they_really_said_is_never_deleted(self):
        self.assertEqual(work_out_in("Use 815, or [= 3 * 270] in total."), "Use 815, or 810 in total.")

    def test_nothing_is_rounded_for_them(self):
        """Which way a count rounds is the question's own business: "how many plates do I need" rounds up and "how
        many can I fill from this" rounds down, and nothing in the sentence says which. The model is asked for
        ceil() where it means it."""
        self.assertEqual(work_out_in("You can fill [= 120 / 50] aliquots."), "You can fill 2.4 aliquots.")
        self.assertEqual(work_out_in("You need [= ceil(500 / 96)] plates."), "You need 6 plates.")

    def test_a_very_small_amount_is_not_nothing(self):
        self.assertEqual(work_out_in("The drop is [= 1 / 10000000000] liters."), "The drop is 0.0000000001 liters.")
        self.assertEqual(spoken(1e-9), "0.000000001")
        self.assertEqual(spoken(0.4), "0.4")


class KeptWhole(unittest.TestCase):
    def test_a_long_first_sentence_is_not_broken_inside_a_sum(self):
        text = ("For three people drinking two liters a day over a full three months that comes to "
                "[= 2 * 3 * 90 liters to gallons] in all, which is a lot")
        chunks, rest = pop_speech_chunks(text, first=True)
        for c in chunks:
            self.assertEqual(c.count("[="), c.count("]"), c)

    def test_nor_at_what_looks_like_a_sentence_end(self):
        out, rest = pop_sentences("That's [= 3. * 2. ] runs. And more")
        self.assertEqual(out, ["That's [= 3. * 2. ] runs."])

    def test_an_unclosed_one_waits(self):
        out, rest = pop_sentences("That's about [= 3 * 90. Then")
        self.assertEqual(out, [])


class InAnswers(quick.Case):
    async def asyncSetUp(self):
        self.bridge = FakeBridge()
        app = web.Application()
        app.router.add_post("/api/chat", self.bridge.chat)
        self.server = TestServer(app)
        await self.server.start_server()
        settings = types.SimpleNamespace(tiiny_url=str(self.server.make_url("")), tiiny_model="m")
        # With a web to fall back on, a question carrying no numbers makes the guard "unsourced": that is how it
        # runs in the bench, and without it nothing is checked at all.
        self.brain = tiiny_brain.TiinyBrain(settings, FakeWeb([]))
        self.convo = Conversation()

    async def asyncTearDown(self):
        if self.brain._http:
            await self.brain._http.close()
        await self.server.close()

    async def ask(self, text):
        return [s async for s in self.brain.reply(self.convo, text)]

    async def test_the_gallons(self):
        self.bridge.lines = [chunk("For a crew of 3 over 90 days that's about [= 1 * 3"), chunk(" * 90] gal"),
                             chunk("lons. "), chunk("", True, "stop")]
        said = await self.ask("How many gallons of water does a crew of three need for three months at a gallon a day?")
        self.assertEqual(said, ["For a crew of 3 over 90 days that's about 270 gallons."])
        self.assertIn("270 gallons", self.convo.messages[-1]["content"], "what was said is what is remembered")

    async def test_a_sum_split_at_its_very_first_bracket(self):
        self.bridge.lines = [chunk("That's ["), chunk("= 5.43 / 2]."), chunk("", True, "stop")]
        self.assertEqual(await self.ask("What's 5.43 divided by 2?"), ["That's 2.715."])

    async def test_one_that_cannot_be_worked_out_is_never_guessed(self):
        self.bridge.lines = [chunk("That's [= lots of] gallons. "), chunk("It's plenty."), chunk("", True, "stop")]
        self.assertEqual(await self.ask("How many gallons?"), [tiiny_brain.CANT_GUESS])

    async def test_what_was_said_before_a_bad_one_stands(self):
        self.bridge.lines = [chunk("A gallon a day each. "), chunk("So [= a lot] gallons."), chunk("", True, "stop")]
        self.assertEqual(await self.ask("How much water for a crew of three?"), ["A gallon a day each."])

    async def test_one_left_open_when_the_stream_ends(self):
        self.bridge.lines = [chunk("That's [= 3 * 90"), chunk("", True, "stop")]
        self.assertEqual(await self.ask("How many days?"), [tiiny_brain.CANT_GUESS])

    async def test_a_volume_puck_worked_out_is_said(self):
        """[= 12 * 25] milliliters is arithmetic Puck did itself, for a question that is no lab maths."""
        self.bridge.lines = [chunk("Use [= 12 * 25] milliliters of agar. "), chunk("", True, "stop")]
        said = await self.ask("I'm pouring 12 plates at 25 milliliters each; how much agar?")
        self.assertEqual(said, ["Use 300 milliliters of agar."])

    async def test_the_seventeenths_litres(self):
        self.bridge.lines = [chunk("That's [= 2 * 3 * 90] liters. "), chunk("", True, "stop")]
        said = await self.ask("What if it's two liters per person per day instead?")
        self.assertEqual(said, ["That's 540 liters."])

    async def test_a_strength_is_not_made_good_by_a_sum(self):
        # (100 milligrams per liter is what they said, in another unit: that may be given again, sum or no sum. The sum
        # doesn't make any other strength sayable. 2026-12-22)
        self.bridge.lines = [chunk("That's [= 100 * 1000 / 500] milligrams per liter. "), chunk("", True, "stop")]
        said = await self.ask("My plates have ampicillin at 100 micrograms per milliliter; how much is that per liter?")
        self.assertNotIn("200 milligrams per liter", " ".join(said))

    async def test_nor_an_instrument_s_own_dials_or_the_chemistry_tables(self):
        """psi and inches of mercury are an instrument's dials, where wrong by a step is a wasted run; a molecular
        weight comes from the tables or the bottle. An audit had all of these spoken (2026-12-18)."""
        for sentence, number in (("The regulator should be [= 40 + 20] psi for that.", "60"),
                                 ("Pull it to [= 20 + 5] inches of mercury.", "25"),
                                 ("That protein is [= 2 * 27] kilodaltons.", "54"),
                                 ("The salt is [= 23 + 35.5] grams per mole.", "58.5"),
                                 ("The insert is [= 3 * 500] bp.", "1,500"),
                                 ("Use [= 2 * 5] micromoles of primer.", "10"),
                                 ("Your buffer ends up [= 50 / 5] X.", "10")):
            self.convo = Conversation()
            self.bridge.lines = [chunk(sentence + " "), chunk("", True, "stop")]
            said = await self.ask("What should I set it to?")
            self.assertNotIn(number, " ".join(said), sentence)

    async def test_a_wrong_conversion_in_its_own_words_is_not_said(self):
        self.bridge.lines = [chunk("For three months that's [= 2 * 3 * 90] liters. "),
                             chunk("That's 47.55 gallons. "), chunk("", True, "stop")]
        said = await self.ask("What if it's two liters per person per day instead?")
        self.assertEqual(said, ["For three months that's 540 liters."])

    async def test_but_a_unit_they_gave_is_theirs_to_work_in(self):
        """15 percent of 240 is 36 percent, said the model: they gave the units, Puck did the arithmetic."""
        self.bridge.lines = [chunk("That's [= 15 / 100 * 240] percent. "), chunk("", True, "stop")]
        self.assertEqual(await self.ask("And 15 percent out of 240, then?"), ["That's 36 percent."])

    async def test_a_percentage_is_not_vouched_for_even_with_no_numbers_in_the_question(self):
        """"What percent is my ethanol?" carries no numbers, so the unsourced filter used to drop a worked-out
        percentage back out of the check and Puck said "104.1 percent ethanol" (2026-12-18)."""
        self.bridge.lines = [chunk("That's [= 0.818 / 0.786 * 100] percent ethanol. "), chunk("", True, "stop")]
        said = await self.ask("What percent is my ethanol by weight?")
        self.assertNotIn("104", " ".join(said))

    async def test_nor_a_percentage_of_something_in_a_flask(self):
        """0.818 over 0.786 is good division and bad chemistry: that ethanol is 90 percent by weight, not 104."""
        self.bridge.lines = [chunk("That's [= 0.818 / 0.786 * 100] percent ethanol. "), chunk("", True, "stop")]
        said = await self.ask("My ethanol weighs 0.818 grams per milliliter, what percent is it?")
        self.assertNotIn("104", " ".join(said))

    async def test_arithmetic_in_the_units_they_gave_is_said(self):
        """They gave the plates and the millilitres; Puck multiplied. A dilution or a molarity would have been
        answered by a calculator before the model ever saw it, and a strength is held back whatever happens."""
        self.bridge.lines = [chunk("Use [= 12 * 25] milliliters of the diluted stock. "), chunk("", True, "stop")]
        said = await self.ask("If I dilute my stock, how much do I need for 12 plates at 25 milliliters?")
        self.assertEqual(said, ["Use 300 milliliters of the diluted stock."])

    async def test_its_own_copy_of_the_result_is_not_said_twice(self):
        self.bridge.lines = [chunk("That's [= 17 * 23] three hundred ninety-one. "), chunk("", True, "stop")]
        self.assertEqual(await self.ask("What's 17 times 23?"), ["That's 391."])

    async def test_a_number_alone_is_the_answer_when_it_is_all_there_is(self):
        self.bridge.lines = [chunk("[= 5.43 / 2]"), chunk("", True, "stop")]
        self.assertEqual(await self.ask("What's 5.43 divided by 2?"), ["2.715"])

    async def test_a_sentence_that_asks_to_change_units_is_dropped_not_guessed(self):
        """The box wrote 540 litres and then "[= 2 * 90 liters to gallons]" -- 47.55, the three people forgotten.
        Neither its number nor one of ours is said: the litres stand and the gallons sentence goes."""
        self.bridge.lines = [chunk("For three months that's [= 2 * 3 * 90] liters. "),
                             chunk("That's [= 2 * 90 liters to gallons]. "), chunk("", True, "stop")]
        said = await self.ask("What if it's two liters per person per day instead?")
        self.assertEqual(said, ["For three months that's 540 liters."])

    async def test_a_number_alone_after_the_answer_is_dropped(self):
        self.bridge.lines = [chunk("You'd need six plates. "), chunk("[= 500 / 96]"), chunk("", True, "stop")]
        self.assertEqual(await self.ask("How many 96-well plates for 500 samples with a blank on each?"), ["You'd need six plates."])   # (without the blank, Puck counts them itself)

    def test_the_prompts_ask_for_it(self):
        self.assertIn("[= 3 * 14]", tiiny_brain.SYSTEM_PROMPT)
        self.assertIn("[= 1 * 3 * 90]", tiiny_brain.ANSWER_PROMPT)
        self.assertIn("[=", tiiny_brain.THINK_PROMPT)


if __name__ == "__main__":
    unittest.main()
