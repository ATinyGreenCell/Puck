"""The sums again, by somebody who hadn't seen the fixes of 2026-12-22: what those had made wrong, and what they left.
Each fault's test failed on the code of that day; the ones named "but..." hold the fixes back, and passed then too."""

import random
import re

from test_audit_blind_numbers import THE_MODEL, Talk

from puck_server import quickparse
from puck_server.brain import Conversation


class APartOfOne(Talk):
    """"A tenth of a mil" was one milliliter, and "one and three quarter liters" a quarter of one (a third look, 2027-01-01)."""

    async def test_is_that_much(self):
        await self.each((
            ("how much 1 molar tris for a tenth of a mil at 50 millimolar", "Use 5 microliters of stock, plus 95 microliters"),
            ("how much 50 millimolar stock do i need for a fifth of a mil at 5 millimolar", "Use 20 microliters of stock, plus 180 microliters"),
            ("i dissolved 50 milligrams of nacl in a tenth of a mil what molarity is that", "8.56 molar"),
            ("how much agarose for a tenth of a liter at one percent", "Weigh out 1 gram"),
            ("how much nacl for one and three quarter liters at 1 molar", "Weigh out 102 grams"),
            ("i dissolved 5 grams of nacl in a tenth of a liter what molarity is that", "856 millimolar"),
            ("how much nacl for a liter and three quarters at 1 molar", "Weigh out 102 grams"),
            ("how much agarose for half a liter at one percent", "Weigh out 5 grams"),
        ))

    def test_as_it_is_read(self):
        for said, its in (("a tenth of a mil", {(0.1, "mL")}), ("two thirds of a liter", {(0.666667, "L")}), ("two and a quarter liters", {(2.25, "L")}), ("a mil and a half", {(1.5, "mL")}), ("three and a half mils", {(3.5, "mL")}),
                          ("50 milligrams per mil", {(50.0, "mg/mL")}), ("2 milligrams a mil", {(2.0, "mg/mL")}), ("25 mls", {(25.0, "mL")}), ("a quarter of 2 liters", {(2.0, "L")}), ("2 mil hela cells", set()), ("seed 2 mil hek293 cells in 10 mils", {(10.0, "mL")}), ("5 mil of cells", {(5.0, "mL")}), ("take 3 mils hela cells", {(3.0, "mL")}),
                          ("5 mils and a third tube", {(5.0, "mL")}), ("the fifth of a liter flasks", {(1.0, "L")})):
            self.assertEqual(quickparse.lab_quantities(said), its, said)


class WhichNumberIsTheStocks(Talk):
    """The volume, the stock's strength and the one that is wanted, in the order they come to mind."""

    async def test_the_volume_to_add_to_is_not_the_stock_that_is_named_after_it(self):
        # "Add 500 liters of diluent to your 500 milliliters of stock", for half a milliliter of kanamycin
        await self.each((
            ("How much kan do I add to 500 mL if the stock is 50 mg/mL and I want 50 µg/mL?",
             "Add 501 microliters of stock to your 500 milliliters of diluent"),
            ("How much IPTG do I add to 50 mL of culture if my stock is 100 mM and I want 0.5 mM?",
             "Add 251 microliters of stock to your 50 milliliters of diluent"),
            ("How much primer do I put in 50 µL when it's at 10 µM and I want 0.5 µM?", "Use 2.5 microliters of stock"),
            ("How much Tris do I need for 100 mL if the stock is 1 M and I want 50 mM?", "Use 5 milliliters of stock"),
            ("In a 25 µL PCR how much 10 µM primer for 0.4 µM?", "Use 1 microliter of stock"),
            ("In 1 liter how much 5 M NaCl do I need for 100 mM?", "Use 20 milliliters of stock"),
            ("For 1X in 100 mL how much 10X do I need?", "Use 10 milliliters of stock"),
            ("How much do I add to 500 mL my stock is 50 mg/mL and I want 50 µg/mL?",
             "Add 501 microliters of stock to your 500 milliliters of diluent"),
        ))

    async def test_and_the_box_is_not_asked_again_what_that_volume_is(self):
        said = await self.ask("How much kan do I need for 500 mL if the stock is 50 mg/mL and I'm after 50 µg/mL?",
                              fills={"stock": 50, "stock_unit": "mg/mL", "final": 50, "final_unit": "ug/mL",
                                     "volume": 500, "volume_unit": "mL"})
        self.assertIn("500 microliters of stock", said)

    async def test_but_a_volume_said_with_its_strength_is_still_of_that_strength(self):
        await self.each((
            ("I have 200 µL of protein at 2 mg/mL and I want 0.5 mg/mL.", "Add 600 microliters of diluent to your 200"),
            ("100 mL of lysozyme is at 50 mg/mL, how do I get 10 mg/mL?", "Add 400 milliliters of diluent to your 100"),
            ("I have 20 µL of my 100 µM primer, how much water for 10 µM?", "Add 180 microliters of diluent to your"),
            ("I have 30 µL of DNA that's at 200 ng/µL and I need 50 ng/µL.", "Add 90 microliters of diluent to your"),
            ("How much 50X TAE for 500 mL at a final concentration of 1X?", "Use 10 milliliters of stock"),
        ))

    async def test_said_in_one_breath_each_number_keeps_its_own_words(self):
        # "In 2 liters stock is 50X I want 1X" was told to add 98 liters to its 2 liters of stock
        await self.each((
            ("How much stock do I use in 2 liters stock is 50X I want 1X?", "Use 40 milliliters of stock"),
            ("How much do I need the final is 1X the total is 50 µL stock is 10X?", "Use 5 microliters of stock"),
            ("How much do I use I want 10 µM with a 100 µM stock final volume 100 µL?", "Use 10 microliters of stock"),
            ("My primer is 100 µM and final volume 50 µL and I need 10 µM.", "Use 5 microliters of stock"),
            ("How much ethanol do I need in 500 mL it's 95% the final concentration should be 70%?",
             "Use 368 milliliters of stock"),
            ("How much of the stock I want 1X my buffer is at 10X total volume is 50 µL?", "Use 5 microliters"),
            ("How much buffer do I need my buffer is at 10X I need 1X to make 20 microliters?", "Use 2 microliters of"),
            ("How much do I need for 30 µL my DNA is at 200 ng/µL I'd like 20 ng/µL?", "Use 3 microliters of stock"),
            ("The stock concentration is 1 M and in 500 mL and I need 50 mM.", "Use 25 milliliters of stock"),
            ("How much do I take the Tris is 1 M in 1 liter I need a final of 50 mM?", "Use 50 milliliters of stock"),
            # (what is used is the stock, not "the reaction"; and a final concentration is one wherever it stands)
            ("How much do I use the reaction is 50 µL final concentration 10 µM it's 100 µM?", "Use 5 microliters of"),
            ("How much do I use the reaction is 50 µL it's 100 µM final concentration 10 µM?", "Use 5 microliters of"),
            ("How much do I need in 50 µL final concentration 1X it's 10X?", "Use 5 microliters of stock"),
        ))

    async def test_but_what_belongs_together_stays_together(self):
        await self.each((
            ("My 500 mL stock is 1 M, how much water do I add for 500 mM?", "Add 500 milliliters of diluent"),
            ("I have a 20 µL aliquot that's 100 µM, how do I get it to 10 µM?", "Add 180 microliters of diluent"),
            ("I have 200 ng/µL DNA in 30 µL, how much water for 50 ng/µL?", "Add 90 microliters of diluent to your 30"),
            ("I want my primer to be 10 µM, my stock is 100 µM, 50 µL.", "Use 5 microliters of stock"),
            ("100 µM primer, 10 µM final, 50 µL. How much do I use?", "Use 5 microliters of stock"),
            ("10X buffer 1X final 50 µL.", "Use 5 microliters of stock"),
            ("I have the primer that is 100 µM, how much for 50 µL at 10 µM?", "Use 5 microliters of stock"),
        ))


