"""What they ask about their own work, and what is in their notebook. Found on 2026-12-22 by asking the real model 21
such questions, with a made-up notebook that had the answer to 17 of them: two were answered out of it."""

import ast
import datetime
import itertools
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src"), str(HERE)]

import quick
import test_lookup
import test_machines
from puck_server import beside, commands, forget, lookup, machines, memory, own, quickparse, tiiny_brain
from puck_server.lookup import Page, brief

LOOKED = tiiny_brain.LOOKING_HERE["history"]
NOTHING = tiiny_brain.NOT_HERE["history"]


class WhatTheyDid(unittest.TestCase):
    def taken(self, text: str) -> bool:
        cmd = commands.parse(text)
        return cmd is not None and cmd.kind == "lookup_own" and commands.place_of_theirs(text) == "history"

    def test_what_they_did_and_what_came_of_it_is_looked_for_in_their_notebook(self):
        for text in ("When was the contamination on the tomato plates?", "How strong was my QR17 miniprep?",
                     "When did I infiltrate the benthamiana?", "What voltage did I run the gel at?",
                     "Which plate got contaminated?", "How long ago did I start the tomato transformation?",
                     "What OD did we use for the tomato cotyledons?", "Did the digest work?",
                     "How much timentin is in the selection plates?", "What was in the selection medium?",
                     "What kanamycin concentration are my explants on?", "How many plants did I infiltrate?",
                     "What was the concentration of the pMDC32 miniprep?", "How much DNA did the miniprep give?",
                     "How old are my tomato seedlings?", "When did I last autoclave tips?", "When did we pour the plates?",
                     "Did I add the kanamycin?", "Where did I put the glycerol stocks?", "Where are my glycerol stocks?",
                     "When was the last time I subcultured the calli?", "Were the plates contaminated?",
                     "What happened to the plates?", "Who did I give the plasmid to?", "How did I sterilize the seeds?",
                     "Hey Puck, what primers did I order?", "When were the seeds sown?", "Which colony had the insert?",
                     "What temperature did I set the water bath to?", "What did I weigh out this morning?",
                     "What was on plate 3?", "When was plate 3 poured?", "What happened to tube B?",
                     "Where's plate 12?"):
            with self.subTest(text):
                self.assertTrue(self.taken(text))

    def test_asked_nicely_too(self):
        for text in ("Can you tell me when I infiltrated the benthamiana?", "Could you tell me when I poured the plates?",
                     "Do you remember which primers I ordered?", "Do you know what I did yesterday?",
                     "Remind me what voltage I used for the gel."):
            with self.subTest(text):
                self.assertTrue(self.taken(text))

    def test_but_not_what_anybody_could_ask(self):
        for text in ("When was PCR invented?", "How long do I boil the agarose?", "How do I store competent cells?",
                     "How strong should kanamycin be for selecting tomato?", "What's the difference between GV3101 and EHA105?",
                     "When did we land on the moon?", "When did we first go to space?", "Which gel is best for small fragments?",
                     "When was the first PCR done?", "When was the tomato genome sequenced?", "What is in LB medium?",
                     "Which medium is used for tomato transformation?", "What chip is in the plate reader?",
                     "Why are my explants browning?", "What did Watson and Crick discover?", "What year was the experiment done?",
                     "Do you know how much NaCl I need for 500 mL of 1 M?", "Do you know what I mean?", "Did I miss anything?"):
            with self.subTest(text):
                self.assertFalse(self.taken(text))

    def test_nor_what_is_puck_s_to_answer(self):
        for text in ("What did I just say?", "What did I ask you?", "Did I wake you?", "What did I do wrong with the gel?",
                     "Did I get that right?", "What was my last question?", "What was my heart rate this morning?",
                     "How long is left on the gel timer?", "Did I set a timer?", "Which timer was I using?"):
            with self.subTest(text):
                self.assertFalse(self.taken(text))

    def test_a_question_that_points_back_is_left_to_the_conversation_to_explain(self):
        self.assertEqual(commands.parse("How strong was my prep of it?"), commands.Command("lookup_own", text=""))
        for text in ("What did I weigh out this morning?", "How many colonies did I pick this week?"):
            self.assertEqual(commands.parse(text), commands.Command("lookup_own", text=text), "\"this\" says when")

    def test_a_plate_with_a_number_is_one_of_theirs(self):
        """"Who threw out plate 3?" was looked for on the web, as "lab bench plate 3 discarded who"."""
        for text in ("Who threw out plate 3?", "Is sample 12 any good?", "Did tube B leak?", "How tall is line 4b?"):
            self.assertTrue(commands.may_be_theirs(text), text)
        for text in ("Is a plate a dish?", "Is it safe to plate 3 mL?", "Do you plant 3 seeds in a pot?",
                     "Is gel 2 mm deep fine?", "What is a plate reader?", "Who sells tube racks?"):
            self.assertFalse(commands.may_be_theirs(text), text)

    def test_and_a_long_one_takes_no_time(self):
        for text in ("plate 3 " * 2000, "who " + "plate number " * 2000,
                     "what " + "a-b " * 3000, "what was the " + "x " * 3000, "how much " + "is " * 3000,
                     "tell me what " + "i ed " * 2000, "when was the " + "the of " * 2000, "did my " + "a " * 4000):
            with self.subTest(text[:20]):
                with quick.at_most(0.5):
                    commands.about_before(text)
                    commands.may_be_theirs(text)


