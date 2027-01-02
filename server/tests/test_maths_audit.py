"""Regression tests from the lab-maths audit: every phrase that once got a confident wrong number.

Each case asserts the right answer or an honest decline / question, never the old wrong number
(noted in a comment where it helps). A wrong confident number is the worst outcome: a researcher
may pipette it.
"""

import json
import types
import unittest

from aiohttp import web
from aiohttp.test_utils import TestServer

from puck_server import labcalc, molar_masses, quickparse, tiiny_brain
from puck_server.brain import Conversation
from puck_server.text import speakable, voice_text
from puck_server.tiiny_brain import CANT_GUESS, TiinyBrain, check_extraction

import quick


def spoken(text: str) -> str | None:
    """What Puck says for `text` straight from the calculators, or None if it declines."""
    found = quickparse.detect(text)
    return None if found is None else labcalc.sentence(found[0], labcalc.run_tool(*found))


class Case(unittest.TestCase):
    def says(self, cases):
        for text, want in cases:
            with self.subTest(text=text):
                self.assertEqual(spoken(text), want)


class FoldAndTimesAreFactors(Case):
    """'fold' and 'times' were read as an X concentration: '10-fold dilution of 2X' used 20 µL."""

    def test_factor_dilutions(self):
        self.says([
            ("Make a 10-fold dilution of my 2X buffer in 100 µL",  # was 20 + 80
             "For a 10-fold dilution, use 10 microliters of stock, plus 90 microliters of diluent."),
            ("Dilute my 10X buffer 5 times into 50 mL",  # was 25 + 25
             "For a 5-fold dilution, use 10 milliliters of stock, plus 40 milliliters of diluent."),
            ("Dilute the 10X buffer 5-fold to make 50 mL",
             "For a 5-fold dilution, use 10 milliliters of stock, plus 40 milliliters of diluent."),
            ("I need a 4 fold dilution of 2X master mix, 40 microliters total",  # was 20 + 20
             "For a 4-fold dilution, use 10 microliters of stock, plus 30 microliters of diluent."),
            ("Dilute 10X TAE ten times to make one liter",
             "For a 10-fold dilution, use 100 milliliters of stock, plus 900 milliliters of diluent."),
            ("Make a 5-fold dilution of 10X buffer in 1 mL",  # was "can't be made by diluting"
             "For a 5-fold dilution, use 200 microliters of stock, plus 800 microliters of diluent."),
            ("Dilute my sample 1 in 10 to a final volume of 500 µL",
             "For a 10-fold dilution, use 50 microliters of stock, plus 450 microliters of diluent."),
            ("Make a tenfold dilution in 1 mL",
             "For a 10-fold dilution, use 100 microliters of stock, plus 900 microliters of diluent."),
            ("Dilute 20 µL of 10X buffer 10-fold",
             "For a 10-fold dilution, add 180 microliters of diluent to your 20 microliters of stock, "
             "for 200 microliters in total."),
        ])

    def test_a_ratio_is_read_as_a_factor_out_loud(self):
        self.says([("Make a 1:10 dilution in 1 mL",
                    "Taking 1 to 10 as a 10-fold dilution, use 100 microliters of stock, plus 900 "
                    "microliters of diluent.")])

    def test_factor_and_concentrations_must_agree(self):
        self.says([
            ("Dilute the 1 M stock 1 to 10 into 10 mL, 100 mM final",
             "Use 1 milliliter of stock, plus 9 milliliters of diluent."),
            ("Dilute 1 M 1 to 10 to get 50 mM in 10 mL", None),
        ])

    def test_multiplication_is_never_a_concentration(self):
        self.says([
            ("I need 2 x 50 mL of 1X PBS", None),  # was "use 25 mL of stock": 5X with a 10X stock
            ("I need two times fifty milliliters of 1X PBS", None),
            ("How much 1X PBS do I need to wash 3 times with 10 mL", None),
            ("Make 3 x 10 mL of 1X from 10X", None),
        ])

    def test_the_x_of_a_buffer_still_reads(self):
        self.says([("How do I make 2 liters of 1X TAE from 10X.",
                    "Use 200 milliliters of stock, plus 1.8 liters of diluent.")])