class WhatTheBufferIsOf(Talk):
    """DTT into 10 mL of 50 mM Tris: the 50 mM is the Tris', and nothing gets diluted."""
    FILLED = {"stock": 50, "stock_unit": "mM", "final": 1, "final_unit": "mM", "volume": 10, "volume_unit": "mL"}

    async def test_what_is_added_to_a_buffer_does_not_dilute_the_buffer(self):
        # "Add 490 milliliters of diluent to your 10 milliliters of stock"
        for text in ("How much lysozyme do I add to 10 mL of 2 mg/mL BSA for 1 mg/mL?",
                     "How much SDS do I add to 100 mL of 5% glycerol for 1%?",
                     "How much ATP do I add to 1 mL of 100 mM HEPES for 5 mM?",
                     "How much DTT do I add to 10 mL of 50 mM Tris for 1 mM?",
                     "How many grams of NaCl do I add to 1 liter of 500 mM Tris for 150 mM?",
                     "How much glucose do I need in 1 liter of 100 mM Tris for 5 mM?",
                     "I have 10 mL of 50 mM Tris. I want to add DTT to 1 mM.",
                     "My buffer is 100 mM Tris. How much DTT do I add to 10 mL for 1 mM?",
                     "How much NaCl do I add to 1 liter of 50 mM Tris for 150 mM?"):
            with self.subTest(text):
                said = await self.ask(text)
                self.assertNotIn("stock", said)     # (nor "the final concentration is higher than the stock")

    async def test_and_no_more_when_it_is_the_model_that_reads_it_so(self):
        for role in ("stock", "diluent", "final"):
            with self.subTest(role):
                self.convo = Conversation()
                said = await self.ask("How much lysozyme do I add to 10 mL of 50 mM Tris for 1 mM?",
                                      fills={**self.FILLED, "volume_is": role})
                self.assertEqual(said, "What's your stock concentration?")

    async def test_but_one_thing_by_two_names_is_one_and_water_dilutes(self):
        await self.each((
            ("How much Tris do I need for 500 mL of 50 mM from my 1 M Tris-HCl?", "Use 25 milliliters of stock"),
            ("How much magnesium chloride for 10 mL of 2 mM from 1 M MgCl2 hexahydrate?", "Use 20 microliters"),
            ("How much salt do I need for 1 liter of 150 mM from 5 M NaCl?", "Use 30 milliliters of stock"),
            ("How much primer do I need for 50 µL of 1 µM from a 100 µM oligo?", "Use 0.5 microliters of stock"),
            ("How much PBS do I add to 1 mL of 10 mg/mL BSA for 1 mg/mL?", "Add 9 milliliters of diluent to your 1"),
            ("How much water do I add to 10 mL of 50 mM Tris for 10 mM?", "Add 40 milliliters of diluent to your 10"),
            ("How much DMSO do I add to 1 mL of 100 mM drug for 10 mM?", "Add 9 milliliters of diluent to your 1"),
            ("How much do I add to 20 µL of 100 µM primer to get 10 µM?", "Add 180 microliters of diluent to your 20"),
        ))

    async def test_and_what_is_added_is_weighed_without_what_is_in_there(self):
        # "Weigh out 6.06 grams of Tris base and 8.77 grams of sodium chloride": the liter had its Tris
        for text, want in (
                ("How much NaCl do I add to 1 liter of 50 mM Tris to get 150 mM NaCl?", "Weigh out 8.77 grams"),
                ("I have 1 liter of 50 mM Tris. How much NaCl do I add for 150 mM NaCl?", "Weigh out 8.77 grams"),
                ("My buffer is 50 mM Tris, how much NaCl do I add to 1 liter for 150 mM?", "Weigh out 8.77 grams"),
                ("How much DTT do I add to 10 mL of 50 mM Tris for 1 mM?", "Weigh out 1.54 milligrams"),
                ("How much EDTA do I add to 500 mL of 10 mM Tris for 1 mM?",
                 "Weigh out 186 milligrams of EDTA disodium dihydrate or 146 milligrams of EDTA free acid")):
            with self.subTest(text):
                self.convo = Conversation()
                said = await self.ask(text)
                self.assertIn(want, said)
                self.assertNotIn("Tris", said)
        await self.ask("How much DTT do I add to 10 mL of 50 mM Tris for 1 mM?")
        self.assertIn("For 50 milliliters: weigh out 7.71 milligrams of DTT", await self.ask("And for 50 mL?"))

    async def test_but_a_recipe_has_both_in_it(self):
        both = "Weigh out 6.06 grams of Tris base and 8.77 grams of sodium chloride"
        await self.each((
            ("How do I make 1 liter of 50 mM Tris and 150 mM NaCl?", both),
            ("How much do I add to 1 liter of water for 50 mM Tris and 150 mM NaCl?", both),
            ("How much NaCl goes into 1 liter of 50 mM Tris and 150 mM NaCl?", both),
        ))


class WhatTheyHaveItIn(Talk):
    """A volume they have is the stock's when the strength is said of it; if not, it's what the stock goes into."""

    async def test_what_is_in_the_flask_is_not_the_stock(self):
        # "Add 4,000 liters of diluent to your 2 liters of stock"
        await self.each((
            ("We have 2 liters of cells, IPTG is 1 M, final 0.5 mM.", "Add 1 milliliter of stock to your 2 liters"),
            ("I have 2 liters of cells and 1 M IPTG, I want 0.5 mM.", "Add 1 milliliter of stock to your 2 liters"),
            ("My flask has 500 mL, the kan is 50 mg/mL and I need 50 µg/mL. How much?", "Add 501 microliters of stock"),
            ("My stock is 1 M. There's 500 mL in the flask. I want 1 mM.", "Add 501 microliters of stock to your 500"),
            ("I've got 250 mL of SOB, my stock of amp is 100 mg/mL, I want 100 µg/mL.", "Add 250 microliters of stock"),
            ("I have 50 mL of PBS and my Tween is 10%. I want 0.1%.", "Add 505 microliters of stock to your 50"),
            ("I have 500 mL and the stock is 50 mg/mL, how much kan do I add for 50 µg/mL?", "Add 501 microliters of"),
            ("How much of the kan do I put in my 500 mL, it's 50 mg/mL and I want 50 µg/mL?", "Add 501 microliters")))

    async def test_but_what_has_the_strength_itself_is(self):
        added = "Add 180 microliters of diluent to your 20 microliters of stock"
        await self.each([(text, added) for text in (
            "I have 20 µL of primer, it's 100 µM. I want 10 µM.",
            "I have 20 µL of primer. The stock is 100 µM. I want 10 µM.",
            "My primer is 100 µM, I have 20 µL and I want 10 µM.", "Dilute my 20 µL, the stock is 100 µM, to 10 µM.",
            "I have a 20 µL PCR at 100 nM. How do I dilute it to 10 nM?")])
        await self.each((("I have a 500 mL bottle of 1 M Tris. How do I get 50 mM?", "Add 9.5 liters of diluent to"),
                         ("My 500 mL stock is 1 M, how do I get to 100 mM?", "Add 4.5 liters of diluent to")))

    async def test_what_nobody_would_do_is_asked_about(self):
        ask = "Is that volume the total you want to make, or the stock you have?"
        apart = "I have 500 mL. The stock is 50 mg/mL and I want 50 µg/mL."     # (500 liters, if it is of the stock)
        await self.each(((apart, ask), ("I have 100 mL of TAE to make, the stock is 50X, for 1X.", ask),
                         ("I have 20 µL, the stock is 10X, I want 2X.", "Add 80 microliters of diluent to your 20")))
        for answers in ((("The total.", "Use 500 microliters of stock"),
                         ("And for a liter?", "use 1 milliliter of stock")),
                        (("It's the culture.", "Add 501 microliters of stock to your 500"),
                         ("And for 2 liters?", "add 2 milliliters of stock to your 2 liters")),
                        (("The stock I have.", "Add 500 liters of diluent to your 500"),)):
            self.convo = Conversation()
            self.assertEqual(await self.ask(apart), ask)
            for said, want in answers:
                with self.subTest(said):
                    self.assertIn(want, await self.ask(said))

    async def test_and_so_it_is_in_one_breath(self):
        # "Add 1,000 liters of diluent to your 500 milliliters of stock": the recognizer had left out the commas
        await self.each((
            ("How much I have 500 mL of LB IPTG is 1 M I want 0.5 mM?", "Add 250 microliters of stock to your 500"),
            ("How much do I add I've got 1 liter of bacteria stock is 50 mg/mL I want 50 µg/mL?", "Add 1 milliliter"),
            ("How much I have 2 liters stock is 100 mM I need 1 mM?", "Is that volume the total you want to make"),
            ("How much I have 50 mL of PBS Tween is 10% I want 0.1%?", "Is that volume the total you want to make"),
            ("I have 500 mL of LB that's 2X, how do I get to 1X?", "Add 500 milliliters of diluent to your 500"),
            ("My 500 mL Tris stock is 1 M, how do I get to 100 mM?", "Add 4.5 liters of diluent to your 500")))

    async def test_nor_is_it_taken_from_the_model(self):
        inputs = {"stock": 50, "stock_unit": "mg/mL", "final": 50, "final_unit": "ug/mL", "volume": 500,
                  "volume_unit": "mL", "volume_is": "stock"}
        await self.ask("I have 500 mL sitting here in two flasks, stock is 50 mg/mL and I want 50 µg/mL.", fills=inputs)
        self.assertIn("use 500 microliters of stock", await self.ask("The total."))


