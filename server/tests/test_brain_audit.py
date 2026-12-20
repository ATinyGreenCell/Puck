"""What an audit of the model's side and the memory found (2026-12-17): private words on their way to the web, right
numbers thrown away and wrong ones let through, and facts learned wrong, refused, replaced or come back."""

import asyncio
import json
import types
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

import test_longterm
import test_lookup
from test_brain import chunk
from test_longterm import exchange

from puck_server import bigread, brain, commands, memory, notebook, own, record, tiiny_brain
from puck_server.brain import Conversation
from puck_server.lookup import Page
from puck_server.session import Session, _claim_fix
from puck_server.tiiny_brain import CANT_GUESS, LOOKING, NOT_SURE
from test_session import FakeCtx, FakeWS


class WithAWeb(test_lookup.InTheBrain if hasattr(test_lookup, "InTheBrain") else test_lookup.Lookups):
    for _name in [n for n in dir(test_lookup.Lookups) if n.startswith("test_")]:   # those run over there
        locals()[_name] = None
    del _name


class WhatLeavesTheHouse(WithAWeb):
    async def asked_of_the_web(self, question, words, bench="", **convo):
        await self.start([f"SEARCH: {words}"], ["There. "])
        for k, v in convo.items():
            setattr(self.convo, k, v)
        with mock.patch.object(tiiny_brain.lab, "read", lambda: bench):   # (start() empties it)
            await self.ask(question)
        return " ".join(self.web.asked)

    async def test_nothing_the_model_has_only_from_what_is_theirs(self):
        """Ten seconds after "clear memory" it sent the species, out of the bench file, along."""
        bench = "- Plant: orchid (Phalaenopsis). The plasmid is pUC19."
        with mock.patch.object(memory, "read", lambda: [memory.Fact("Keeps the cosmid clones at Rosenthal's")]):
            sent = await self.asked_of_the_web("How long does plasmolysis take?",
                                               "orchid Phalaenopsis pUC19 plasmolysis duration Rosenthal cosmid", bench)
            self.assertEqual(sent, "plasmolysis duration")
            sent = await self.asked_of_the_web("How long does plasmolysis take in an orchid?", "orchid Phalaenopsis plasmolysis", bench)
            self.assertEqual(sent, "orchid plasmolysis", "what they say themselves may go")

    async def test_nor_the_wearer_nor_the_town_unless_it_is_about_the_town(self):
        where = "- The puck is in or near Springfield, Illinois (from its internet address, so approximate). Use it..."
        sent = await self.asked_of_the_web("Is a resting pulse like that normal?", "resting pulse 112 normal Springfield",
                                           where=where, wearer="From their watch: heart rate 112.")
        self.assertEqual(sent, "resting pulse normal")
        sent = await self.asked_of_the_web("What's open near here?", "restaurants open Springfield", where=where)
        self.assertEqual(sent, "restaurants open Springfield")

    def test_what_was_read_out_to_them_stays_too(self):
        s = Session(FakeWS(), FakeCtx(), "test")
        s._remember_turn("Read my last note.", ["Your last note: Bluebird goes to Rosenthal."], theirs=True)
        s._remember_turn("What time is it?", ["It's four."])
        self.assertEqual(s.conversation.keep_notes_home("Bluebird Rosenthal party ideas"), "party ideas")