class WhatTheVolumeIs(Case):
    """A bare volume is the total to make; 'add ... to V', 'V of it', 'V left' are not."""

    def test_stock_volume_wording(self):
        stock_20 = "Add 180 microliters of diluent to your 20 microliters of stock, for 200 microliters in total."
        self.says([
            ("I have 100 µM primer. How much water do I add to 20 µL of it to get 10 µM?", stock_20),  # was 2 + 18
            ("There's 20 µL left of my 100 µM primer, dilute it to 10 µM", stock_20),
            ("I have 100 µM primer in 20 µL, dilute it to 10 µM", stock_20),
            ("How much water do I add to 20 µL of 100 µM primer to get 10 µM?", stock_20),
            ("How much water to add to 5 mL of 1 M Tris to make it 100 mM?",  # was a refusal
             "Add 45 milliliters of diluent to your 5 milliliters of stock, for 50 milliliters in total."),
            ("Add water to 10 mL of 50X TAE to make it 1X",
             "Add 490 milliliters of diluent to your 10 milliliters of stock, for 500 milliliters in total."),
        ])

    def test_diluent_volume(self):
        five_into_45 = "Add 5 microliters of stock to your 45 microliters of diluent, for 50 microliters in total."
        self.says([
            ("How much 10X buffer do I add to 45 µL of water to get 1X?", five_into_45),  # was 4.5 + 40.5
            ("How much 10X buffer do I add to 45 microliters to get 1X?", five_into_45),
        ])

    def test_unclear_volumes_are_declined(self):
        self.says([
            ("Dilute 100 µM to 10 µM using 20 µL", None),
            ("Dilute 100 µM to 10 µM with 20 µL of water", None),
        ])

    def test_a_bare_volume_is_the_total(self):
        self.says([
            ("Make 10 mL of 100 mM from 1 M", "Use 1 milliliter of stock, plus 9 milliliters of diluent."),
            ("Make 10 µM from 100 µM in 50 µL", "Use 5 microliters of stock, plus 45 microliters of diluent."),
            ("Dilute my fwd primer from 100 µM to 10 µM in 50 µL",  # "fwd" was read as an MW: "0.05 micrograms"
             "Use 5 microliters of stock, plus 45 microliters of diluent."),
        ])

    def test_implied_one_x(self):
        self.says([
            ("How much 50X TAE for 1 L?",
             "Taking the final as 1X, use 20 milliliters of stock, plus 980 milliliters of diluent."),
            ("How much 1000X ampicillin do I add to 500 mL of LB?",
             "Taking the final as 1X, add 501 microliters of stock to your 500 milliliters of diluent, "
             "for 501 milliliters in total."),
            ("I need 50 mL of 10X TAE", None),  # the 10X is what they're making
            ("Make 1 L of 10X TBE", None),
        ])


class StrayNumbers(Case):
    """Every number must be used: a ratio, a count of tubes... was silently ignored."""

    def test_declined(self):
        self.says([
            ("What's the molarity of 10 mg/mL IPTG diluted 1:1000?", None),  # was "42 millimolar" (1000x)
            ("What's the molarity of 10 mg/mL IPTG after a 1 in 1000 dilution?", None),
            ("How much NaCl for 3 tubes of 100 mL at 1 M?", None),  # was 5.84 g, for one tube
            ("I need 8 reactions of 50 µL at 1X from 10X", None),
            ("Make 50 µL of 1X from 10X for each of 12 samples", None),
            ("Make 50 mL of 1 mM from 1 M, then aliquot into 5 tubes", None),
            ("Make 10-20 mL of 1X from 10X", None),
            ("Weigh out how much for 50 mL of 2 M, MW 58.44 and the old one was 60", None),
        ])

    def test_allowed_numbers(self):
        self.says([
            ("How many grams of Tris do I need for 1 L of 1 M Tris base, pH 8?",
             "Weigh out 121 grams, using 121.14 grams per mole for Tris base."),
            ("What's the molarity of 5 grams of NaCl in 250 mL of water at 37 degrees?",
             "That's 342 millimolar, using 58.44 grams per mole for sodium chloride."),
        ])

    def test_their_stock_is_not_weighed(self):
        self.says([("How much of my NaCl stock do I need for 100 mL at 150 mM?", None)])  # was "weigh out 877 mg"
        self.assertEqual(spoken("How much NaCl do I weigh to make 100 mL of a 5 M stock?"),
                         "Weigh out 29.2 grams, using 58.44 grams per mole for sodium chloride.")