class HowMuchWater(Talk):
    """Who asks for the water has the other thing in front of them."""

    async def test_the_water_is_what_is_told_and_the_volume_is_what_they_have(self):
        # "Add 2.22 microliters of stock to your 20 microliters of diluent": 20 µL of cDNA was taken for the water
        added = "Add 180 microliters of diluent to your 20 microliters of stock"
        await self.each([(text, added[4:]) for text in (
            "How much water do I add to 20 µL of cDNA for a 1 to 10 dilution?",
            "How much water should I put into 20 µL of cDNA to dilute it 10-fold?",
            "How much TE do I add to 20 µL of DNA to dilute it 1 to 10?",
            "How much water do I add to 20 µL to dilute it 1 to 10?",
            "How much water do I add to 20 µL of primer to go from 100 µM to 10 µM?",
            "How much water goes into 20 µL of 100 µM primer for 10 µM?",
            "What do I add to 20 µL of cDNA to dilute it 1 to 10?",
            "How do I make a 1 to 10 dilution of 20 µL of cDNA?")])

    async def test_but_what_goes_into_water_or_medium_is_told_as_before(self):
        await self.each((
            ("How much antibody do I add to 10 mL of buffer for a 1 to 1000 dilution?", "add 10 microliters of stock"),
            ("How much do I add to 10 mL of milk for a 1 to 1000 dilution?", "add 10 microliters of stock to your 10"),
            ("How much do I add to 10 mL of buffer to dilute it 1 to 1000?", "add 10 microliters of stock to your 10"),
            ("How much overnight do I add to 10 mL of LB for a 1 to 100 dilution?", "add 101 microliters of stock"),
            ("How much 10X buffer do I add to 45 µL of water?", "add 5 microliters of stock to your 45 microliters"),
            ("How much buffer do I add to 45 mL of water for a 1 to 10 dilution?", "add 5 milliliters of stock"),
            ("How much ethanol do I add to 500 mL of LB for 70% from a 95% stock?", "1.4 liters of stock to your 500"),
            ("How much water do I need for 500 mL of a 1 to 10 dilution?", "plus 450 milliliters of diluent"),
            ("How much water goes into 1 liter of 1X TAE from 50X?", "plus 980 milliliters of diluent"),
            ("How much water do I add to a 1 liter bottle for 1X TAE from 50X?", "plus 980 milliliters of diluent"),
            ("How do I make 20 µL of a 1 to 10 dilution of cDNA?", "use 2 microliters of stock, plus 18"),
        ))

    async def test_a_reaction_that_is_diluted_is_there_already(self):
        # "Use 2 microliters of stock, plus 18 microliters of diluent", since a reaction's volume is a total
        added = "add 180 microliters of diluent to your 20 microliters of stock"
        await self.each([(text, added) for text in (
            "How do I dilute my 20 µL reaction 10-fold?",
            "I have a 20 µL PCR. How much water do I add to dilute it 1 to 10?",
            "My 20 µL cDNA reaction needs to be diluted 1 to 10.",
            "My cDNA reaction is 20 µL. How do I dilute it 1 to 10?",
            "I have a 20 µL digest that I need to dilute 1 to 10.")])
        self.convo = Conversation()
        self.assertIn("Add 180", await self.ask("I have a 20 µL PCR, it's at 100 nM. How do I dilute it to 10 nM?"))

    async def test_but_what_is_diluted_in_a_reaction_is_a_part_of_it(self):
        use = "use 2 microliters of stock, plus 18 microliters of diluent"
        await self.each([(text, use) for text in (
            "Dilute the antibody 1 to 10 in my 20 µL reaction.",
            "I have primer, how do I dilute it 1 to 10 for a 20 µL PCR?",
            "My reaction is 20 µL and the enzyme is diluted 1 to 10.",
            "My reaction is 20 µL. How much buffer for a 1 to 10 dilution?",
            "How much water goes in a 20 µL reaction with a 1 to 10 dilution of the buffer?")])
        self.convo = Conversation()
        self.assertIn("Use 2 microliters of stock, plus 48", await self.ask(
            "My reaction is 50 µL. I have 10 µM primer. How do I dilute it to 0.4 µM?"))


class DyeGoesOnTop(Talk):
    """6X dye for 10 µL of sample is 2 µL more, one part to five."""

    async def test_however_the_sample_is_named(self):
        # "Use 1.67 microliters of stock, plus 8.33 microliters of diluent", where nothing gets diluted
        await self.each((
            ("How many microliters of 6X dye go in 10 µL of sample?", "add 2 microliters of stock to your 10"),
            ("How much 6X loading buffer goes in 10 µL of DNA?", "add 2 microliters of stock to your 10"),
            ("How much 6X dye per 10 µL sample?", "add 2 microliters of stock to your 10"),
            ("How much 6X loading dye for 10 µL?", "add 2 microliters of stock to your 10"),
            ("How much 4X Laemmli for 6 samples of 30 µL?", "add 10 microliters of stock to your 30")))

    async def test_but_a_total_has_it_in_it_and_so_has_a_reaction_its_buffer(self):
        await self.each((
            ("How much 6X loading dye for 30 µL total?", "use 5 microliters of stock, plus 25"),
            ("How much 6X dye for a 15 µL well?", "use 2.5 microliters of stock, plus 12.5"),
            ("How do I dilute 6X loading dye to 1X in 1 mL?", "Use 167 microliters of stock"),
            ("How much 10X buffer goes in 50 µL?", "use 5 microliters of stock, plus 45")))


