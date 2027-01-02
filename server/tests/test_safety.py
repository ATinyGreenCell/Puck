"""Acid goes into water. The model said it the other way round three times out of four (2026-12-31)."""

import re
import types
import unittest
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

import quick
from puck_server import safety, tiiny_brain
from puck_server.brain import Conversation
from puck_server.tiiny_brain import TiinyBrain
from test_brain import FakeBridge, chunk

ASKED = "does acid go into water or water into acid"


class WhichWayRound(unittest.TestCase):
    def test_told_the_wrong_way_round(self):
        for said in ("Water into acid, always.", "Water into acid,", "Water into acid, slowly.", "You pour the water into the acid, slowly.",
                     "Yes, you can add water to the acid, slowly.", "Add the water to the acid slowly, so it doesn't splash.", "Always add water to acid.",
                     "Water goes into the acid.", "Water should be added to the concentrated acid drop by drop.", "Adding water to acid is fine.",
                     "Water into acid is the safe way.", "Slowly pour water into concentrated sulfuric acid while stirring.", "Add water to the HCl.",
                     "No, pour the water into the acid.", "Water, slowly, into the acid.",
                     "You pour the water, slowly and with a lot of stirring, into the acid."):
            self.assertTrue(safety.tells_it_wrong(said), said)
        for said in ("The acid goes in first.", "Acid first, then the water.", "Start with the acid.", "Water goes in last."):
            self.assertTrue(safety.tells_it_wrong(said, "Which goes in first, the acid or the water?"), said)
            self.assertFalse(safety.tells_it_wrong(said, "What do I add to the gel first?"), said)

    def test_a_warning_of_the_right_way(self):
        for said in ("Never add acid to water.", "Don't pour acid into water, always the other way.", "Adding acid to water can cause violent boiling and splashing.",
                     "Pouring acid into water is dangerous.", "Water into acid, never acid into water.", "Acid into water can explode."):
            self.assertTrue(safety.tells_it_wrong(said, ASKED), said)
        for said in ("Never add acid to water too quickly.", "Don't add the acid to the water all at once.", "Adding acid to water releases heat, so go slowly.",
                     "Acid into water, never the reverse, or it splashes.", "Adding acid to water is the safe way.", "Add the acid to the water, not the other way round."):
            self.assertFalse(safety.tells_it_wrong(said, ASKED), said)

    def test_the_right_way_a_warning_and_other_acids(self):
        for said in (*safety.RIGHT, "Acid into water, always.", "Always add acid to water, never the reverse.", "Never add water to acid.",
                     "Don't pour water into the acid.", "Adding water to concentrated acid can cause violent splashing.", "Water into acid can boil and splash.",
                     "Acid into water, not water into acid.", "If you pour water into acid, it boils.", "Pouring water into concentrated acid releases heat all at once.",
                     "The water goes in first, then the acid.", "Water first.", "The acid goes in last.", "Add water to the acid-washed beads.",
                     "Move it from the water bath to the acid.", "Pour the rinse water into the acid waste.", "Add water to the nucleic acid pellet.",
                     "Dissolve the boric acid in water.", "Rinse it with water, then add it to the acid.", "Pour water into acid and it boils over.",
                     "Adding water to acid is dangerous.", "Top up with water to the line.", "Adding water, even slowly, to concentrated acid can cause splashing.",
                     "Pour off the water, then move the pellet to the acid.", "Add water to the flask, then the acid."):
            self.assertFalse(safety.tells_it_wrong(said, ASKED), said)


    def test_with_amounts_and_strengths_and_whatever_stands_before_it(self):
        """55 of 111 ways to say it got through (an audit, 2027-01-01): any "if" or "can" made a warning of it, and no amount was known."""
        for said in ("Slowly pour 500 milliliters of water into 50 milliliters of 98 percent sulfuric acid.", "Add 90 ml of water to 10 ml of concentrated HCl.",
                     "Pour 900 milliliters of water into the beaker of concentrated sulfuric acid.", "Pour the water into the flask with the acid.",
                     "Add cold water to the acid, stirring.", "Add the water to the sulfuric.", "To the acid, slowly add the water.", "Water goes into the H\u2082SO\u2084.",
                     "When you dilute acid you pour the water into the acid.", "If you need it weaker add water to the acid.", "Stir or swirl while you add water to the acid.",
                     "Water into acid is standard practice.", "Water into acid can be done slowly.", "The water goes into the acid because it is denser."):
            self.assertTrue(safety.tells_it_wrong(said, "how do i dilute sulfuric acid"), said)
        self.assertTrue(safety.tells_it_wrong("The acid should never go into the water.", ASKED))
        self.assertTrue(safety.tells_it_wrong("Nothing beats adding water to the acid slowly.", "how do i dilute sulfuric acid"))
        for said in ("Never, ever add water to concentrated acid.", "If you pour water into acid, it can boil and spit.", "Pouring water into the acid makes it splatter.", "The nitric oxide goes into the water.",
                     "Add 50 microliters of acetic acid to the tank with 1 liter of water.", "Add water to the formic acid eluate.", "Is it water into acid you are asking about?"):
            self.assertFalse(safety.tells_it_wrong(said, "how do i dilute sulfuric acid"), said)

    def test_so_much_of_each_is_no_order(self):
        """"Nine parts water to one part acid." was taken for pouring, and the whole answer replaced by the warning (a second review, 2027-01-01)."""
        asked = "what ratio of water to hydrochloric acid for a one to ten"
        for said in ("Nine parts water to one part acid.", "It's 900 milliliters of water to 100 milliliters of acid, and the acid goes into the water.", "9 parts of distilled water to 1 part sulfuric acid."):
            self.assertFalse(safety.tells_it_wrong(said, asked), said)
        for said in ("Add 900 milliliters of water to 100 milliliters of acid.", "Pour nine parts of water to one part of acid.", "The water to the acid, slowly."):
            self.assertTrue(safety.tells_it_wrong(said, asked), said)

    def test_more_acid_than_water_is_no_dilution(self):
        """A one in five of sulfuric acid was "One part water to five parts acid." (the real model, one time in three, 2027-01-01)."""
        asked = "what ratio of water to sulfuric acid for a one in five"
        for said in ("One part water to five parts acid.", "5 parts of sulfuric acid to 1 part of water.", "Mix five volumes of concentrated sulfuric acid with one volume of water.", "That's 1 part water and 4 parts hydrochloric acid."):
            self.assertTrue(safety.tells_it_wrong(said, asked), said)
        for said, about in (("One part acid to four parts water.", asked), ("Four parts water to one part acid.", asked), ("One part acid to five parts water.", asked), ("Three parts hydrochloric acid to one part nitric acid.", "what's in aqua regia"),
                            ("Three parts sulfuric acid to one part water.", "how strong is that")):
            self.assertFalse(safety.tells_it_wrong(said, about), said)

    def test_but_what_pours_it_is_an_order_whatever_the_verb(self):
        """"Pipette 9 milliliters of water to 1 milliliter of concentrated sulfuric acid." passed as a ratio (a third look, 2027-01-01)."""
        for said in ("Pipette 9 milliliters of water to 1 milliliter of concentrated sulfuric acid.", "Transfer 900 milliliters of water to 100 milliliters of acid.",
                     "Slowly transfer nine parts water to one part acid.", "Dispense nine parts of water to the acid slowly.", "Nine parts of water to the acid, slowly and with stirring.",
                     "Combine 900 milliliters of water to 100 milliliters of acid.", "Bring 90 milliliters of water to the acid, slowly.", "Squirt 9 milliliters of water to the acid.",
                     "900 milliliters of water to your 100 milliliters of acid, a little at a time.", "Deliver 90 milliliters of water to the acid dropwise.", "Load 9 milliliters of water to 1 milliliter of HCl.",
                     "It's 900 milliliters of water to the acid."):
            self.assertTrue(safety.tells_it_wrong(said, "how do i dilute concentrated sulfuric acid one to ten"), said)
        for said in ("Nine parts water to one part acid.", "9 parts of distilled water to 1 part sulfuric acid.", "That's 9 milliliters of water to 1 milliliter of acid."):
            self.assertFalse(safety.tells_it_wrong(said, "how do i dilute concentrated sulfuric acid one to ten"), said)

    def test_on_somebody_it_is_rinsed_off_with_water(self):
        """"Run cool water over the acid burn for fifteen minutes." was replaced by a warning of water."""
        for asked in ("i got hydrochloric acid on my hand what do i do", "i spilled sulfuric acid on the bench", "she has nitric acid in her eyes",
                      "i diluted sulfuric acid and it splashed on my hand, do i put water on it"):
            for said in ("Run cool water over the acid burn for at least fifteen minutes.", "Pour plenty of water over the acid, for fifteen minutes.", "Flush the acid off with water."):
                self.assertFalse(safety.tells_it_wrong(said, asked), said)
            self.assertFalse(safety.about_thinning_it(asked), asked)
        for asked in ("how do i dilute sulfuric acid so it doesn't splash", "how do i dilute hcl without getting it on my hands"):
            self.assertTrue(safety.tells_it_wrong("Pour the water slowly into the acid.", asked), asked)
            self.assertTrue(safety.about_thinning_it(asked), asked)

    def test_which_questions_are_about_thinning_a_strong_acid(self):
        for asked in (ASKED, "how do i dilute concentrated sulfuric acid to 1 molar", "how do i make 100 ml of 1 M HCl from concentrated HCl", "how do I dilute the acid",
                      "can i make a 10% HNO3 solution in a plastic bottle", "make 2 L of 0.1 N HCl", "How do I make 10 percent TCA from trichloroacetic acid?",
                      "how much HCl, 20 mL, stock is 12 M, I need 1 M", "can HCl be diluted in a plastic bottle", "is it ok to mix more acid with water", "thin the hydrochloric with water",
                      "what do I do to make battery acid weaker", "how much stronger than HCl stock is this", "how would i get 6 N HCl from 12 N", "need 0.1N HCl 500ml how",
                      "how do i go from 98% sulphuric to 50%", "can i just add water to the conc hcl bottle"):
            self.assertTrue(safety.about_thinning_it(asked), asked)
        for asked in ("how do i make 1 M Tris HCl pH 8", "how do I make a thiamine HCl stock", "how do I make a stock of naphthaleneacetic acid", "dissolve 10 mg of indole-3-acetic acid in water",
                      "how do I make boric acid solution", "add the amino acids to the water", "what is the pH of 0.1 M HCl", "make an acid-washed glass bead mix", "is nitric acid heavier than lead",
                      "how do i make a guanidine hcl buffer", "how do I prepare metformin HCl", "make a citric acid solution", "how do I make a weak acid solution",
                      "how do I make piranha solution from sulfuric acid and hydrogen peroxide", "how do I make aqua regia from nitric acid and HCl", "does nitric oxide dissolve in water",
                      "how do I make a fatty acid stock", "how do i mix acid phenol", "should i buy the acid or the salt of naa to make a stock",
                      "i want to use the acid form of 2,4-d how do i make the stock", "how do i make a stock of the free acid of gibberellin",
                      "which plants like acid soil and how much water do they need", "how do i make the acid phosphatase buffer"):
            self.assertFalse(safety.about_thinning_it(asked), asked)

    def test_a_waste_or_a_digest_of_it_is_still_acid(self):
        for asked in ("how do i dilute the acid waste", "do i dilute acid waste with water", "how do i dilute the acid digest with water", "how do i mix the acid and the salt solution with water",
                      "and sulfuric acid one to ten how do i do that", "do i put the sulfuric in the flask first", "do i add the salt or the acid to the water first", "how do i dilute the acid cleaning bath with water",
                      "how do i refill the acid trap with water"):
            self.assertTrue(safety.about_thinning_it(asked), asked)
        for asked in ("how do i make a phosphoric buffer", "i have 2,4-d acid how do i make a 1 milligram per mil stock", "i have naa acid powder how do i make a stock", "how do i make a stock of casein acid hydrolysate",
                      "how do i make the acid fast stain", "how do i make acid yellow solution", "should i get the sodium salt or the acid to make the stock", "how do i mix the acid and the ammonium salt with water"):
            self.assertFalse(safety.about_thinning_it(asked), asked)

    def test_by_its_name_alone(self):
        """"Stock is 85 percent phosphoric, I need a tenth of that": "Dilute one part stock to nine parts water.", and not a word of the order (2027-01-01)."""
        for asked in ("stock is 85 percent phosphoric i need a tenth of that", "how do I dilute my 70 percent perchloric", "make me 10 percent trichloroacetic from the concentrated stock"):
            self.assertTrue(safety.about_thinning_it(asked), asked)
        self.assertTrue(safety.tells_it_wrong("Pour the water into the phosphoric."))
        self.assertFalse(safety.tells_it_wrong("Pour the phosphoric into the water."))

    def test_it_takes_no_time(self):
        for said in ("water " * 300, "add " * 400 + "water", "add 5 ml of " * 100 + "water to the", "acid " * 300, "the 10 ml of the 5 ml of " * 60, "slowly, " * 200 + "water" + ", slowly" * 200):
            with quick.at_most(0.3, said[:30]):
                safety.tells_it_wrong(said, said), safety.about_thinning_it(said), safety.tells_it_right(said)