class NumberStyles(Case):
    def test_unreadable_numbers_are_declined(self):
        self.says([
            ("Make 10 mL of 0,5 mM from 1 M", None),  # was 5 mM: 10x
            ("Make 10 mL of 1 point 5 mM from 1 M", None),  # was 5 mM
            ("Make 1 point 5 mL of 1X from 10X", None),
            ("Make a few hundred microliters of 1X from 10X", None),  # was 100 µL
            ("Make a couple hundred microliters of 1X from 10X", None),
        ])

    def test_big_numbers_stay_digits(self):
        self.assertEqual(quickparse.normalize("1500 thousand nanoliters"), "1500000 nanoliters")  # was 1.5e+06
        self.says([("Make 1500 thousand nanoliters of 1X from 10X",
                    "Use 150 microliters of stock, plus 1.35 milliliters of diluent.")])
        self.assertEqual(quickparse.normalize("a hundred microliters"), "100 microliters")


class Reagents(Case):
    """The longest name anywhere used to win: 'EDTA ... pH 8 with sodium hydroxide' used NaOH."""

    def test_ph_adjusters_are_not_the_reagent(self):
        self.assertIsNone(spoken("How much EDTA do I weigh for 100 mL of 0.5 M, pH 8 with sodium hydroxide?"))
        self.assertEqual(quickparse.form_question("How much EDTA do I weigh for 100 mL of 0.5 M, pH 8 with sodium hydroxide?"),
                         "Which EDTA is it: disodium dihydrate or free acid? It's on the bottle.")
        self.says([
            ("How much disodium EDTA do I weigh for 100 mL of 0.5 M, pH 8 with sodium hydroxide?",
             "Weigh out 18.6 grams, using 372.24 grams per mole for EDTA disodium dihydrate."),
            ("How much Tris do I need to make 200 mL of 1 M, adjusting pH with potassium hydroxide?",
             "Weigh out 24.2 grams, using 121.14 grams per mole for Tris base."),
        ])

    def test_several_reagents_are_asked_about(self):
        for text, ask in [
            ("How much sucrose or glucose for 100 mL of 1 M?", "Which reagent is it: sucrose or glucose?"),
            ("What's the molarity of 5 g of sucrose in 100 mL of tris hydrochloride buffer?",
             "Which reagent is it: sucrose or Tris?"),
        ]:
            with self.subTest(text=text):
                self.assertIsNone(spoken(text))
                self.assertEqual(quickparse.form_question(text), ask)

    def test_but_what_it_is_dissolved_in_is_the_solvent(self):
        """A hormone stock goes into a drop of sodium hydroxide, a salt into a buffer: the reagent asked for is the
        one weighed, and until 2026-12-25 each of these asked which of the two it was about."""
        self.says([
            ("How much IPTG for 10 mL of 100 mM in sodium chloride buffer?",
             "Weigh out 238 milligrams, using 238.3 grams per mole for IPTG."),
            ("How much sucrose do I need for 100 mL of 1 M dissolved in tris hydrochloride?",
             "Weigh out 34.2 grams, using 342.3 grams per mole for sucrose."),
            ("How much kinetin do I need for 10 mL of 10 mM in NaOH?",
             "Weigh out 21.5 milligrams, using 215.21 grams per mole for kinetin."),
        ])
        # ...and where the form is in doubt, that is the only thing left to ask.
        self.assertEqual(quickparse.form_question("How much glucose do I need for 100 mL of 1 M in potassium "
                                                  "phosphate dibasic buffer?"),
                         "Which glucose is it: anhydrous or monohydrate? It's on the bottle.")


