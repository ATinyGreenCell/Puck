"""Acid goes into water. The model said it the other way round three times out of four (2026-12-31)."""

import re
import types
import unittest

from aiohttp import web
from aiohttp.test_utils import TestServer

import quick
from puck_server import safety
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

    async def test_and_what_is_right_is_left_alone(self):
        for said in ("Acid into water, always.", "Always add acid to water, never the reverse."):
            self.assertEqual(" ".join(await self.ask(said)), said)


if __name__ == "__main__":
    unittest.main()