class AnotherAmount(Talk):
    """"And for a liter?", "What if I have 10X?": which of the numbers takes the place of its own."""
    TAE, TRIS = "How much 50X TAE for 1 liter of 1X?", "How much 1 M Tris for 500 mL of 50 mM?"
    HAVE = "I have 50 µL of 100 µM primer, how much water do I add for 10 µM?"

    async def after(self, first: str, *cases) -> None:
        """(what is asked next, what the answer has in it; None: the model's to answer)"""
        for text, want in cases:
            with self.subTest(text, after=first):
                self.convo = Conversation()
                await self.ask(first)
                self.assertIn(THE_MODEL if want is None else want, await self.ask(text))

    async def test_what_they_have_is_another_stock(self):
        # "For 10 X in 1 liter: use 200 milliliters of stock", to somebody who has a 10X
        await self.after(self.TAE, ("What if I have 10X?", "From 10 X: use 100 milliliters of stock, plus 900"),
                         ("And with 10X?", "From 10 X: use 100 milliliters of stock, plus 900"))
        await self.after(self.TRIS, ("What if I use 0.5 M?", "From 0.5 molar: use 50 milliliters of stock"), ("And from 0.5 M?", "From 0.5 molar: use 50 milliliters of stock"),
                         ("And from 100 mL?", None), ("No, make that 250 mL.", "use 12.5 milliliters of stock"))   # (100 milliliters of the stock, that is)
        await self.after("How much 1 M IPTG do I add to 500 mL of culture for 1 mM?",
                         ("And with 100 mM?", "From 100 millimolar: add 5.05 milliliters of stock to your 500"))
        self.convo = Conversation()
        for text, want in ((self.TAE, "Use 20"), ("What if I use 10X?", "use 100"), ("And for 500 mL?", "use 50 m")):
            self.assertIn(want, await self.ask(text))

    async def test_but_what_they_want_is_another_one_to_make_and_what_isn_t_said_is_not_guessed(self):
        await self.after(self.TRIS, ("And for 100 mM?", "use 50 milliliters of stock, plus 450"),
                         ("What if I want 100 mM?", "use 50 milliliters of stock, plus 450"),
                         ("What about 100 mM?", "use 50 milliliters of stock, plus 450"))
        await self.after(self.TAE, ("And at 10X?", "use 200 milliliters of stock"), ("And 10X?", None),
                         ("And with 2X?", None))

    async def test_the_volume_they_want_is_what_comes_of_it(self):
        # "Add 900 microliters of diluent to your 100 microliters of stock", of which they have 50
        await self.after(self.HAVE, ("What if I want 100 µL?", "use 10 microliters of stock, plus 90"),
                         ("What if I make 100 µL?", "use 10 microliters of stock, plus 90"),
                         ("And in 100 µL?", "use 10 microliters of stock, plus 90"))
        await self.after("How much 5X buffer do I add to 20 µL of DNA?",
                         ("What if I want 50 µL?", "use 10 microliters of stock, plus 40"))

    async def test_what_it_is_added_to_stays_that(self):
        await self.after("How much 5X buffer do I add to 20 µL of DNA?",
                         ("And to 50 µL?", "add 12.5 microliters of stock to your 50"),
                         ("And for 50 µL?", "add 12.5 microliters of stock to your 50"),
                         ("And to make 50 µL?", "use 10 microliters of stock, plus 40"))
        await self.after(self.HAVE, ("And to 100 µL?", "use 10 microliters of stock, plus 90"))

    async def test_but_what_they_have_stays_what_it_was(self):
        await self.after(self.HAVE, ("What if I have 20 µL?", "add 180 microliters of diluent to your 20"),
                         ("And for 20 µL?", "add 180 microliters of diluent to your 20"))
        await self.after(self.TRIS, ("What if I have 10 mL?", None),        # (of the stock, or in all?)
                         ("What if I make 250 mL?", "use 12.5 milliliters of stock"))
        await self.after("How much NaCl for 500 mL of 1 molar?", ("What if I have 1 liter?", "weigh out 58.4 grams"))

    async def test_twice_a_molarity_is_not_the_one_in_twice_the_volume(self):
        # "171 millimolar." "Double that." "For 1 liter: that's 85.6 millimolar"
        await self.after("What's the molarity of 5 grams of NaCl in 500 mL?", ("Double that.", None),
                         ("Half of that.", None), ("What's 10 percent more of that?", None),
                         ("And in a liter?", "85.6 millimolar"))
        await self.after("How much NaCl for 500 mL of 1 molar?", ("Double that.", "weigh out 58.4 grams"))


class SizesAndCounts(Talk):
    """A size and a count are taken out of a question before its strengths are read, and nothing else may be."""

    async def test_a_filter_sterilized_stock_keeps_its_strength(self):
        # 100 mM was 100 millimeters of filter, and what was left had 981 micrograms weighed out
        await self.each((
            ("How much 100 mM filter-sterilized acetosyringone for 100 µM in 50 mL?", "Use 50 microliters of stock"),
            ("How much 200 mM filter sterilized acetosyringone do I add to 1 liter for 200 µM?", "Add 1 milliliter of"),
            ("How much 100 mM filtered acetosyringone for 100 µM in 50 mL?", "Use 50 microliters of stock"),
            ("How do I dilute 100 nM membrane protein to 10 nM in 50 µL?", "Use 5 microliters of stock"),
            ("How do I make 500 mL of 100 mM filter sterilized NaCl?", "Weigh out 2.92 grams")))

    async def test_but_the_size_of_a_filter_is_none(self):
        await self.each([(text, "Weigh out 29.2 grams") for text in (
            "How do I make 500 mL of 1 M NaCl, 0.22 µm filter-sterilized?",
            "How do I make 500 mL of 1 M NaCl, 0.22 µm sterile-filtered?",
            "How do I make 500 mL of 1 M NaCl with 0.22 µM filter sterilization?",
            "How do I make 500 mL of 1 M NaCl and pass it through a 0.45 µm PES filter?",
            "How do I make 500 mL of 1 M NaCl for a 47 mm membrane?")])

    async def test_two_50_millimolar_is_no_50(self):
        # the recognizer's way to write "two fifty": a fifth of it was weighed out
        await self.each((
            ("How much NaCl do I weigh for 1 liter at two 50 millimolar?", None),
            ("How much 5 M NaCl for two 50 millimolar in 1 liter?", None),
            ("How much kan do I add to 500 mL for 50 µg/mL from two 50 mg/mL?", None)))

    async def test_but_two_gels_are_two(self):
        await self.each((
            ("How much agarose for two 1 percent gels of 100 mL?", "For 100 milliliters: weigh out 1 gram"),
            ("How much agarose for two 0.8 percent 100 mL gels?", "For 100 milliliters: weigh out 800 milligrams"),
            ("How much Tris for three 1 molar bottles of 500 mL?", "For 500 milliliters: weigh out 60.6 grams"),
            ("How much 10X buffer for three 50 µL reactions?", "use 5 microliters of stock")))


class TheWaterOfASalt(Talk):
    """CH3COONa 3H2O: three water, and they weigh something."""

    async def test_the_count_before_it_is_the_water_s_and_not_the_metal_s(self):
        # "Three sodium, is 146.03 grams per mole"
        await self.each((
            ("What's the molecular weight of CH3COONa 3H2O?", "with three water? Then it's 136.08"),
            ("What's the molecular weight of CH3COONa3H2O?", "with three water? Then it's 136.08"),
            ("What's the molecular weight of NaI 2H2O?", "with two water? Then it's 185.92"),
            ("What's the molecular weight of MgCl2 6H2O?", "with six water? Then it's 203.30"),
            ("What's the molecular weight of C6H12O6H2O?", "198.17"),
            ("What's the molecular weight of CH3COONa?", "82.03")))

    async def test_what_is_weighed_has_its_water_in_it(self):
        # 42.4 grams, of the anhydrous
        ask = "I don't have the molar mass of lithium chloride monohydrate. What's the molecular weight?"
        await self.each((
            ("How much LiCl H2O for 1 L of 1 M?", ask), ("How much LiCl.H2O for 1 L of 1 M?", ask),
            ("How much CaCl2.2H2O for 1 L of 100 mM?", "Weigh out 14.7 grams"),
            ("What's the molarity of 5 grams of MgCl2.6H2O in 100 mL?", "That's 246 millimolar")))
        self.convo = Conversation()
        await self.ask("How much LiCl.H2O for 1 L of 1 M?")
        self.assertIn("Weigh out 60.4 grams", await self.ask("60.41"))

    async def test_and_its_count_is_a_number_that_is_used(self):
        # "MgCl2.6H2O" was weighed, and with a space or a dot in the middle the 6 was a number too many
        await self.each([(f"How much {salt} for 1 liter of 1 molar?", f"Weigh out {grams} grams") for salt, grams in (
            ("MgCl2 6H2O", 203), ("MgCl2·6H2O", 203), ("MgCl2 6 H2O", 203), ("CaCl2 2H2O", 147), ("MgSO4 7H2O", 246),
            ("sodium acetate 3H2O", 136))])
        await self.each((
            ("How much CoCl2 6H2O for 1 L of 100 mM?", "What's the molecular weight?"),
            ("How much MgCl2 6H2O for 2 bottles of 500 mL at 1 M?", "For 500 milliliters: weigh out 102 grams"),
            ("How much MgCl2 6H2O do I add to 1 liter of 50 mM Tris for 10 mM?", "Weigh out 2.03 grams of magnesium "
             "chloride hexahydrate, using")))
        await self.each([(text, None) for text in (     # (these count bottles, and washes)
            "How much NaCl, 2 H2O bottles of 500 mL, for 1 M?", "How much NaCl 2 H2O bottles of 500 mL at 1 M?",
            "How much NaCl for 1 liter of 1 M, 3 H2O washes?", "How much NaCl and 2 H2O for 1 liter of 1 M?")])

    async def test_but_water_to_make_it_up_with_is_none_of_it(self):
        await self.each((
            ("How much NaCl, H2O to 1 L, for 1 M?", "Weigh out 58.4 grams"),
            ("How much NaCl in 1 L of H2O for 1 M?", "Weigh out 58.4 grams")))