class Asked(quick.Case):
    """The model that answers has seen the bench file and the end of the conversation, never the notebook."""

    ask, prompt = test_lookup.Lookups.ask, test_lookup.Lookups.prompt
    NOTES = ("Started the tomato transformation with EHA105, OD 0.4.\n\nPlate 3 of the tomato has contamination, a white fuzz. "
             "Threw it out.")

    async def start(self, *scripts, notes=NOTES, **more):
        await test_lookup.Lookups.start(self, *scripts, **more)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        day = datetime.date.today() - datetime.timedelta(days=8)
        (root / f"{day:%Y}").mkdir()
        (root / f"{day:%Y}" / f"{day}.md").write_text(f"# Lab notebook: {day}\n\n## 10:02\n\n{notes}\n", encoding="utf-8")
        self.brain.own = own.Own(vault_url=None, notebook_root=root)
        self.addAsyncCleanup(self.brain.own.close)
        talk = mock.patch.object(own.memory, "past", return_value={})   # (nobody's own record)
        talk.start()
        self.addCleanup(talk.stop)

    async def test_no_record_of_it_is_said_only_after_a_look_in_their_notebook(self):
        for denial in ("I don't have a record of that. Want to tell me, so I remember?", "I can't see your plates from here.",
                       "I don't have that recorded.", "I have nothing on that in your notebook or our conversations.",
                       "I don't have a note about that.", "I don't have that in my notes.",
                       "I don't know who threw out plate 3.", "You haven't told me about that.",
                       "I can't see your lab results or equipment readings.", "There's no record of that."):
            with self.subTest(denial):
                await self.start([denial], ["Your notes say plate 3 had a white fuzz, and you threw it out."])
                self.assertEqual(await self.ask("Who threw out plate 3 of the tomato?"),
                                 [LOOKED, "Your notes say plate 3 had a white fuzz, and you threw it out."])
                self.assertIn("a white fuzz", self.prompt())
                self.assertEqual([m["content"] for m in self.convo.messages],
                                 ["Who threw out plate 3 of the tomato?",
                                  "Your notes say plate 3 had a white fuzz, and you threw it out."])
                self.assertEqual(self.web.asked, [])

    async def test_the_od_is_something_to_look_for(self):
        await self.start(["I don't have an OD reading in our conversation."], ["Your notes say it was 0.4."])
        self.assertEqual(await self.ask("What was the OD?"), [LOOKED, "Your notes say it was 0.4."])

    async def test_with_nothing_in_it_the_model_s_answer_stands_whole(self):
        await self.start(["I can't see your freezer. ", "Was it the box with the primers?"], notes="Ordered tips.")
        self.assertEqual(await self.ask("Is the enzyme cooler empty?"),
                         ["I can't see your freezer.", "Was it the box with the primers?"])
        self.assertEqual(len(self.bridge.requests), 1)

    async def test_and_if_the_answer_isn_t_in_it_that_is_what_puck_says(self):
        for again in (NOTHING, "I couldn't find that in your notes.", "SEARCH: plate reader price"):
            with self.subTest(again):
                await self.start(["I don't have a record of that."], [again])
                self.assertEqual(await self.ask("Who paid for the tomato plates?"), [LOOKED, NOTHING])
                self.assertEqual([m["content"] for m in self.convo.messages], ["Who paid for the tomato plates?", NOTHING])
                self.assertNotIn("own", self.convo.messages[0])
                self.assertEqual(self.web.asked, [])

    async def test_their_notes_come_before_the_web(self):
        await self.start(["SEARCH: tomato plate contamination date"], ["Your notes say plate 3 had a white fuzz."])
        self.assertEqual(await self.ask("When did plate 3 get contaminated, the tomato one of ours?"),
                         [LOOKED, "Your notes say plate 3 had a white fuzz."])
        self.assertEqual(self.web.asked, [])

    async def test_and_the_web_after_them(self):
        page = [Page("phytotechlab.com", "Timentin", "Timentin is used at 100 milligrams per liter in plant tissue culture.")]
        await self.start(["SEARCH: timentin concentration tomato plates"], [NOTHING],
                         ["PhytoTechnology uses 100 milligrams per liter."], pages=page)
        self.assertEqual(await self.ask("How much timentin was on our tomato plates?"),
                         [LOOKED, tiiny_brain.LOOKING, "PhytoTechnology uses 100 milligrams per liter."])
        self.assertEqual(self.web.asked, ["timentin concentration tomato plates"])
        self.assertNotIn("own", self.convo.messages[0], "what the web said may go in a later search")

    async def test_but_what_isn_t_about_their_work_goes_to_the_web_at_once(self):
        for text in ("When was the first tomato transformation published?", "Who won the tomato festival?",
                     "How much kanamycin should I use for tomato?"):
            with self.subTest(text):
                await self.start(["SEARCH: something online"], ["It says so."])
                self.assertEqual((await self.ask(text))[0], tiiny_brain.LOOKING)

    async def test_and_a_denial_with_an_answer_in_it_or_to_a_call_for_advice_is_said(self):
        for text, answer in (("What makes the tomato plates smell?",
                              "I can't see your plates, but a sweet smell usually means bacteria."),
                             ("What should I do with plate 3 of the tomato?", "I can't see your plates from here."),
                             ("What do you think of plate 3 of the tomato?", "I can't see your plates from here.")):
            with self.subTest(text):
                await self.start([answer])
                self.assertEqual(" ".join(await self.ask(text)), answer)
                self.assertEqual(len(self.bridge.requests), 1)


