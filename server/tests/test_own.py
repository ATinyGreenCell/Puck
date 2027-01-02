"""Searching the scientist's own material: the notebook on this machine, the vault on the box.

The rule these tests exist for: nothing of theirs ever becomes a web search, and a number Puck
speaks is in the notes it was shown.
"""

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import quick
import test_lookup
from datetime import date

from puck_server import commands, handback, lab, notebook, own, tiiny_brain
from puck_server.brain import Conversation
from puck_server.lookup import Page, SearchFailed
from puck_server.tiiny_brain import LOOKING, LOOKING_HERE, NOT_HERE, NOT_IN_NOTES, OR_ONLINE, TiinyBrain

HERE = LOOKING_HERE["notes"]

COLUMNS = """# Lab notebook: Wednesday 9 December 2026

## 17:55

Tonight's HPLC run is the shortest column on the orchid extract, 1100 psi, test one.
Tomorrow the middle column, same extract.
"""


class Notebook(quick.Case):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "2026").mkdir()
        (self.root / "2026" / "2026-12-09.md").write_text(COLUMNS, encoding="utf-8")
        self.own = own.Own(vault_url=None, notebook_root=self.root)
        self.addAsyncCleanup(self.own.close)

    async def test_the_day_that_talks_about_it_is_found(self):
        pages = await self.own.search("which column am I on tonight")
        self.assertEqual([p.title for p in pages], ["the notebook, 2026-12-09"])
        self.assertIn("shortest column", pages[0].text)
        self.assertEqual(pages[0].date, "2026-12-09")

    async def test_a_day_about_something_else_is_left_out(self):
        (self.root / "2026" / "2026-12-01.md").write_text("Ordered pipette tips.", encoding="utf-8")
        pages = await self.own.search("which column am I on tonight")
        self.assertEqual([p.date for p in pages], ["2026-12-09"])

    async def test_the_newest_day_comes_first_among_equals(self):
        for day in ("2026-12-05", "2026-12-07"):
            (self.root / "2026" / f"{day}.md").write_text("The middle column on the orchid extract.", encoding="utf-8")
        pages = await self.own.search("orchid column")
        self.assertEqual([p.date for p in pages][:1], ["2026-12-09"])
        self.assertLessEqual(len(pages), own.NOTEBOOK_HITS)

    async def test_the_bench_file_counts_as_theirs(self):
        (self.root / lab.FILE_NAME).write_text("- The plasmid in use is pUC19.", encoding="utf-8")
        pages = await self.own.search("what is pUC19")
        self.assertIn("the bench notes", [p.title for p in pages])

    def test_words_that_are_in_every_notebook_do_not_rank_a_day(self):
        (self.root / lab.FILE_NAME).write_text("- Gels are 1% agarose in TAE.", encoding="utf-8")
        pages = self.own.notebook_pages("is there anything in my notes about agarose")
        self.assertEqual([p.title for p in pages], ["the bench notes"])  # not the newest day

    async def test_their_files_are_not_crowded_out_by_their_notebook(self):
        """Whoever reads these keeps only the first few pages: asked to look in their files, Puck
        must not spend them all on the notebook (2026-12-10)."""
        async def handler(request):
            return web.json_response({"results": [
                {"source": "2026-12-03.txt", "text": "Arabidopsis vacuum infiltration, Gateway."},
                {"source": "2026-12-02.txt", "text": "pCAMBIA1390 in lettuce leaf discs."}]})
        app = web.Application()
        app.router.add_post("/tiiny/vault", handler)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        for day in ("2026-12-07", "2026-12-08"):
            (self.root / "2026" / f"{day}.md").write_text("Orchid column work.", encoding="utf-8")
        mine = own.Own(vault_url=str(server.make_url("/tiiny/vault")), notebook_root=self.root)
        self.addAsyncCleanup(mine.close)
        pages = await mine.search("orchid column")
        self.assertEqual([p.site for p in pages][:2], ["your notebook", "your files"])

    async def test_no_notebook_at_all_says_so_rather_than_answering_nothing(self):
        empty = own.Own(vault_url=None, notebook_root=self.root / "nowhere")
        self.addAsyncCleanup(empty.close)
        with self.assertRaises(SearchFailed):
            await empty.search("anything")

    async def test_a_notebook_with_nothing_on_the_subject_is_not_a_failure(self):
        self.assertEqual(await self.own.search("the melting point of tungsten"), [])


class Vault(quick.Case):
    async def serve(self, handler):
        app = web.Application()
        app.router.add_post("/tiiny/vault", handler)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        mine = own.Own(vault_url=str(server.make_url("/tiiny/vault")),
                       notebook_root=Path(self.tmp.name))
        self.addAsyncCleanup(mine.close)
        return mine

    async def test_the_box_s_passages_come_back_as_pages(self):
        async def handler(request):
            self.asked = await request.json()
            return web.json_response({"results": [
                {"source": "2026-12-08.txt", "text": "Ran the column at 1100 psi.", "entry_id": "e1"}]})
        mine = await self.serve(handler)
        pages = await mine.search("column pressure")
        self.assertEqual(pages, [Page(site="your files", title="2026-12-08.txt, in your vault",
                                      text="Ran the column at 1100 psi.", date="")])
        self.assertEqual(self.asked, {"question": "column pressure", "top_k": own.VAULT_HITS})

    async def test_a_box_that_is_down_costs_nothing_but_the_vault(self):
        async def handler(request):
            return web.json_response({"error": "the box is locked"}, status=502)
        mine = await self.serve(handler)
        with self.assertLogs("puck_server.own", "WARNING"):
            self.assertEqual(await mine.search("anything"), [])

    async def test_nonsense_from_the_box_is_not_an_answer(self):
        async def handler(request):
            return web.Response(text="<html>not json</html>", content_type="text/html")
        mine = await self.serve(handler)
        with self.assertLogs("puck_server.own", "WARNING"):
            self.assertEqual(await mine.search("anything"), [])

    async def test_a_hit_without_text_is_dropped(self):
        async def handler(request):
            return web.json_response({"results": [{"source": "x.txt", "text": "  "}, "not a dict"]})
        mine = await self.serve(handler)
        self.assertEqual(await mine.search("anything"), [])