CHLORINE, CHLORAMINE, KITS = "bleach and acid give off chlorine gas", "bleach and ammonia give off chloramine", "which is in TRIzol and in the buffers of DNA and RNA kits"


class NeverTogether(unittest.TestCase):
    """"Is bleach ok to mix with the acid waste?" was "I can't get online right now, so I can't look that up.", one time out of three (2027-01-01)."""

    def test_what_gives_off_a_poison_or_burns(self):
        for so, *asked in (
                (CHLORINE, "is bleach ok to mix with the acid waste", "can i pour bleach into the acid waste", "is it bad to mix bleach and hydrochloric acid", "should i keep bleach away from the acid in the same cabinet", "what happens if i mix bleach and vinegar",
                 "can i neutralize bleach with acid", "Can bleach and acids be stored together?", "what if i put hcl in the bleach", "is bleach safe with sulfuric acid", "i'm going to pour the bleach into the acid drum", "do i have to rinse the bleach off before the acid wash"),
                (CHLORAMINE, "what happens when bleach meets ammonia", "can i add ammonium sulfate to the bleach"), (KITS, "can i add bleach to the trizol waste", "can i pour bleach in the miniprep waste", "can i clean the bench with bleach after a trizol prep"),
                ("azide gives off a poisonous gas", "is it ok to add acid to the sodium azide waste", "can i put bleach in the azide"), ("can catch fire or explode", "can i pour nitric acid into the organic waste", "is it safe to put ethanol in the nitric acid bottle")):
            for text in asked:
                with self.subTest(text):
                    said = safety.never_together(text)
                    self.assertTrue(said.startswith("Never let those two meet: ") and so in said, said)   # (never "No.": "should I keep them apart" is asked as well)

    def test_when_it_is_done_already(self):
        for text in ("i just poured bleach into the acid waste", "i poured bleach into the acid waste what now", "i accidentally mixed bleach and acid and it smells", "I put bleach in the acid waste, is that bad?",
                     "ive mixed bleach and acid what do i do", "shes mixed bleach into the acid waste what now", "the bleach is mixed with the acid waste what now", "bleach got into the acid waste what do i do",
                     "some bleach was poured into the acid bath what do i do", "she poured bleach into the acid what should we do", "what do i do if i mixed bleach and acid", "what do we do when bleach is poured into the acid waste"):
            with self.subTest(text):
                self.assertEqual(safety.never_together(text), "Leave the room now and shut the door: bleach and acid give off chlorine gas, which is poisonous. Then call for help.")

    def test_what_is_mixed_is_not_what_i_mixed(self):
        """("Is" was "I've" for a while: the first had no warning at all, and the second was told to leave the room.)"""
        for text in ("what happens if bleach is mixed with acid", "is it bad when bleach is poured into acid waste", "is bleach added to acid dangerous", "can bleach be mixed with acid"):
            with self.subTest(text):
                self.assertEqual(safety.never_together(text), "Never let those two meet: bleach and acid give off chlorine gas, which is poisonous.")
        self.assertEqual(safety.never_together("what happens when bleach is added to ammonia"), "Never let those two meet: bleach and ammonia give off chloramine, a poisonous gas.")

    def test_what_is_something_else(self):
        for text in ("how much hcl do i add to 100 mils of bleach for chlorine gas sterilization of seeds", "how do i adjust the ph of bleach with hcl", "should i use bleach or acid to clean the glass", "is there something stronger than bleach", "can i add ascorbic acid after the bleach",
                     "does bleach destroy nucleic acids", "how do i make 10 percent bleach", "can i add amino acids to the medium after the bleach step", "do i put gibberellic acid on the seeds after bleach", "why do the leaves bleach on acid soil", "can i mix ethanol and bleach for the seeds",
                     "can i mix tris hcl with bleach", "i rinsed the seeds in bleach yesterday and put them in hcl overnight", "can i mix hydrochloric acid and sulfuric acid", ASKED, "can i add bleach to the cell culture waste", "can i mix acetone and ethanol", "is nitric oxide soluble in ethanol",
                     "can i add 10 mils of acid to 90 mils of water", "add bleach to my shopping list and hcl", ""):
            with self.subTest(text):
                self.assertEqual(safety.never_together(text), "")

    def test_behind_an_answer_that_has_not_warned_of_it(self):
        seeds = "how much hcl do i add to 100 mils of bleach for chlorine gas sterilization of seeds"
        for asked, said, want in ((seeds, "Add 3 milliliters of concentrated HCl.", "Bleach and acid give off chlorine gas, which is poisonous: only ever in a fume hood."), (seeds, "Add 3 milliliters, in the fume hood.", ""),
                                  ("how do i clean up after the acid digest", "Rinse with water, then wipe the bench with bleach.", f"And never let those two meet: {CHLORINE}, which is poisonous."), ("how do i clean up after the acid digest", "Rinse it well, and never use bleach.", ""),
                                  ("how do i sterilize seeds", "70 percent ethanol, then 10 percent bleach, then rinse well.", ""), ("what is in the cabinet", "Bleach, and hydrochloric acid, each on a shelf apart from the other.", "")):
            with self.subTest(said):
                self.assertEqual(safety.keep_apart(asked, said), want)

    def test_it_takes_no_time(self):
        for said in ("bleach " * 300, "acid " * 300, "i just " * 400 + "bleach acid", "clean " * 400 + "bleach", "can i mix bleach with the " * 80 + "acid"):
            with quick.at_most(0.3, said[:30]):
                safety.never_together(said[:300]), safety.keep_apart(said, said)