class AllTheDaysTheyAskAbout(unittest.TestCase):
    """"What did I do last week?" was answered out of its two newest days: Monday's transformation was left out."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.own = own.Own(vault_url=None, notebook_root=self.root)
        today = mock.patch.object(own, "date", mock.Mock(wraps=datetime.date, today=lambda: datetime.date(2026, 12, 22)))
        today.start()
        self.addCleanup(today.stop)

    def day(self, on: str, *entries: str) -> None:
        folder = self.root / on[:4]
        folder.mkdir(exist_ok=True)
        (folder / f"{on}.md").write_text(f"# Lab notebook: {on}\n" + "".join(
            f"\n## {9 + i // 6:02d}:{i % 6}0\n\n{text}\n" for i, text in enumerate(entries)), encoding="utf-8")

    def shown(self, question: str) -> str:
        """What the model reads of the notebook for it."""
        pages = self.own.notebook_pages(own.subject(question) or question, said=question, further=False)
        return brief(pages, own.without_when(question))

    def test_a_week_is_all_of_its_days(self):
        self.day("2026-12-02", "Pseudomonas in the incubator.")
        self.day("2026-12-14", "Started the tomato transformation.")
        self.day("2026-12-16", "Miniprep of QR17, 312 nanograms per microliter.")
        self.day("2026-12-18", "Ordered kanamycin.", "Poured forty plates.")
        self.day("2026-12-21", "Infiltrated twelve benthamiana.")
        for question in ("What did I do last week?", "What experiments did I run last week?", "What have I done in the last ten days?"):
            with self.subTest(question):
                shown = self.shown(question)
                for what in ("tomato transformation", "QR17", "kanamycin", "forty plates", "benthamiana"):
                    self.assertIn(what, shown)
                self.assertNotIn("Pseudomonas", shown)
        self.assertIn("Pseudomonas", self.shown("What did I do this month?"))

    def test_a_day_is_all_of_its_entries(self):
        self.day("2026-12-21", *(f"Entry number {i} is about sample S{i:02d}. " + "It went as it did the last time. " * 8
                                 for i in range(12)))
        shown = self.shown("What did I do yesterday?")
        self.assertEqual([i for i in range(12) if f"S{i:02d}" not in shown], [])

    def test_a_month_is_some_of_every_week_and_says_so(self):
        for day in range(1, 31):
            self.day(f"2026-11-{day:02d}", *(f"On day {day} the culture {'was ' * 30} fine." for _ in range(6)),
                     *(["The begonia explant bloomed."] if day == 17 else []))
        shown = self.shown("What did I do last month?")
        self.assertRegex(shown, r"of the 181 entries\)")
        self.assertLessEqual(len(shown), own.DAYS_ROOM + 400)
        for week in (range(1, 8), range(8, 15), range(15, 22), range(22, 31)):
            self.assertTrue(any(f"2026-11-{day:02d}" in shown for day in week), week)
        self.assertIn("The begonia explant bloomed.", self.shown("What did I do with the begonia last month?"))

    def test_what_a_question_is_about_is_read_whole(self):
        self.day("2026-12-15", *["Watered everything. " * 30] * 5, "The gel. " + "It was a long one. " * 40 + "It ran at 120 volts.")
        self.day("2026-12-16", *["Cleaned the hood. " * 30] * 6)
        self.assertIn("120 volts", self.shown("What voltage did I run the gel at last week?"))

    def test_a_day_written_by_hand_without_headings_is_read_too(self):
        self.day("2026-12-16", "Miniprep of QR17.")
        (self.root / "2026" / "2026-12-17.md").write_text("# Thursday\n\nSubcultured the calli.\n", encoding="utf-8")
        self.assertIn("Subcultured the calli.", self.shown("What did I do last week?"))

    def test_but_one_day_and_something_in_it_is_the_part_of_the_day_it_is_in(self):
        self.day("2026-12-21", *["Watered everything. " * 30] * 5, "The gel ran at 120 volts.")
        shown = self.shown("What voltage did I run the gel at yesterday?")
        self.assertIn("120 volts", shown)
        self.assertLess(len(shown), 800)


class InWhateverForm(unittest.TestCase):
    """"How many plants did I infiltrate?" found nothing in "Infiltrated four benthamiana", and "What was the OD
    yesterday?" had no word in it that was looked for: OD has two letters."""

    ENTRIES = {1: "Infiltrated four benthamiana with GV3101 QR17 at OD 0.5, two leaves each.",
               3: "Poured twelve plates of selection medium, pH 5.8, 50 kan.", 5: "Froze eight tubes of competent cells.",
               9: "Transformed EHA105 with pMDC32. Ligation went overnight at 16 C.", 12: "Dried the seeds and planted two trays."}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for ago, text in self.ENTRIES.items():
            day = datetime.date.today() - datetime.timedelta(days=ago)
            (Path(tmp.name) / f"{day:%Y}").mkdir(exist_ok=True)
            (Path(tmp.name) / f"{day:%Y}" / f"{day}.md").write_text(f"# Lab notebook: {day}\n\n## 10:02\n\n{text}\n")
        self.own = own.Own(None, Path(tmp.name))

    def test_a_word_is_found_in_another_form(self):
        for asked, ago in (("How many plants did I infiltrate?", 1), ("What was the OD yesterday?", 1), ("What was the OD?", 1),
                           ("When was the infiltration?", 1), ("How many leaves did I infiltrate per plant?", 1),
                           ("When did I pour the plates?", 3), ("What was the pH of the selection media?", 3),
                           ("How many tubes did I freeze?", 5), ("Which plasmid did I use for the transformation?", 9),
                           ("How long did I ligate?", 9), ("When did I dry the seeds?", 12), ("What did I plant?", 12)):
            with self.subTest(asked):
                self.assertTrue(own.says_what_about(asked))
                pages = self.own.notebook_pages(asked, said=asked)
                self.assertIn(self.ENTRIES[ago], pages[0].text if pages else "")
                self.assertIn(self.ENTRIES[ago], brief(pages, asked))

    def test_words_that_only_look_alike_are_not_one(self):
        for group in ("plant planted plants planting", "infiltrate infiltrated infiltration infiltrating", "time times timed timing",
                      "ligate ligated ligation ligations", "mix mixes mixed mixing", "assay assays assayed", "run ran running runs",
                      "apply applied applying", "box boxes", "colony colonies", "leaf leaves", "medium media", "bacteria bacterium",
                      "measure measured measurement", "treat treated treatment", "dilute diluted dilution", "tomato tomatoes",
                      *self.PLURALS):
            roots = {lookup.root(k) for w in group.split() for k in lookup.keywords(w)}
            self.assertEqual(len(roots), 1, (group, roots))
        for pair in ("plan plant", "cat cation", "pig pigment", "cell cellulose", "transform transfer", "ligand ligation", "rat rate",
                     "incubator incubation", "stain strain", "seed see", "elute elution"):
            one, other = pair.split()
            self.assertEqual(lookup.root(one) == lookup.root(other), pair == "elute elution", pair)

    # ("How many copies did I make?" found no "one copy", nor "the viruses" a note on "the virus")
    PLURALS = ("copy copies copied copying", "orchid orchids", "try tries tried trying", "vary varies varied varying", "body bodies",
               "virus viruses", "gas gases", "lens lenses", "nucleus nuclei", "locus loci", "genus genera", "matrix matrices",
               "index indices", "spectrum spectra", "serum sera", "mouse mice", "half halves", "shelf shelves", "larva larvae",
               "shake shook shaken shaking", "find found", "lose lost", "hold held", "draw drew drawn", "give gave given")

    def test_a_quick_look_lets_through_what_has_the_word_in_any_form(self):
        """What a note says of "timing the digest" was passed over when asked "What did I time?": there is no "time"
        in it."""
        for group in ("time timed timing timings", "save saving", "region regions", "move moving movement", *self.PLURALS):
            for asked, there in itertools.permutations(group.split(), 2):
                for word in lookup.keywords(asked):
                    self.assertTrue(lookup.may_have(word, f"about {there} again"), (asked, there))
        self.assertFalse(lookup.may_have("time", "about the gel again"))

    def test_a_year_of_notes_takes_no_time(self):
        lookup.root.cache_clear()
        text = " ".join(f"{w}{i % 97} {w}" for i, w in enumerate((" ".join(self.ENTRIES.values()) + " ").split() * 2000))
        with quick.at_most(2.0):
            lookup.shared({"infiltrate", "od", "plant"}, text)

    def test_what_is_new_is_no_question_to_a_notebook(self):
        for text in ("What's new in the transformation of begonias?", "What's the latest on the transformation of wheat?"):
            self.assertFalse(commands.may_be_theirs(text), text)
        self.assertTrue(commands.may_be_theirs("What was my latest OD reading?"))