class InTheConversation(test_lookup.Lookups):
    """The brain end: their notes answer, their words never go to the web."""

    async def start_own(self, *scripts, notes=COLUMNS, vault=None):
        await self.start(*scripts)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "2026").mkdir()
        if notes:
            (root / "2026" / "2026-12-09.md").write_text(notes, encoding="utf-8")
        self.brain.own = own.Own(vault_url=vault, notebook_root=root)
        self.addAsyncCleanup(self.brain.own.close)

    async def test_their_notes_answer_and_no_web_search_happens(self):
        await self.start_own(["You're on the shortest column tonight, your note says."])
        said = [s async for s in self.brain.look_up_own(self.convo, "search my notes for tonight's column", "tonight's column")]
        self.assertEqual(said, [HERE, "You're on the shortest column tonight, your note says."])
        self.assertEqual(self.web.asked, [])
        self.assertIn("shortest column", self.prompt())          # the note was shown to the model
        self.assertIn("their words and their files", self.prompt())

    async def test_a_question_that_names_its_subject_is_searched_as_said(self):
        await self.start_own(["You're on the shortest column tonight."])
        said = [s async for s in self.brain.look_up_own(self.convo, "What do my notes say about the shortest column?", "")]
        self.assertEqual(said[0], HERE)
        self.assertEqual(len(self.bridge.requests), 1, "the box was asked for search words it didn't need")

    async def test_but_one_that_points_back_asks_the_box_what_it_means(self):
        await self.start_own(["SEARCH: sorbitol concentration"], ["Your note says 0.2 molar."])
        self.convo.messages += [{"role": "user", "content": "How much sorbitol?"},
                                {"role": "assistant", "content": "I'm not sure of the exact number."}]
        said = [s async for s in self.brain.look_up_own(self.convo, "Search internally for that number.", "")]
        self.assertEqual(said[0], tiiny_brain.LOOKING_HERE["all"])
        self.assertEqual(len(self.bridge.requests), 2, "it should have asked the box what 'that' is")

    async def test_a_question_about_their_things_goes_to_their_notes_by_itself(self):
        await self.start_own(["Your notes say the shortest column."])
        said = await self.ask("What do my notes say about tonight's run?")
        self.assertEqual(said, ["Your notes say the shortest column."])
        self.assertEqual(self.web.asked, [])

    async def test_with_nothing_in_their_notes_the_question_is_answered_as_usual(self):
        await self.start_own(["Keep plasmids at minus twenty degrees Celsius."], notes="Ordered tips.")
        said = await self.ask("How should I store my plasmids?")
        self.assertEqual(said, ["Keep plasmids at minus twenty degrees Celsius."])
        self.assertEqual(self.web.asked, [])
        self.assertNotIn("Ordered tips", self.prompt())

    async def test_a_number_not_in_their_notes_is_not_spoken(self):
        await self.start_own(["Your note says 2200 psi."])
        said = [s async for s in self.brain.look_up_own(self.convo, "check my notes for the psi I used", "psi")]
        self.assertEqual(said, [HERE, tiiny_brain.NOT_SURE])

    async def test_a_number_that_is_in_their_notes_is_spoken(self):
        await self.start_own(["Your note says 1100 psi."])
        said = [s async for s in self.brain.look_up_own(self.convo, "check my notes for the psi I used", "psi")]
        self.assertEqual(said, [HERE, "Your note says 1100 psi."])

    async def test_nothing_found_says_so_when_they_asked_for_their_notes(self):
        await self.start_own(notes="Ordered pipette tips.")
        said = [s async for s in self.brain.look_up_own(self.convo, "search my notes for agarose", "agarose")]
        self.assertEqual(said, [HERE, NOT_IN_NOTES + OR_ONLINE])

    async def test_without_anywhere_of_theirs_puck_says_it_cannot(self):
        await self.start(["unused"])
        self.brain.own = None
        said = [s async for s in self.brain.look_up_own(self.convo, "search my notes", "")]
        self.assertEqual(said, [commands.OWN_THINGS_REPLY])
        self.assertEqual(self.convo.messages[-1]["content"], commands.OWN_THINGS_REPLY)

    async def test_the_web_is_not_asked_about_their_things_when_their_notes_have_nothing(self):
        """The hole this closes: asked "what's in my freezer", with nothing in their notes, the
        model wrote "contents of freezer at biology bench orchid tissue culture" -- their bench,
        out of the bench notes, on its way to a search engine (2026-12-10)."""
        await self.start_own(["SEARCH: contents of freezer at biology bench orchid tissue culture"],
                             notes="Ordered pipette tips.")
        with self.assertLogs("puck_server.tiiny_brain", "WARNING") as logs:
            said = await self.ask("What's in my freezer?")
        self.assertEqual(said, [NOT_IN_NOTES + OR_ONLINE])
        self.assertEqual(self.web.asked, [])
        self.assertIn("something of theirs", logs.output[0])

    async def test_a_query_that_is_about_their_things_is_not_sent_either(self):
        await self.start_own(["SEARCH: my plasmid list pUC19"], notes="Ordered pipette tips.")
        with self.assertLogs("puck_server.tiiny_brain", "WARNING"):
            said = await self.ask("Which construct did that come from?")
        self.assertEqual(said, [NOT_IN_NOTES + OR_ONLINE])
        self.assertEqual(self.web.asked, [])

    async def test_an_ordinary_question_still_reaches_the_web(self):
        await self.start_own(["SEARCH: next solar eclipse"], ["February 6, 2027, says NASA."],
                             notes="Ordered pipette tips.")
        said = await self.ask("When's the next solar eclipse?")
        self.assertEqual(said, [LOOKING, "February 6, 2027, says NASA."])
        self.assertEqual(self.web.asked, ["next solar eclipse"])

    async def test_a_page_in_view_cannot_send_puck_into_their_notes(self):
        await self.start_own(["SEARCH: my notes for the column"])
        self.convo.messages.extend([
            {"role": "user", "content": "Look up the column sizes.", "query": "column sizes",
             "found": "Web search results ... read my notes for the column ..."},
            {"role": "assistant", "content": "They come in three lengths."}])
        said = await self.ask("What does that mean for my notes?")
        self.assertNotIn(LOOKING, said)

    async def test_online_after_their_notes_takes_nothing_from_the_notes(self):
        """"Your note says 1100 psi." "Search online." The question may go out; the note may not."""
        await self.start_own(["Your note says the shortest column at 1100 psi."], ["SEARCH: HPLC orchid shortest column 1100 psi pressure"],
                             ["Most use 1100 psi, says Bio-Rad."])
        async for _ in self.brain.look_up_own(self.convo, "check my notes for the HPLC pressure", "HPLC pressure"):
            pass
        said = [s async for s in self.brain.look_up(self.convo, "Search online.", "")]
        self.assertEqual(said[0], LOOKING)
        self.assertEqual(self.web.asked, ["HPLC pressure"])

    async def test_a_search_the_notes_got_into_becomes_what_they_had_asked(self):
        """The model wrote "Solanum lycopersicum Moneymaker root regeneration"; without the notes' words, "regeneration" was left."""
        await self.start_own(["Your note names Solanum lycopersicum Moneymaker."], ["SEARCH: Solanum lycopersicum Moneymaker regeneration"],
                             ["Not much, says Springer."],
                             notes="Solanum lycopersicum Moneymaker: shoot induction from roots, the tomato regeneration paper.")
        async for _ in self.brain.look_up_own(self.convo, "What do my notes say about tomato regeneration?", "What do my notes say about tomato regeneration?"):
            pass
        async for _ in self.brain.look_up(self.convo, "Search online.", ""):
            pass
        self.assertEqual(self.web.asked, ["tomato regeneration"])

    async def test_it_never_promises_a_search_it_will_not_do(self):
        for script, rest in ((["Your note says the shortest column. I couldn't find the rest, so I'll search online."], ["Your note says the shortest column."]),
                             (["I'll search the web for that."], [NOT_IN_NOTES + OR_ONLINE])):
            await self.start_own(script)
            said = [s async for s in self.brain.look_up_own(self.convo, "search my notes for tonight's column", "tonight's column")]
            self.assertEqual(said, [HERE, *rest])
            self.assertEqual(self.web.asked, [])

    async def test_with_the_web_off_it_is_not_offered(self):
        await self.start_own(notes="Ordered pipette tips.")
        self.brain.web = None
        said = [s async for s in self.brain.look_up_own(self.convo, "search my notes for agarose", "agarose")]
        self.assertEqual(said, [HERE, NOT_IN_NOTES])

    async def test_past_conversations_answer_and_puck_s_own_words_are_marked(self):
        await self.start_own(["I told you 1 to 3 milligrams per liter on Monday."], notes="Ordered pipette tips.")
        with Record({"2026-12-14": [("14:39", "What TDZ range for tomatoes?", "Use 1 to 3 mg/L."), ("14:50", "Is the gel done now?", "I can't see it.")]}):
            said = [s async for s in self.brain.look_up_own(self.convo, "search our conversations for the TDZ range", "the TDZ range")]
        self.assertEqual(said[0], LOOKING_HERE["talks"])
        self.assertIn("You answered: Use 1 to 3 mg/L.", self.prompt())
        self.assertNotIn("gel", self.prompt())
        self.assertEqual(self.web.asked, [])

    async def test_what_was_said_today_is_found_before_it_is_in_the_record(self):
        await self.start_own(["You asked about BAP."], notes="")
        self.convo.messages.extend([{"role": "user", "content": "How strong is the BAP stock?", "at": 1_797_000_000.0},
                                    {"role": "assistant", "content": "You didn't say.", "at": 1_797_000_000.0}])
        with Record({}):
            said = [s async for s in self.brain.look_up_own(self.convo, "search internally for BAP", "BAP")]
        self.assertEqual(said, [LOOKING_HERE["all"], "You asked about BAP."])
        self.assertIn("How strong is the BAP stock?", self.prompt())

    async def test_nothing_anywhere_names_where_it_looked(self):
        await self.start_own(notes="Ordered pipette tips.")
        with Record({}):
            for words, where in (("search internally for agarose", "all"), ("search our conversations for agarose", "talks")):
                said = [s async for s in self.brain.look_up_own(self.convo, words, "agarose")]
                self.assertEqual(said, [LOOKING_HERE[where], NOT_HERE[where] + OR_ONLINE])