class WhatIsMissing(Talk):
    """A question back, or a reason, is for something that helps."""

    async def test_no_molecular_weight_turns_an_x_into_milligrams(self):
        kan = {"stock": 1000, "stock_unit": "X", "final": 50, "final_unit": "ug/mL", "volume": 500, "volume_unit": "mL"}
        self.assertEqual(await self.ask("How much 1000X kanamycin do I add to 500 mL for 50 µg/mL?",
                                        fills={**kan, "volume_is": "diluent"}),
                         "I can't turn X into micrograms per milliliter without knowing what 1 X is.")
        for stock, final, unit, need in ((10, 5, "mM", "a molecular weight"),
                                         (10, 5, "mg/mL", "knowing whether that's percent by weight")):
            with self.subTest(unit):
                self.convo = Conversation()
                said = await self.ask(f"How much {stock}% SDS for 100 mL at {final} {unit}?",
                                      fills={"stock": stock, "stock_unit": "%", "final": final, "final_unit": unit,
                                             "volume": 100, "volume_unit": "mL"})
                self.assertTrue(said.endswith(f"without {need}."), said)


# ---- ordinary questions, made by rule --------------------------------------------------------------------------------
#
# What turns one wording right can turn three others wrong: here that shows. Some four hundred ways to ask, and the
# parts of a question in any order, each with numbers drawn by lot, and with the right answer worked out here and not by
# Puck's code: C1 x V1 = C2 x V2. None may be wrong. A few are asked about, or left to the model, and that is held, too.
# {S} is the stock, {F} what they want, {V} a volume, {N} what it is, {R} how much it is diluted; "(a|b)" is two ways.