class WhatMaySaid(WithAWeb):
    async def test_the_numbers_in_their_own_bench_file(self):
        await self.start(["You make it at 120 grams per liter. "])
        with mock.patch.object(tiiny_brain.lab, "read", lambda: "- Sugar water here is 120 g/L."):
            self.assertEqual(await self.ask("How strong do I make the sugar water?"), ["You make it at 120 grams per liter."])

    async def test_a_strength_is_never_begun_before_it_is_checked(self):
        await self.start(["Most people make their sugar water up at 200, maybe 250 grams per liter of water. "],
                         ["SEARCH: sugar water strength"], ["It's one to four, says Example. "])
        said = await self.ask("How strong should sugar water be?")
        self.assertNotIn("200", " ".join(said))
        self.assertIn(LOOKING, said)
        self.assertNotIn(CANT_GUESS, said, "the search it called for runs, also with the beginning of a sentence out")

    async def test_a_study_by_people_who_are_on_none_of_the_pages(self):
        await self.start(["It's in February. ", "A study by Harrington and Bell showed it lasts ten days. ", "Take care of your eyes. "])
        said = await self.look_up("Look up the next eclipse", "next eclipse")
        self.assertEqual(said[1:], ["It's in February.", "Take care of your eyes."])

    async def test_plain_sentences_are_not_citations(self):
        for sentence in ("Both work, but the first is quicker.", "This experiment needs a control.", "Filter paper works well for that.",
                         "If the results show two bands, cut them both out."):
            await self.start([sentence + " "])
            self.assertEqual(await self.ask("Which one do I take?"), [sentence])

    async def test_a_stopped_answer_is_remembered(self):
        await self.start(["They purr to heal. ", "And to talk. ", "And more. "])
        answer = self.brain.reply(self.convo, "Why do cats purr?")
        self.assertEqual(await anext(answer), "They purr to heal.")
        await answer.aclose()
        del answer
        await asyncio.sleep(0.05)
        self.assertEqual([m["content"] for m in self.convo.messages], ["Why do cats purr?", "They purr to heal."])

    async def test_no_results_are_no_pages(self):
        c = Conversation([{"role": "user", "content": "q", "query": "q", "found": "(No results.)"}, {"role": "assistant", "content": "a"}])
        self.assertFalse(c.shows_pages(), "and the next question may be searched for")

    def test_claims(self):
        for claim in ("Setting a timer for ten minutes.", "Saved.", "It's in your notebook.", "I'll remember that.", "I've turned the volume up.",
                      "I put it on your list.", "Timer is running.", "I've made a note of that."):
            self.assertIsNotNone(_claim_fix(claim), claim)
        for fine in ("I remember that you use hygromycin.", "The gel is running too hot.", "Timers count in minutes.", "It's on the gel."):
            self.assertIsNone(_claim_fix(fine), fine)