class Record:
    """A record of past days to search: {day: [(time, heard, said)]}."""

    def __init__(self, days):
        self.days = days

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        for day, talk in self.days.items():
            (Path(self.tmp.name) / f"{day}.jsonl").write_text("".join(json.dumps(
                {"at": f"{day}T{e[0]}:00", "heard": e[1], "said": [e[2]], "did": e[3] if len(e) > 3 else "model"}) + "\n" for e in talk))
        self.patches = [mock.patch.object(own.record, "RECORD_DIR", Path(self.tmp.name)), mock.patch.object(own.memory, "read", return_value=[])]
        for p in self.patches:
            p.start()

    def __exit__(self, *_):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()


class PastConversations(unittest.TestCase):
    def pages(self, days, query, lately=()):
        with Record(days):
            return own.Own().talk_pages(query, list(lately))

    def test_the_day_with_the_rare_word_comes_before_a_newer_one_with_a_common_one(self):
        pages = self.pages({"2026-12-10": [("10:00", "How much ethidium for the agarose?", "20 microliters.")],
                            "2026-12-12": [("10:00", "How much water for the agarose?", "Some."), ("10:05", "And more agarose now?", "No.")]},
                           "ethidium with agarose")
        self.assertEqual([p.date for p in pages], ["2026-12-10", "2026-12-12"])

    def test_what_they_had_puck_forget_is_not_brought_up(self):
        pages = self.pages({"2026-12-10": [("10:00", "How much ethidium do I need?", "20."), ("11:00", "Clear your memory", "Okay.", "forget")]}, "ethidium")
        self.assertEqual(pages, [])

    def test_an_earlier_search_for_it_is_not_an_answer(self):
        self.assertEqual(self.pages({"2026-12-10": [("10:00", "Search my notes for ethidium", "Nothing.", "lookup_own")]}, "ethidium"), [])

    def test_the_same_talk_is_quoted_once(self):
        said = {"at": "2026-12-10T10:00:00", "heard": "How much ethidium do I need?", "said": ["20."], "did": "model"}
        pages = self.pages({"2026-12-10": [("10:00", said["heard"], "20.")]}, "ethidium", [said])
        self.assertEqual(pages[0].text.count("ethidium"), 1)