class Forms(Case):
    """A form said next to the name is used; one the table doesn't have is never swapped."""

    def test_new_forms(self):
        self.says([
            ("How much ampicillin trihydrate do I weigh for 10 mL of 100 mM?",  # was the sodium salt
             "Weigh out 403 milligrams, using 403.45 grams per mole for ampicillin trihydrate."),
            ("How much copper sulfate anhydrous for 100 mL of 100 mM?",  # was the pentahydrate: +56%
             "Weigh out 1.6 grams, using 159.61 grams per mole for copper sulfate anhydrous."),
            ("How much K2HPO4 trihydrate for 1 L of 1 M?",
             "Weigh out 228 grams, using 228.22 grams per mole for potassium phosphate dibasic trihydrate."),
            ("How much HEPES sodium salt for 100 mL of 1 M?",
             "Weigh out 26 grams, using 260.29 grams per mole for HEPES sodium salt."),
            ("How much glucose monohydrate for 100 mL of 1 M?",
             "Weigh out 19.8 grams, using 198.17 grams per mole for glucose monohydrate."),
        ])

    def test_multi_form_reagents_ask(self):
        for text, ask in [
            ("How much HEPES for 50 mL of 1 M?", "Which HEPES is it: free acid or sodium salt? It's on the bottle."),
            ("How much ampicillin for 10 mL of 100 mM?", "Which ampicillin is it: sodium salt or trihydrate? It's on the bottle."),
            ("How much EDTA do I need for 500 mL of 0.5 M for my nucleic acid preps?",  # was "free acid"
             "Which EDTA is it: disodium dihydrate or free acid? It's on the bottle."),
            ("How many grams of Tris do I need for 1 L of 1 M Tris-HCl pH 8?",  # was Tris hydrochloride
             "Which Tris is it: Tris base or Tris hydrochloride? It's on the bottle."),
        ]:
            with self.subTest(text=text):
                self.assertIsNone(spoken(text))
                self.assertEqual(quickparse.form_question(text), ask)

    def test_forms_not_in_the_table_ask_for_the_weight(self):
        for text, ask in [
            ("How much anhydrous sodium citrate for 100 mL of 1 M?",
             "I don't have the molar mass of trisodium citrate anhydrous. What's the molecular weight? It's on the bottle."),
            ("How much tetracycline free base for 10 mL of 10 mM?",
             "I don't have the molar mass of tetracycline free base. What's the molecular weight? It's on the bottle."),
        ]:
            with self.subTest(text=text):
                self.assertIsNone(spoken(text))
                self.assertEqual(quickparse.form_question(text), ask)

    def test_plain_tris_is_tris_base(self):
        self.says([("How much Tris for 100 mL of 1 M?", "Weigh out 12.1 grams, using 121.14 grams per mole for Tris base.")])

    def test_form_words_count_only_next_to_the_name(self):
        r = molar_masses.lookup("magnesium chloride for 100 mL of 1 M dissolved in anhydrous ethanol")
        self.assertIsNone(r.mw)

    def test_molar_mass_answers(self):
        for text, want in [
            ("What's the molar mass of glucose monohydrate?", "Glucose monohydrate is 198.17 grams per mole."),
            ("What's the molar mass of HEPES sodium salt?", "HEPES sodium salt is 260.29 grams per mole."),
            ("What's the molar mass of MgCl2?",  # formula digits: was sent to the model
             "Magnesium chloride hexahydrate is 203.3 grams per mole, and anhydrous is 95.21. Check which is on your bottle."),
            ("What's the molar mass of Tris?", "Tris base is 121.14 grams per mole."),
        ]:
            with self.subTest(text=text):
                self.assertEqual(molar_masses.describe(text), want)

    def test_table_values(self):
        for name, form, mw in [("ampicillin", "trihydrate", 403.45), ("copper sulfate", "anhydrous", 159.61),
                               ("potassium phosphate dibasic", "trihydrate", 228.22),
                               ("HEPES", "sodium salt", 260.29), ("glucose", "monohydrate", 198.17)]:
            self.assertEqual(molar_masses._BY_NAME[name].forms[form], mw)


class Ligation(Case):
    def test_direction_and_whose_mass(self):
        self.says([
            ("I want a 3 to 1 vector to insert ratio with 50 ng of a 3 kb vector and a 1 kb insert", None),  # was 9x
            ("Vector to insert 3:1, 50 ng of a 5 kb vector, 1 kb insert, how much insert?", None),
            ("I have 30 ng of a 1 kb insert and a 5 kb vector, how much vector do I need?", None),
            ("I have 30 nanograms of a 500 base pair fragment and a 3 kb plasmid, how much plasmid?", None),
            ("Use 100 ng of a 6 kb backbone with a 2 kb insert at 1 to 1",
             "Use 33.3 nanograms of insert for 100 nanograms of vector at 1 to 1."),
            ("My 3 kb vector, 50 ng, and a 750 bp insert: insert to vector 3 to 1",
             "Use 37.5 nanograms of insert for 50 nanograms of vector at 3 to 1."),
        ])