class TheMemory(test_longterm.Scratch, unittest.TestCase):
    def facts(self):
        return [f.text for f in memory.read()]

    def test_a_correction_is_not_known_already(self):
        self.assertTrue(memory.add("My bike is locked to rack number 12 behind the north entrance", told=True))
        self.assertTrue(memory.add("My bike is locked to rack number 14 behind the north entrance", told=True))
        self.assertFalse(memory.add("My bike is locked to rack number 14 behind the north entrance", told=True))
        self.assertTrue(memory.add("The lab is open on Sundays", told=True))
        self.assertTrue(memory.add("The lab is not open on Sundays", told=True))

    def test_only_what_they_said_by_value(self):
        for heard, right, wrong in (("I run the pump at 1100 psi now.", "Runs the pump at 1100 psi.", "Runs the pump at 100 psi."),
                                    ("I used 25 liters for the pump test.", "Used 25 liters for the pump test.", "Used 2.5 liters for the pump test."),
                                    ("The garden evaluation of the plants is done.", "Did a garden evaluation of plants.",
                                     "Did the garden evaluation of plants with Eva.")):
            self.assertEqual(memory.why_not(right, [1], [exchange(heard)]), "", right)
            self.assertIn("isn't in their words", memory.why_not(wrong, [1], [exchange(heard)]), wrong)

    def learn(self, fact, updates, heard=("I was looking into violin strings.", "Which violin strings are the best ones?")):
        record.write_private(self.make(record.path(date(2026, 12, 16))), "".join(json.dumps(exchange(h)) + "\n" for h in heard))
        with mock.patch.object(memory, "box", return_value={"subjects": [], "facts": [{"fact": fact, "lines": [1, 2], "updates": updates}]}):
            return memory.learn(date(2026, 12, 16), test_longterm.SETTINGS)

    @staticmethod
    def make(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def test_a_night_never_replaces_what_they_said_or_wrote(self):
        told = "My violin is at the luthier on Elm Street, ticket 4417"
        memory.add(told, told=True)
        self.assertTrue(self.learn("Was looking into violin strings.", 1))
        self.assertIn(told, self.facts())

    def test_a_line_taken_out_by_hand_stays_out(self):
        self.learn("Was looking into violin strings.", 0)
        memory.file().write_text(memory.HEADER)
        self.learn("Was looking into violin strings.", 0)
        self.assertEqual(self.facts(), [])

    def test_their_order_is_kept(self):
        mine = "# Mine\n\n## House\n\n- Has a blue bicycle\n\n## Garden\n\n- Grows tomatoes\n  - only the small kind\n\nA remark.\n"
        memory.file().parent.mkdir(parents=True, exist_ok=True)
        memory.file().write_text(mine)
        memory.add("Plays the violin on Thursdays", told=True)
        now = memory.file().read_text()
        self.assertTrue(now.startswith(mine), now)
        memory.forget("the blue bicycle")
        self.assertIn("## House\n\n\n## Garden", memory.file().read_text())

    def test_cleared_just_after_midnight(self):
        at = datetime.now() - timedelta(minutes=15)
        said = {"at": at.isoformat(timespec="seconds"), "heard": "Somebody took my blue bike from the station.", "did": "model"}
        old = {**said, "at": (at - timedelta(days=2)).isoformat(timespec="seconds")}
        self.assertEqual(len(memory.worth_reading([old, said])), 2)
        memory.clear_day()
        self.assertEqual(memory.worth_reading([old, said]), [old])

    def test_too_many_and_theirs_stay(self):
        with mock.patch.object(memory, "MAX_FACTS", 3):
            memory.add("My violin is at the luthier", told=True)
            for text in ("Read about beekeeping", "Asked about old maps", "Looked into telescopes"):
                memory.add(text)
        self.assertEqual(self.facts(), ["My violin is at the luthier", "Asked about old maps", "Looked into telescopes"])

    def test_one_huge_day_does_not_hide_the_others(self):
        with mock.patch.object(bigread, "CHARS", 60_000):
            for day, text in ((date(2026, 12, 15), "Wednesday's gel was fine."), (date(2026, 12, 16), "x" * 500 + "\n")):
                path = self.make(notebook.NOTEBOOK_DIR / "2026" / f"{day}.md")
                path.write_text("# Lab notebook\n\n" + text * (1 if "gel" in text else 400))
            self.assertIn("gel was fine", " ".join(e["heard"] for e in bigread.everything(date(2026, 12, 16))))

    def test_a_visitor_is_not_them(self):
        from puck_server.review import Turn
        kept = record.exchange(Turn(at=datetime(2026, 12, 16, 9), heard="I keep my bike in the hall.", not_answered=0.1))
        self.assertEqual(kept["did"], "not_them")
        self.assertEqual(memory.worth_reading([kept]), [])


class Days(unittest.TestCase):
    def test_today_and_the_weekend(self):
        thursday = date(2026, 12, 17)
        self.assertEqual(own.days_meant("what did I do this morning?", thursday), (thursday, thursday))
        self.assertEqual(own.days_meant("what did I do last weekend?", thursday), (date(2026, 12, 12), date(2026, 12, 13)))
        self.assertEqual(commands.place_of_theirs("What did we talk about this morning?"), "history")


class Sentences(unittest.TestCase):
    def test_where_they_end(self):
        self.assertEqual(brain.pop_sentences("A 2013 study on Solanum lycopersicum cv. Moneymaker did it. Next")[0],
                         ["A 2013 study on Solanum lycopersicum cv. Moneymaker did it."])
        self.assertEqual(brain.pop_speech_chunks("Most people make it up at 200, maybe", True), ([], "Most people make it up at 200, maybe"))


if __name__ == "__main__":
    unittest.main()