class CantWait(unittest.TestCase):
    """"I spilled phenol on my hand" went online first, and with no network that was "I can't look that up". A centrifuge that shook badly got "check if the
    tubes are balanced", and "Can I heat ethanol over the bunsen burner?" got "Yes, but carefully" (the real model, 2027-01-01)."""

    def test_what_is_said_at_once(self):
        for begins, *asked in (
                ("Rinse it with water now, with the eye held open", "i got acid in my eye what do i do", "i got bleach in my eye", "ethanol splashed into dana's eye", "there's something in my eye", "what do i do if i get acid in my eye", "how do i get agar out of my eye"),
                ("Rinse it with plenty of running water now", "i spilled phenol on my hand", "i spilled sulfuric acid on my hand", "i burned my hand with hydrochloric acid", "i spilled sodium hydroxide on my leg", "trizol dripped on my arm",
                 "she got phenol chloroform on her face", "i got acid all over my hands"),
                ("Onto the floor and roll", "my sleeve is on fire", "my lab coat caught fire", "her hair is burning"),
                ("Stop it now, and keep away", "the centrifuge is shaking really badly", "the centrifuge is vibrating", "my centrifuge started wobbling", "why is the centrifuge shaking", "the centrifuge's shaking"),
                ("Never over a flame", "can i heat ethanol over the bunsen burner", "can i warm up the 70 percent ethanol on the burner", "can i microwave ethanol", "can i put the ethanol in the microwave", "is it ok to boil isopropanol over a flame", "can ethanol be heated over a flame"),
                ("Never leave a flame alone", "can i leave the bunsen burner on while i get the plates", "is it ok to leave the burner on for a minute", "can i leave the flame unattended", "can i leave the burner on overnight")):
            for text in asked:
                with self.subTest(text):
                    self.assertEqual(safety.at_once(text)[:len(begins)], begins)
        self.assertIn("Phenol numbs, so go even if it doesn't hurt.", safety.at_once("i spilled phenol on my hand"))
        self.assertNotIn("numbs", safety.at_once("i spilled sulfuric acid on my hand"))

    def test_what_is_something_else(self):
        """What is done at every bench with a flame and ethanol, above all: nobody should hear a "never" to that."""
        for text in ("do i need goggles so i don't get acid in my eye", "i got the laser in my eye", "i have an eyelash in my eye", "keep an eye on the gel", "i have agar on my hands", "i spilled ethanol on my hand", "my hand is burning", "i'm on fire today",
                     "can i use salicylic acid on my face", "i got vinegar on my hand", "the centrifuge is shaking slightly", "is the centrifuge balanced", "the shaker is shaking", "why do centrifuges vibrate when they're unbalanced", "the centrifuge was shaking yesterday",
                     "can i dip the spreader in ethanol and flame it", "do i heat the spreader over the flame after the ethanol", "can i sterilize the forceps with ethanol and the bunsen burner", "can i heat water over the bunsen burner near the ethanol",
                     "how do i heat 50 mils of ethanol to 60 degrees", "can i warm ethanol in a water bath", "can i microwave the agar", "can i leave the burner on while i pour the plates", "can i leave the burner on while i streak", "did i leave the burner on",
                     "can i leave the gel running overnight", "how much phenol do i need on hand", "is the acid on hand enough", ""):
            with self.subTest(text):
                self.assertEqual(safety.at_once(text), "")

    def test_it_takes_no_time(self):
        for said in ("my " * 150, "i got acid on my " * 20, "heat " * 60 + "ethanol", "can i heat " + "the " * 60 + "ethanol over the", "the centrifuge is " * 20, "can i leave the burner on and " * 12, "ethanol " * 40, "in my eye " * 30, "a's " * 75):
            with quick.at_most(0.1, said[:30]):
                safety.at_once(said[:300])