class PrimerTm(Case):
    def test_split_sequences_are_declined(self):
        self.says([
            ("What's the Tm of ATG CGTACGTTAGCATGCAA?", None),  # was the 17-mer's Tm
            ("What's the Tm of ATGC GTACGTTAGCATGCAA?", None),
        ])
        self.assertEqual(quickparse.detect("What's the Tm of A T G C G T A C G T T A G C A T G C A A?"),
                         ("primer_tm", {"sequence": "ATGCGTACGTTAGCATGCAA"}))

    def test_conditions_it_would_ignore_are_declined(self):
        self.says([("What's the Tm of ATGCGTACGTTAGCATGCAA at 2 mM magnesium?", None)])


class Rounding(unittest.TestCase):
    def test_unit_after_rounding(self):
        self.assertEqual(labcalc.molarity(58.42, "g", 1, "L", 58.44)["say"], "that's 1 molar")  # was 1,000 millimolar
        self.assertEqual(labcalc.mass_for_solution(58.44, 0.99999, "M", 17.112, "mL")["say"], "weigh out 1 gram")

    def test_tiny_amounts_are_not_read_out(self):
        for text in ["Make 1 µL of 1 pM from 10 M", "Make 0.1 nL of 1 pM from 1 M"]:  # was "0.0000000001", "0"
            with self.subTest(text=text):
                said = spoken(text)
                self.assertIn("intermediate dilution", said)
                self.assertNotRegex(said, r"\d")
        said = spoken("How much NaCl for 1 L of 1 pM?")
        self.assertIn("too little to weigh", said)
        self.assertNotRegex(said, r"\d")


class Voice(unittest.TestCase):
    def test_minus_signs_are_spoken(self):
        for text, want in [
            ("Keep the enzyme at –20 °C, not 4 °C.", "Keep the enzyme at minus 20 degrees Celsius, not 4 degrees Celsius."),
            ("Store it at —80 °C.", "Store it at minus 80 degrees Celsius."),
            ("Keep it at ‑20 °C.", "Keep it at minus 20 degrees Celsius."),
            ("Store it at - 80 °C.", "Store it at minus 80 degrees Celsius."),
            ("Anneal at 55–60 °C.", "Anneal at 55 to 60 degrees Celsius."),
            ("In the 1990s.", "In the 1990s."),
            ("Prepared on 2026-12-09.", "Prepared on December 9, 2026."),
            ("Run the gel for 1:30.", "Run the gel for 1:30."),
            ("Add 1/2 volume of beads.", "Add one half volume of beads."),  # was "one slash two"
        ]:
            with self.subTest(text=text):
                self.assertEqual(voice_text(speakable(text)), want)
        self.assertEqual(speakable("Keep it at –20 °C."), "Keep it at –20 degrees Celsius.")  # caption unchanged


class ExtractionChecks(unittest.TestCase):
    """The model's inputs must bind to what was said: value, unit and role."""

    def test_scrambled_roles_are_asked_about(self):
        said = "Make 100 microliters of 1X PCR buffer from 10X; my primers are at 10 micromolar."
        self.assertEqual(check_extraction({"stock": 100, "stock_unit": "X", "final": 10, "final_unit": "X",
                                           "volume": 1, "volume_unit": "uL"}, said), quickparse.ASK["stock"])
        self.assertEqual(check_extraction({"stock": 10, "stock_unit": "uM", "final": 1, "final_unit": "uM",
                                           "volume": 100, "volume_unit": "uL", "volume_is": "stock"}, said),
                         quickparse.ASK["final"])
        self.assertIsNone(check_extraction({"stock": 10, "stock_unit": "X", "final": 1, "final_unit": "X",
                                            "volume": 100, "volume_unit": "uL"}, said))

    def test_volume_role_must_match_the_wording(self):
        said = "I have 20 µL of a 100 µM stock and some 10 µM working solution"
        args = {"stock": 100, "stock_unit": "uM", "final": 10, "final_unit": "uM", "volume": 20, "volume_unit": "uL"}
        self.assertEqual(check_extraction(args, said), tiiny_brain.VOLUME_ASK)
        self.assertIsNone(check_extraction({**args, "volume_is": "stock"}, said))

    def test_thousandfold_slips_are_caught(self):
        self.assertEqual(check_extraction({"molecular_weight": 58440, "concentration": 1, "concentration_unit": "M",
                                           "volume": 100, "volume_unit": "mL"},
                                          "How much do I weigh for 100 mL of 1 M? The molecular weight is 58.44."),
                         "What's the molecular weight? It's on the bottle.")
        self.assertIsNotNone(check_extraction({"vector_ng": 50, "vector_bp": 3, "insert_bp": 500, "ratio": 3},
                                              "Ligation with 50 ng of my 3 kb vector, insert is 500 bp, 3 to 1"))
        self.assertIsNone(check_extraction({"molecular_weight": 66500, "concentration": 1, "concentration_unit": "uM",
                                            "volume": 10, "volume_unit": "mL"},
                                           "10 mL of 1 µM, molecular weight 66.5 kDa"))