class SaysWhatItIsAbout(unittest.TestCase):
    """Whether the box has to be asked what to search for, or the question says it (2026-12-18). Asking costs 2-3 s,
    and for these questions the box mostly answers instead of giving words, which is then thrown away."""

    def test_the_question_names_its_subject(self):
        for q in ("What do my notes say about the shortest column?", "Search my notes for the contamination I had.",
                  "What have I tried on tomato?", "What's in my freezer?", "search my notes for the mannitol concentration",
                  "What did I say about the gel this morning?"):
            self.assertTrue(own.says_what_about(q), q)

    def test_it_points_back_at_the_conversation(self):
        for q in ("Can you search internally for that number?", "Look that up in my notes.",
                  "What do my notes say about it?", "Search my notes.", "check my notes",
                  "Search our conversations for what I decided about that.", "Search my notes for what I did yesterday.",
                  # the pronouns commands.py reads as pointing back, which this used to miss
                  "search internally for what they said about the tomato", "search internally for their concentrations",
                  "search internally for its working concentration",
                  # ...and the asking words that aren't a subject: "our" was being searched for as one
                  "search our conversations", "check our conversations", "search our chats",
                  "look through my notes", "go through my notes", "look through my files", "try my notes"):
            self.assertFalse(own.says_what_about(q), q)

    def test_asking_for_the_rest_names_no_subject_at_all(self):
        """After "There's more. Say go on", a bare "Go on." was a question of its own: their notebook was searched for
        the words of it, and the answer was a callus entry from another day (a replay of 2026-12-17, run 2026-12-25)."""
        for q in ("Go on.", "Continue.", "Keep going.", "Tell me more.", "What else?", "Go deeper into that.",
                  "Go ahead.", "Yeah.", "Yes.", "Carry on.", "Elaborate.", "And the rest?"):
            self.assertFalse(own.says_what_about(q), q)

    def test_but_asking_for_more_about_something_still_names_it(self):
        for q, about in (("Tell me more about the silica.", "silica"), ("What else is in my freezer?", "freezer"),
                         ("Go on about the callus.", "callus"), ("What more do my notes say about tobacco?", "tobacco")):
            self.assertTrue(own.says_what_about(q), q)
            self.assertEqual(own.subject(q), about, q)

    def test_what_is_searched_for_is_the_subject_not_the_sentence(self):
        """"notes", "search" and "tonight" would help choose which 600 characters of a day the model is shown,
        which is how the number asked for goes missing (2026-12-18)."""
        self.assertEqual(own.subject("search my notes for the mannitol concentration tonight"),
                         "mannitol concentration")
        self.assertEqual(own.subject("What do my notes say about the shortest column?"), "shortest column")


class OnSubject(unittest.TestCase):
    def test_what_shares_one_word_of_two_gives_way(self):
        def page(text):
            return Page(site="", title="", text=text)
        spin, tomato, talk = page("Spin columns. A tomato on the bench."), page("Regenerating callus of tomato."), page("They said: tomato regeneration?")
        self.assertEqual(own.on_subject([spin, tomato, talk], "search internally for tomato regeneration"), [tomato, talk])
        self.assertEqual(own.on_subject([spin], "tomato regeneration"), [spin])
        self.assertEqual(own.on_subject([spin, tomato], "zebrafish"), [spin, tomato])


class WhichPlace(unittest.TestCase):
    def test_here(self):
        for text, what, where in (
                ("Search internally for the competent cell prep.", "the competent cell prep", "all"),
                ("Search internal for the competent cell prep", "the competent cell prep", "all"),
                ("Look up the competent cell prep internally.", "the competent cell prep", "all"),
                ("What's the competent cell prep? Search offline.", "What's the competent cell prep", "all"),
                ("Search our past conversations for TDZ", "TDZ", "talks"),
                ("Check your memory for the tray number", "the tray number", "talks"),
                ("Check what we discussed about tomato explants", "tomato explants", "talks"),
                ("Search internally.", "", "all"), ("What about my notes?", "", "notes"), ("Look through our old chats for that", "", "talks")):
            with self.subTest(text):
                self.assertEqual(commands.parse(text), commands.Command("lookup_own", text=what))
                self.assertEqual(commands.place_of_theirs(text), where)

    def test_online(self):
        for text, what in (("Search online.", ""), ("And online?", ""), ("Yes, search online.", ""), ("Search online for TDZ in tomatoes", "TDZ in tomatoes"),
                           ("Search for internal ribosome entry sites", "internal ribosome entry sites"),
                           ("Look up internal standards for qPCR", "internal standards for qPCR"), ("Look up offline reading apps", "offline reading apps")):
            with self.subTest(text):
                self.assertEqual(commands.parse(text), commands.Command("lookup", text=what))

    def test_neither(self):
        for text in ("How do plasmids replicate internally?", "Does this work offline?", "Where can I buy agarose locally?",
                     "Look at the discussion on Reddit about Claude", "What's online?"):
            with self.subTest(text):
                self.assertIsNone(commands.parse(text))
        self.assertEqual(commands.parse("Check your memory").kind, "memory")