class OnMyList(unittest.TestCase):
    def test_my_list_is_the_to_do_list(self):
        for text, cmd in (("Add email Tom about the primers to my list.", ("todo_add", "email Tom about the primers")),
                          ("Put tips on my list.", ("todo_add", "tips")), ("What's on my list?", ("todo_read", "")),
                          ("Add to my list: order tips.", ("todo_add", "order tips")),
                          ("Read me my list.", ("todo_read", "")), ("Take tips off my list.", ("todo_remove", "tips")),
                          ("Cross tips off my list.", ("todo_done", "tips")),
                          ("Check order tips off my to-do list.", ("todo_done", "order tips"))):
            with self.subTest(text):
                got = commands.parse(text)
                self.assertEqual((got.kind, got.text), cmd)

    def test_but_a_list_with_a_name_or_of_something_is_that_one(self):
        for text in ("What's on my plasmid list?", "What's on my list of primers?", "Is AB1234 on my strain list?",
                     "What's on my reading list?", "What's on my wish list?", "Add spectinomycin to the list."):
            with self.subTest(text):
                self.assertFalse((getattr(commands.parse(text), "kind", None) or "").startswith("todo_"))


class LookUpTheWeather(unittest.TestCase):
    """It went to a web search, whose pages say what the weather was when they were read."""

    def test_the_weather_looked_up_is_the_forecast(self):
        for text, place in (("Look up the weather in Boston tomorrow.", "Boston"), ("Can you look up tomorrow's weather?", ""),
                            ("Google the weather in Paris.", "Paris"), ("Search online for the weather in Boston.", "Boston")):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.place), ("weather", place))
        self.assertEqual(commands.parse("Look up the weather in Boston tomorrow."), commands.parse("What's the weather in Boston tomorrow?"))

    def test_but_what_only_has_the_word_in_it_is_looked_up(self):
        self.assertEqual(commands.parse("Look up the weather satellite images of hurricane Ian.").kind, "lookup")


TWO_PLATES = "Rooting plates: 10 mg/L.\nSelection plates: spectinomycin 25 mg/L."
TWO_NOTES = "Notes on begonia: BAP 1 mg/L\nNotes on orchid: BAP 2 mg/L"


class WhatStandsBeforeAColon(unittest.TestCase):
    """"Spectinomycin selection plates: 25 ug/mL": cut at the colon, the 25 stood beside nothing. With a 50 for other plates in
    the notebook, "your file says 25 for the selection plates" was not said; and "short column: 1100 psi, long column: 1500 psi"
    had the 1100 beside the long column (2026-12-22)."""

    PLATES = "Spectinomycin selection on the orchid plates tonight, 50 ug/mL, shortest column, 1100 psi.\n"
    COLUMNS = ("Short column: 1100 psi, long column: 1500 psi.", "Short column: 1100 psi; long column: 1500 psi.",
             "Short column: 1100 psi\nLong column: 1500 psi", "Short column 1100 psi, long column 1500 psi.")

    def test_is_what_the_number_is_of(self):
        for source, says in (
                (self.PLATES + "Spectinomycin selection plates: 25 ug/mL.",
                 ("Your floral-dip file says 25 micrograms per milliliter for selection plates.",)),
                *((text, ("The long column ran at 1500 psi.", "The short column ran at 1100 psi.", "The column ran at 1500 psi."))
                  for text in self.COLUMNS),
                ("Kanamycin: 50 ug/mL\nSpectinomycin: 25 ug/mL",
                 ("Your notes say 50 micrograms per milliliter of kanamycin.", "Spectinomycin is at 25 mg/L.")),
                ("At 14:05 the older ethanol was 0.819 g/mL, at 14:20 the fresh one 0.807 g/mL.",
                 ("The older ethanol was 0.819 g/mL.",))):
            for sentence in says:
                self.assertEqual(beside.moved_a_number(sentence, source), "", (sentence, source))

    def test_of_all_the_numbers_under_it(self):
        for source, says in (
                ("LB agar: 10 g tryptone, 5 g yeast extract, 10 g NaCl; 15 g agar per liter.",
                 ("LB agar takes 15 grams of agar per liter.", "Your LB has 5 grams of yeast extract.")),
                ("TAE 50X: 242 g Tris base\n57.1 mL acetic acid\n18.6 g EDTA",
                 ("TAE takes 242 grams of Tris base and 57.1 mL of acetic acid.",)),
                ("Ethanol: 0.807 g/mL for the fresh; 0.819 g/mL for the older.",
                 ("The older ethanol is 0.819 grams per milliliter.", "The fresh ethanol is 0.807 grams per milliliter.")),
                (TWO_PLATES, ("The rooting plates have 10 mg/L.", "The selection plates have 25 mg/L.",
                              "The selection plates have 25 milligrams per liter of spectinomycin.")),
                (TWO_PLATES.replace("\n", " "), ("The selection plates have 25 mg/L.",)),
                (TWO_NOTES, ("Your orchid notes say 2 milligrams per liter of BAP.",))):
            for sentence in says:
                self.assertEqual(beside.moved_a_number(sentence, source), "", (sentence, source))

    def test_and_put_on_another_it_is_noticed(self):
        for source, sentence in (
                *((text, wrong) for text in self.COLUMNS
                  for wrong in ("The short column ran at 1500 psi.", "The long column ran at 1100 psi.")),
                ("Kanamycin: 50 ug/mL\nSpectinomycin: 25 ug/mL", "Your notes say 25 mg/L of kanamycin."),
                ("Ethanol: 0.807 g/mL for the fresh; 0.819 g/mL for the older.", "The older ethanol is 0.807 g/mL."),
                ("TAE 50X: 242 g Tris base\n57.1 mL acetic acid\n18.6 g EDTA", "Your TAE has 242 grams of EDTA."),
                (TWO_PLATES, "The rooting plates have 25 mg/L."),
                (TWO_PLATES.replace("\n", " "), "The rooting plates have 25 mg/L."),
                ("Plate 1 (begonia): 5 mg/L\nPlate 2 (orchid): 7 mg/L", "The orchid plate had 5 mg/L."),
                ("Selection plates: spectinomycin 25 mg/L, kanamycin 50 mg/L", "The spectinomycin is at 50 mg/L.")):
            self.assertTrue(beside.moved_a_number(sentence, source), (sentence, source))