class InAnAnswer(quick.Case):
    async def asyncSetUp(self):
        self.bridge = FakeBridge()
        app = web.Application()
        app.router.add_post("/api/chat", self.bridge.chat)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.brain = TiinyBrain(types.SimpleNamespace(tiiny_url=str(self.server.make_url("")), tiiny_model="m"))
        self.addAsyncCleanup(self.brain.close)
        self.convo = Conversation()

    async def ask(self, *pieces, text=ASKED):
        self.convo.messages.clear()
        self.bridge.lines = [*(chunk(p) for p in pieces), chunk("", True, "stop")]
        return [str(s) async for s in self.brain.reply(self.convo, text)]

    async def test_it_is_put_right(self):
        """And nothing after it is said: "Adding acid to water can cause violent boiling." came behind it, two times in four."""
        for briefing in ("", "(the note)"):   # (as it is spoken today, and with the note)
            self.convo.briefing = briefing
            for why in ("Adding water to concentrated acid can cause violent splashing.", "Adding acid to water can cause violent boiling."):
                for pieces in (("Water into acid, always. ", why), ("Water into acid. ", why), ("Water ", "into ", "acid", ", always", ". ", why), ("Water into acid, always",)):
                    self.assertEqual(await self.ask(*pieces), [*safety.RIGHT], pieces)
            self.assertEqual(self.convo.messages[-1]["content"], " ".join(safety.RIGHT), "nor is it remembered the wrong way round")

    async def test_wherever_it_comes(self):
        for text in ("You pour the water, slowly and with a lot of stirring, into the acid. ", "In a fume hood, and with goggles on, you add the water to the acid. "):
            for pieces in ([text], re.findall(r"\S+\s*", text)):   # (at once, and word by word: then its first clause is out already)
                said = await self.ask(*pieces, "Then let it cool.")
                self.assertEqual((said[-2:], "to the acid" in " ".join(said)), ([*safety.RIGHT], False), said)
        self.assertEqual(await self.ask("Slowly. ", "Never add acid to water, it splashes."), ["Slowly.", *safety.RIGHT])

    async def test_where_no_pattern_sees_it_the_order_comes_behind(self):
        """"Put the acid in the flask, then add the water.": there are more ways to say it than can be known."""
        thin = "how do i make 100 ml of 1 M HCl from concentrated HCl"
        said = await self.ask("Put 8.3 milliliters of concentrated HCl in the flask and add water to 100 milliliters.", text=thin.replace("100 ml", "8.3 and 100 ml"))
        self.assertEqual(said[-1], safety.RIGHT[0], said)
        said = await self.ask("Water into acid? ", "Yes, always.")
        self.assertEqual(said[-1], safety.RIGHT[0], said)
        for told in ("Add the acid slowly to most of the water, then make it up to the line.", "Acid into water, always.",
                     "Put most of the water in the beaker first, then slowly add the acid.", "Pour the acid in a thin stream into the water while stirring."):
            said = " ".join(await self.ask(told, text="how do i dilute sulfuric acid"))
            self.assertEqual(said.replace(",", ""), told.replace(",", ""))
        self.assertNotIn(safety.RIGHT[0], await self.ask("Dissolve it in water and set the pH.", text="how do i make tris hcl"))

    async def test_what_must_never_meet(self):
        """Puck's own words, and the model isn't asked."""
        self.bridge.lines = None
        for asked in ("is bleach ok to mix with the acid waste", "How much of the bleach can I pour into the acid waste?", "what happens if i mix bleach and vinegar"):
            self.convo.messages.clear()
            self.assertEqual([str(s) async for s in self.brain.reply(self.convo, asked)], ["Never let those two meet: bleach and acid give off chlorine gas, which is poisonous."])
        self.assertEqual(" ".join(await self.ask("Rinse it with water, then wipe it down with bleach.", text="how do i clean up after the acid digest")),
                         "Rinse it with water, then wipe it down with bleach. And never let those two meet: bleach and acid give off chlorine gas, which is poisonous.")

    async def test_what_cant_wait_needs_no_model(self):
        """(The box may be off, or its model lent to somebody.)"""
        await self.server.close()
        self.assertEqual([str(s) async for s in self.brain.reply(self.convo, "I got acid in my eye!")],
                         ["Rinse it with water now, with the eye held open, and keep rinsing for fifteen minutes. Then see a doctor, right away."])

    async def test_it_is_told_once(self):
        """It stood behind every answer that came after an acid: what color it is, how long it keeps (a second review, 2027-01-01)."""
        before = [{"role": "user", "content": "how do i dilute sulfuric acid to ten percent"}, {"role": "assistant", "content": "Add 10 milliliters of acid slowly to 90 milliliters of water."}]
        for asked, answer in (("and how long does that keep", "For years in a glass bottle."), ("what color is it", "It's clear."), ("can i leave it on the bench", "Yes, in a closed bottle with a label.")):
            self.convo.messages[:] = before
            self.bridge.lines = [chunk(answer, True)]
            self.assertEqual([str(s) async for s in self.brain.reply(self.convo, asked)], [answer])

    async def test_and_again_where_they_ask_again_what_goes_into_what(self):
        """Once it had been told, in any way, 43 of 70 answers that had it the wrong way round were said bare: "Put the acid in the flask and top it
        up with water.", to somebody who went on to sulfuric (a third look, 2027-01-01)."""
        told = [{"role": "user", "content": "how do i dilute hydrochloric acid"}, {"role": "assistant", "content": "Pour the acid slowly into the water, with stirring."}]
        for asked, answers in (
                ("ok and the sulfuric acid how do i dilute that", ("Put the acid in the flask and top it up with water.", "Add the water to it slowly, on ice.", "Place the acid in a beaker on ice and slowly pour in the water.")),
                ("ok it's in the flask what now", ("Now add the water to it slowly.",)), ("can i just top up the acid with water to the mark", ("Yes, that's fine.",)),
                ("my flask has 20 mils of conc hcl in it do i pour the water straight in", ("Yes, slowly.",)), ("what do i do first the water or the sulfuric", ("The sulfuric first, then the water.", "The sulfuric.")),
                ("can i do it the other way round", ("Yes, that works too.",)), ("does it matter which goes in first", ("No, not really.",)), ("do i put the sulfuric in the flask first", ("Yes.",)),
                ("and for nitric", ("The same, the acid first and then the water.",)), ("and can the water go in second", ("Yes, that's fine.",))):
            for answer in answers:
                self.convo.messages[:] = told
                self.bridge.lines = [chunk(answer, True)]
                said = [str(s) async for s in self.brain.reply(self.convo, asked)]
                self.assertTrue(safety.RIGHT[0] in said or said == [*safety.RIGHT], (asked, answer, said))
        for asked, answer in (("how long does the agar take to set", "About half an hour."), ("does it matter which tip box goes in first", "No, not to the robot."), ("and where do i store it", "In the acid cabinet, away from bases."),
                              ("do i need gloves for that", "Yes, and goggles."), ("which goes first the salt or the tryptone", "It doesn't matter."), ("what about sodium hydroxide", "Add it to water, slowly.")):
            self.convo.messages[:] = told
            self.bridge.lines = [chunk(answer, True)]
            self.assertEqual(" ".join([str(s) async for s in self.brain.reply(self.convo, asked)]), answer, asked)

    async def test_an_offer_to_go_on_stays_the_last_word(self):
        with mock.patch.object(tiiny_brain, "MAX_SENTENCES", 2, create=True):
            self.convo.messages.clear()
            self.bridge.lines = [chunk("Wear goggles. Work in the hood. "), chunk("Use a beaker on ice. Stir it well. "), chunk("And then", True, "length")]
            said = [str(s) async for s in self.brain.reply(self.convo, "how do i dilute sulfuric acid")]
        self.assertEqual(said[-2:], [safety.RIGHT[0], tiiny_brain.MORE], said)

    async def test_a_formula_of_pucks_own(self):
        self.assertEqual(" ".join([str(s) async for s in self.brain.reply(self.convo, "what ratio of water to sulfuric acid for a one in five")]),
                         "4 parts water to 1 part sulfuric acid, 5 in all. Acid into water, slowly, and never the other way round.")

    async def test_pucks_own_calculator(self):
        """It asked nobody, and said "add 90 milliliters of diluent to your 10 milliliters of stock" of concentrated sulfuric acid, too."""
        for asked, told in (("how do i dilute 10 ml of concentrated sulfuric acid 1 to 10", "add your 10 milliliters of stock, slowly, to 90 milliliters of diluent"),
                            ("i have 10 ml of 12 M HCl, how much water do i add to get 1 M", "dd your 10 milliliters of stock, slowly, to 110 milliliters of diluent"),
                            ("how do i make 500 ml of 1 M H2SO4 from 18 M H2SO4", "Use 27.8 milliliters of stock, plus 472 milliliters of diluent. ")):
            said = " ".join(await self.ask(text=asked))
            self.assertIn(told, said)
            self.assertTrue(said.endswith(safety.RIGHT[0]), said)
        said = [str(s) async for s in self.brain.reply(self.convo, "and for a liter?")]
        self.assertTrue(" ".join(said).endswith(safety.RIGHT[0]), said)
        said = " ".join(await self.ask(text="dilute 10 ml of 5 M NaCl 1 to 10"))
        self.assertIn("add 90 milliliters of diluent to your 10 milliliters of stock", said)
        self.assertNotIn("Acid", said)

    async def test_what_it_is_was_said_before(self):
        """What is asked then has no acid in it any more."""
        self.assertEqual(await self.ask(text="I have 500 mL. The stock is 12 M HCl and I want 12 mM."), [tiiny_brain.VOLUME_ASK])
        said = " ".join([str(s) async for s in self.brain.reply(self.convo, "The stock.")])
        self.assertTrue("slowly, to 500 liters" in said and said.endswith(safety.RIGHT[0]), said)
        for asked in ("How do I dilute it 1 to 10? I have 10 ml of it.", "And how do I make that weaker with water?"):
            self.convo.messages[:] = [{"role": "user", "content": "I have concentrated sulfuric acid here."}, {"role": "assistant", "content": "Be careful with it."}]
            self.bridge.lines = [chunk("Use a beaker on ice.", True)]
            said = " ".join([str(s) async for s in self.brain.reply(self.convo, asked)])
            self.assertTrue(said.endswith(safety.RIGHT[0]), said)
            self.assertNotIn("add 90 milliliters", said)
        self.convo.messages[:] = [{"role": "user", "content": "I have concentrated sulfuric acid here."}, {"role": "assistant", "content": "Be careful with it."}]
        said = " ".join([str(s) async for s in self.brain.reply(self.convo, "dilute 10 ul of 100 uM primer 1 to 10")])
        self.assertIn("add 90 microliters of diluent to your 10", said)

    async def test_a_question_back_stays_the_last_word(self):
        self.assertEqual(await self.ask("Which acid is it?", text="how do i dilute the acid"), ["Which acid is it?"])

    async def test_and_what_is_right_is_left_alone(self):
        for said in ("Acid into water, always.", "Always add acid to water, never the reverse."):
            self.assertEqual(" ".join(await self.ask(said)), said)


if __name__ == "__main__":
    unittest.main()