class UnwantedPhrases(unittest.TestCase):
    def test_content_is_kept(self):
        for s in ["Have good ventilation when you use chloroform.",
                  "Have a good look at the gel before cutting the band.",
                  "Anything else in the buffer, like EDTA, will chelate the magnesium.",
                  "Happy to help: use 50 microliters.", "Feel free to use either buffer.",
                  "Lambda is a temperate bacteriophage who lives as a prophage in its host."]:
            with self.subTest(s=s):
                self.assertIsNone(tiiny_brain._UNWANTED.search(s))

    def test_sign_offs_and_persona_are_dropped(self):
        for s in ["I hope that helps your experiment.", "Good luck with your experiment!", "Hope that helps.",
                  "Is there anything else I can help you with?", "Have a great day!", "Anything else?",
                  "I am a small cheerful bacteriophage who lives on a round screen.",
                  "Let me know if you need anything else."]:
            with self.subTest(s=s):
                self.assertIsNotNone(tiiny_brain._UNWANTED.search(s))


def chunk(text, done=False, reason=None):
    obj = {"message": {"role": "assistant", "content": text}, "done": done}
    if reason:
        obj["done_reason"] = reason
    return json.dumps(obj).encode() + b"\n"


class Bridge:
    """A fake tiiny-bridge: chat streams `reply`; counts requests."""

    def __init__(self):
        self.reply = "No numbers here."
        self.requests = []

    async def chat(self, request):
        body = await request.json()
        self.requests.append(body)
        if "format" in body:
            return web.json_response({"message": {"content": json.dumps({"applies": False})}, "done": True})
        resp = web.StreamResponse()
        await resp.prepare(request)
        await resp.write(chunk(self.reply + " "))
        await resp.write(chunk("", True, "stop"))
        await resp.write_eof()
        return resp