class HowMuchGoesIn(unittest.TestCase):
    """What was handed to the model, which may not work it out: plain ways to ask how much of a stock a reaction takes."""

    def each(self, *cases) -> None:
        for said, *want in cases:
            with self.subTest(said):
                found = quickparse.detect(said, several=True)
                args = found[1] if found else {}
                self.assertEqual([args.get(k) for k in ("stock", "volume", "volume_is", "say_for")][:len(want)], want)

    def test_a_reaction_s_buffer(self):
        self.each(("How much 5X buffer goes in a 20 microliter reaction?", 5, 20, None),
                  ("How much 10X buffer do I put in a 50 microliter PCR?", 10, 50, None),
                  ("How much 2X master mix do I use in a 25 microliter reaction?", 2, 25, None),
                  ("How much 5X buffer per 20 microliter reaction?", 5, 20, None),
                  ("I do my PCRs in 25 microliters. How much 2X master mix do I need?", 2, 25, None),
                  ("How much 50X TAE goes into 1 liter?", 50, 1, None))

    def test_of_several_reactions_the_answer_is_for_one_and_says_so(self):
        self.each(("I have 24 reactions of 25 microliters. How much 2X master mix do I need?", 2, 25, None, True),
                  ("I have 24 PCRs of 25 microliters each, how much 2X master mix do I need?", 2, 25, None, True),
                  ("How much 2X master mix for 24 25 µL reactions?", 2, 25, None, True),
                  ("I'm setting up eight 20 microliter reactions, how much 5X buffer is that?", 5, 20, None, True),
                  ("How much 5X buffer for ten 20 microliter ligations?", 5, 20, None, True))

    def test_dye_goes_on_top_of_a_reaction_that_is_done(self):
        """"How much 6X loading dye for a 25 microliter PCR?" was 4.17: that dye came out at 0.86X."""
        self.each(("How much 6X loading dye for a 25 microliter PCR?", 6, 25, "diluent"),
                  ("How much 6X loading dye goes in a 20 microliter digest?", 6, 20, "diluent"),
                  ("I have 4 digests of 20 microliters. How much 6X loading dye do I need?", 6, 20, "diluent", True),
                  ("How much 6X loading dye for a 30 microliter total?", 6, 30, None))

    def test_but_nothing_is_worked_out_that_wasn_t_asked_or_can_t_be_known(self):
        self.each(("How much 10X TBE is in my 50 mL bottle?", None), ("How much 10X TAE is left in the 1 liter bottle?", None),
                  ("We had 10X buffer in a 50 microliter reaction.", None), ("Did I use 10X buffer in a 50 microliter PCR?", None),
                  ("How much water goes in a 20 microliter reaction?", None))


class ThePaperTheyHaveHad(unittest.TestCase):
    """"Find the paper you mentioned" was looked for in their notes, and "show me that paper" was the chat model's."""

    def each(self, *cases) -> None:
        for said, *want in cases:
            with self.subTest(said):
                cmd = commands.parse(said) or commands.Command("nothing")
                self.assertEqual([cmd.kind, cmd.text, cmd.label][:len(want)], want)

    def test_is_that_paper_however_it_is_asked_for(self):
        for verb in ("Find", "Find me", "Can you find", "Send me", "Pull up", "Download", "Get me", "Look up", "Show me", "Open", "Bring up"):
            self.each(*((f"{verb} {what}.", "paper", "", "") for what in (
                "that paper", "the paper you mentioned", "the paper we talked about", "the paper that you told me about",
                "the study you mentioned earlier", "the article you just cited", "the paper you recommended", "the paper we were talking about")))
        self.each(("Find the paper you found yesterday.", "paper", "", "another day"), ("Look up the paper you found yesterday.", "paper", "", "another day"),
                  ("Show me the paper you sent me last week.", "paper", "", "another day"))

    def test_and_one_on_something_is_looked_for_by_that(self):
        self.each(("Send me the paper on begonias you mentioned.", "paper", "begonias"), ("Send me the paper you mentioned about begonias.", "paper", "begonias"),
                  ("Find the paper about begonias that you found yesterday.", "paper", "begonias"), ("Get me the paper on electroporation.", "paper", "electroporation"),
                  ("Find the Mullis paper you mentioned.", "paper", "mullis"))

    def test_but_one_of_their_own_stays_at_home(self):
        self.each(*((text, "lookup_own") for text in (
            "Find the paper I mentioned.", "Find the paper I told you about.", "Find the paper Dave sent me.", "Find my draft paper.", "Find the paper we wrote last year.",
            "Get me the paper we sent to Nature.", "Find the paper I'm writing.", "Look up the paper I told you about.", "Find the paper you found on my plants.",
            "Find the paper we submitted.")))

    def test_and_what_is_no_paper_is_not_one(self):
        self.each(("Show me the paper towels.", "nothing"), ("Open the study.", "nothing"), ("Show me how to write a paper.", "nothing"))