if __name__ == "__main__":
    unittest.main()


class WhichDays(unittest.TestCase):
    """"What did I do yesterday?": which days that is (own.days_meant). Wednesday 16 December 2026."""

    def days(self, question):
        got = own.days_meant(question, date(2026, 12, 16))
        return got and (f"{got[0]}", f"{got[1]}")

    def test_the_ones_they_mean(self):
        for question, days in (("what did I do yesterday?", ("2026-12-15", "2026-12-15")),
                               ("what did I say on Monday?", ("2026-12-14", "2026-12-14")),
                               ("what did we talk about last week?", ("2026-12-07", "2026-12-15")),
                               ("what was I doing this week?", ("2026-12-14", "2026-12-16")),
                               ("what did I try two weeks ago?", ("2026-11-29", "2026-12-05")),
                               ("what did I do last month?", ("2026-11-01", "2026-11-30")),
                               ("what did I ask the other day?", ("2026-12-09", "2026-12-15"))):
            with self.subTest(question):
                self.assertEqual(self.days(question), days)

    def test_and_when_they_mean_no_day_at_all(self):
        for question in ("what did I try on tomato?", "what day is it?", "how many days does it take?",
                         "set a timer for two weeks", "what came of the GUS assay?"):
            self.assertIsNone(self.days(question), question)


class WhatWasSaidThen(unittest.TestCase):
    """A question about a day, with nothing else in it: that day, not the words of the question."""

    DAYS = {"2026-12-15": [*((f"1{i}:00", f"Thing number {i} about the tomatoes.", "Noted.") for i in range(9)),
                           ("19:00", "The gel ran at 120 volts.", "Okay.")],
            "2026-12-14": [("10:00", "Something else entirely, the day before.", "Okay.")]}

    def pages(self, question):
        real = own.days_meant
        with Record(self.DAYS), mock.patch.object(own, "days_meant", lambda q, today: real(q, date(2026, 12, 16))):
            return own.Own().talk_pages(question, [])

    def test_the_day_itself_comes_back(self):
        pages = self.pages("What did I do yesterday?")
        self.assertEqual([p.title for p in pages], ["what was said on 2026-12-15"])
        self.assertIn("Thing number 0", pages[0].text)
        self.assertIn("Thing number 8", pages[0].text, "spread over the day, not only its start")
        self.assertNotIn("the day before", pages[0].text)

    def test_a_day_with_a_subject_keeps_to_that_subject(self):
        pages = self.pages("What did I say about the gel yesterday?")
        self.assertIn("120 volts", " ".join(p.text for p in pages))
        self.assertNotIn("Thing number", " ".join(p.text for p in pages), "'yesterday' isn't the subject")

    def test_a_day_with_nothing_in_it(self):
        self.assertEqual(self.pages("What did I do on Sunday?"), [])


class ThinkingHard(test_lookup.Lookups):
    """"Think hard about ...": everything of theirs on it, a minute of the box, and nothing online."""

    async def brain(self, *scripts, notes=COLUMNS):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "2026").mkdir()
        (root / "2026" / "2026-12-09.md").write_text(notes, encoding="utf-8")
        await self.start(*scripts)
        self.brain.own = own.Own(vault_url=None, notebook_root=root)
        self.addAsyncCleanup(self.brain.own.close)
        return self.brain

    async def test_their_notes_go_in_and_nothing_goes_out(self):
        brain = await self.brain(["I think the shortest column is the one to repeat.", " Run it twice before you judge it."])
        convo = Conversation()
        said = [line async for line in brain.think(convo, "Think hard about which column to use.", "which column to use")]
        self.assertEqual(said[0], LOOKING_HERE["think"])
        self.assertIn("shortest column", " ".join(said[1:]))
        self.assertEqual(self.web.asked, [], "nothing of theirs ever reaches the web")
        self.assertIn("1100 psi", self.prompt(), "their notebook went in")
        self.assertTrue(self.bridge.requests[-1]["think"], "the box was asked to think first")
        self.assertEqual(convo.messages[-2]["own"], "think")

    async def test_the_pages_are_dropped_once_it_has_answered(self):
        brain = await self.brain(["A thought-out answer."])
        convo = Conversation()
        async for _ in brain.think(convo, "Think hard about the columns.", "the columns"):
            pass
        self.assertNotIn("1100 psi", json.dumps(convo.messages), "13,000 tokens are not carried into the next question")

    async def test_thinking_for_too_long_still_gets_an_answer(self):
        brain = await self.brain([("think", "Weighing it up. " * 400)], ["The answer anyway."])
        with mock.patch.object(tiiny_brain, "THINK_S", 0.0):
            said = [line async for line in brain.think(Conversation(), "Think hard.", "the columns")]
        self.assertEqual(said[-1], "The answer anyway.")
        self.assertIn("Weighing it up.", self.prompt(), "asked again with what it had thought")

    async def test_with_nothing_of_theirs_it_says_so_in_the_prompt(self):
        brain = await self.brain(["Nothing of yours on it, but here's what I think."], notes="Ordered tips.")
        said = [line async for line in brain.think(Conversation(), "Think hard about yeast.", "yeast")]
        self.assertIn(tiiny_brain.DEEP_NOTHING, self.prompt())
        self.assertEqual(said[-1], "Nothing of yours on it, but here's what I think.")

    async def test_a_subject_of_its_own_is_not_mixed_with_the_question_before(self):
        """(It stood in a class that doesn't wait for its tests, and never ran, until 2026-12-22.)"""
        brain, about = await self.brain(["Silica, I think."], ["Tomato explants."], ["TDZ."]), []
        for what in ("whether to use agarose or silica", ""):
            convo = Conversation()
            convo.messages += [{"role": "user", "content": "What have I tried on tomato?"},
                               {"role": "assistant", "content": "TDZ and BAP."}]
            with mock.patch.object(brain.own, "everything_about", side_effect=lambda a, talk: about.append(a) or ""):
                async for _ in brain.think(convo, f"Think hard about {what or 'that'}.", what):
                    pass
        self.assertEqual(about[0], "whether to use agarose or silica")
        self.assertIn("What have I tried on tomato?", about[1], "pointing back: what was asked before is the subject")