# V is what comes of it
TOTAL = """\
How much {S} {N} (do I need |)(for|to make) {V} of {F}?
How much {S} {N} (for {V} at {F}|for {F} in {V}|do I use for {V} of {F}|do I use to make {V} at {F}\
|do I take for {V} of {F})?
How much of (the {S} {N} do I need for|my {S} {N} do I need for|my {S} {N} goes into\
|the {S} stock do I need for) {V} of {F}?
How much {S} stock do I need for {V} of {F} {N}?
How much {N} do I need for {V} of {F}( from {S}?| if my stock is {S}?| if I have {S}?|, the stock is {S}?\
|? The stock is {S}.)
How much {N} do I need for {V} (at {F} if my stock is {S}?|of {F}? My stock is {S}.|of {F}? I have {S}.)
How much {N} do I need for {V}( if my| when my|, the) stock is {S} and I want {F}?
How much {N} do I need for {V}( if the stock is {S} and I need {F}?|? The stock is {S} and I want {F}.)
How much (stock do I need for {V} of {F} {N} from {S}?\
|{N} do I need for {V}? My stock is {S} and I want it at {F}.)
How do I make {V} of {F} {N} (from|from my|with|using|if I have|if my stock is|when the stock is) {S}?
How do I make {V} of {F} {N} (from a|from the|using my) {S} stock?
How do I make {F} {N} (from {S}, {V}|from {S} in {V}|in {V} from {S}|from {S} for {V})?
How do I (get {V} of {F} {N} from {S}|get from {S} to {F} in {V}|get {F} {N} in {V} from {S}\
|go from {S} to {F} in {V})?
How do I dilute {S} {N} to {F}( in|,| for| in a total of| in a final volume of) {V}?
How do I dilute {S} {N} (to {F}, {V} total|to make {V} of {F}|to get {V} of {F}|down to {F} in {V})?
How do I dilute (my {S} {N} to {V} of {F}|my {N} from {S} to {F}( in|,) {V}|the {N} to {F} in {V} from {S})?
Dilute {S} {N} to ({F} in {V}|{F}, {V} total|{F}, {V}|{V} at {F}).
Dilute (|{N} )from {S} to {F} in {V}.
Dilute my {S} {N} to {F}(, I need|, I want|. I need) {V}.
Make (|me ){V} of {F} (from {S} {N}|{N} from {S}).
Make {F} {N} from {S}(,| in) {V}.
(Prepare {V} of {F} {N} from the {S} stock|I (need|want) {V} of {F} {N} from {S}).
I (need|want) {V} of {F} {N} and I have {S}.
I need {V} of {F} {N}( and|,|.) (my stock is {S}|I have a {S} stock).
I (need|want) {V} of {F} {N}(,|.) how much {S} do I (use|need)?
I need {V} of {F}, how much {S} {N}?
I want {V} at {F}, how much {S} {N} do I need?
I want {F} (in {V} and I have {S} {N}.|{N} in {V}, how much {S} do I use?)
I want to (make {V} of {F} {N} from {S}|make {V} of {F} {N}. The stock is {S}|dilute {S} {N} to {F} in {V}).
I want to dilute my {N} from {S} to {F} in {V}.
I'm making {V} of {F} {N}( from {S}.|. How much {S} do I need?|, how much {S} goes in?)
I have {S} {N} and (I need {V} of {F}|I need {V} at {F}|want {V} of {F}|want {F} in {V}).
I have {S} {N}(. How do I make|. How much for|, how do I make) {V} of {F}?
(I have a {S} stock of {N} and need {V} at {F}|I have a {S} {N} stock and I need {V} of {F}\
|I've got {S} {N} and I need {V} of {F}).
My {N} is( {S} and I need {V} of {F}.| {S} and I need {V} at {F}.| at {S}. How do I make {V} of {F}?\
| at {S}, I need {V} at {F}.)
My {N} stock is {S}(. How much do I need for {V} of|, how much for {V} at) {F}?
My stock is {S}(, I want {V} at {F}| and I want {F} in {V}).
The {N} is {S}(, I need {V} of {F}.|. I need {V} at {F}, how much do I take?)
The stock is {S}(, how much do I need for {V} of|. How much for {V} at) {F}?
With (a {S} stock, how much for|{S} {N}, how do I make) {V} of {F}?
From {S}( {N}, make {V} of {F}.|, how do I make {V} of {F}?)
For {V} of {F}( {N}, how much {S}( do I need|)| how much {S} {N} do I need)?
For ({V} at {F}, how much {S} {N}|{F} in {V}, how much {S} {N}|{F} {N} in {V} how much {S} do I need)?
To make {V} of {F} {N}(, how much {S} do I need| how much {S} do I use)?
To (make {V} of {F} from {S} how much do I take|get {F} in {V} how much {S} {N} do I need\
|get {F} {N} in {V}, how much {S} do I use)?
What volume of {S} {N} (do I need for|for|makes) {V} of {F}?
What( do I need|'s the dilution) to make {V} of {F} {N} from {S}?
If I have {S} {N}(, how do I make {V} of {F}| and want {V} of {F}, how much do I use)?
If my (stock|{N}) is {S}(, how much do I need for {V} of| how much do I use for {V} at) {F}?
If the stock is {S} and I want {F} in {V}, how much do I use?
If I want ({V} of {F} {N}|{F} {N} in {V}), how much {S} do I use?
If I (want {F} in {V} and the stock is|need {V} at {F} and I have) {S}, how much do I (need|take)?
{S}( {N} to {F} in| to {F},) {V}.
{V} of {F}( {N} from {S}.| from {S} {N}, how much?)
(Can you work out {V} of {F} {N} from {S}|(Can you tell me|Do you know) how much {S} {N} I need for {V} of {F})?
Tell me how much {S} {N} to use for {V} of {F}.
(Okay, how much {S} {N} for {V} of {F}, please|Hey, um, how much {S} {N} do I need for, uh, {V} of {F})?
So I need {V} of {F} {N}, and the stock is {S}."""
# V is there, and gets something added
ADD = """\
How much {S} {N} (do I|should I|do I need to|do I have to) add to {V}( to get| for| to make it| to get to) {F}?
How much {S} {N} do I add to {V} of (water to get {F}|medium for {F}|LB for a final of {F}|LB for {F} final\
|LB to reach {F})?
How much {S} {N} should I add to (my {V} culture for|{V} of culture to get) {F}?
How much of (the {S} {N} do I add to {V}|my {S} {N} do I add to {V} of LB) for {F}?
How much {N} do I add to {V}( for {F} if my stock is {S}| if my stock is {S} and I want {F}\
| if the stock is {S} and I need {F})?
How much {N} do I add to {V}( of LB if| when) the stock is {S} and I want {F}?
How much {N} do I add to {V}? The stock is {S}( and|,) I want {F}.
How much {N} do I add to {V} of LB for {F}(? The stock is {S}.|, my stock is {S}?| from a {S} stock?)
How much ({N} do I add to {V} of LB to get {F}? I have {S}.|{S} do I add to {V} of LB for {F} {N}?)
What (do I add to {V} of LB for {F} {N}? The stock is {S}.|volume of {S} {N} do I add to {V} for {F}?)
I have {V} of LB(, how much {S} {N} do I add for|. How much {S} {N} do I add for) {F}?
(I have {V} of medium and want|I have a {V} culture and need) {F} {N}(, how|. How) much {S} do I add?
(I have {V} of culture. How much {S} {N} do I add to get|I've got {V} of LB, how much {S} {N} for) {F}?
My culture is {V}(. How much {S} {N} do I add for|, how much {S} {N} to get) {F}?
There's {V} of LB in the bottle, how much {S} {N} do I add for {F}?
To {V} of LB, how much {S} {N} do I add for {F}?
(To get|For) {F}( {N}, how much {S} do I add to {V} of LB|, how much {S} {N} do I add to {V})?
If I (have {V} of LB, how much {S} {N} do I add for {F}|want {F} {N} in my {V} culture, how much {S} do I add)?
(Add|I want to add) {S} {N} to {V} of LB to {F}, how much?
I'm adding {S} {N} to {V} of LB for {F}, how much?"""
# V is the stock's
HAVE = """\
I have {V} of {S} {N}(, how do I get to {F}?| and want it at {F}.| and I want to make it {F}.\
| and need to dilute it to {F}.)
I have {V} of {S} {N}. How much water (do I add to get|for) {F}?
I have {V} of {N} at {S}(, how much water do I add for {F}| and want {F}, how much water do I add)?
I've got {V} of {N} at {S}. How do I get it to {F}?
My {N} is ({V} at {S}. How much water to get|at {S}, I have {V}, how much water for) {F}?
How much water do I add to {V} of {S} {N} (to get|to make it|for) {F}?
How much water do I add to {V} of {N} at {S} (to get|for) {F}?
How much water do I add to {V} (|of {N} )to go from {S} to {F}?
How much water do I add to {V} of {N} to (get|bring it) from {S} to {F}?
How much water (do I need |)to dilute {V} of {S} {N} to {F}?
How much water (to dilute {V} of {N} from {S} to|do I add to my {V} of {S} {N} to get\
|goes into {V} of {S} {N} for|brings {V} of {S} {N} to) {F}?
What do I add to {V} of {S} {N} to get {F}?
How do I dilute (|my ){V} of {S} {N} to {F}?
How do I dilute {V} of {N} (from|at) {S} to {F}?
How do I (bring {V} of {S} {N}|bring {V} of {N} from {S}|get {V} of {S} {N}) to {F}?
Dilute (|my ){V} of {S} {N} to {F}.
Dilute {V} of ({N} from {S}|{N} at {S}|{S}) to {F}.
Take {V} of {S} {N} down to {F}.
If I have {V} of ({S} {N}, how much water do I add to get|{N} at {S}, how much water for) {F}?
Starting with {V} of {S} {N}, how do I get {F}?"""
FOLD_TOTAL = """\
Dilute my {N} {R}( in {V}| in {V} total|, {V} total| in a final volume of {V}| for {V}).
Dilute (the {N} {R} in {V}|{N} {R} in {V} of buffer).
How do I dilute (|my ){N} {R} in {V}?
How do I make a {R} dilution( in {V}| of my {N} in {V}| of {N}, {V} total)?
How do I make {V} of a {R} dilution(| of my {N})?
I need {V} of a {R} dilution(| of my {N}).
I (need a {R} dilution of my {N} in {V}|need a {R} dilution in {V}|want a {R} dilution of my {N}, {V}\
|want {V} of a {R} dilution of {N}).
Make (a {R} dilution of my {N} in {V}|{V} of a {R} dilution of my {N}|me a {R} dilution in {V}).
What('s| volumes for| do I pipette for) a {R} dilution in {V}?
How much {N} (|do I need |do I use )for a {R} dilution in {V}?
How much {N} (|do I need )for {V} of a {R} dilution?
For a {R} dilution in {V}(, how much {N}| how much {N} do I need)?
(For {V} of a {R} dilution, how much {N} do I need|To make a {R} dilution in {V}, how much {N} do I need\
|To make {V} of a {R} dilution, how much {N})?
If I (want a {R} dilution in {V}|need {V} of a {R} dilution), how much {N} do I use?
A {R} dilution (in {V}|of my {N} in {V}, please)."""
FOLD_ADD = """\
How much {N} do I add to {V}(| of buffer| of LB) for a {R} dilution?
How much {N} (do I add to {V} of water to dilute it {R}|do I add to {V} to get a {R} dilution\
|should I add to {V} for a {R} dilution)?
I have {V} of LB(, how|. How) much {N} do I add for a {R} dilution?
For a {R} dilution, how much {N} do I add to {V}(| of LB)?
(To {V} of LB|If I have {V} of LB), how much {N} do I add for a {R} dilution?"""
FOLD_HAVE = """\
Dilute ({V} of {N}|{V} of my {N}|my {V} of {N}|{V}) {R}.
How do I dilute ({V} of {N}|my {V} of {N}|{V} of my {N}) {R}?
I have {V} of {N}(, dilute it {R}.|, how do I dilute it {R}?|. How do I dilute it {R}?)
I have {V} of {N} and (want|I need) to dilute it {R}.
I have {V} of {N}(. How much water do I add for a {R} dilution|, how much water for a {R} dilution\
|. How much water to dilute it {R})?
How much water do I add to {V} of (|my ){N} (to dilute it {R}|for a {R} dilution)?
How much (water do I add to my {V} of {N}|water do I add to {V}\
|buffer do I add to {V} of {N}) for a {R} dilution?
How much (water do I add to {V}|TE do I add to {V} of {N}|water should I add to {V} of {N}) to dilute it {R}?
How much water (do I need to|to|does it take to) dilute {V} of {N} {R}?
What do I add to {V} of {N} to dilute it {R}?
My {N} is {V}(. How much water do I add for a {R} dilution|, how much water to dilute it {R})?
If I have {V} of {N}, how much water (do I add to dilute it {R}|for a {R} dilution)?
Take {V} of {N} and dilute it {R}.
For a {R} dilution of my {V} of {N}, how much water do I add?"""
WEIGH = """\
How much {N} do I weigh (|out )for {V} (of|at) {F}?
How much {N} do I need (for {V} of|for {V} at|to make {V} of) {F}(| {N})?
How much {N} do I need (to make a {F} solution, {V}|for a {F} solution in {V}|for three bottles of {V} at {F}\
|for each bottle of {V} at {F})?
How much {N} (for {V} of {F}|for {V} at {F}|for {F} in {V}|goes into {V} of {F}|goes into {V} for {F}\
|goes in {V} for {F}|per {V} for {F}|per {V} at {F})?
How much {N} do I (put in|add to|dissolve in) {V} (for|to get) {F}?
How much {N} do I (add to {V} to make it|add to {V} of water for|add to {V} of LB for\
|dissolve in {V} of water for) {F}?
How many grams of {N} (|do I need |do I weigh )for {V} of {F}?
How many grams (of {N} do I need for {V} at {F}|of {N} in {V} of {F}|of {N} go into {V} for {F}\
|{N} for {V} {F})?
What do I weigh (|out )for {V} of {F} {N}?
What (weight of {N}|mass of {N} do I need|amount of {N} do I weigh) for {V} of {F}?
How do I (make|prepare) {V} of {F} {N}?
How do I make (a {F} {N} solution, {V}|{F} {N}, {V}|{F} {N} in {V})?
I need {V} of {F} {N}(. How much do I weigh|, how much do I weigh out)?
I need to make {V} of {F} {N}(. How many grams|, how many grams do I weigh)?
I want (to make {V} of {F} {N}. How much {N}|{V} of {F} {N}. What do I weigh)?
I'm making {V} of {F} {N}(. How much do I weigh|, how many grams is that)?
For {V} of {F} {N}(, how much do I weigh| how many grams do I need)?
For {V} (of {F}, how much {N}|of {F} how much {N} do I weigh|at {F}, how much {N} do I need)?
To make {V} of {F} {N}(, how much do I weigh| how many grams do I need)?
To get {F}( in {V}, how much {N} do I weigh| {N} in {V} how many grams)?
If I (want {V} of {F} {N}, how much do I weigh|make {V} of {F} {N}, how many grams do I need)?
(Weigh|Work) out {N} for {V} of {F}.
({V} of {F} {N}, how much do I weigh|{V} of {F} {N}. How many grams|{F} {N}, {V}, how many grams)?
(Can you tell me how much {N} I need|Do you know how much {N} to weigh) for {V} of {F}?
Tell me how much {N} to weigh for {V} of {F}.
(Hey, um, how much {N} do I weigh for, uh, {V} of {F}|Okay so how much {N} for {V} of {F}, please)?"""