class SaidPolitely(unittest.TestCase):
    """"Open the miniprep protocol, please." and "What's my heart rate right now?" went to the model, "Take a note,
    please." wrote a note that said "please", and "Is it raining at the moment?" was asked about a town called that."""

    ORDERS = ("Cancel the gel timer", "Flashlight on", "Turn the volume up", "Add tips to my list", "Take a note",
              "Start a lab entry", "Stand down", "Change your voice to TARS", "Learn my voice", "Stop",
              "Set a timer for the gel for 40 minutes", "Remind me to order tips")
    QUESTIONS = ("What time is it", "What's the weather", "Is it raining", "What's the temperature in Boston",
                 "What's my heart rate", "What do you remember about me", "How loud are you", "Is anything broken",
                 "What version are you running")

    @staticmethod
    def read(text):
        cmd = commands.parse(text)
        return cmd and (cmd.kind, cmd.label.lower(), cmd.place, cmd.seconds)

    def test_it_is_the_same_command(self):
        for order in self.ORDERS:
            plain = self.read(f"{order}.")
            self.assertIsNotNone(plain, order)
            for said in ("{}, please.", "{} for me.", "{} now.", "{} right now.", "{}, okay?", "{}, thanks.",
                         "{} real quick.", "{} again.", "Okay, {}.", "Can you {} for me?", "Just {}, please.",
                         "Go ahead and {}.", "I'd like you to {}, if you can.", "By the way, {}."):
                said = said.format(order if said.startswith("{") else order[0].lower() + order[1:])
                if (order, said[-7:]) != ("Remind me to order tips", " again."):   # ("to order tips again")
                    self.assertEqual(self.read(said), plain, said)
        for question in self.QUESTIONS:
            plain = self.read(f"{question}?")
            self.assertIsNotNone(plain, question)
            for said in ("{}, please?", "{} right now?", "{} at the moment?", "{} again?", "{}, Puck?", "So, {}?",
                         "Tell me, {}?", "Quick question, {}?", "Okay, {}?"):
                said = said.format(question if said.startswith("{") else question[0].lower() + question[1:])
                self.assertEqual(self.read(said), plain, said)

    def test_the_words_of_a_note_stay_in_it(self):
        for said, text in (("Note that we should run it again.", "We should run it again"),
                           ("Note that Dave ran the gel for me.", "Dave ran the gel for me"),
                           ("Okay, make a note that the plates look okay.", "The plates look okay"),
                           ("Note that the gel ran at 100 volts, please.", "The gel ran at 100 volts"),
                           ("Log that it is 0.8 grams, is that okay?", "It is 0.8 grams, is that okay?")):
            self.assertEqual(commands.parse(said), commands.Command("note", text=text), said)
        self.assertEqual(commands.parse("Record that the gel ran at 120 volts, please."),
                         commands.Command("note", text="The gel ran at 120 volts"))
        for said in ("Save that.", "Record that, please.", "Can you save that for later?", "Record that number."):
            self.assertEqual(commands.parse(said), commands.Command("note_that"), said)   # (what was just said)
        self.assertEqual(commands.parse("Remember that the kanamycin is in the door, okay?"),
                         commands.Command("remember", text="The kanamycin is in the door"))
        self.assertEqual(commands.parse("Remind me to check the gel again.").label, "check the gel again")
        self.assertEqual(commands.parse("Can you remember that the second gel is for me?"),
                         commands.Command("remember", text="The second gel is for me"))
        self.assertEqual(commands.parse("Set a timer for ten minutes from now."),
                         commands.Command("timer_set", seconds=600))

    def test_nothing_is_deleted_or_made_up_for_it(self):
        self.assertEqual(commands.parse("Forget what I just said real quick.").label, "unsure")   # (it asks first)
        for said in ("What was the temperature then?", "Do that again, please.", "Let's go on.", "Not right now.",
                     "I need to go now.", "Is it done now?", "What's the pKa of Tris again?", "Okay then.",
                     "Tell me, do you like music?", "Delete that now.", "Print it again, please."):
            self.assertIsNone(commands.parse(said), said)

    def test_a_step_of_an_open_protocol(self):
        for said, kind in (("Start the timer, please.", "protocol_timer"), ("Next step, thanks.", "protocol_next"),
                           ("Close the protocol for now.", "protocol_stop"), ("Go back, Puck.", "protocol_back")):
            self.assertEqual(getattr(commands.parse_protocol_step(said), "kind", None), kind, said)
        self.assertIsNone(commands.parse_protocol_step("Got it, thanks.", after_step=True))

    def test_a_ringing_timer_is_snoozed(self):
        ask = commands.Command("stop", then=commands.Command("timer_ask"))
        five = commands.Command("stop", then=commands.Command("timer_set", seconds=300))
        for said in ("Snooze.", "Snooze it, please.", "Okay, snooze the alarm."):
            self.assertEqual(commands.parse_alarm_reply(said), ask, said)
        for said in ("Add five minutes.", "Five more minutes now.", "Can I have five more minutes?",
                     "Stop, and five more minutes.", "Snooze it for five minutes.",
                     "Snooze the gel timer for five minutes, please.", "Set it for five more minutes."):
            self.assertEqual(commands.parse_alarm_reply(said), five, said)
        for said in ("We need five more minutes on the gel.", "Add five microliters.", "Can I have five more tubes?"):
            self.assertEqual(commands.parse_alarm_reply(said).kind, "alarm_ignore", said)


class TheWeatherAtTheLab(unittest.TestCase):
    """"Is it raining at the lab?" was asked of the forecast service as a town by the name of "the lab"."""

    def test_is_the_weather_here(self):
        for text, what, when in (("Is it raining at the lab?", "rain", "now"),
                                 ("What's the weather like at the lab?", "", ""),
                                 ("How cold is it outside the lab?", "", ""),
                                 ("Will it rain at work tomorrow?", "rain", "tomorrow"),
                                 ("Is it raining at the lab right now?", "rain", "now"),
                                 ("Is it raining right now?", "rain", "now"),
                                 ("Is it snowing right now?", "snow", "now"),
                                 ("What's the weather like right now?", "", "now"),
                                 ("What's the temperature outside right now?", "", "now")):
            self.assertEqual(commands.parse(text), commands.Command("weather", label=what, text=when), text)

    def test_but_not_the_temperature_of_the_room(self):
        for text in ("How cold is it in the lab?", "What's the temperature in the lab?"):
            self.assertIsNone(commands.parse(text), text)
        self.assertEqual(commands.parse("Is it raining in Boston?").place, "Boston")