class AskingForIt(unittest.TestCase):
    def test_think_hard(self):
        for text, what in (("Think hard about why my tomatoes won't root.", "why my tomatoes won't root"),
                           ("Why won't my tomatoes root? Think hard.", "Why won't my tomatoes root"),
                           ("Think really hard about this: should I use TDZ or BAP?", "should I use TDZ or BAP"),
                           ("Take your time and think about what to try next.", "what to try next"),
                           ("Give the tomato problem some serious thought.", "the tomato problem"),
                           ("Think hard.", ""), ("Think about it carefully.", "")):
            with self.subTest(text):
                self.assertEqual(commands.parse(text), commands.Command("think", text=what))

    def test_and_what_is_only_talk(self):
        for text in ("I think hard agar is better.", "I have to think hard about this.", "Don't think too hard about it.",
                     "We should think carefully about this.", "Think of a number.", "What do you think?"):
            self.assertNotEqual(getattr(commands.parse(text), "kind", None), "think", text)

    def test_what_they_did_before_is_searched_where_it_is(self):
        for text in ("What have I tried on tomato?", "Have I ever tried TDZ?", "What came of the GUS assay?",
                     "How did the GUS assay go?", "What did I learn about kanamycin?", "Which hormones was I comparing?",
                     "What do you remember about the centrifuge?", "What did I do yesterday?", "What was I reading about last week?"):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.text), ("lookup_own", text), text)
                self.assertEqual(commands.place_of_theirs(text), "history")

    def test_and_what_is_not_about_their_own_past(self):
        for text in ("What happened to the Titanic?", "What did I do wrong with the gel?", "Did my timer go off?",
                     "What have people tried on tomatoes?", "What should I try next on tomato?", "How many steps have I done?",
                     "What do you know about tomatoes?", "Which timer was I using?", "How did the moon form?"):
            self.assertNotEqual(getattr(commands.parse(text), "kind", None), "lookup_own", text)


