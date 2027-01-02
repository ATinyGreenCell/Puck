"""TiinyBrain against a fake bridge: what gets spoken when the model's stream misbehaves, and what
happens when its calculator inputs contain numbers nobody said."""

import json
import types
import unittest

from aiohttp import web
from aiohttp.test_utils import TestServer

from puck_server import quickparse, tiiny_brain
from puck_server.brain import Conversation
from puck_server.tiiny_brain import MORE, TiinyBrain, check_extraction

import quick


def chunk(text, done=False, reason=None, thinking=False):
    obj = {"message": {"role": "assistant", **({"thinking": text} if thinking else {"content": text})}, "done": done}
    if reason:
        obj["done_reason"] = reason
    return json.dumps(obj).encode() + b"\n"


class FakeBridge:
    """Streams scripted NDJSON for chat requests; answers extraction (format) requests with `extract`."""

    def __init__(self):
        self.lines: list[bytes] = []
        self.extract: dict | str = {"applies": False}
        self.status = 200
        self.requests: list[dict] = []

    async def chat(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        self.requests.append(body)
        if self.status != 200:
            return web.Response(status=self.status, text="nope")
        if "format" in body:
            content = self.extract if isinstance(self.extract, str) else json.dumps(self.extract)
            return web.json_response({"message": {"role": "assistant", "content": content}, "done": True})
        resp = web.StreamResponse()
        await resp.prepare(request)
        for line in self.lines:
            await resp.write(line)
        await resp.write_eof()
        return resp


class Brain(quick.Case):
    async def asyncSetUp(self):
        self.bridge = FakeBridge()
        app = web.Application()
        app.router.add_post("/api/chat", self.bridge.chat)
        self.server = TestServer(app)
        await self.server.start_server()
        settings = types.SimpleNamespace(tiiny_url=str(self.server.make_url("")), tiiny_model="m")
        self.brain = TiinyBrain(settings)
        self.convo = Conversation()

    async def asyncTearDown(self):
        if self.brain._http:
            await self.brain._http.close()
        await self.server.close()

    async def ask(self, text):
        return [s async for s in self.brain.reply(self.convo, text)]

    async def test_a_reply_cut_by_the_token_limit_never_speaks_the_fragment(self):
        self.bridge.lines = [chunk("Thaw the cells on ice. "), chunk("For each transformation, add 1"),
                             chunk("", done=True, reason="length")]
        said = await self.ask("How do I transform these cells?")
        self.assertEqual(said, ["Thaw the cells on ice.", MORE])
        self.assertEqual(self.convo.messages[-1]["content"], f"Thaw the cells on ice. {MORE}")

    async def test_a_finished_reply_keeps_its_last_unpunctuated_sentence(self):
        self.bridge.lines = [chunk("Store them at minus eighty. "), chunk("Thaw on ice"),
                             chunk("", done=True, reason="stop")]
        self.assertEqual(await self.ask("How do I store competent cells?"),
                         ["Store them at minus eighty.", "Thaw on ice"])

    async def test_long_replies_offer_the_rest(self):
        self.bridge.lines = [chunk(f"Step {i} is done. ") for i in range(10)] + [chunk("", True, "stop")]
        said = await self.ask("Walk me through the protocol.")
        self.assertEqual(len(said), tiiny_brain.MAX_SENTENCES + 1)
        self.assertEqual(said[-1], MORE)

    async def test_a_plain_question_gets_about_two_sentences(self):
        # Qwen4 answered "why is my gel smiling?" for 25 seconds, with a spoken list (2026-12-13).
        self.bridge.lines = [chunk(f"Reason {i} is heat. ") for i in range(10)] + [chunk("", True, "stop")]
        said = await self.ask("Why is my gel smiling?")
        self.assertEqual(len(said), tiiny_brain.SHORT_SENTENCES + 1)
        self.assertEqual(said[-1], MORE)

    async def test_thinking_something_through_gets_the_longer_answer(self):
        """Five minutes on what Puck could become, and "go on" four times, because every answer stopped at
        three sentences (2026-12-17)."""
        for ask in ("Do you think we can do recursive self improvement?",
                    "How far do you think I can go with a competent lab assistant?",
                    "How should I go about planning the monitoring?",
                    "What are the trade-offs of fine-tuning?",
                    "What are my options here?",
                    "Is it worth fine-tuning, or are there better options?"):
            self.bridge.lines = [chunk(f"Point {i} is this. ") for i in range(10)] + [chunk("", True, "stop")]
            self.convo = Conversation()
            said = await self.ask(ask)
            self.assertEqual(len(said), tiiny_brain.MAX_SENTENCES + 1, ask)

    async def test_but_a_plain_lab_question_still_gets_two(self):
        # An audit found 15 of 16 of these getting the long cap: "how do we", "how should we", "why would",
        # "what else", "which way" are everyday bench phrasings, not thinking something through (2026-12-18).
        for ask in ("Should I use one or two microliters?", "Why is my gel smiling?", "Is the incubator humid?",
                    "What temperature for Taq?", "How do we store competent cells?", "How should we plate these?",
                    "Why would my gel smile?", "Which way round does the gel go?", "What else is in the freezer?",
                    "What would it be at room temperature?"):
            self.bridge.lines = [chunk(f"Reason {i} is heat. ") for i in range(10)] + [chunk("", True, "stop")]
            self.convo = Conversation()
            said = await self.ask(ask)
            self.assertEqual(len(said), tiiny_brain.SHORT_SENTENCES + 1, ask)

    async def test_only_asking_for_the_rest_makes_it_stick(self):
        """"Is that in my protocol?" was making every answer long for the rest of the day (2026-12-18)."""
        for ask in ("Is that in my protocol?", "List what's in the freezer.", "Describe the pellet.",
                    "Explain the gel."):   # these do get a long answer; they must not make every later one long
            self.convo = Conversation()
            self.bridge.lines = [chunk(f"Thing {i}. ") for i in range(10)] + [chunk("", True, "stop")]
            await self.ask(ask)
            self.assertFalse(self.convo.wants_longer, ask)

    async def test_a_fresh_start_makes_the_answers_short_again(self):
        self.bridge.lines = [chunk(f"More {i}. ") for i in range(10)] + [chunk("", True, "stop")]
        await self.ask("Go on.")
        self.assertTrue(self.convo.wants_longer)
        self.convo.messages.clear()        # "fresh start" and "clear your memory" do this, keeping the object
        self.assertFalse(self.convo.wants_longer, "it outlived a fresh start")

    async def test_once_they_ask_for_the_rest_the_rest_of_the_talk_is_longer(self):
        self.bridge.lines = [chunk(f"Reason {i} is heat. ") for i in range(10)] + [chunk("", True, "stop")]
        self.assertEqual(len(await self.ask("Why is my gel smiling?")), tiiny_brain.SHORT_SENTENCES + 1)
        self.bridge.lines = [chunk(f"More {i}. ") for i in range(10)] + [chunk("", True, "stop")]
        await self.ask("Go on.")
        self.assertTrue(self.convo.wants_longer)
        self.bridge.lines = [chunk(f"Later {i}. ") for i in range(10)] + [chunk("", True, "stop")]
        self.assertEqual(len(await self.ask("Why do plates dry out?")), tiiny_brain.MAX_SENTENCES + 1)
        # ...and a fresh conversation is short again
        self.convo = Conversation()
        self.bridge.lines = [chunk(f"Reason {i} is heat. ") for i in range(10)] + [chunk("", True, "stop")]
        self.assertEqual(len(await self.ask("Why is my gel smiling?")), tiiny_brain.SHORT_SENTENCES + 1)

    async def test_bad_lines_and_think_blocks_are_skipped(self):
        self.bridge.lines = [b"not json\n", b"\xff\xfe\n", b"[1, 2]\n", chunk("<think>hmm, let me"),
                             chunk(" see</think>It's fine at room temperature. "), chunk("", True, "stop")]
        self.assertEqual(await self.ask("Can I leave agarose out?"), ["It's fine at room temperature."])

    async def test_an_answer_given_twice_is_said_once(self):
        """Thinking hard, the model now and then answers, closes its thoughts once more and answers again (2026-12-31)."""
        self.bridge.lines = [chunk("<think>hmm</think>It's fine at room temperature. "), chunk("</th"), chunk("ink>It's fine "),
                             chunk("at room temperature."), chunk("", True, "stop")]
        self.assertEqual(await self.ask("Can I leave agarose out?"), ["It's fine at room temperature."])
        self.assertEqual(self.convo.messages[-1]["content"], "It's fine at room temperature.")

    async def test_an_empty_reply_is_not_silence(self):
        self.bridge.lines = [chunk("", True, "stop")]
        self.assertEqual(await self.ask("Hmm?"), ["Sorry, I didn't catch that. Could you say it again?"])

    async def test_sign_offs_are_not_spoken_or_remembered(self):
        self.bridge.lines = [chunk("Store them at minus eighty degrees. "),
                             chunk("I hope that helps your experiment."), chunk("", True, "stop")]
        said = await self.ask("How should I store competent cells?")
        self.assertEqual(said, ["Store them at minus eighty degrees."])
        self.assertNotIn("hope", self.convo.messages[-1]["content"])  # or it copies the habit

    async def test_its_own_persona_is_not_read_back(self):
        self.bridge.lines = [chunk("I am not whistling. "),
                             chunk("I am a small cheerful bacteriophage who lives on a round screen. "),
                             chunk("", True, "stop")]
        self.assertEqual(await self.ask("Stop whistling."), ["I am not whistling."])

    async def test_a_reply_that_is_only_a_pleasantry_is_still_spoken(self):
        self.bridge.lines = [chunk("Good luck with your experiment!"), chunk("", True, "stop")]
        self.assertEqual(await self.ask("Wish me luck."), ["Good luck with your experiment!"])

    async def test_the_prompt_says_it_cannot_act(self):
        self.assertIn("can't set timers", tiiny_brain.SYSTEM_PROMPT)

    async def test_a_failed_request_leaves_no_dangling_question(self):
        self.bridge.status = 500
        said = await self.ask("What does ligase do?")
        self.assertEqual(said, ["I can't reach the Tiiny box right now. Is it on?"])
        self.assertEqual(self.convo.messages, [])

    async def test_unsaid_numbers_from_extraction_are_asked_for(self):
        # The model "knows" a weight it was never told: ask, never take it from the model.
        self.bridge.extract = {"applies": True, "molecular_weight": 95.21, "concentration": 1,
                               "concentration_unit": "M", "volume": 100, "volume_unit": "mL"}
        said = await self.ask("How much unobtainium chloride do I weigh for 100 milliliters of 1 molar?")
        self.assertEqual(said, ["What's the molecular weight? It's on the bottle."])
        said = await self.ask("The molecular weight is 120.")  # read together with the question
        self.assertEqual(said, ["Weigh out 12 grams, using 120 grams per mole."])

    async def test_which_hydrate_is_asked_then_calculated(self):
        said = await self.ask("How much magnesium chloride do I weigh for 100 milliliters of 1 molar?")
        self.assertEqual(said, ["Which magnesium chloride is it: hexahydrate or anhydrous? It's on the bottle."])
        self.assertEqual(self.bridge.requests, [], "the model is never asked")
        said = await self.ask("Hexahydrate.")
        self.assertEqual(said, ["Weigh out 20.3 grams, using 203.3 grams per mole for magnesium chloride hexahydrate."])

    async def test_molar_mass_comes_from_the_table_with_every_form(self):
        said = await self.ask("What's the molar mass of meropenem?")
        self.assertEqual(said, ["Meropenem trihydrate is 437.52 grams per mole, and anhydrous is 383.46. "
                                "Check which is on your bottle."])
        self.assertEqual(self.bridge.requests, [])

    async def test_an_exact_answer_is_stood_by_when_they_ask_it_to_be_checked(self):
        # Asked to check its own arithmetic, the model said "I made a mistake. Let me redo that properly" and then
        # answered another question of ten minutes before (a replay of 2026-12-17, run 2026-12-25).
        said = await self.ask("How much mannitol do I need for half a liter of 0.2 molar?")
        self.assertEqual(said, ["Weigh out 18.2 grams, using 182.17 grams per mole for mannitol."])
        self.bridge.requests.clear()
        for again in ("Double check that.", "Are you quite sure?", "Is that right?"):
            said = await self.ask(again)
            self.assertEqual(said, ["Same answer, from my calculator. Weigh out 18.2 grams, "
                                    "using 182.17 grams per mole for mannitol."], again)
            self.assertEqual(self.bridge.requests, [], f"the model is never asked ({again})")

    async def test_the_tables_answers_are_stood_by_too(self):
        said = await self.ask("What's the molar mass of mannitol?")
        self.assertEqual(said, ["Mannitol is 182.17 grams per mole."])
        said = await self.ask("Are you sure?")
        self.assertEqual(said, ["Same answer, from the chemistry table. Mannitol is 182.17 grams per mole."])
        self.assertEqual(self.bridge.requests, [])

    async def test_a_conversion_is_not_called_the_chemistry_table(self):
        await self.ask("What's 5 parts per million in milligrams per liter?")
        said = await self.ask("Are you sure?")
        self.assertTrue(said[0].startswith("Same answer, from the definition of the units. 5 parts per million"), said)

    async def test_but_the_model_still_answers_for_what_it_said_itself(self):
        self.bridge.lines = [chunk("Friable callus is crumbly. "), chunk("", True, "stop")]
        await self.ask("What does friable mean?")
        self.bridge.lines = [chunk("Yes, that's right: it crumbles under a spatula. "), chunk("", True, "stop")]
        self.bridge.requests.clear()
        said = await self.ask("Are you sure?")
        self.assertEqual(said, ["Yes, that's right: it crumbles under a spatula."])
        self.assertTrue(self.bridge.requests, "a question of the model's own is checked by the model")

    async def test_a_conversion_is_worked_out_here(self):
        # "What's 5 ppm in mg/L?" went to a web search, and the model's own answer for it was wrong (convert.py).
        said = await self.ask("What's 5 parts per million in milligrams per liter?")
        self.assertEqual(len(said), 1)
        self.assertIn("5 parts per million is 5 milligrams per liter.", said[0])
        self.assertEqual(self.bridge.requests, [], "the model is never asked for a conversion")

    async def test_a_conversion_can_be_asked_again_in_another_unit(self):
        # "And in micromolar for 2,4-D?" reached a calculator, which asked for a mass and a volume nobody had said.
        await self.ask("What's 5 parts per million in milligrams per liter?")
        self.bridge.requests.clear()
        said = await self.ask("And in micromolar for 2,4-D?")
        self.assertIn("5 milligrams per liter is 22.62 micromolar, at 221.04 grams per mole.", said[0])
        self.assertEqual(self.bridge.requests, [])
        # ...and again from that one, which is now what was last converted.
        self.assertIn("22.62 micromolar is 0.02262 millimolar.", (await self.ask("What about in millimolar?"))[0])

    async def test_but_not_every_in_something_is_that_question(self):
        self.bridge.lines = [chunk("The hood is fine for that. "), chunk("", True, "stop")]
        await self.ask("What's 5 parts per million in milligrams per liter?")
        self.assertEqual(await self.ask("What about in the hood?"), ["The hood is fine for that."])

    async def test_unreadable_molarity_is_asked_for_then_calculated(self):
        said = await self.ask("What's the molarity of 6 grams of unobtainium per liter?")
        self.assertEqual(said, [quickparse.WEIGHT_ASK])      # (the mass and the volume were said)
        self.assertEqual(self.bridge.requests, [], "the model is never asked to do the maths")
        said = await self.ask("Its molecular weight is 250.")
        self.assertEqual(said, ["That's 24 millimolar, using 250 grams per mole."])

    async def test_checked_extraction_is_calculated(self):
        self.bridge.extract = {"applies": True, "molecular_weight": 58.44, "concentration": 1,
                               "concentration_unit": "M", "volume": 500, "volume_unit": "mL"}
        said = await self.ask("Weigh what for 1 molar in 500 milliliters, molecular weight 58.44 and 2 more?")
        self.assertEqual(said, ["For 500 milliliters: weigh out 29.2 grams."])   # (the 2 went into nothing: say so)

    async def test_extraction_failure_is_not_answered_by_free_chat(self):
        self.bridge.extract = "null"
        self.bridge.lines = [chunk("You need 36.8 milliliters. "), chunk("", True, "stop")]
        said = await self.ask("My stock is 1 M and I need 10 mM: what goes in 50 mL or 25 mL?")
        self.assertEqual(said, ["Sorry, I didn't get all the numbers. Could you say them again?"])


class CheckExtraction(unittest.TestCase):
    def test_numbers_must_have_been_said(self):
        args = {"stock": 10, "stock_unit": "uM", "final": 200, "final_unit": "nM", "volume": 50, "volume_unit": "uL"}
        self.assertIsNone(check_extraction(args, "ten micromolar stock, fifty microliters at two hundred nanomolar"))
        half = {"stock": 12, "stock_unit": "M", "final": 1, "final_unit": "M", "volume": 500, "volume_unit": "mL"}   # (they were asked for the volume again)
        said = "I have 12 molar hydrochloric and need half a liter of one molar"
        self.assertIsNone(check_extraction(half, said))
        self.assertIsNone(check_extraction({**half, "volume": 0.5, "volume_unit": "L", "final": 1000, "final_unit": "mM"}, said))
        for wrong in ({"volume": 5000}, {"volume_unit": "uL"}, {"volume": 0.5}):
            self.assertEqual(check_extraction({**half, **wrong}, said), "What volume do you want to make?", wrong)
        self.assertEqual(check_extraction({**half, "stock": 10, "stock_unit": "mg/mL"}, "I have 1 percent and need half a liter of one molar"), "What's your stock concentration?")
        self.assertEqual(check_extraction(args, "ten micromolar stock at two hundred nanomolar"),
                         "What volume do you want to make?")

    def test_units_must_have_been_said(self):
        args = {"molecular_weight": 58.44, "concentration": 5, "concentration_unit": "mM",
                "volume": 100, "volume_unit": "mL"}
        self.assertEqual(check_extraction(args, "5 millimoles in 100 mL, molecular weight 58.44"),
                         "Which units was the 5 in?")

    def test_kilobases_and_defaults(self):
        args = {"vector_ng": 50, "vector_bp": 3000, "insert_bp": 1000, "ratio": 3}
        self.assertIsNone(check_extraction(args, "50 ng of a 3 kb vector with a 1 kb insert"))


if __name__ == "__main__":
    unittest.main()



class ADictatedEntryIsNotSearchWords(unittest.TestCase):
    """A lab entry they spoke into the notebook is in the conversation and the model reads it, but it
    is a record they made, not a question they asked, so its words may not become a web search
    (Conversation.their_words, 2026-12-18).

    The hole this closes: asked to summarise an ethanol entry, the model wrote
    "Northwind Chemical anhydrous ethanol denatured isopropyl alcohol specifications" and Puck sent
    it, because an entry was stored as an ordinary user message and their own words may go.
    """

    def convo(self):
        c = Conversation()
        c.messages += [
            {"role": "user", "content": "My lab entry: Northwind Chemical anhydrous ethanol, three angstrom sieves.",
             "dictated": True},
            {"role": "assistant", "content": "It's in your notebook."},
            {"role": "user", "content": "Can you summarize the last lab entry?"},
        ]
        return c

    def test_the_entry_is_not_among_their_words(self):
        words = self.convo().their_words()
        self.assertIn("summarize", words)
        for out in ("Northwind", "anhydrous", "angstrom"):
            self.assertNotIn(out, words, out)

    def test_so_a_search_cannot_be_worded_out_of_it(self):
        self.assertEqual(self.convo().grounded("Northwind Chemical anhydrous ethanol specifications"), "")

    def test_but_what_they_actually_asked_still_goes(self):
        c = self.convo()
        c.messages.append({"role": "user", "content": "Search online for anhydrous ethanol suppliers."})
        self.assertIn("anhydrous", c.grounded("anhydrous ethanol suppliers"))

    def test_an_ordinary_turn_is_still_theirs(self):
        c = Conversation()
        c.messages.append({"role": "user", "content": "How do I dry ethanol with sieves?"})
        self.assertIn("sieves", c.their_words())