class YesDeleteIt(unittest.TestCase):
    """"Yes, delete it for good.", to Puck's own "Say yes, and I'll delete that.", was asked about once more."""

    def test_is_a_yes(self):
        for text in ("Yes, delete it.", "Yes, delete it for good.", "Yes, erase it.", "Yeah, get rid of it, please.",
                     "Yes, wipe that permanently.", "Yes, forget it.", "Yes, remove it completely.",
                     "Delete it for good.", "Yes, delete what I said.", "Yes, delete what I said earlier."):
            self.assertEqual(commands.answer_to_offer(text, "forget_last", "delete that"), "yes", text)
        for text in ("Yes, delete it for good.", "Yes, forget that.", "Yes, get rid of it."):
            self.assertEqual(commands.answer_to_offer(text, "unremember", "forget it"), "yes", text)

    def test_but_not_what_may_mean_never_mind_nor_more_than_was_offered(self):
        for text in ("Forget it.", "Okay.", "Yes, delete everything.", "Yes, but not the timer."):
            self.assertEqual(commands.answer_to_offer(text, "forget_last", "delete that"), "unsure", text)
        for text in ("No, don't delete it.", "Don't delete that.", "No, don't."):
            self.assertEqual(commands.answer_to_offer(text, "forget_last", "delete that"), "no", text)
        self.assertEqual(commands.answer_to_offer("Don't forget it.", "unremember", "forget it"), "no")


class IsItWell(test_machines.Folder):
    """"Is the box well?" was looked up online ("Tiiny box status check"), "Is the Prusa broken?" was the model's to say."""

    def test_is_a_question_about_the_machine(self):
        for kw in ({"id": "box", "called": "the box", "kind": "box"}, {"id": "prusa", "called": "the Prusa", "kind": "prusalink"}):
            machines.save(machines.Machine(**{"address": "192.0.2.5", **kw}))
        for text in ("Is the box well?", "Is the box doing well?", "Is the box healthy?", "Is the box all right?", "Is the box down?", "How well is the box doing?",
                     "Is anything wrong with the box?", "What's wrong with the box?", "Does the box feel well?", "Any problems with the box?", "Is the box in good shape?"):
            for said, which in ((text, "box"), (text.replace("the box", "the Prusa"), "prusa")):
                with self.subTest(said):
                    cmd = commands.parse(said) or commands.Command("nothing")
                    self.assertEqual((cmd.kind, cmd.label.lower()), ("machine_status", which))
        for text, which in (("Are the machines well?", "machines"), ("Is anything wrong with my printers?", "printers"), ("How are my instruments doing?", "instruments"),
                            ("Are all of my machines okay?", "machines"), ("Printer status?", "printers"), ("How are my computers?", "computers")):
            with self.subTest(text):
                cmd = commands.parse(text) or commands.Command("nothing")
                self.assertEqual((cmd.kind, cmd.text), ("machine_all", which))

    def test_but_not_one_about_something_else(self):
        machines.save(machines.Machine(id="box", called="the box", kind="box"))
        for text in ("Is the tip box empty?", "Is the glove box working well?", "What's wrong with the box of tips?", "Is the box centrifuge down?", "Is it well?", "Is anything wrong?",
                     "Are the plates well?", "What's wrong with my gel?", "Is the box well plate sterile?"):
            with self.subTest(text):
                self.assertNotIn(getattr(commands.parse(text), "kind", ""), ("machine_status", "machine_all"))


class TheSameAgain(quick.Case):
    """"And for a liter?", after an answer of the calculator's, was the chat model's to work out: it searched online, or its
    numbers were held back as nobody's."""

    async def talk(self, *said):
        await test_lookup.Lookups.start(self, *[["The model said this."]] * len(said))
        for asked, answer in zip(said[::2], said[1::2]):
            with self.subTest(asked):
                self.assertEqual(" ".join(await test_lookup.Lookups.ask(self, asked)), answer)

    async def test_for_another_volume(self):
        await self.talk("How much Bis-Tris do I weigh for 200 mL of 20 mM?",
                        "Weigh out 837 milligrams, using 209.24 grams per mole for Bis-Tris.",
                        "And for a liter?", "For 1 liter: weigh out 4.18 grams, using 209.24 grams per mole for Bis-Tris.",
                        "Half of that.", "For 500 milliliters: weigh out 2.09 grams, using 209.24 grams per mole for Bis-Tris.",
                        "And for 100?", "For 100 milliliters: weigh out 418 milligrams, using 209.24 grams per mole for Bis-Tris.",
                        "What's 10 percent more of that?",
                        "For 110 milliliters: weigh out 460 milligrams, using 209.24 grams per mole for Bis-Tris.")

    async def test_for_another_strength(self):
        await self.talk("Dilute 1 molar Tris to 50 millimolar in 500 milliliters.",
                        "Use 25 milliliters of stock, plus 475 milliliters of diluent.", "And at 100 millimolar?",
                        "For 100 millimolar in 500 milliliters: use 50 milliliters of stock, plus 450 milliliters of diluent.",
                        "What about 2 molar?", "The model said this.")   # (more than there is in the stock)

    async def test_of_several_reagents(self):
        await self.talk("How do I make 500 milliliters of 50 millimolar Tris and 150 millimolar sodium chloride?",
                        "Weigh out 3.03 grams of Tris base and 4.38 grams of sodium chloride, using 121.14 and 58.44 grams per mole.",
                        "And for a liter?", "For 1 liter: weigh out 6.06 grams of Tris base and 8.77 grams of sodium chloride, "
                        "using 121.14 and 58.44 grams per mole.",
                        "And for two liters?", "For 2 liters: weigh out 12.1 grams of Tris base and 17.5 grams of sodium chloride, "
                        "using 121.14 and 58.44 grams per mole.",
                        "And at 100 millimolar?", "The model said this.")    # (which of the two?)

    async def test_another_question_is_no_answer_to_one_of_puck_s(self):
        for asked, back in (("How much mannitol do I weigh out for 0.2 molar?", "What volume do you want to make?"),
                            ("What's the molarity of 5 grams of NaCl?", quickparse.MOLARITY_ASK)):
            for other in ("How long do I autoclave 2 liters?", "How do I store 2 liters?", "Can I autoclave 2 liters?", "Is 2 liters too much?",
                          "And do I autoclave 2 liters?"):
                await self.talk(asked, back, other, "The model said this.")
            for answer in ("2 liters.", "2 liters?", "How about 2 liters?", "Um, make it 2 liters."):
                await test_lookup.Lookups.start(self)
                await test_lookup.Lookups.ask(self, asked)
                with self.subTest(answer):
                    self.assertRegex(" ".join(await test_lookup.Lookups.ask(self, answer)), "^(?:Weigh out 72.9 grams|That's 42.8 millimolar)")

    async def test_a_question_deleted_meanwhile_is_kept_nowhere_for_it(self):
        await self.talk("How do I make 500 milliliters of 50 millimolar Tris and 150 millimolar sodium chloride?",
                        "Weigh out 3.03 grams of Tris base and 4.38 grams of sodium chloride, using 121.14 and 58.44 grams per mole.",
                        "And for a liter?", "For 1 liter: weigh out 6.06 grams of Tris base and 8.77 grams of sodium chloride, "
                        "using 121.14 and 58.44 grams per mole.")
        first = self.convo.messages[0]["content"]
        self.assertEqual(forget._strip(self.convo.messages, [mock.Mock(messages=lambda: {forget._norm(first)}, pairs=[])]), 2)
        self.assertNotIn("tris and", str(self.convo.messages).lower())

    async def test_but_only_right_after_one_and_only_what_is_such_a_question(self):
        await self.talk("How much agarose for 100 milliliters of a 1 percent gel?",
                        "Weigh out 1 gram, taking percent as weight per volume.",
                        "How long do I boil it?", "The model said this.", "And for a liter?", "The model said this.")
        for text in ("And for 5 microliters of primer?", "What about 37 degrees?", "A liter.", "500 milliliters.", "And for KCl?",
                     "Half.", "What about the 2 liters I made yesterday?", "And 0 percent?", "And for 3 of them?"):
            self.assertIsNone(quickparse.another(text), text)

    def test_and_hard_input_takes_no_time(self):
        for text in ("and " * 30, "what about " + "1" * 100, "and for 1" + " of it" * 18, "so " * 39 + "1", "1 " * 60,
                     "and for 5 " + "x " * 50, "what's " + "10 percent " * 9 + "more", "ok, " * 25 + "twice"):
            with quick.at_most(0.05, text[:30]):
                quickparse.another(text[:120])