class TwoPasses(test_lookup.Lookups):
    """Their notebook answers at once and their files are added when the box comes back
    (own.in_two_passes, tiiny_brain._first_here_then_the_files, 2026-12-18).

    The rule these exist for: Puck never says it couldn't find something in their files while those
    files are still being read. Waiting for the box was 4 to 7 seconds of the silence after "search
    internally"; skipping it was worse, and was reverted the same night.
    """

    # Their notebook says what they used; the reference protocol in their vault says something else.
    # That is the ordinary shape of it: the vault holds the documents for what the notebook talks about.
    NOTES = """# Lab notebook: Wednesday 9 December 2026

## 17:55

Spectinomycin selection on the orchid plates tonight, 50 ug/mL, shortest column, 1100 psi.
"""
    FILES = [{"source": "floral-dip.md", "text": "Spectinomycin selection plates: 25 ug/mL."}]

    async def start_two(self, *scripts, notes=None, files=None, slow=0.0, status=200):
        await self.start(*scripts)
        self.vault_asked, self.vault_back = [], None

        async def handler(request):
            self.vault_asked.append(await request.json())
            if slow:
                await asyncio.sleep(slow)
            self.vault_back = time.monotonic()
            if status != 200:
                return web.json_response({"error": "the box is locked"}, status=status)
            return web.json_response({"results": self.FILES if files is None else files})

        app = web.Application()
        app.router.add_post("/tiiny/vault", handler)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "2026").mkdir()
        if (notes := self.NOTES if notes is None else notes):
            (root / "2026" / "2026-12-09.md").write_text(notes, encoding="utf-8")
        self.brain.own = own.Own(vault_url=str(server.make_url("/tiiny/vault")), notebook_root=root)
        self.addAsyncCleanup(self.brain.own.close)
        self.started = time.monotonic()

    async def search_own(self, text="search my notes for the spectinomycin", query="spectinomycin"):
        """What was said, and when each of it was said."""
        said, when = [], []
        async for line in self.brain.look_up_own(self.convo, text, query):
            said.append(line)
            when.append(time.monotonic())
        self.said, self.when = said, when
        return said

    # ── the point of it: the first word doesn't wait for the box ──

    async def test_their_notebook_answers_before_their_files_have_been_read(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter, the shortest column."], ["Nothing to add."], slow=0.4)
        await self.search_own()
        self.assertEqual(self.said[:2], [HERE, "Your notes say 50 micrograms per milliliter, the shortest column."])
        self.assertLess(self.when[1], self.vault_back, "the answer waited for the box's vault")
        self.assertEqual(len(self.vault_asked), 1, "the vault must still be asked, every time")

    async def test_the_vault_is_asked_before_the_notebook_is_even_read(self):
        """It is the slow one, so it starts first and the disk is read while it works."""
        await self.start_two(["Your notes say the shortest column."], ["Nothing to add."])
        await self.search_own()
        self.assertEqual(self.vault_asked, [{"question": "spectinomycin", "top_k": own.VAULT_HITS}])

    async def test_what_their_files_say_is_added_as_its_own_sentence(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter."],
                             ["Your floral-dip file says 25 micrograms per milliliter for selection plates."])
        said = await self.search_own()
        self.assertEqual(said, [HERE, "Your notes say 50 micrograms per milliliter.",
                                "Your floral-dip file says 25 micrograms per milliliter for selection plates."])
        self.assertIn("Spectinomycin selection plates: 25 ug/mL.", self.prompt())
        self.assertIn("You have just told them:", self.prompt())
        self.assertIn("Your notes say 50 micrograms per milliliter.", self.prompt())

    async def test_what_their_files_say_comes_without_its_working(self):
        """Behind the note (handback.briefing) it may mark a line as its working, or as words for Puck: neither is for them."""
        for wrote, added in (("THINK: the file has 25\nYour files say 25 micrograms per milliliter.", ["Your files say 25 micrograms per milliliter."]),
                             ("PUCK: what time is it", [])):
            await self.start_two(["Your notes say 50 micrograms per milliliter."], [wrote])
            self.convo.briefing = handback.briefing()
            self.assertEqual(await self.search_own(), [HERE, "Your notes say 50 micrograms per milliliter.", *added])

    async def test_pass_two_reads_nothing_but_the_files(self):
        """Its prompt is pass one's with one turn added, so the box reads only what is new: a prompt
        that begins differently is read from the first token (1,068 tokens, 2026-12-18)."""
        await self.start_two(["Your notes say 50 micrograms per milliliter."], ["Your files say 25 micrograms per milliliter."])
        await self.search_own()
        first = [m["content"] for m in self.bridge.requests[0]["messages"]]
        second = [m["content"] for m in self.bridge.requests[1]["messages"]]
        self.assertEqual(second[:len(first)], first, "pass two began differently: the box re-read it all")
        self.assertEqual(len(second), len(first) + 2)   # ...the answer it gave, and the files

    # ── and the thing that must never happen ──

    async def test_their_files_are_never_denied_while_they_are_still_being_read(self):
        """The hole this closes: gating the vault made Puck say "I couldn't find that in your files"
        with the answer sitting in a file, unread (12 of 12 realistic questions, 2026-12-18). Pass one
        may not deny: it holds its denial back and the files answer."""
        await self.start_two(["Nothing in your notes about that."],
                             ["Your floral-dip file says 25 micrograms per milliliter."])
        said = await self.search_own()
        self.assertEqual(said, [HERE, "Your floral-dip file says 25 micrograms per milliliter."])
        self.assertNotIn("Nothing in your notes about that.", said)
        for line in said:
            self.assertNotIn("couldn't find", line)

    async def test_a_denial_that_also_answers_is_spoken(self):
        """"Your notes don't have the psi, but they do have 1100 on the 9th" denies and then answers."""
        await self.start_two(["Your notes don't have that exactly, but they do say 50 micrograms per milliliter."],
                             ["Nothing to add."])
        said = await self.search_own()
        self.assertEqual(said[1], "Your notes don't have that exactly, but they do say 50 micrograms per milliliter.")

    async def test_an_answer_followed_by_a_denial_is_added_to_not_answered_again(self):
        """Pass one answered and then said it had nothing more: that is an answer, so the files are
        added to it. (Reading it the other way, Puck answered the whole question twice over.)"""
        await self.start_two(["Your notes say 50 micrograms per milliliter.",
                              " Nothing else in your notes about it."],
                             ["Your files say 25 micrograms per milliliter."])
        said = await self.search_own()
        self.assertEqual(said, [HERE, "Your notes say 50 micrograms per milliliter.",
                                "Your files say 25 micrograms per milliliter."])

    async def test_pucks_own_stand_in_for_a_denial_is_held_back_too(self):
        """Not only the model's words: when nothing it wrote could be spoken, Puck says so itself, and
        that sentence is just as untrue while their files are being read."""
        await self.start_two([tiiny_brain.SEARCHED_NO_ANSWER],
                             ["Your files say 25 micrograms per milliliter."])
        said = await self.search_own()
        self.assertEqual(said, [HERE, "Your files say 25 micrograms per milliliter."])

    async def test_with_nothing_anywhere_the_honest_sentence_comes_once(self):
        await self.start_two(["Nothing in your notes about that."], files=[])
        said = await self.search_own()
        self.assertEqual(said, [HERE, NOT_IN_NOTES + OR_ONLINE])

    async def test_the_held_denial_is_not_remembered_as_an_answer(self):
        await self.start_two(["Nothing in your notes about that."],
                             ["Your floral-dip file says 25 micrograms per milliliter."])
        await self.search_own()
        self.assertEqual(self.convo.messages[-1]["content"],
                         "Your floral-dip file says 25 micrograms per milliliter.")
        self.assertEqual([m["role"] for m in self.convo.messages], ["user", "assistant"])

    # ── what may be said off a file ──

    async def test_a_number_only_their_files_have_is_spoken(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter."], ["Your files say 25 micrograms per milliliter."])
        said = await self.search_own()
        self.assertEqual(said[-1], "Your files say 25 micrograms per milliliter.")

    async def test_a_number_in_neither_place_is_not_spoken(self):
        """The same rule as every other answer, over what the model was shown in this pass: their
        notebook says 50, their file says 25, and 75 was in nobody's hand (a_number_nobody_gave)."""
        await self.start_two(["Your notes say 50 micrograms per milliliter."],
                             ["Your files say 75 micrograms per milliliter."])
        with self.assertLogs("puck_server.tiiny_brain", "WARNING"):
            said = await self.search_own()
        self.assertEqual(said, [HERE, "Your notes say 50 micrograms per milliliter."])

    async def test_nothing_to_add_is_not_spoken(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter."], ["Nothing to add."])
        self.assertEqual(await self.search_own(), [HERE, "Your notes say 50 micrograms per milliliter."])

    async def test_nor_is_a_paraphrase_of_it(self):
        for excuse in ("The files add nothing new.", "Nothing further here.",
                       "They repeat what you told them.", "Nothing more to add.",
                       "Nothing in your files about that.", "I couldn't find anything else."):
            with self.subTest(excuse):
                await self.start_two(["Your notes say 50 micrograms per milliliter."], [excuse])
                self.assertEqual(await self.search_own(), [HERE, "Your notes say 50 micrograms per milliliter."])

    async def test_the_files_may_not_start_a_web_search(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter."], ["SEARCH: spectinomycin selection concentration"])
        with self.assertLogs("puck_server.tiiny_brain", "INFO"):
            said = await self.search_own()
        self.assertEqual(said, [HERE, "Your notes say 50 micrograms per milliliter."])
        self.assertEqual(self.web.asked, [])

    async def test_at_most_two_sentences_are_added(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter."],
                             ["Your files say 25 micrograms per milliliter.", " And it is on page two.",
                              " And the plates keep a month.", " And so on."])
        said = await self.search_own()
        self.assertEqual(len(said), 4, said)   # the announcement, the answer, and two

    # ── when the box is slow, broken or interrupted ──

    async def test_a_sentence_that_lands_too_late_is_not_spoken(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter."], ["Your files say 25 micrograms per milliliter."], slow=0.6)
        with mock.patch.object(tiiny_brain, "FILES_AFTER_S", 0.2), \
                self.assertLogs("puck_server.tiiny_brain", "WARNING") as logs:
            said = await self.search_own()
        self.assertEqual(said, [HERE, "Your notes say 50 micrograms per milliliter."])
        # They asked Puck to look in their files and it couldn't wait: the nightly report says so
        # (test_review.NewGuards).
        self.assertTrue(any("their files hadn't come back" in line for line in logs.output))

    async def test_but_with_nothing_said_yet_the_box_is_waited_for(self):
        """Nothing has been spoken, so there is nothing else to wait for: the vault gets its own timeout,
        exactly as it did before there were two passes."""
        await self.start_two(["Nothing in your notes about that."],
                             ["Your files say 25 micrograms per milliliter."], slow=0.4)
        with mock.patch.object(tiiny_brain, "FILES_AFTER_S", 0.1):
            said = await self.search_own()
        self.assertEqual(said, [HERE, "Your files say 25 micrograms per milliliter."])

    async def test_a_box_that_fails_costs_nothing_but_the_files(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter."], status=502)
        with self.assertLogs("puck_server.own", "WARNING"):
            said = await self.search_own()
        self.assertEqual(said, [HERE, "Your notes say 50 micrograms per milliliter."])

    async def test_stopping_half_way_lets_go_of_the_box(self):
        await self.start_two(["Your notes say 50 micrograms per milliliter."], ["Your files say 25 micrograms per milliliter."], slow=5.0)
        tasks = []
        real = own.Own.in_two_passes

        async def watched(mine, *a, **kw):
            pages, asking = await real(mine, *a, **kw)
            tasks.append(asking)
            return pages, asking

        with mock.patch.object(own.Own, "in_two_passes", watched):
            answering = self.brain.look_up_own(self.convo, "search my notes for the spectinomycin", "spectinomycin")
            said = [await anext(answering), await anext(answering)]
            await answering.aclose()
        await asyncio.sleep(0.05)   # cancel() asks; the task still has to come round to it
        self.assertEqual(said, [HERE, "Your notes say 50 micrograms per milliliter."])
        self.assertTrue(tasks and tasks[0].cancelled(), "the vault was left running")

    async def test_what_their_files_say_never_becomes_a_web_search(self):
        """Their files are an attribute of the question (`found`), never a message, so nothing out of
        them is in `their_words` and nothing out of them can be sent to a search engine."""
        await self.start_two(["Your notes say 50 micrograms per milliliter."],
                             ["Your floral-dip file says 25 micrograms per milliliter."],
                             ["SEARCH: spectinomycin selection plates 25 ug/mL floral dip"])
        await self.search_own()
        said = await self.ask("And what does everyone else use?")
        self.assertNotIn("floral-dip", " ".join(self.web.asked))
        self.assertNotIn("25", " ".join(self.web.asked))
        for text in (self.convo.their_words(), " ".join(self.web.asked)):
            self.assertNotIn("Spectinomycin selection plates", text)
        self.assertTrue(said)

    # ── and the places that have no vault to wait for ──

    async def test_our_conversations_are_one_pass_because_nothing_there_is_slow(self):
        await self.start_two(["I told you about the columns on the 9th."])
        self.convo.messages += [{"role": "user", "content": "I'm on the shortest column."},
                                {"role": "assistant", "content": "Noted."}]
        said = [s async for s in self.brain.look_up_own(self.convo, "search our conversations for the columns", "columns")]
        self.assertEqual(said[0], LOOKING_HERE["talks"])
        self.assertEqual(self.vault_asked, [], "the vault has nothing to do with our conversations")
        self.assertEqual(len(self.bridge.requests), 1, "a second pass with no files to add")


class ASummaryOfTheirOwnEntry(unittest.TestCase):
    """"Can you summarize the last lab entry?" asks about their notebook, and nothing in it may be
    sent to a search engine (2026-12-18).

    What this closes: replaying a real entry four times, one run answered "Searching online." and read
    out a supplier's page on a reagent the entry named -- a question about their own entry, answered
    off the web, searched for with words out of that entry. The openers in `_ASKS_THEIR_OWN` want
    what/which/is/are, so "Can you summarize..." matched nothing at all.
    """

    def test_asking_for_their_entry_is_theirs(self):
        for text in ("Can you summarize the last lab entry?", "Summarise my last lab entry.",
                     "Read my latest note back to me.", "What was in the last lab entry?",
                     "summarize my entry", "go over the lab entry again",
                     "Can you recap the previous note?"):
            with self.subTest(text):
                self.assertTrue(commands.about_their_own_things(text), text)

    def test_and_what_is_not_about_an_entry_of_theirs(self):
        for text in ("How do people keep lab notes?", "Summarize the French Revolution.",
                     "How do I make an entry in a logbook?", "What happened to the Titanic?",
                     "What's the entry fee for the conference?"):
            with self.subTest(text):
                self.assertFalse(commands.about_their_own_things(text), text)
