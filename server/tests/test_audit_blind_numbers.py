"""The numbers Puck works out for the bench: what a review found on 2026-12-22, done without a look at any before it.
Each fault's test failed on the code of that day; the ones named "but..." hold the fixes back, and passed then too."""

import json
import types
import unittest
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

from puck_server import everyday, labcalc, molar_masses, quickparse
from puck_server.brain import Conversation
from puck_server.tiiny_brain import TiinyBrain

import quick

THE_MODEL = "The model answered."


class _Box:
    """The Tiiny bridge, scripted: `fills` are the inputs it copies out for a calculator (None: "that isn't one"),
    `says` its answer to anything else."""

    def __init__(self):
        self.fills: dict | None = None
        self.says = THE_MODEL

    async def chat(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        if "format" in body:
            inputs = {"applies": False} if self.fills is None else {"applies": True, **self.fills}
            return web.json_response({"message": {"role": "assistant", "content": json.dumps(inputs)}, "done": True})
        resp = web.StreamResponse()
        await resp.prepare(request)
        for obj in ({"message": {"role": "assistant", "content": self.says + " "}, "done": False},
                    {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop"}):
            await resp.write(json.dumps(obj).encode() + b"\n")
        await resp.write_eof()
        return resp


class Talk(quick.Case):
    """What is said to one question after another, the way they come from the microphone; only the model is scripted."""

    async def asyncSetUp(self):
        self.box = _Box()
        app = web.Application()
        app.router.add_post("/api/chat", self.box.chat)
        self.server = TestServer(app)
        await self.server.start_server()
        self.brain = TiinyBrain(types.SimpleNamespace(tiiny_url=str(self.server.make_url("")), tiiny_model="m"))
        self.convo = Conversation()

    async def asyncTearDown(self):
        await self.brain.close()
        await self.server.close()

    async def ask(self, text: str, fills: dict | None = None, says: str = THE_MODEL) -> str:
        self.box.fills, self.box.says = fills, says
        return " ".join([s async for s in self.brain.reply(self.convo, text)])

    async def each(self, cases) -> None:
        """(question, what the answer has in it, None: not a calculator's to answer)"""
        for text, want in cases:
            with self.subTest(text):
                self.convo = Conversation()
                self.assertIn(THE_MODEL if want is None else want, await self.ask(text))


class TimesAndSizesAreNoStrengths(Talk):
    """In small letters 3 PM is 3 pM and a 0.22 µm filter 0.22 µM: salt to be weighed "can't be made by diluting"."""

    async def test_a_filter_and_an_hour_leave_the_salt_to_be_weighed(self):
        await self.each((
            ("How do I make 500 mL of 1 M NaCl and filter it through a 0.22 µm filter?", "29.2 grams"),
            ("How do I make 500 mL of 1 M NaCl and filter it through 0.22 µm?", "29.2 grams"),
            ("How do I make 1 L of 50 mM Tris and filter it through a point four five micron filter?", "6.06 grams"),
            ("How do I make 1 L of 50 mM Tris and filter it through a 0.45 µM PVDF membrane?", "6.06 grams"),
            ("I need 500 mL of 1 M NaCl by 3 PM, how much do I weigh?", "29.2 grams"),
            ("I need to make 500 mL of 1 M Tris at 3 pm.", "60.6 grams"),
            ("How much mannitol and sorbitol for 500 mL at 0.2 molar each by 3 PM?", "18.2 grams of mannitol"),
            ("How do I dilute 10 mM IPTG to 1 mM in 50 mL for 100 mm plates?", "5 milliliters of stock")))

    async def test_a_size_is_not_the_stock(self):
        await self.each((("How do I dilute 1 mL of 10 nm silica to 1 nM?", None),
                         ("How do I dilute 1 mL of 50 nm silica to 1 nM?", None)))

    async def test_the_model_cant_fill_in_an_hour_as_a_strength(self):
        said = await self.ask("Dilute my 10 nM probe for the gel at 3 PM, 100 µL.",
                              fills={"stock": 10, "stock_unit": "nM", "final": 3, "final_unit": "pM", "volume": 100,
                                     "volume_unit": "uL"})
        self.assertEqual(said, "What final concentration do you need?")

    async def test_but_a_strength_stays_one(self):
        await self.each((
            ("I need 1 mL at 8 pM from 100 pM.", "80 microliters of stock"),
            ("How do I dilute 5 mM gold chloride to 1 mM in 10 mL?", "2 milliliters of stock"),
            ("How do I make 200 mL of 50 mM NaCl through a sterile filter?", "584 milligrams"),
            ("How do I dilute 100 mM IPTG to 1 mM in 500 mL for plates?", "5 milliliters of stock")))


class OnlyWhatWasAskedForIsWeighed(Talk):
    """"How much HCl do I need to bring 1 liter of 1 M Tris to pH 8?" had the Tris weighed."""

    async def test_something_else_is_asked_for(self):
        await self.each([(q, None) for q in (
            "How much HCl do I need to bring 1 liter of 1 M Tris to pH 8?",
            "How much HCl to bring 1 liter of 1 M Tris to pH 8?",
            "How much NaOH do I need to bring 1 liter of 1 M Tris to pH 8?",
            "How much do I need to bring 1 liter of 1 M Tris to pH 8?",
            "How much ethanol do I need to precipitate 500 µL of 1 M NaCl?",
            "How long do I need to autoclave 500 mL of 1 M NaCl?",
            "How many times can I freeze 1 mL of 1 M DTT?",
            "Do I need a 0.22 µm filter for 500 mL of 1 M Tris?",
            "Do I need to autoclave 500 mL of 1 M NaCl?",
            "How much HCl do I need to bring 1 liter of 0.2 molar mannitol and 0.1 molar sorbitol to pH 7?")])

    async def test_but_the_reagent_by_any_name_is_weighed(self):
        await self.each((
            ("How much salt do I need for 500 mL of 1 M NaCl?", "29.2 grams"),
            ("How much powder do I weigh for 500 mL of 1 M NaCl?", "29.2 grams"),
            ("How much solid do I need for 500 mL of 1 M NaCl?", "29.2 grams"),
            ("How much, um, NaCl do I need for 500 mL of 1 M?", "29.2 grams"),
            ("How much do I weigh for 500 mL of 1 M NaCl?", "29.2 grams"),
            ("How much exactly do I weigh for 500 mL of 1 M NaCl?", "29.2 grams"),
            ("Do you know how much NaCl I need for 500 mL of 1 M?", "29.2 grams"),
            ("What do I need for 500 mL of 1 M NaCl?", "29.2 grams"),
            ("How much of the hexahydrate do I weigh for 100 mL of 1 M magnesium chloride hexahydrate?", "20.3 grams"),
            ("How do I make 1 L of 1 M Tris and bring it to pH 8?", "121 grams"),
            ("I want 1 L of 1 M Tris. How much do I weigh, and how much HCl to bring it to pH 8?", "121 grams"),
            ("How much Tris do I need to get 1 L of 1 M at pH 8?", "121 grams"),
            ("How much kinetin do I need for 10 mL of 10 mM in NaOH? The molecular weight is 215.21.",
             "21.5 milligrams"),
            # What it is dissolved in is not what is weighed: a hormone stock goes into a drop of sodium hydroxide
            # or into ethanol. This asked "Which reagent is it: kinetin or sodium hydroxide?" until 2026-12-25.
            ("How much kinetin do I need for 10 mL of 10 mM in NaOH?", "21.5 milligrams"),
            ("How much 2,4-D for 100 mL of 5 micromolar dissolved in ethanol?", "111 micrograms")))


class WhichStrengthIsTheStock(Talk):
    """Two strengths and a volume: what they have and what they want is read for all three together."""

    async def test_a_recipe_or_a_choice_is_not_a_dilution(self):
        """The two ingredients of a buffer were a stock and its dilution: "Use 167 milliliters of stock"."""
        for text in ("How do I make 500 mL of 50 mM Tris and 150 mM NaCl?",
                     "How do I make 1 liter of PBS with 137 mM NaCl and 2.7 mM KCl?",
                     "How do I make 500 mL of LB with 100 µg/mL ampicillin and 50 µg/mL kanamycin?",
                     "I'm making 1 liter of media with 3 percent sucrose and 0.8 percent agar. How much agar?",
                     "Shoot medium is 2 mg/L BAP and 0.1 mg/L NAA in a liter.",
                     "Is 0.5 mM or 1 mM IPTG better for 50 mL of culture?",
                     "My notes say 1 mM IPTG but the paper says 0.5 mM, it's a 500 mL culture."):
            with self.subTest(text):
                self.convo = Conversation()
                said = await self.ask(text)
                self.assertNotIn("stock", said)
                self.assertNotIn("diluent", said)

    async def test_nor_when_the_model_fills_it_in_as_one(self):
        fills = {"stock": 150, "stock_unit": "mM", "final": 50, "final_unit": "mM", "volume": 500, "volume_unit": "mL"}
        self.assertEqual(await self.ask("I want 500 mL with 50 mM of the one salt and 150 mM of the other.", fills),
                         "What's your stock concentration?")
        self.convo = Conversation()
        self.assertEqual(await self.ask("Would 50 mM do as well as 150 mM of the salt in 500 mL?", fills),
                         "What's your stock concentration?")

    async def test_what_they_want_stronger_is_not_diluted(self):
        """"I have 200 µL at 2 mg/mL and I need it at 10 mg/mL" was told to add 800 microliters of diluent."""
        await self.each([(q, "can't be made by diluting") for q in (
            "I have 200 µL of protein at 2 mg/mL and I need it at 10 mg/mL.",
            "I have 500 mL at 150 mM NaCl and want 300 mM. How much NaCl do I add?",
            "I have 200 µL of DNA at 50 ng/µL and need 100 ng/µL.",
            "My stock is at 10 mM. How do I make 500 mL at 100 mM?",
            "My buffer is at 150 mM and I need it at 300 mM, 500 mL.",
            "I've got 100 mL at 0.5X and want 1X.")])

    async def test_how_much_of_the_stock_is_a_dilution(self):
        """"How many microliters of 100 µM primer do I need in 50 µL for 10 µM?" was told it can't be done."""
        await self.each((
            ("How many microliters of 100 µM primer do I need in 50 µL for 10 µM?", "Use 5 microliters of stock"),
            ("How many microliters of 1 M IPTG do I need in 100 mL for 1 mM?", "Use 100 microliters of stock"),
            ("How many milliliters of 10X TAE do I need in 500 mL for 1X?", "Use 50 milliliters of stock"),
            ("How many microliters of 1 mg/mL BAP do I add to 500 mL of media for 2 mg/L?", "Add 1 milliliter of"),
            ("What volume of 100 mM IPTG do I add to 50 mL of culture for 0.5 mM?", "Add 251 microliters of stock"),
            ("How much 1X TAE can I make from 100 mL of 50X?", "for 5 liters in total"),
            ("How much 70 percent ethanol can I make from 500 mL of 95 percent?", "for 679 milliliters in total")))

    async def test_what_they_have_is_what_gets_diluted(self):
        """"How do I dilute 1 mL of culture 10-fold?" was told to add 111 microliters to it."""
        await self.each((
            ("How do I dilute 1 mL of culture 10-fold?", "add 9 milliliters of diluent to your 1 milliliter"),
            ("I have 50 mL of medium at 100 µg/mL and want to dilute it to 25 µg/mL.", "Add 150 milliliters of"),
            ("My 100 mL of lysozyme is at 50 mg/mL and I want it at 10 mg/mL.", "Add 400 milliliters of diluent"),
            ("How much 2X loading buffer for 20 µL of sample?", "add 20 microliters of stock to your 20 microliters"),
            ("How much 5X loading buffer for 20 µL of sample?", "add 5 microliters of stock to your 20 microliters")))

    async def test_what_it_goes_into_is_there_already(self):
        """"How much 6X loading dye for 25 µL of PCR product?" was told 4.17 microliters, and 20.8 of diluent."""
        await self.each((
            ("How much 6X loading dye for 25 µL of PCR product?", "add 5 microliters of stock to your 25 microliters"),
            ("How much 6X loading dye for 10 µL of digest?", "add 2 microliters of stock to your 10 microliters"),
            ("I ran a 50 µL PCR. How much 6X loading dye do I add?", "add 10 microliters of stock to your 50"),
            ("How much of a 100 mg/mL ampicillin stock goes into 1 liter of LB to get 100 µg/mL?",
             "Add 1 milliliter of stock to your 1 liter of diluent"),
            ("Dilute the overnight 1 to 100 into 25 mL of LB.", "add 253 microliters of stock to your 25 milliliters"),
            ("How much 10X buffer goes into 45 µL of water to get 1X?", "Add 5 microliters of stock to your 45"),
            ("How much water for 20 µL of lysate diluted 1 to 5?", "add 80 microliters of diluent to your 20")))

    async def test_but_a_reaction_or_a_medium_that_is_being_made_is_the_total(self):
        await self.each((
            ("How much 10X buffer for 50 µL of reaction?", "use 5 microliters of stock, plus 45 microliters"),
            ("How much 10X buffer for a 25 µL PCR?", "use 2.5 microliters of stock, plus 22.5 microliters"),
            ("How much 10X CutSmart for 50 µL of digest?", "use 5 microliters of stock, plus 45 microliters"),
            ("How much 5X M9 goes into 1 liter of medium for 1X?", "Use 200 milliliters of stock, plus 800"),
            ("How much 5 M NaCl goes into 500 mL for 150 mM?", "Use 15 milliliters of stock, plus 485"),
            ("Dilute my antibody 1 to 1000 in 10 mL.", "use 10 microliters of stock, plus 9.99 milliliters")))

    async def test_but_dilutions_that_were_right_are_said_as_before(self):
        await self.each((
            ("How do I make 500 mL of 1X TAE from 50X?", "Use 10 milliliters of stock"),
            ("I have a 1 M stock of Tris and I need 200 mL at 50 mM.", "Use 10 milliliters of stock"),
            ("I need 200 mL of 50 mM Tris, my stock is 1 M.", "Use 10 milliliters of stock"),
            ("I need 200 mL of 50 mM Tris and the stock is 1 M.", "Use 10 milliliters of stock"),
            ("The stock's 1 M and I want 200 mL at 50 mM.", "Use 10 milliliters of stock"),
            ("Dilute 1 M Tris to 50 mM in 200 mL.", "Use 10 milliliters of stock"),
            ("1 M, 50 mM, 200 mL.", "Use 10 milliliters of stock"),
            ("I have 20 µL of plasmid at 100 ng/µL. How much water do I add to get 10 ng/µL?", "Add 180 microliters"),
            ("How much 50 mg/mL kanamycin do I add to 500 mL of LB for 50 µg/mL?", "Add 501 microliters of stock"),
            ("How much of the 10X buffer for a 50 µL reaction at 1X?", "Use 5 microliters of stock"),
            ("I have a 1 µM stock and need 10 µM in 50 µL.", "can't be made by diluting")))


class ARecipeIsWeighed(Talk):
    """"How do I make 500 mL of 1 M NaCl?" was weighed, the same question with two salts was not."""

    async def test_every_reagent_of_it(self):
        await self.each((
            ("How do I make 500 mL of 50 mM Tris and 150 mM NaCl?",
             "Weigh out 3.03 grams of Tris base and 4.38 grams of sodium chloride, using 121.14 and 58.44"),
            ("How do I make 1 liter of PBS with 137 mM NaCl and 2.7 mM KCl?",
             "Weigh out 8.01 grams of sodium chloride and 201 milligrams of potassium chloride"),
            ("I need 1 liter of 10 mM Tris, 1 mM EDTA.", "372 milligrams of EDTA disodium dihydrate or 292 milligrams"),
            ("How do I prepare 50 mM Tris and 150 mM NaCl?", "What volume do you want to make?")))

    async def test_never_a_part_of_it_nor_a_choice(self):
        await self.each([(q, None) for q in (
            "How do I make 500 mL of 50 mM Tris, 150 mM NaCl and 0.1 percent Tween?",
            "How do I make 500 mL of 50 mM Tris and 150 mM betalain?",
            "Do I need 50 mM Tris or 20 mM HEPES to make 500 mL?",
            "How do I make 500 mL of 50 mM Tris and 150 mM NaCl from my 1 M and 5 M?",
            "Why do we need 50 mM Tris and 150 mM NaCl in the 500 mL?")])


class TheMolecularWeightTheySay(Talk):
    """Asked for the molecular weight on the bottle, they said "One second." and it was weighed with 1 gram per mole."""

    # Phloroglucinol, which the chemistry table hasn't got: BAP stood here until it was added to the table
    # (2026-12-25), and then Puck knew its 225.25 and never asked. 126.11 is this one's, said by them below.
    BAP = "How much phloroglucinol do I weigh for 10 mL of 10 mM?"
    ASKED = "What's the molecular weight? It's on the bottle."

    async def test_anything_else_with_a_number_in_it_is_not_one(self):
        for text in ("One second.", "Hold on one second.", "I don't have one.", "Does E. coli grow at 37?",
                     "How long do I spin at 13,000 g?", "It's 37 degrees in here.", "It's 58.44.5"):
            with self.subTest(text):
                self.convo = Conversation()
                self.assertEqual(await self.ask(self.BAP), self.ASKED)
                self.assertEqual(await self.ask(text), THE_MODEL)

    async def test_the_weight_is_taken_and_said_back(self):
        for text in ("126.11", "It's 126.11.", "The Sigma one says 126.11", "Okay, it's 126.11 grams per mole.",
                     "The molecular weight's 126.11", "one hundred twenty six point one one"):
            with self.subTest(text):
                self.convo = Conversation()
                await self.ask(self.BAP)
                self.assertEqual(await self.ask(text), "Weigh out 12.6 milligrams, using 126.11 grams per mole.")

    async def test_a_growth_regulator_the_table_knows_is_never_asked_about(self):
        """The auxins and cytokinins went into the table on 2026-12-25: before that, every one of them was this
        question, and an answer of theirs away."""
        for text, want in (("How much BAP do I weigh for 10 mL of 10 mM?", "22.5 milligrams"),
                           ("How much 2,4-D for 500 mL of 5 micromolar?", "553 micrograms"),
                           ("How much TDZ do I weigh for 100 mL of 10 micromolar?", "220 micrograms")):
            with self.subTest(text):
                self.convo = Conversation()
                said = await self.ask(text)
                self.assertIn(want, said)
                self.assertNotIn("on the bottle", said)

    async def test_after_a_look_at_the_bottle(self):
        for text in ("One second.", "Let me look at the bottle.", "Hang on."):
            with self.subTest(text):
                self.convo = Conversation()
                await self.ask(self.BAP)
                await self.ask(text, says="Take your time.")
                self.assertEqual(await self.ask("It's 126.11"),
                                 "Weigh out 12.6 milligrams, using 126.11 grams per mole.")

    async def test_but_a_protein_in_kilodaltons_is_one(self):
        await self.ask("How much lysozyme do I weigh for 10 mL of 1 mM?")
        self.assertIn("Weigh out 143 milligrams", await self.ask("14.3 kilodaltons"))


class TheFormTheySay(Talk):
    """Asked which calcium chloride it is, dihydrate or anhydrous, they asked what a dihydrate is, and it was weighed as
    one."""

    CACL2 = "How do I make 250 mL of 1 M calcium chloride?"

    async def test_a_question_about_them_is_none(self):
        for text in ("What does dihydrate mean?", "Okay, what's the dihydrate?", "How do I know if it's anhydrous?",
                     "Where does it say dihydrate?", "Which one should I use, the dihydrate?",
                     "Does it matter if it's anhydrous?", "Hmm. What’s a dihydrate?"):
            with self.subTest(text):
                self.convo = Conversation()
                self.assertIn("dihydrate or anhydrous?", await self.ask(self.CACL2))
                self.assertEqual(await self.ask(text), THE_MODEL)

    async def test_but_the_form_is_taken_however_they_say_it(self):
        for text in ("Dihydrate.", "What does it say? Dihydrate.", "What's on the bottle is dihydrate.",
                     "What about the dihydrate?", "What I have is the dihydrate.", "It's not anhydrous.",
                     "I have the dihydrate, I think?", "Can I use the dihydrate?"):
            with self.subTest(text):
                self.convo = Conversation()
                await self.ask(self.CACL2)
                self.assertIn("Weigh out 36.8 grams", await self.ask(text))


class ANameInsideALongerOne(Talk):
    """Bis-Tris was weighed as Tris base, for the name inside its own: 6.06 grams instead of 10.5."""

    MW = "What's the molecular weight? It's on the bottle."

    async def test_bis_tris_is_not_tris(self):
        await self.each((
            ("How much Bis-Tris do I need for 1 liter of 50 mM?", "Weigh out 10.5 grams, using 209.24 grams per mole"),
            ("How much bis tris propane do I weigh for 500 mL of 1 M?", "Weigh out 141 grams, using 282.33 grams"),
            ("What's the molecular weight of Bis-Tris?", "Bis-Tris is 209.24 grams per mole."),
            ("How do I make 1 liter of 20 mM Bis-Tris and 150 mM NaCl?", "Weigh out 4.18 grams of Bis-Tris and 8.77")))

    async def test_nor_is_any_other_compound_what_its_name_ends_or_begins_with(self):
        await self.each([(f"How much {name} do I weigh for 1 liter of 10 mM?", self.MW) for name in (
            "tetramethyl ammonium chloride", "thio urea", "hydroxy-L-proline", "deoxy-D-glucose", "UDP-glucose",
            "ceric ammonium nitrate", "aluminum potassium sulfate", "ferric sodium EDTA", "Tris maleate",
            "inositol hexaphosphate", "glycine methyl ester", "alanyl-L-glutamine")])

    async def test_and_the_one_named_beside_it_is_not_weighed_alone(self):
        await self.each([(q, None) for q in (
            "How much Fe-EDTA and boric acid do I weigh for 1 liter of 100 µM?",
            "How much Tris acetate EDTA do I weigh for 1 liter of 40 mM?",
            "How much glucose 6-phosphate do I weigh for 10 mL of 100 mM, adjusting the pH with NaOH?")])

    async def test_but_the_ways_a_reagent_is_named_still_find_it(self):
        await self.each([(f"How much {name} do I weigh for 1 liter of 100 mM?", said) for name, said in (
            ("L-proline", "11.5 grams"), ("D-mannitol", "18.2 grams"), ("ultrapure urea", "6.01 grams"),
            ("ammonium sulfate", "13.2 grams"), ("Trizma base", "12.1 grams"), ("anhydrous glucose", "18 grams"),
            ("disodium EDTA", "37.2 grams"), ("Tris(hydroxymethyl)aminomethane", "12.1 grams"),
            ("NaCl in Tris phosphate buffer", "5.84 grams"))])


class WhatIsRuledOut(Talk):
    """"Not the anhydrous." was weighed as the anhydrous: 47.6 grams of magnesium chloride instead of 102."""

    MG = "How much magnesium chloride do I weigh for 500 mL of 1 M?"
    WHICH = "Which magnesium chloride is it: hexahydrate or anhydrous? It's on the bottle."

    async def answers(self, question: str, cases) -> None:
        for text, want in cases:
            with self.subTest(text):
                self.convo = Conversation()
                await self.ask(question)
                self.assertIn(want, await self.ask(text))

    async def test_the_form_that_is_left_is_weighed_and_named(self):
        hexahydrate = "Weigh out 102 grams, using 203.3 grams per mole for magnesium chloride hexahydrate."
        anhydrous = "Weigh out 47.6 grams, using 95.21 grams per mole for magnesium chloride anhydrous."
        await self.answers(self.MG, (
            ("Not the anhydrous.", hexahydrate), ("It isn't anhydrous.", hexahydrate),
            ("We're out of the anhydrous.", hexahydrate), ("The hexahydrate, not the anhydrous.", hexahydrate),
            ("Not the hexahydrate, the other one.", anhydrous), ("Anhydrous instead of hexahydrate.", anhydrous)))

    async def test_with_two_left_or_none_it_asks(self):
        await self.answers(self.MG, (("Not the monohydrate.", self.WHICH), ("It doesn't say anhydrous.", THE_MODEL),
                                     ("Neither the hexahydrate nor the anhydrous.",
                                      "I don't have the molar mass of magnesium chloride other than hexahydrate or "
                                      "anhydrous. What's the molecular weight? It's on the bottle.")))
        self.assertEqual(await self.ask("It's 131.24."), "Weigh out 65.6 grams, using 131.24 grams per mole.")
        await self.answers("How much betaine do I weigh for 1 liter of 1 M?",
                           (("Not the hydrochloride.", "Which betaine is it: anhydrous or monohydrate?"),))

    async def test_in_the_question_itself(self):
        await self.each((
            ("How much Tris HCl, not Tris base, do I weigh for 1 liter of 1 M?", "158 grams, using 157.6 grams"),
            ("How much Tris, not the HCl, do I weigh for 1 liter of 1 M?", "121 grams, using 121.14 grams"),
            ("How much HEPES, not the sodium salt, for 1 liter of 1 M?", "238.3 grams per mole for HEPES free acid"),
            ("How much NaCl instead of KCl do I weigh for 1 liter of 1 M?", "58.44 grams per mole for sodium chloride"),
            ("How much kanamycin, not the sulfate, for 10 mL of 100 mM?", "What's the molecular weight?"),
            ("How much NaCl do I need for 500 mL of 150 mM, not 300 mM?", None)))    # 300 mM was the stock

    async def test_but_a_doubt_rules_nothing_out(self):
        await self.answers(self.MG, (("Not sure, anhydrous I think.", "47.6 grams"), ("No, the hexahydrate.", "102"),
                                     ("Can't tell, looks anhydrous.", "47.6"), ("Hexahydrate.", "102 grams")))
        await self.each((("How do I make 500 mL of 1 M out of the anhydrous magnesium chloride?", "47.6 grams"),))


def _dilution(stock: str, final: str, volume: str) -> dict:
    """The inputs for the dilution calculator as the model fills them in: _dilution("10 X", "1 X", "50 uL")."""
    inputs = {}
    for name, said in (("stock", stock), ("final", final), ("volume", volume)):
        value, unit = said.split()
        inputs |= {name: float(value), f"{name}_unit": unit}
    return inputs


def _weighing(volume: float, mw: float = 58.44) -> dict:
    return {"molecular_weight": mw, "concentration": 1, "concentration_unit": "M",
            "volume": volume, "volume_unit": "mL"}


_LIGATION = {"vector_ng": 50, "vector_bp": 5000, "insert_bp": 1000}


class HowManyThereAre(Talk):
    """"Both bottles", "24 reactions of 25 µL": the amount for one was given as if it were for all of them."""

    async def filled(self, cases) -> None:
        """(question, the inputs the model fills in, how the answer begins)"""
        for text, fills, want in cases:
            with self.subTest(text):
                self.convo = Conversation()
                self.assertEqual((await self.ask(text, fills))[:len(want)], want)

    async def test_the_answer_says_what_it_is_for(self):
        await self.each((
            ("How much NaCl do I weigh for both 500 mL bottles at 1 M?", "For 500 milliliters: weigh out 29.2 grams"),
            ("How much NaCl do I weigh for 3 x 500 mL of 1 M?", "For 500 milliliters: weigh out 29.2 grams"),
            ("How much 10X buffer do I need for both 50 µL reactions at 1X?", "For 50 microliters: use 5 microliters"),
            ("How much 10X buffer for three 50 µL reactions at 1X?", "For 50 microliters: use 5 microliters"),
            # (each of them alone was 0.125 microliters, which nobody can pipette: everyday.for_all, 2027-01-01)
            ("How much 100 µM primer for 24 reactions of 25 µL at 0.5 µM?", "For all 24, 600 microliters: use 3 microliters of stock"),
            ("I want 200 µL per well in a 96-well plate at 1X from the 10X stock.", "For all 96, 19.2 milliliters: use 1.92 milliliters of stock"),
            ("Dilute 10 mM to 1 mM in 100 µL each for ten tubes.", "For 100 microliters: use 10 microliters"),
            ("I need 100 µL at 1 mM from a 10 mM stock in triplicate.", "For 100 microliters: use 10 microliters"),
            ("How much magnesium chloride do I weigh for both 500 mL bottles at 1 M?", "Which magnesium chloride is")))
        self.assertIn("For 500 milliliters: weigh out 102 grams", await self.ask("The hexahydrate."))

    async def test_also_when_the_model_filled_in_the_inputs(self):
        await self.filled((
            ("How much 100 µM primer at 0.5 µM for my 24 people, 25 µL each?", _dilution("100 uM", "0.5 uM", "25 uL"),
             "For 25 microliters: use 0.125 microliters"),
            ("I have 500 µL of the 10X stock. What goes into 50 mL of 1X?", _dilution("10 X", "1 X", "50 mL"),
             "For 50 milliliters: use 5 milliliters"),
            ("How much insert for 50 ng of a 5 kb vector with a 1 kb insert for 4 ligations?", _LIGATION,
             "For 50 nanograms of vector: use 30 nanograms of insert")))

    async def test_another_value_for_the_same_thing_is_asked_about(self):
        volume, final = "What volume do you want to make?", "What final concentration do you need?"
        ratio = "What insert to vector ratio do you want?"
        await self.filled((
            ("What do I weigh for 500 mL, sorry, 250 mL of 1 M, molecular weight 58.44?", _weighing(500), volume),
            ("What do I weigh for 250 mL or 500 mL of 1 M, molecular weight 58.44?", _weighing(500), volume),
            ("I need 10 mL each of 1, 2 and 5 mM from a 100 mM stock.", _dilution("100 mM", "5 mM", "10 mL"), final),
            ("I need 1 mM, I mean 2 mM, in 10 mL from a 100 mM stock.", _dilution("100 mM", "1 mM", "10 mL"), final),
            ("How much insert for 50 ng of a 5 kb vector with a 1 kb insert at 5 to 1?", _LIGATION, ratio),
            ("How much insert for 50 ng of a 5 kb vector with a 1 kb insert, vector to insert 3 to 1?",
             {**_LIGATION, "ratio": 3}, ratio)))

    async def test_but_what_was_said_of_something_else_changes_nothing(self):
        await self.filled((
            ("How much 10X buffer do I put in a 1.5 mL tube to get 50 µL at 1X?", _dilution("10 X", "1 X", "50 uL"),
             "Use 5 microliters"),
            ("I need 10 mL of 1X from the 10X stock in half an hour.", _dilution("10 X", "1 X", "10 mL"),
             "Use 1 milliliter"),
            ("I need 50 mL of 10% PEG 8000 from a 40% stock.", _dilution("40 %", "10 %", "50 mL"),
             "Use 12.5 milliliters"),
            ("What do I weigh for 500, no, 250 mL of 1 M, the molecular weight is 58.44?", _weighing(250),
             "Weigh out 14.6 grams"),
            ("How much insert for 50 ng of a 5 kb vector with a 1 kb insert at 5 to 1, in a 20 µL ligation?",
             {**_LIGATION, "ratio": 5}, "Use 50 nanograms of insert")))


class AMeltingTemperature(Talk):
    """A sequence in pieces, two of them, or a salt beside it: the Tm was the model's own, said like a computed one."""

    WHOLE = "That gives a Tm of about 59.6 degrees Celsius for this 17-base primer, 53 percent GC."
    SEQUENCE = "What's the primer's sequence, from five prime to three prime? I work the Tm out from that."
    ONE = "Is that one primer of 17 bases?"
    MEMORY = "The Tm is about 62 degrees Celsius."

    async def talks(self, *talks) -> None:
        """(what they say | and say next, what Puck says last)"""
        for said, want in talks:
            with self.subTest(said):
                self.convo = Conversation()
                for text in said.split(" | "):
                    answer = await self.ask(text, says=self.MEMORY)
                self.assertEqual(answer, want)

    async def test_with_its_ends_it_is_worked_out(self):
        await self.talks(
            ("What's the Tm of 5'-GTAAAACGACGGCCAGT-3'?", self.WHOLE),
            ("What's the Tm of 5 prime GTAAAACGACGGCCAGT 3 prime?", self.WHOLE),
            ("What's the Tm of 3 prime TGACCGGCAGCAAAATG 5 prime?", self.SEQUENCE))    # written backwards

    async def test_with_a_salt_or_a_volume_it_says_what_it_is_for(self):
        for more in ("with 3 millimolar magnesium", "in 5 percent DMSO", "for a 25 µL PCR"):
            await self.talks((f"What's the Tm of GTAAAACGACGGCCAGT {more}?",
                              "For 50 millimolar salt, 1.5 millimolar magnesium and nothing else: t" + self.WHOLE[1:]))

    async def test_in_pieces_it_is_asked_about(self):
        for pieces in ("GTA AAA CGA CGG CCA GT", "gta aaa cga cgg cca gt", "GTAAAACG ACGGCCAGT",
                       "GTAAAACGACGGCCAGT, it's 18 bases"):
            asked = f"What's the Tm of {pieces}?"
            await self.talks((asked, self.ONE), (f"{asked} | Yes.", self.WHOLE), (f"{asked} | No.", self.SEQUENCE))

    async def test_two_are_done_one_at_a_time(self):
        two = "What's the Tm of GTAAAACGACGGCCAGT and CAGGAAACAGCTATGAC?"
        await self.talks((two, "One primer at a time, please. What's the sequence of the first?"),
                         (f"{two} | GTAAAACGACGGCCAGT", self.WHOLE))

    async def test_without_a_sequence_it_asks_for_one(self):
        await self.talks(*((f"What's the Tm of {what}?", self.SEQUENCE) for what in (
            "my primer", "the M13 forward primer", "a 20-mer with 50 percent GC")),
            ("What's the Tm of my primer? | It's G T A A A A C G A C G G C C A G T.", self.WHOLE),
            ("What's the Tm of my primer? | GTA AAA CGA CGG CCA GT | Yes", self.WHOLE))

    async def test_but_general_questions_are_the_models(self):
        for text, answer in (("What's a good Tm for a primer?", "Aim for 55 to 65 degrees."),
                             ("What anneals at 60?", "Primers with a Tm of about 65 degrees do."),
                             ("What's the melting temperature of agarose?", "Agarose melts at about 88 degrees."),
                             ("My primer's Tm is 61, I noted. What's the Tm of my primer?", "You noted 61 degrees.")):
            with self.subTest(text):
                self.assertEqual(await self.ask(text, says=answer), answer)


class WhatALiquidWeighs(Talk):
    """The check of a pipette, with a volume in it: ethanol was weighed like a solid, percent as grams per 100 mL."""

    async def test_ethanol_is_read_off_its_density(self):
        await self.each((
            ("What should 1 mL of 95 percent ethanol weigh?", "1 milliliter weighs 0.804 grams."),
            ("What does 1 mL of 100 percent ethanol weigh?", "1 milliliter weighs 0.789 grams."),
            ("How much does 50 mL of 70 percent ethanol weigh?", "50 milliliters weighs 43.4 grams."),
            ("What should 20 µL of 95 percent ethanol weigh?", "20 microliters weighs 0.0161 grams."),
            ("What's the weight of 1 mL of 95 percent ethanol?", "1 milliliter weighs 0.804 grams."),
            ("What should 95 percent ethanol weigh per milliliter?", "0.804 grams per milliliter at 20 degrees")))

    async def test_so_is_pure_ethanol(self):
        pure = "Pure ethanol is 0.789 grams per milliliter at 20 degrees Celsius"
        await self.each((
            ("How heavy is 50 mL of absolute ethanol?", f"{pure}, so 50 milliliters weighs 39.5 grams."),
            ("What should 1 mL of pure ethanol weigh?", f"{pure}, so 1 milliliter weighs 0.789 grams."),
            ("What should 200 µL of absolute ethanol weigh?", f"{pure}, so 200 microliters weighs 0.158 grams."),
            ("What's the density of absolute ethanol?", f"{pure}.")))

    async def test_what_isnt_in_a_table_is_not_weighed_as_what_is_dissolved_in_it(self):
        await self.each(((text, None) for text in (
            "How much does 1 mL of 37 percent hydrochloric acid weigh?", "What does 50 mL of 10 percent SDS weigh?",
            "How much does 500 mL of 1 M NaCl weigh?", "What does 1 L of 50 mM Tris and 150 mM NaCl weigh?")))

    async def test_but_what_goes_into_it_is_weighed(self):
        await self.each((
            ("How much glycerol do I weigh for 50 mL of 10 percent?", "Weigh out 5 grams"),
            ("For 50 mL of 10 percent SDS, how much should I weigh?", "Weigh out 5 grams"),
            ("How much does the NaCl for 500 mL of 1 M weigh?", "Weigh out 29.2 grams"),
            ("How many grams of NaCl does 500 mL of 1 M need?", "Weigh out 29.2 grams"),
            ("For 500 mL of 1 M NaCl, what should I weigh out?", "Weigh out 29.2 grams")))


class APercentageOnTop(Talk):
    """"Plus 10 percent": added to an amount as a bare 0.1, and to be weighed as 10 percent agar."""

    async def test_the_models_sum_gets_a_tenth_more(self):
        with mock.patch.object(everyday, "in_all", lambda text: ""):   # (since 2027-01-01 Puck works that one out itself)
            self.assertEqual(await self.ask("How much master mix for 24 reactions of 20 microliters plus 10 percent?",
                                            says="Make [= 24 * 20 + 10%] microliters."), "Make 528 microliters.")
        self.convo.messages.clear()
        self.assertEqual(await self.ask("How much master mix for 24 reactions of 20 microliters plus 10 percent?", says="Make 5 liters."), "528 microliters, with 10 percent extra.")

    async def test_it_is_no_strength(self):
        await self.each(((text, None) for text in (
            "How much agar for 500 mL plus 10 percent?", "How much agar for 500 mL with 10 percent extra?",
            "How much agar for 12 plates of 25 mL plus 10 percent?",
            "How much agar for 500 mL of 1.5 percent plus 10 percent extra?")))     # (was diluted to 1.5)

    async def test_but_a_strength_after_plus_is_one(self):
        await self.each((("How much SDS do I weigh for 50 mL of water plus 10 percent SDS?", "Weigh out 5 grams"),
                         ("How much agar for 500 mL at 1.5 percent?", "Weigh out 7.5 grams")))


class TheSameInAnotherUnit(Talk):
    """"How many millimolar is 0.15 molar?" was refused its answer, with a sum or without one: "I won't guess".

    Since 2026-12-25 Puck converts an amount itself (convert.py), so these never reach the model at all. The model's
    own conversions still have to pass the guard, which is what the second half of this is about."""

    async def test_puck_converts_it_itself(self):
        for text, want in (("How many millimolar is 0.15 molar?", "0.15 molar is 150 millimolar."),
                           ("What's 50 micromolar in millimolar?", "50 micromolar is 0.05 millimolar."),
                           ("What's 2 kilobases in base pairs?", "2 kilobases is 2,000 base pairs."),
                           ("What's 5 ppm in milligrams per liter?", "5 parts per million is 5 milligrams per liter.")):
            with self.subTest(text):
                self.convo = Conversation()
                said = await self.ask(text, says="0.15 molar is 15 millimolar.")   # (the model, wrong, and unasked)
                self.assertIn(want, said)
                self.assertNotIn("15 millimolar", said.replace("150 millimolar", ""))

    async def test_what_they_said_may_be_given_again_in_another_unit(self):
        """Where the question is not one Puck converts ("Is 50 mg/mL the same as 50 g/L?" is, since 2027-01-01), the model may
        say it, if the numbers check out."""
        for text, says, sum_worked_out in (
                ("One says 50 mg/mL and the other 50 g/L. Are they the same?", "Yes: 50 mg/mL, which is 50 g/L.", ""),
                ("I have 0.15 molar. Is that a lot?", "That's [= 0.15 * 1000] millimolar.", "That's 150 millimolar.")):
            with self.subTest(says):
                self.convo = Conversation()
                self.assertEqual(await self.ask(text, says=says), sum_worked_out or says)

    async def test_but_a_wrong_one_is_not_said(self):
        for text, says in (("One says 50 mg/mL and the other 50 g/L. Are they the same?", "No: 50 mg/mL, which is 5 g/L."),
                           ("I have 0.15 molar. Is that a lot?", "That's [= 0.15 * 100] millimolar."),
                           ("I have 50 mg/mL kanamycin. What do plates need?", "Use 25 micrograms per milliliter.")):
            with self.subTest(says):
                self.convo = Conversation()
                self.assertIn("I won't guess", await self.ask(text, says=says))


def _fills(stock: str, final: str, volume: str) -> dict:
    return dict(p for key, said in (("stock", stock), ("final", final), ("volume", volume))
                for p in ((key, float(said.split()[0])), (f"{key}_unit", said.split()[1])))


class TheAnswerToPucksQuestion(Talk):
    """"What's your stock concentration?" "100 micromolar.": that went to the chat model, which set the sum up itself
    and got it wrong. It is put in with what they had said before."""
    PRIMER = "How much primer stock do I need for 50 µL at 0.5 µM?"
    ITS_FILLS = _fills("100 uM", "0.5 uM", "50 uL")

    async def talks(self, cases) -> None:
        """(question, what the model fills in for it, "answer | answer", what Puck says to each: "... | ...")"""
        for question, fills, answers, wants in cases:
            with self.subTest(f"{question} {answers}"):
                self.convo = Conversation()
                said = [await self.ask(question, fills)] + [await self.ask(a) for a in answers.split(" | ")]
                self.assertEqual(len(said), len(wants.split(" | ")))
                for want, says in zip(wants.split(" | "), said):
                    self.assertIn(THE_MODEL if want == "-" else want, says)

    async def test_it_goes_to_the_calculator(self):
        stock = "What's your stock concentration?"
        await self.talks((
            (self.PRIMER, self.ITS_FILLS, "100 micromolar.", f"{stock} | Use 0.25 microliters of stock"),
            (self.PRIMER, self.ITS_FILLS, "The stock's at 100 micromolar, I think.", f"{stock} | Use 0.25 microliters"),
            (self.PRIMER, _fills("0.5 uM", "0.5 uM", "50 uL"), "100 micromolar.", f"{stock} | Use 0.25 microliters"),
            (self.PRIMER, self.ITS_FILLS, "One second. | 100 micromolar.", f"{stock} | - | Use 0.25 microliters"),
            (self.PRIMER, self.ITS_FILLS, "A hundred. | Micromolar.",
             f"{stock} | Which units was the 100 in? | Use 0.25 microliters of stock"),
            ("How much 10X buffer do I need to get 1X?", _fills("10 X", "1 X", "50 uL"), "Half a liter.",
             "What volume do you want to make? | Use 50 milliliters of stock"),
            ("Dilute 1 M to 10 or 20 mM in 50 mL.", _fills("1 M", "20 mM", "50 mL"), "10 millimolar.",
             "What final concentration do you need? | For 50 milliliters: use 500 microliters of stock"),
            ("How do I dilute 5 molar salt to 150 in 50 mL?", _fills("5 M", "150 mM", "50 mL"), "Millimolar.",
             "Which units was the 150 in? | Use 1.5 milliliters of stock"),
            ("How much insert do I need for 50 ng of a 5 kb vector?", {**_LIGATION, "insert_bp": 700}, "1 kb.",
             "How long is the insert? | Use 30 nanograms of insert")))

    async def test_which_volume_it_was(self):
        for answer, want in (("The total.", "Use 2 microliters of stock, plus 18"),
                             ("The total, not the stock.", "Use 2 microliters of stock, plus 18"),
                             ("What I have.", "Add 180 microliters of diluent to your 20 microliters of stock"),
                             ("Neither, it's the water.", "Add 2.22 microliters of stock to your 20 microliters"),
                             ("I have no idea.", "-"), ("I'm not sure what I have.", "-"), ("Yes.", "-")):
            await self.talks([(
                "How much 10X buffer with 20 µL of water for 1X?", _fills("10 X", "1 X", "20 uL"), answer,
                f"Is that volume the total you want to make, or the stock you have? | {want}")])

    async def test_but_something_else_is_no_answer(self):
        for says, want in (("How much 10X buffer for 50 µL of 1X?", "Use 5 microliters of stock"),
                           ("How long do I spin it at 4000 g?", "-"), ("Is it 100 micromolar?", "-"),
                           ("I need it at 10 micromolar.", "-"), ("100 micromolar and 10 micromolar.", "-"),
                           ("50 microliters.", "-"), ("I don't know.", "-"), ("I have two of them.", "-")):
            await self.talks([(self.PRIMER, self.ITS_FILLS, says, f"What's your stock concentration? | {want}")])

    async def test_and_one_stock_is_not_taken_for_two_ingredients(self):
        """5 molar would be the salt's, and 50 millimolar is the Tris."""
        await self.talks([(
            "Make 500 mL of 50 mM Tris and 150 mM NaCl from stocks.", _fills("150 mM", "50 mM", "500 mL"),
            "5 molar.", "What's your stock concentration? | -")])
        self.convo = Conversation()
        self.assertIn("For 50 millimolar in 500 milliliters: use 25 milliliters of stock", await self.ask(
            "I have 1 M Tris. I need 50 mM Tris and 150 mM NaCl in 500 mL.", _fills("1 M", "50 mM", "500 mL")))


class OnlyWhatIsMissingIsAskedFor(Talk):
    """"What's the concentration of my stock if I dissolve 5 grams of NaCl in 100 mL?" got "I can work that out
    exactly if you tell me the mass, the volume, and what it is", and saying them again led to the chat model."""
    ALL_THREE = quickparse.MOLARITY_ASK
    WEIGHT = "I can work that out exactly if you tell me the molecular weight."

    async def talks(self, *cases) -> None:
        for says, wants in cases:
            with self.subTest(says):
                self.convo = Conversation()
                for says_one, want in zip(says.split(" | "), wants, strict=True):
                    self.assertIn(want, await self.ask(says_one))

    async def test_their_stock_is_what_they_are_making(self):
        salt = "That's 856 millimolar, using 58.44 grams per mole for sodium chloride."
        await self.talks(
            ("What's the concentration of my stock if I dissolve 5 grams of NaCl in 100 mL?", [salt]),
            ("I dissolved 5 grams of NaCl in 100 mL. What's the molarity of my stock?", [salt]),
            ("How concentrated is my salt stock with 5 grams of NaCl in 100 mL?", [salt]))

    async def test_but_not_what_goes_into_a_stock_they_have(self):
        await self.talks(*((q, [self.ALL_THREE]) for q in (
            "If I add 5 grams of NaCl to 100 mL of my stock, what's the concentration?",
            "What's the concentration of my stock if I add 5 grams of NaCl to 100 mL of it?",
            "What's the concentration of my stock if I add another 5 grams of NaCl to 100 mL?",
            "What's the concentration of my stock if I dissolve 5 grams of NaCl in 100 mL of Tris stock?")))

    async def test_a_concentration_needs_no_molecular_weight(self):
        await self.talks(
            ("What's the concentration of 10 mg of BSA in 5 mL?", ["That's 2 milligrams per milliliter."]),
            ("What's the concentration of my BSA stock if I dissolve 5 mg in 5 mL?",
             ["That's 1 milligram per milliliter."]),
            ("What's the concentration of 1 mg of antibody in 2 mL?", ["That's 0.5 milligrams per milliliter."]),
            ("What's the concentration of 10 µg of peptide in 1 mL?", ["That's 10 micrograms per milliliter."]),
            ("What's the concentration of 5 µg of plasmid in 50 µL?", ["That's 100 nanograms per microliter."]))

    async def test_but_a_molarity_does_and_what_the_table_has_is_molar(self):
        await self.talks(
            ("What's the molarity of 10 mg of BSA in 5 mL? | 66.5 kilodaltons.",
             [self.WEIGHT, "That's 30.1 micromolar"]),
            ("What's the molarity of 5 grams of APS in 50 mL? | 228.2", [self.WEIGHT, "That's 438 millimolar"]),
            ("What's the molarity of 5 grams in 100 mL? | It's NaCl.", [self.WEIGHT, "That's 856 millimolar"]),
            ("What's the molarity of 5 grams of APS in 50 mL? | How long does it keep?", [self.WEIGHT, THE_MODEL]),
            ("What's the concentration of 5 grams of NaCl in 100 mL?", ["That's 856 millimolar"]),
            ("What's the concentration of 5 grams of magnesium chloride in 100 mL?", ["Which magnesium chloride"]))

    async def test_what_they_say_again_counts_once(self):
        """Asked for all three, they say all three, with what they had said before."""
        await self.talks(
            ("What's the molarity of 5 grams of NaCl? | 5 grams in 100 mL.", [self.ALL_THREE, "That's 856 millimolar"]),
            ("What's the molarity of 5 grams of NaCl? | 100 mL.", [self.ALL_THREE, "That's 856 millimolar"]),
            ("What's the molarity of 6 grams of NaCl? | Sorry, 5 grams of NaCl in 100 mL.",
             [self.ALL_THREE, "That's 856 millimolar"]),
            ("What's the molarity of 5 grams of BSA? | 5 grams in 100 mL. | 66.5 kDa",
             [self.ALL_THREE, self.WEIGHT, "That's 752 micromolar"]),
            ("What's the concentration of 10 mg of BSA? | 5 mL.", [self.ALL_THREE, "That's 2 milligrams per mill"]),
            ("What's the molarity of 5 grams of NaCl? | 100 mL or 200 mL.", [self.ALL_THREE, THE_MODEL]))


class AFullStopChangesNothing(Talk):
    """"Dilute 5 mL of culture 1 to 100" was worked out, and with the full stop the recognizer puts there it went to
    the chat model."""

    async def test_after_a_ratio(self):
        for says, want in (
                ("Dilute 5 mL of overnight culture 1 to 100", "add 495 milliliters of diluent to your 5 milliliters"),
                ("Dilute 10 µL of phage 1 in 100", "add 990 microliters of diluent to your 10 microliters"),
                ("Dilute 20 µL of the lysate 1 to 2.5", "add 30 microliters of diluent to your 20 microliters"),
                ("The insert is 1 kb and the vector is 5 kb. I'm using 50 ng of vector at 3 to 1", "Use 30 nanograms"),
                ("50 ng of a 5 kb vector, 1 kb insert, 3 to 1. How much insert", "Use 30 nanograms")):
            for end in ("", ".", "?", "!", ". Thanks."):
                with self.subTest(says + end):
                    self.convo = Conversation()
                    self.assertIn(want, await self.ask(says + end))

    async def test_a_time_at_the_end_is_no_ratio(self):
        """"By 1:30." would have been a 30-fold dilution, now that a full stop may follow one."""
        await self.each([
            ("Dilute 20 µL of lysate by 1:30.", None), ("Dilute 20 µL of lysate before 1:30.", None),
            ("I have to dilute 5 mL of culture by 1:15 today.", None),
            ("I want to dilute 5 mL of culture around 1:45.", None),
            ("Dilute 20 µL of lysate by 1:30 in the afternoon.", None),
            ("Dilute my antibody 1:50 in 10 mL by 1:30.", "use 200 microliters of stock"),
            ("Dilute 20 µL of 10 mM down to 1 mM by 2:30.", "Add 180 microliters of diluent"),
            ("How much NaCl do I weigh for 500 mL of 1 M by 14:30?", "Weigh out 29.2 grams")])

    async def test_but_a_ratio_that_looks_like_a_time_is_one_where_only_a_ratio_fits(self):
        await self.each([
            ("Dilute my antibody at 1:50 in 10 mL.", "use 200 microliters of stock"),
            ("Dilute my antibody by 1:10 in 10 mL.", "use 1 milliliter of stock"),
            ("Dilute 20 µL of lysate 1:30.", "add 580 microliters of diluent"),
            ("Dilute 20 µL of lysate by 1 to 30.", "add 580 microliters of diluent")])


class AQuarterLiter(Talk):
    async def test_it_is_a_volume_like_half_a_liter(self):
        for volume, grams in (("a quarter liter", "14.6"), ("a quarter of a liter", "14.6"), ("half a liter", "29.2"),
                              ("one quarter of a liter", "14.6"), ("three quarters of a liter", "43.8")):
            await self.each([(f"How much NaCl for {volume} of 1 molar?", f"Weigh out {grams} grams")])

    async def test_and_what_stands_in_front_of_it_counts(self):
        """Left to the model until 2027-01-01; "one and three quarter liters" was a quarter of one: 14.6 grams of 102."""
        await self.each([(f"How much NaCl for {volume} of 1 molar?", f"Weigh out {grams} grams") for volume, grams in (
            ("2 and a quarter liters", "131"), ("three and a quarter liters", "190"), ("a liter and a quarter", "73"), ("one and three quarter liters", "102"))])

    async def test_but_only_when_it_is_all_there_is(self):
        await self.each([(f"How much NaCl for {volume} of 1 molar?", None) for volume in (
            "half a quarter liter", "a quarter of the volume", "two quarter liter bottles")])
        await self.each([("How much NaCl for a quarter of 2 liters of 1 molar?", "Weigh out 29.2 grams")])   # (since 2027-01-01: half a liter)


class ALongTextFullOfNames(unittest.TestCase):
    def test_puck_isnt_deaf_while_it_looks_them_up(self):
        with quick.at_most(0.4):   # was about a second
            self.assertEqual(molar_masses.lookup(("tris " * 300)[:quickparse.LONGEST_QUESTION]).name, "Tris")


if __name__ == "__main__":
    unittest.main()