class Conversations(quick.Case):
    async def asyncSetUp(self):
        self.bridge = Bridge()
        app = web.Application()
        app.router.add_post("/api/chat", self.bridge.chat)
        self.server = TestServer(app)
        await self.server.start_server()
        self.brain = TiinyBrain(types.SimpleNamespace(tiiny_url=str(self.server.make_url("")), tiiny_model="m"))
        self.convo = Conversation()

    async def asyncTearDown(self):
        await self.brain.close()
        await self.server.close()

    async def ask(self, text, model=None):
        if model is not None:
            self.bridge.reply = model
        return [s async for s in self.brain.reply(self.convo, text)]

    async def test_a_changed_request_is_a_new_question(self):
        await self.ask("How much magnesium chloride for 100 mL of 1 M?")
        said = await self.ask("Hexahydrate, but actually make it 2 molar", model="Weigh out 40.7 grams.")
        self.assertEqual(said, [CANT_GUESS])  # was "Use 50 milliliters of stock, plus 50 milliliters of diluent."

    async def test_the_hydrate_answer_completes_the_question(self):
        await self.ask("How much magnesium chloride for 100 mL of 1 M?")
        self.assertEqual(await self.ask("The hexahydrate one."),
                         ["Weigh out 20.3 grams, using 203.3 grams per mole for magnesium chloride hexahydrate."])

    async def test_which_reagent_then_which_form(self):
        # What it is dissolved in is the solvent, so the only question left is the form (2026-12-25): this asked
        # which of the two reagents it was about first, and "Glucose." was the answer to that.
        self.assertEqual(await self.ask("How much glucose for 100 mL of 1 M in sodium chloride?"),
                         ["Which glucose is it: anhydrous or monohydrate? It's on the bottle."])
        self.assertEqual(await self.ask("Monohydrate."),
                         ["Weigh out 19.8 grams, using 198.17 grams per mole for glucose monohydrate."])
        self.assertEqual(self.bridge.requests, [], "the model is never asked")

    async def test_an_unlisted_form_takes_the_weight_they_say(self):
        await self.ask("How much tetracycline free base for 10 mL of 10 mM?")
        self.assertEqual(await self.ask("It's 444.43"), ["Weigh out 44.4 milligrams, using 444.43 grams per mole."])

    async def test_tris_hcl_is_asked(self):
        await self.ask("How many grams of Tris do I need for 1 L of 1 M Tris-HCl pH 8?")
        self.assertEqual(await self.ask("Tris base"), ["Weigh out 121 grams, using 121.14 grams per mole for Tris base."])

    async def test_model_arithmetic_is_not_spoken(self):
        # (it isn't asked any more where everything is added to something plain: formulas.how_strong)
        self.assertEqual(await self.ask("What's the final concentration if I add 2 µL of 10 mM dNTPs to 50 µL?"), ["0.385 millimolar."])
        self.convo.messages.clear()
        said = await self.ask("What's the final concentration if I add 2 µL of 10 mM dNTPs to 50 µL of my dNTP stock?",
                              model="That gives about 0.385 millimolar.")
        self.assertEqual(said, [CANT_GUESS])
        self.assertEqual(self.convo.messages[-1]["content"], CANT_GUESS)

    async def test_a_follow_up_the_calculator_cant_read_is_not_guessed(self):
        await self.ask("Make 50 µL of 1 µM from 100 µM")
        # (this one it can, since 2026-12-22: what the model would have said isn't asked)
        said = await self.ask("What about for 200 microliters?", model="Use 3 microliters of stock and 197 of water.")
        self.assertEqual(said, ["For 200 microliters: use 2 microliters of stock, plus 198 microliters of diluent."])
        said = await self.ask("And if the stock is only half as strong?",
                              model="Use 4 microliters of stock and 196 of water.")
        self.assertEqual(said, [CANT_GUESS])

    async def test_numbers_they_said_can_be_repeated(self):
        said = await self.ask("Is 50 µg/mL kanamycin right for E. coli?",
                              model="Yes, 50 micrograms per milliliter is standard.")
        self.assertEqual(said, ["Yes, 50 micrograms per milliliter is standard."])

    async def test_knowledge_without_lab_quantities_is_free(self):
        said = await self.ask("How should I store competent cells?", model="Freeze them in 50 microliter aliquots.")
        self.assertEqual(said, ["Freeze them in 50 microliter aliquots."])

    async def test_command_turns_in_the_history(self):
        await self.ask("How much magnesium chloride for 100 mL of 1 M?")
        self.convo.messages += [{"role": "user", "content": "Set a timer for 5 minutes."},
                                {"role": "assistant", "content": "Timer set for 5 minutes."}]
        said = await self.ask("Hexahydrate.", model="Then weigh out 20.3 grams.")
        self.assertEqual(said, [CANT_GUESS])  # not merged across the timer, and no unchecked number
        self.assertEqual(await self.ask("Make 10 mL of 100 mM from 1 M"),
                         ["Use 1 milliliter of stock, plus 9 milliliters of diluent."])

    async def test_a_dilution_question_with_one_concentration_is_not_guessed(self):
        said = await self.ask("If I mix 5 µL of 10 µM primer with 45 µL water, what's the concentration?")
        self.assertEqual(said, ["1 micromolar."])  # was asked for "the mass ... or its molecular weight"
        self.convo.messages.clear()
        said = await self.ask("If I mix 5 µL of 10 µM primer with 45 µL of my primer mix that already has some, what's the concentration?",
                              model="That makes 1 micromolar.")
        self.assertEqual(said, [CANT_GUESS])


if __name__ == "__main__":
    unittest.main()