class WhatIsKnownAlready(unittest.TestCase):
    """What the night learns by itself: a second fact that differs from the first in one word wasn't written down, and
    Puck went on answering with the first."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for module, name in ((memory.notebook, "NOTEBOOK_DIR"), (memory, "STATE_DIR")):
            patch = mock.patch.object(module, name, Path(folder.name))
            patch.start()
            self.addCleanup(patch.stop)

    def test_two_facts_with_a_word_each_of_their_own_are_two(self):
        for first, second in (("The callus cells are in the red incubator.", "The callus cells are in the blue incubator."),
                              ("The orchid explants came from the north greenhouse.", "The orchid explants came from the campus greenhouse."),
                              ("Their Agrobacterium strain is grown with rifampicin.", "Their Agrobacterium strain is grown with gentamicin.")):
            with self.subTest(second):
                self.assertTrue(memory.add(first))
                self.assertTrue(memory.add(second))
                self.assertLessEqual({first, second}, {f.text for f in memory.read()})

    def test_but_the_same_in_other_words_is_known(self):
        self.assertTrue(memory.add("The orchid callus grows best in the dark."))
        for again in ("Orchid callus grows best in the dark.", "The orchid callus is growing best in the dark.",
                      "The orchid callus grows best in darkness.", "Callus of the orchid grows best in the dark."):
            with self.subTest(again):
                self.assertFalse(memory.add(again))
        self.assertEqual(len(memory.read()), 1)


class ANameIsGivenOnce(unittest.TestCase):
    def test_no_module_and_no_class_gives_a_name_twice(self):
        """What came first is gone without a word. Two patterns of a file of 3,000 lines had one name, and "Take your time
        with that one" looked for "that one" (2026-12-22). Of two tests with one name, only the second is ever run."""
        twice = []
        for path in sorted(p for part in ("src", "tests") for p in (HERE.parent / part).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for body in (tree.body, *(c.body for c in self.classes(tree))):
                twice += [f"{path.name}:{line}: {name}, as in line {before}" for name, before, line in self.given_twice(body)]
        self.assertEqual(twice, [])

    def test_and_it_would_see_one(self):
        two = ("A = 1\nclass C:\n    B = 2\n    def f(self):\n        if 1:\n            class D:\n                def g(self): 0\n"
               "                def g(self): 1\n    B, X = 3, 4\nA = A + 1\nfor A in (): pass\nA: int = 5\ndef C(): 0\n")
        tree = ast.parse(two)
        self.assertEqual([(name, line) for body in (tree.body, *(c.body for c in self.classes(tree)))
                          for name, _, line in self.given_twice(body)], [("A", 12), ("C", 13), ("B", 9), ("g", 8)])

    @classmethod
    def classes(cls, node: ast.AST):
        """Every class in it, one in a function too. (Statements only: a class is never inside an expression, and those
        are most of a file.)"""
        for part in ("body", "orelse", "handlers", "finalbody", "cases"):
            for x in getattr(node, part, None) or ():
                if isinstance(x, ast.ClassDef):
                    yield x
                yield from cls.classes(x)

    @staticmethod
    def given_twice(body: list[ast.stmt]):
        given: dict[str, int] = {}
        for node in body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            names = {x.id for target in targets for x in ast.walk(target) if isinstance(x, ast.Name)}
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = {node.name}
            if again := names & given.keys():   # (one made of itself adds to it; so does a property's setter)
                made_of = {x.id for x in ast.walk(node) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)}
                yield from ((name, given[name], node.lineno) for name in sorted(again - made_of))
            given |= dict.fromkeys(names, node.lineno)

    def test_think_about_that_one(self):
        for text in ("Take your time with that one.", "Give this one some serious thought.", "Think hard about that one."):
            self.assertEqual(commands.parse(text), commands.Command("think", text=""), text)


if __name__ == "__main__":
    unittest.main()