# Stock, what they want, how many times that is, what it is, and the volumes it is usual in
DILUTIONS = (("1 M", "50 mM", 20, "Tris", "500 mL|1 liter|50 milliliters"),
             ("50X", "1X", 50, "TAE", "500 mL|2 liters"), ("10X", "1X", 10, "buffer", "50 µL|20 microliters"),
             ("100 µM", "10 µM", 10, "primer", "100 µL|50 microliters"), ("200 ng/µL", "20 ng/µL", 10, "DNA", "30 µL"),
             ("50 mg/mL", "50 µg/mL", 1000, "kan", "500 mL|20 mL"),
             ("95%", "70%", 95 / 70, "ethanol", "500 mL|1 liter"),
             ("100 millimolar", "1 millimolar", 100, "IPTG", "50 mL|1 liter"))
FOLDS = (("1 to 10", 10), ("1:10", 10), ("1 in 10", 10), ("10-fold", 10), ("tenfold", 10), ("1 to 1000", 1000),
         ("1:50", 50))
# ... what goes into a flask, and what is kept in a tube
INTO_A_FLASK = (("50 mg/mL", "50 µg/mL", 1000, "kan"), ("1 M", "0.5 mM", 2000, "IPTG"), ("10%", "0.1%", 100, "Tween"),
                ("100 mM", "1 mM", 100, "IPTG"), ("1 molar", "1 millimolar", 1000, "DTT"))
IN_A_TUBE = (("100 µM", "10 µM", 10, "primer"), ("2 mg/mL", "0.1 mg/mL", 20, "protein"),
             ("1 mg/mL", "5 µg/mL", 200, "antibody"), ("200 ng/µL", "10 ng/µL", 20, "DNA"))
# ... the strengths to weigh out for, in moles or grams per liter, and how heavy a mole is
STRENGTHS = (("1 M", 1.0, "mol"), ("150 mM", .15, "mol"), ("0.2 molar", .2, "mol"), ("2 percent", 20.0, "g"),
             ("30 g/L", 30.0, "g"), ("5 mg/mL", 5.0, "g"))
SALTS = (("NaCl", 58.44), ("Tris", 121.14), ("sucrose", 342.3), ("sodium chloride", 58.44))

# A question in clauses, in any order: the stock, what they want, the volume, and what they ask
THE_STOCK = """my stock is {S}|the stock is at {S}|I have a {S} stock|it's {S}|the {N} is {S}|I have {S} {N}|\
I've got {S} {N}|from {S}|using {S} {N}|with a {S} stock|my {N} is at {S}|the stock concentration is {S}|stock is {S}"""
WANTED = """I want {F}|I need {F}|the final is {F}|final concentration {F}|I want it at {F}|to {F}|for {F}|down to {F}|\
it should be {F}|I want a final concentration of {F}|the final concentration should be {F}|I need a final of {F}|\
to get {F}|I'd like {F}"""
IN_ALL = """in {V}|for {V}|the total is {V}|{V} total|I want {V}|I need {V}|final volume {V}|I want to make {V}|\
in a {V} reaction|the reaction is {V}|total volume is {V}|I'm making {V}|in a final volume of {V}|\
the final volume is {V}|to make {V}"""
ASKED = """how much do I need|how much do I take|how much stock do I use|how much do I use|how much {N} do I need|\
how much of the stock|how do I dilute it|"""
# What they have, and the stock in a clause of its own: what is in the flask isn't the stock, what is in the tube is
A_FLASK = """I have {V}|I have {V} of cells|I have {V} of culture|I have a {V} culture|I've got {V} of SOB|\
I have {V} of LB|we have {V} of cells|my flask has {V}|my flask has {V} in it|the bottle has {V} in it|\
there's {V} in the flask|my culture is {V}|I've got {V} here|I have {V} of medium|I've got {V} of bacteria"""
ITS_STOCK = """the {N} is {S}|my {N} is {S}|{N} is {S}|the {N} stock is {S}|my stock of {N} is {S}|my {N} is at {S}|\
I have {S} {N}|I have a {S} {N} stock|the stock is {S}|my stock is {S}|the {N}'s {S}|stock is {S}"""
A_TUBE = """I have {V} of {N}|I've got {V} of {N}|there's {V} of {N}|I have {V} of my {N}|I have {V} of {N} left|\
dilute my {V} of {N}|dilute {V} of {N}"""
ITS_STRENGTH = "it's {S}|it's at {S}|it is at {S}|the stock is {S}|it's a {S} stock|the {N} is {S}|that's {S}"

# The same again for another amount, and what the volume is then, after each kind of question ("?": nobody can tell)
AGAIN = {"And for {V}?|And {V}?|What about {V}?|How about {V}?|Same for {V}.|Okay, and for {V}?":
         ("total", "add", "have"),
         "What if I want {V}?|What if I need {V}?|What if I make {V}?|And to make {V}?": ("total", "total", "total"),
         "And to {V}?|And in {V}?": ("total", "add", "total"),
         "What if I have {V}?|What if I use {V}?": ("?", "add", "have")}
OTHER_FINALS = "And for {}?|And at {}?|What if I want {}?|What if I need {}?|Same at {}.|And to {}?"
OTHER_STOCKS = "What if I have {}?|What if I use {}?|And with {}?|Same with {}.|What about with {}?"
OTHERS = {"Tris": ("100 mM", 10, "2 M", 40), "TAE": ("0.5X", 100, "10X", 10), "buffer": ("2X", 5, "5X", 5),
          "primer": ("5 µM", 20, "200 µM", 20), "kan": ("100 µg/mL", 500, "100 mg/mL", 2000),
          "ethanol": ("50%", 95 / 50, "100%", 100 / 70), "DNA": ("50 ng/µL", 4, "100 ng/µL", 5),
          "IPTG": ("0.5 millimolar", 200, "1 molar", 1000)}

_UNITS = {"nano": 1e-9, "micro": 1e-6, "milli": 1e-3, "": 1.0, "µl": 1e-6, "ml": 1e-3, "kilo": 1e3}


def _every(ways: str) -> list[str]:
    """Each way to ask that is in these lines."""
    def without(text: str) -> list[str]:
        if (m := re.search(r"\(([^()]*)\)", text)) is None:
            return [text]
        return [way for one in m[1].split("|") for way in without(text[:m.start()] + one + text[m.end():])]
    return [way for line in ways.split("\n") for way in without(line)]


def _amounts(said: str, unit: str) -> list[float]:
    """The liters or the grams in what was said, or asked."""
    said = re.sub(r"(?<=\d),(?=\d{3})", "", said)
    return [float(n) * _UNITS[short or long] for n, short, long in
            re.findall(rf"(\d[\d.]*) (?:(µl|ml)|(nano|micro|milli|kilo|){unit}s?)\b(?! per)", said.lower())]


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= .012 * max(a, b)       # (three figures are said)


def _diluted(said: str, role: str, volume: float, times: float) -> bool:
    """Whether that is the right way to dilute something so many times, `volume` being all of it ("total"), what the
    stock is added to ("add") or the stock itself ("have"); what nobody can tell ("?") isn't to be answered."""
    if role == "?":
        return False
    said = said.rpartition(": ")[2].lower()     # ("For 2 liters: use ...")
    amounts = _amounts(said, "liter")
    if "of stock, plus" in said:        # (to add to 20 µL, that is the same dilution, with its own water)
        return role in ("total", "add") and _close(amounts[0], volume / times) and \
            _close(amounts[1], volume - volume / times)
    goes_in, words = (volume / (times - 1), "of stock to your") if role == "add" else \
        (volume * (times - 1), "of diluent to your")
    return words in said and _close(amounts[0], goes_in) and _close(amounts[1], volume)


class AskedInEveryWay(Talk):
    ROUNDS = 1      # (20 of them take half a minute: after a larger change, that is worth it)

    def setUp(self):
        self.lot, self.wrong, self.left, self.asked = random.Random(20261222), [], [], 0

    def one(self, ways: str) -> str:
        return self.lot.choice(ways.split("|"))

    async def hold(self, text: str, right, same_talk: bool = False) -> bool:
        """Ask it, and see to it that the answer is `right`, or none. Whether there was one."""
        if not same_talk:
            self.convo = Conversation()
        said, self.asked = await self.ask(text), self.asked + 1
        if answered := not (THE_MODEL in said or said.endswith("?")):
            self.wrong += [] if right(said) else [f"{text} -> {said}"]
        else:
            self.left.append(text)
        return answered

    def judge(self, at_most: float) -> None:
        """None wrong, and no more than that part of them asked back or left to the model."""
        if self.wrong:
            self.fail("\n".join([f"{len(self.wrong)} of {self.asked} are wrong:", *self.wrong[:20]]))
        self.assertLessEqual(len(self.left), at_most * self.asked, "\n".join(["Not answered:", *self.left]))

    def sentence(self, clauses: list[str], ask: str, **said: str) -> str:
        if ask and self.lot.random() < .3:
            text = " ".join([ask, *clauses])        # in one breath, and the recognizer writes no commas
        else:
            text = self.lot.choice([", ", ". ", " and "]).join(clauses)
            text = text + self.lot.choice([", ", ". "]) + ask if ask else text
        text = text.format(**said)
        return re.sub(r"(^|\. )([a-z])", lambda m: m[1] + m[2].upper(), text) + ("?" if ask else ".")

    async def test_a_dilution(self):
        for role, ways in (("total", TOTAL), ("add", ADD), ("have", HAVE)):
            for way in _every(ways) * self.ROUNDS:
                stock, final, times, name, volumes = self.lot.choice(DILUTIONS)
                v = self.one(volumes)
                await self.hold(way.format(S=stock, F=final, V=v, N=name),
                                lambda said: _diluted(said, role, _amounts(v, "liter")[0], times))
        self.judge(.02)

    async def test_a_dilution_by_so_many_times(self):
        for role, ways in (("total", FOLD_TOTAL), ("add", FOLD_ADD), ("have", FOLD_HAVE)):
            for way in _every(ways) * self.ROUNDS:
                (ratio, times), v = self.lot.choice(FOLDS), self.one("1 mL|500 microliters|20 µL|10 mL")
                await self.hold(way.format(R=ratio, V=v, N=self.one("antibody|cDNA|culture|lysate")),
                                lambda said: _diluted(said, role, _amounts(v, "liter")[0], times))
        self.judge(0)

    async def test_what_is_weighed_out(self):
        for way in _every(WEIGH) * self.ROUNDS:
            (strength, much, per), (name, mole) = self.lot.choice(STRENGTHS), self.lot.choice(SALTS)
            v = self.one("500 mL|1 liter|20 milliliters")
            grams = much * _amounts(v, "liter")[0] * (mole if per == "mol" else 1)
            await self.hold(way.format(F=strength, V=v, N=name), lambda said: ("eigh out" in said or per != "mol") and
                            _close(_amounts(said.partition(", using")[0], "gram")[0], grams))
        self.judge(.4)      # (percent "of NaCl" may be of a stock they have: the model asks. So many grams per liter make so many grams: third.py, 2027-01-01)

    async def test_the_parts_of_a_dilution_in_any_order(self):
        for _ in range(200 * self.ROUNDS):
            stock, final, times, name, volumes = self.lot.choice(DILUTIONS)
            v, parts = self.one(volumes), [self.one(THE_STOCK), self.one(WANTED), self.one(IN_ALL)]
            self.lot.shuffle(parts)
            await self.hold(self.sentence(parts, self.one(ASKED), S=stock, F=final, V=v, N=name),
                            lambda said: _diluted(said, "total", _amounts(v, "liter")[0], times))
        self.judge(.03)

    async def test_what_they_have_in_a_flask_and_in_a_tube(self):
        for _ in range(150 * self.ROUNDS):
            role = self.lot.choice(["add", "add", "have"])
            stock, final, times, name = self.lot.choice(INTO_A_FLASK if role == "add" else IN_A_TUBE)
            v = self.one("500 mL|1 liter|2 liters|50 mL" if role == "add" else "20 µL|50 microliters|200 µL")
            parts = [self.one(ways) for ways in ((A_FLASK, ITS_STOCK) if role == "add" else (A_TUBE, ITS_STRENGTH))]
            if role == "add" and self.lot.random() < .3:
                parts.reverse()
            ask = self.one("how much|how much {N} do I add|how much do I add|how much of the stock do I add|") \
                if role == "add" else ""
            await self.hold(self.sentence([*parts, self.one("I want {F}|I need {F}|I want it at {F}|it should be {F}")],
                                          ask, S=stock, F=final, V=v, N=name),
                            lambda said: _diluted(said, role, _amounts(v, "liter")[0], times))
        self.judge(.12)     # ("I have 500 mL and the stock is 1 M": of what? Puck asks)

    async def test_the_same_again_for_another_amount(self):
        roles = ("total", "add", "have")
        for _ in range(150 * self.ROUNDS):
            stock, final, times, name, volumes = self.lot.choice(DILUTIONS)
            role, v = self.lot.choice(roles), self.one(volumes)
            first = {"total": "How much {S} {N} for {V} of {F}?", "add": "How much {S} {N} do I add to {V} for {F}?",
                     "have": "I have {V} of {S} {N}, how do I get to {F}?"}[role]
            await self.hold(first.format(S=stock, F=final, V=v, N=name),
                            lambda said: _diluted(said, role, _amounts(v, "liter")[0], times))
            for _ in range(2):
                other_final, by_final, other_stock, by_stock = OTHERS[name]
                kind = self.lot.choice("VFS")
                if kind == "V":
                    ways, becomes = self.lot.choice(list(AGAIN.items()))
                    v, role = self.one(volumes), becomes[roles.index(role)]
                    text = self.one(ways).format(V=v)
                else:
                    other, times = (other_final, by_final) if kind == "F" else (other_stock, by_stock)
                    text = self.one(OTHER_FINALS if kind == "F" else OTHER_STOCKS).format(other)
                if not await self.hold(text, lambda said: _diluted(said, role, _amounts(v, "liter")[0], times), True) \
                        or kind != "V":     # (one strength changed: the next would be of both)
                    break
        self.judge(.05)
