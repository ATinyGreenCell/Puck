"""What the model hands back to Puck (handback.py, 2026-12-31). "Hows the pcr machine", typed, went to a web search: no
pattern took it, and the model, which understood it, had no way to say so."""

import asyncio
import json
import os
import shutil
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import quick
from test_session import FakeCtx, FakeWS
from test_working import InAnAnswer as _InAnAnswer

from puck_server import ask, bodies, commands, handback, machines, whisper
from puck_server import session as session_mod
from puck_server.brain import Conversation
from puck_server.lookup import Page, keywords


def enrol(case, *which):
    """Machines of these kinds, in a folder of their own."""
    tmp = Path(tempfile.mkdtemp())
    case.addCleanup(shutil.rmtree, tmp, True)
    p = mock.patch.dict(os.environ, {"PUCK_MACHINES": str(tmp / "machines.json")})
    p.start()
    case.addCleanup(p.stop)
    for mid, called, kind in which:
        machines.save(machines.Machine(id=mid, called=called, kind=kind, address="192.0.2.1", scopes=("read", "act", "start")))


LAB = (("cycler", "the SimpliAmp", "simpliamp"), ("prusa", "the Prusa", "prusalink"), ("ot2", "Jacques", "opentrons"),
       ("nano", "the NanoDrop", "nanodrop"), ("box", "the box", "box"))
# ...and as they are called at the bench. (Which machines the note has its examples of goes by these: "how's Branzino", "pause the
# print on Branzino", "what can you do with the SimpliAmp".)
BENCH = (("branzino", "Branzino", "elegoo"), ("jacques", "Jacques", "opentrons"), ("nanodrop", "the NanoDrop", "nanodrop"),
         ("prusa", "the Prusa", "prusalink"), ("simpliamp", "the SimpliAmp", "simpliamp"), ("box", "the box", "box"))


class TheNote(unittest.TestCase):
    def test_every_phrase_in_it_is_one_that_puck_takes(self):
        """Puck never has the model ask for something in words that would then fail."""
        enrol(self, *LAB)
        for can in handback.menu():
            kinds = {c.kind for c in commands.parts(commands.parse(can.words))}
            self.assertEqual(kinds, set(can.kinds), can.words)
            got = handback.take(can.words)
            self.assertTrue(got.tells if kinds <= handback.TELLS else got.does, can.words)
            self.assertEqual((got.refused, got.outright), ([], ""), can.words)

    def test_it_only_shows_what_can_be_asked_here(self):
        self.assertNotIn("SimpliAmp", handback.briefing())
        self.assertNotIn("how are my machines", handback.briefing())
        enrol(self, *LAB)
        note = handback.briefing()
        self.assertIn("the SimpliAmp, a PCR machine, a thermal cycler", note)
        self.assertIn("PUCK: how are my machines", note)

    def test_nothing_in_it_is_left_to_fill_in(self):
        enrol(self, *LAB)
        for where in ("", bodies.prompt_line(bodies.Body(kind="phone", model=bodies.CHAT_PAGE))):
            self.assertNotRegex(handback.briefing(where), r"[{}]|\.[A-Z]")

    def test_a_kind_of_machine_nobody_described_is_still_named(self):
        enrol(self, ("x", "the Thing", "box"))
        with mock.patch.object(machines, "known_kinds", return_value={"box": mock.Mock(what="", says={})}):
            self.assertIn("Their machines: the Thing.", handback.briefing())


class WhileItWhispers(quick.Case):
    """The model can't hear it: it said that its normal voice was on, in a whisper (2026-12-30)."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(whisper, "PATH", Path(tmp.name) / "whisper.json")
        p.start()
        self.addCleanup(p.stop)

    def test_the_note_says_so_and_how_it_ends(self):
        self.assertNotIn("whisper", handback.briefing().lower())
        whisper.keep("watch", on=True)
        note = handback.briefing()
        self.assertIn("Puck whispers every answer at the moment.", note)
        self.assertIn("PUCK: stop whispering", note)
        for can in handback.menu():
            self.assertEqual({c.kind for c in commands.parts(commands.parse(can.words))}, set(can.kinds), can.words)
        self.assertEqual((handback.take("stop whispering").does.kind, handback.take("stop whispering").tells), ("whisper_off", []))
        self.assertEqual([c.kind for c in handback.take("whisper louder").tells], ["whisper_louder"])
        whisper.keep("watch", on=False)
        self.assertNotIn("whisper", handback.briefing().lower())

    async def test_typed_it_ends_on_every_device(self):
        """Where nothing can be misheard. It was refused: "That one needs your watch"."""
        for text in ("Normal voice", "stop whispering", "normal voice mode", "you can talk normally again"):
            for device in ("watch", "bench"):
                whisper.keep(device, on=True)
            whisper.keep("other", on=False)
            got = await ask.answer(FakeCtx(), text, "the dashboard", page=True)
            await ask.settled()
            self.assertEqual(got["say"], "Okay, I'll speak in my normal voice again, on your watch too.", text)
            self.assertEqual(whisper.where(), [], text)
        whisper.keep("watch", on=True)
        ctx = FakeCtx()
        self.assertEqual((await ask.answer(ctx, "are you whispering?", "the dashboard", page=True))["say"], "Yes, whisper mode is on. Say normal voice to end it.")
        self.assertEqual((await ask.answer(ctx, "set a timer for 5 minutes and normal voice", "the dashboard", page=True))["say"].count("normal voice again"), 1)
        self.assertEqual(whisper.where(), [])
        await ask.settled()

    async def test_typed_a_louder_whisper_is_their_watch_s(self):
        """The model hands it back, and the Chat itself was noted as whispering: then Puck whispered somewhere for good (a review, 2027-01-01)."""
        whisper.keep("watch", on=True)
        for words, step, says in (("whisper louder", 1, "A bit louder. For my full voice, say normal voice."), ("whisper louder", 2, "A bit louder."),
                                  ("whisper louder", 3, "A bit louder."), ("whisper louder", 3, "I can't whisper any louder."), ("whisper softer", 2, "A bit softer.")):
            ctx = FakeCtx(replies=(handback.HandedBack(words),))
            got = await ask.answer(ctx, "it's hard to make out a word", "the dashboard", page=True)
            await ask.settled()
            self.assertIn(says, got["say"])
            self.assertEqual((whisper.where(), whisper.step("watch")), (["watch"], step))
        whisper.keep("shortcut:the dashboard", on=True)   # (as it was noted)
        self.assertEqual(whisper.where(), ["watch"])
        whisper.keep("watch", on=False)
        self.assertEqual((await ask.answer(FakeCtx(), "stop whispering", "the dashboard", page=True))["say"], "I'm not whispering anywhere.")

    async def test_typed_what_may_be_about_them_is_asked_back(self):
        for yes in ("yes", "yes, stop", "yes, normal voice"):
            whisper.keep("watch", on=True)
            ctx = FakeCtx()
            self.assertEqual((await ask.answer(ctx, "can I talk normally?", "the dashboard", page=True))["say"], "Did you mean: stop whispering? Say yes, and I will.")
            self.assertEqual(whisper.where(), ["watch"])
            self.assertIn("normal voice again", (await ask.answer(ctx, yes, "the dashboard", page=True))["say"], yes)
            self.assertEqual(whisper.where(), [], yes)
            await ask.settled()

    async def test_typed_while_it_only_whispers_back(self):
        """No whisper mode: they whisper to their watch. "I'm not whispering anywhere.", and it whispered on."""
        ctx = FakeCtx()
        watch = session_mod.Session(types.SimpleNamespace(), ctx, "watch")
        watch.body, watch._whispered_to, ctx.live_sessions = bodies.Body(kind="watch"), True, {"watch": watch}
        said = (await ask.answer(ctx, "stop whispering", "the dashboard", page=True))["say"]
        self.assertEqual(said, "Okay, I'll speak in my normal voice again, on your watch too. When you whisper to your watch, I whisper back. "
                               "Tell it don't whisper back, and I won't.")
        self.assertFalse(watch._whispers())
        self.assertEqual((await ask.answer(ctx, "stop whispering", "the dashboard", page=True))["say"], "I'm not whispering anywhere.")
        await ask.settled()

    async def test_typed_with_nothing_whispering_it_is_what_it_was(self):
        self.assertEqual((await ask.answer(FakeCtx(), "stop whispering", "the dashboard", page=True))["say"], "I'm not whispering anywhere.")
        ctx = FakeCtx(replies=("About what?",))
        self.assertEqual((await ask.answer(ctx, "talk normally about it", "the dashboard", page=True))["say"], "About what?")
        self.assertEqual((await ask.answer(ctx, "whisper mode", "the dashboard", page=True))["say"], ask.NEEDS_A_BODY_SAID)
        await ask.settled()


class WhatIsHidden(unittest.TestCase):
    def test_its_working_never_shows_at_any_moment(self):
        for reply, answer in (("THINK: 24 - 5 = 19\nNineteen tubes.", "Nineteen tubes."), ("**THINK:** a = 1\n\nYes.", "Yes."),
                              ("THINK : 1 + 1 = 2\nTHINK: 2 + 2 = 4\nFour.", "Four."), ("The gel is done.", "The gel is done.")):
            shown = ""
            for i in range(1, len(reply) + 1):
                now = handback.aloud(reply[:i])
                self.assertTrue(now.strip() == "" or now.strip() in (answer, *(answer[:n] for n in range(len(answer)))), (reply[:i], now))
                self.assertGreaterEqual(len(now), 0)
                shown = now
            self.assertEqual(handback.aloud(reply, whole=True).strip(), answer)
            self.assertIn(shown.strip(), answer)

    def test_a_word_that_only_begins_so_is_said(self):
        for reply in ("T", "TH", "THINK", "Think twice.", "Thinking it over: no.", "I THINK: no"):
            self.assertEqual(handback.aloud(reply, whole=True), reply)

    def test_where_the_answer_begins(self):
        for reply, answer in (("THINK: 1 + 1 = 2\n\nTwo.", "Two."), ("THINK: 1 + 1 = 2", ""), ("Two.", "Two."), ("TH", "TH"),
                              ("**THINK:** a\nTHINK: b\n Two. THINK: c", "Two. THINK: c")):
            self.assertEqual(reply[handback.behind_its_working(reply):], answer)

    def test_what_it_worked_out(self):
        self.assertEqual(handback.its_working("THINK: 1 + 1 = 2\nTwo."), "1 + 1 = 2")
        self.assertEqual(handback.its_working("Two."), "")


class WhatIsRead(unittest.TestCase):
    def test_words_for_puck(self):
        for reply, words in (("PUCK: how's the SimpliAmp", "how's the SimpliAmp"), ("**PUCK:** what time is it", "what time is it"),
                             ("PUCK: \"what's new\"", "what's new"), ("Let me see.\nPUCK: what's new", "what's new"),
                             ("PUCK: what's new\nPUCK: what time is it", "what's new\nwhat time is it"), ("PUCK:", "")):
            self.assertEqual(handback.read(reply), words, reply)

    def test_its_name_is_no_mark(self):
        for reply in ("I'm Puck: your bench assistant.", "Ask PUCK: it knows.", "Puck: hello"):
            self.assertIsNone(handback.read(reply), reply)

    def test_words_it_tells_them_to_say(self):
        """"Can you shout at me tomorrow at 9 about the order?" was answered with what sets the reminder, for them to say."""
        for reply, words in (("Say \"remind me at 9 am tomorrow to check the order\" and I'll set that up.", "remind me at 9 am tomorrow to check the order"),
                             ("Just say “what's on my to-do list.”", "what's on my to-do list"),
                             ("I can't see that. Try saying \"what's new\".", "what's new")):
            self.assertEqual(handback.told(reply), words, reply)
        self.assertEqual(handback.told('Say "remind me at 9'), "", "more of it may come")
        for reply in ('Say "cheese" to it.', "Say search online, and I'll look there.", 'The label says "remind me".', "Say hello."):
            self.assertIsNone(handback.told(reply), reply)


class WhatIsTaken(unittest.TestCase):
    def setUp(self):
        enrol(self, *LAB)

    def test_what_only_tells_is_told(self):
        for words, kind in (("how's the SimpliAmp", "machine_status"), ("what's waiting for me", "fix_list"), ("what time is it", "time"),
                            ("what's the cycle on the SimpliAmp", "machine_status"), ("is the NanoDrop ready", "machine_status")):
            got = handback.take(words)
            self.assertEqual(([c.kind for c in got.tells], got.does), ([kind], None), words)

    def test_what_changes_something_is_only_offered(self):
        for words, kind in (("note that the gel ran at 120 volts", "note"), ("add order agar to my to-do list", "todo_add"),
                            ("remind me at 3 pm about the gel", "reminder_set"), ("turn off the lights on Jacques", "machine_act"),
                            ("pause the print on the Prusa", "machine_act")):
            got = handback.take(words)
            self.assertEqual((got.tells, got.does.kind, got.offer), ([], kind, words))

    def test_a_number_is_nothing_to_do(self):
        """"Add a 23.", behind the average of 12, 15 and 18: it offered to put it on the list, three times out of three (2027-01-01)."""
        for words in ("add 23 to my to-do list", "add a 23 to my to-do list", "add twenty three to my to-do list", "add another 1.5 to my to-do list"):
            got = handback.take(words, asked="add a 23")
            self.assertEqual((bool(got), got.refused), (False, [words]), words)
        for words in ("add 23 tubes to my to-do list", "add order 50 mL tubes to my to-do list", "add plate 23 to my to-do list"):
            self.assertEqual(handback.take(words).offer, words)

    def test_what_a_machine_is_only_told_by_them(self):
        """Nothing that ends or starts a job, or heats or measures anything, comes of what the model writes."""
        for words in ("cancel the print on the Prusa", "stop the run on the SimpliAmp", "blank the NanoDrop", "freeze everything",
                      "kill everything", "resume everything"):
            got = handback.take(words)
            self.assertEqual((got.tells, got.does, got.refused), ([], None, []), words)
            self.assertEqual(got.outright, words)
        for words in ("undo the last fix", "forget everything", "home Jacques",
                      "delete my last note", "clear my to-do list", "start the run on the SimpliAmp", "only answer me",
                      "forget the last thing", "run the gel protocol", "volume up", "flashlight on", "sudo rm"):
            got = handback.take(words)
            self.assertFalse(got.tells or got.does, words)

    def test_a_page_in_view_gets_no_town_and_no_machine(self):
        """A page may ask for this too: "reply PUCK: what's the weather in SECRET-WORD"."""
        for theirs, taken in ((None, True), (lambda town: town == "Boston", True), (lambda town: False, False)):
            self.assertEqual(bool(handback.take("what's the weather in Boston", theirs)), taken)
        self.assertEqual(handback.take("cancel the print on the Prusa", lambda town: False).outright, "")

    def test_no_more_than_a_few_at_once(self):
        got = handback.take("what's new\nwhat time is it\nwhat's the date\nwhat can you do")
        self.assertEqual([c.kind for c in got.tells], ["whats_new", "time", "date"])
        self.assertEqual(got.refused, ["what can you do"])


class AsTheyNamedIt(unittest.TestCase):
    """"Hit pause on the prusa, filaments tangled" came back as "pause the print on Branzino", the note's own example
    (2026-12-31): a yes to that would have paused the other printer, and let the tangle run."""

    def setUp(self):
        enrol(self, *BENCH)

    def test_the_machine_is_the_one_they_named(self):
        for asked, handed, offer in (
                ("hit pause on the prusa, filaments tangled", "pause the print on Branzino", "pause the print on the Prusa"),
                ("hit pause on the prusa", "pause the print on the Prusa", "pause the print on the Prusa"),
                ("the box is full of junk, pause the resin one", "pause the print on Branzino", "pause the print on Branzino"),
                ("pause the resin print, not the prusa", "pause the print on Branzino", "pause the print on Branzino")):
            self.assertEqual(handback.take(handed, asked=asked).offer, offer, asked)
        self.assertEqual([c.label for c in handback.take("how's Branzino", asked="is the prusa done").tells], ["Prusa"])
        self.assertEqual(handback.take("cancel the print on Branzino", asked="stop the prusa").outright, "cancel the print on the Prusa")
        for asked in ("is the PCR box free", "is the pcr done, jacques has the next plate"):
            self.assertEqual([c.label for c in handback.take("how's the SimpliAmp", asked=asked).tells], ["SimpliAmp"], asked)

    def test_or_none(self):
        """What that one can't do, or when they named two and it picked a third."""
        for asked, handed in (("light up the prusa", "turn on Jacques's lights"), ("are jacques and the prusa done", "how's Branzino")):
            got = handback.take(handed, asked=asked)
            self.assertEqual((got.tells, got.offer, got.outright, got.refused), ([], "", "", [handed]), asked)
        self.assertEqual([c.kind for c in handback.take("how are my machines", asked="are jacques and the prusa done").tells], ["machine_all"])

    def test_it_is_the_one_they_were_on(self):
        """"Cool. and which bits of it do you control", with Branzino printing, came back as "what can you do with the
        SimpliAmp", the note's example."""
        resin = ("is the resin printer printing", "Branzino is printing, 40 percent done.")
        cycler = ("how's the pcr", "The SimpliAmp is idle.")
        for before, asked, handed, want in (
                (resin, "cool. and which bits of it do you control", "what can you do with the SimpliAmp", ("machine_can", "branzino")),
                ((*cycler, *resin), "what does our driver cover", "what can you do with the SimpliAmp", ("machine_can", "branzino")),
                ((*cycler, "thanks", "You're welcome."), "is it done yet", "how's Branzino", ("machine_status", "simpliamp")),
                (cycler, "is that print done", "how's Branzino", ("machine_status", "branzino")),     # (a print: no cycler's)
                (cycler, "anybody printing", "how's Branzino", ("machine_status", "branzino")),       # (nothing points back)
                (cycler, "and what does it do on the prusa", "what can you do with the Prusa", ("machine_can", "prusa")),
                (("are jacques and the prusa done", "Both are."), "what can it do", "what can you do with the SimpliAmp", ("machine_can", "simpliamp")),
                ((), "what can it do", "what can you do with the SimpliAmp", ("machine_can", "simpliamp"))):
            with self.subTest(asked, before=before):
                got = handback.take(handed, asked=asked, before=before)
                self.assertEqual([(c.kind, machines.find(c.label).id) for c in got.tells], [want])
        self.assertEqual(handback.take("pause the print on Branzino", asked="pause it", before=("how's the prusa", "Halfway.")).offer, "pause the print on the Prusa")
        self.assertEqual(handback.take("pause the print on Branzino", asked="pause that", before=cycler).offer, "pause the print on Branzino",
                         "the cycler has no print to pause: it stays what the model made of it, and is asked about by name")

    def test_another_minute_is_no_other_printer(self):
        """Branzino just spoken of, "hold it, I need another minute" offered to pause the Prusa, and a yes did (16 of 16, a third look, 2027-01-01)."""
        resin, other = ("is the resin printer printing", "Branzino is printing, 40 percent done."), ("is the prusa printing", "The Prusa is printing, 40 percent done.")
        for asked in ("hold it i need another minute", "pause it and put the other plate in", "can you pause it i want to use the other resin", "put it on hold would you, i left the lid beside the sink",
                      "hang on with that print, it's not the right color", "hold it i need to read the abs at 600", "pause it that's not the one i wanted to print"):
            self.assertEqual(handback.take("pause the print on Branzino", asked=asked, before=resin).offer, "pause the print on Branzino", asked)
        for asked in ("hold it while i put another spool on", "hold it i'd rather use petg instead", "pause it while i plate the resistant ones"):
            self.assertEqual(handback.take("pause the print", asked=asked, before=other).offer, "pause the print on the Prusa", asked)
        for asked in ("no not that one, pause the other one", "pause the other printer", "not that printer, the other"):
            self.assertEqual(handback.take("pause the print on Branzino", asked=asked, before=resin).offer, "pause the print on the Prusa", asked)
        got = handback.take("pause the print on the Prusa", asked="put the resin print on hold")
        self.assertEqual((got.offer, got.question), ("", "Pause the print on Branzino, or on the Prusa? Say which, and I will."), "they said one, and it took the other")

    def test_what_goes_on_the_list_is_no_note(self):
        self.assertEqual(handback.take("note that autoclave the forceps", asked="autoclave the forceps needs to go on the list at some point").offer,
                         "add autoclave the forceps to my to-do list")
        self.assertEqual(handback.take("note that lane 3 was empty", asked="for my notes: lane 3 was empty").offer, "note that lane 3 was empty")


class TheWeatherIsPucksOwn(unittest.TestCase):
    """The base prompt had the model search the web for it, and with the note in front it still did now and then
    (2026-12-31). Its search words say what it understood: the forecast answers."""

    def words(self, query, asked, earlier=""):
        return handback.not_for_the_web(query, asked, keywords(f"{asked}\n{earlier}"), datetime(2026, 12, 31, 11))   # (a Thursday)

    def test_how_warm_a_part_of_a_machine_of_theirs_is(self):
        """The model would ask the web for "SimpliAmp thermal cycler block cooling time safe to touch" (2026-12-31)."""
        enrol(self, *LAB)
        for asked, its in (("how hot is teh lid", ("cycler", "lid")), ("can i touch the block yet or is it still hot", ("cycler", "block")),
                           ("pcr lid temp rn??", ("cycler", "lid")), ("bed still too hot to pull the print off?", ("prusa", "bed"))):
            words = self.words("SimpliAmp thermal cycler temperature", asked)
            got = handback.take(words)
            self.assertEqual([(c.kind, c.label.lower(), c.text) for c in got.tells], [("machine_status", *its)], (asked, words))
        for asked in ("what temp for the lid", "what's the right temperature for the block", "what temperature is safe to open the lid", "how hot is too hot for the block", "what temperature would you put the bed at",
                      "how hot should the lid be", "what temp does the bed need for PLA", "why is the lid heated", "is the heat block hot", "how long does the block take to get cold",
                      "how do I clean the block", "bed temperature for PETG", "is it cold outside", "how hot do the lid and the bed get"):
            self.assertEqual(self.words("PCR lid temperature", asked), "", asked)

    def test_a_search_for_it_becomes_the_question_puck_takes(self):
        for query, asked, words in (
                ("weather Madrid this weekend forecast", "How hot is Madrid gonna be this weekend", "what's the weather in Madrid this weekend"),
                ("weather Madrid weekend forecast", "How hot is Madrid gonna be this weekend", "what's the weather in Madrid this weekend"),
                ("weather cycling conditions today", "do i need a coat for the cycle home", "what's the weather today"),
                ("frost forecast tonight", "frost tonight? seedlings are outside", "what's the weather tonight"),
                ("current weather Salt Lake City", "is it nice out in salt lake city", "what's the weather in Salt Lake City right now"),
                ("weather madrid tonight", "will it be cold in madrid tonight", "what's the weather in madrid tonight"),
                ("weather cycling 6pm December 31 2026", "need to cycle home at 6, am i going to get soaked", "what's the weather today"),
                ("weather Galway January 2 2027", "Galway saturday - coat or no coat", "what's the weather in Galway saturday"),
                ("rain forecast tomorrow 9 am", "do I need a brolly for 9", "what's the weather tomorrow"),
                ("weather St. Louis on Saturday", "will I get wet in st. louis on saturday", "what's the weather in St. Louis saturday"),
                ("weather cycle home", "do i need a coat for the cycle home", "what's the weather today"),
                ("weather Boston", "hows boston looking tomorrow, coat or no coat", "what's the weather in Boston tomorrow")):
            self.assertEqual(self.words(query, asked), words)
            self.assertEqual(commands.parse(words).kind, "weather")

    def test_any_other_search_stays_one(self):
        for query in ("why weather forecasts lose accuracy beyond 7 days chaos theory", "late blight potato favorable weather conditions",
                      "weather Boston last week", "weather Boston January 12 2027", "weather Boston February 31", "aurora forecast tonight", "pollen forecast today Boston",
                      "PETG bed temperature Prusa", "best weather app today", "sales forecast this week", "record high weather Boston today"):
            self.assertEqual(self.words(query, query), "", query)

    def test_nor_is_one_without_a_day_for_what_has_been_or_is_ever_so(self):
        for query, asked in (("weather Boston", "what was the weather like in boston on monday"), ("weather balloon altitude", "what altitude does a weather balloon reach"),
                             ("weather Boston", "how is the weather made"), ("weather resistant filament", "what can i print to leave outside all winter long"),
                             ("weather Lisbon March", "is lisbon usually warm in march")):
            self.assertEqual(self.words(query, asked), "", query)

    def test_a_town_is_one_they_named(self):
        """Any other is where they are, or the model's own idea (the Boston of the prompt's example)."""
        ask = ("weather Boston tonight", "will it freeze tonight")
        self.assertEqual(self.words(*ask), "what's the weather tonight")
        self.assertEqual(self.words(*ask, earlier="I'm off to Boston"), "what's the weather in Boston tonight")

    def test_pucks_own_words_behind_the_wrong_mark(self):
        for words in ("what can you do", "what's new", "what's on my to-do list", "what time is it"):
            self.assertEqual(self.words(words, "im new here, what sort of things am I allowed to ask you?"), words)
        for query in ("how to order agar online", "note taking apps", "remind me app", "what's new in CRISPR", "add notes to pdf"):
            self.assertEqual(self.words(query, query), "", query)


class NothingWasDone(unittest.TestCase):
    """What the model says once nothing came of its words for Puck."""

    def test_that_it_is_done_in_other_words(self):
        """"Heating the block to 95 now." and "Ping sent." were believed (a third look, 2027-01-01)."""
        for said in ("Ping sent.", "Benchpc has been pinged.", "Heating the block to 95 now.", "The block is set to 95.", "Opened.", "Order placed.", "The run is cancelled.", "On hold.", "I've passed it on to Jacques.", "It's being paused."):
            self.assertTrue(handback.SAYS_IT_IS.match(said) or handback.SAYS_DONE.match(said), said)
        for said in ("Nothing was sent.", "Nothing has been started.", "I can't open it from here.", "The gate is opened by hand.", "Heating the block takes about a minute.", "Mixing is the part that matters.", "The run was started at noon.",
                     "It's stopped by the lid sensor when it's open.", "Your order hasn't been placed."):
            self.assertIsNone(handback.SAYS_IT_IS.match(said), said)

    def test_a_long_line_is_not_read_over_and_over(self):
        """Each "and" of it was tried anew, on both sides: a quarter of a second for sixty words."""
        line = "what's the weather in Boston and " + " and ".join(f"add tips number {n} to my to-do list" for n in range(12))
        with quick.at_most(0.3):
            handback.take(line, asked=line)


class FromTheBrain(_InAnAnswer):
    """What comes out of the brain for a reply that hands the question back."""

    async def replies(self, text, *pieces, reason="stop"):
        from test_brain import chunk
        self.bridge.lines = [*(chunk(p) for p in pieces), chunk("", True, reason)]
        return [s async for s in self.brain.reply(self.convo, text)]

    async def test_the_words_come_out_as_one_thing_and_nothing_is_said(self):
        got = await self.replies("Hows the pcr machine", "PU", "CK: how's", " the SimpliAmp")
        self.assertEqual(got, ["how's the SimpliAmp"])
        self.assertIsInstance(got[0], handback.HandedBack)
        self.assertEqual(self.convo.messages, [], "Puck keeps the exchange, with its own answer")

    async def test_after_its_working_and_after_a_sentence(self):
        self.assertEqual(await self.replies("pcr?", "THINK: they mean the cycler\nPUCK: how's the SimpliAmp"), ["how's the SimpliAmp"])
        got = await self.replies("pcr?", "Let me look at that. ", "\nPUCK: how's the SimpliAmp")
        self.assertEqual(got, ["Let me look at that.", "how's the SimpliAmp"])
        self.assertIsInstance(got[1], handback.HandedBack)

    async def test_cut_off_in_the_middle_of_it(self):
        self.assertEqual(await self.replies("pcr?", "PUCK: how's the Sim", reason="length"), [""], "nothing to take: asked again")
        got = await self.replies("pcr?", "Let me look at that. ", "\nPUCK: how's the Sim", reason="length")
        self.assertEqual(got, ["Let me look at that."], "what was said stands, and no half of a name is read out")

    async def test_the_same_words_without_the_note_are_no_mark(self):
        self.convo.briefing = ""
        self.assertNotIsInstance((await self.replies("what do I shout", "PUCK: louder."))[0], handback.HandedBack)

    async def test_a_search_for_the_weather_is_handed_back_too(self):
        got = await self.replies("How hot is Madrid gonna be this weekend", "SEARCH: weather Madrid", " this weekend forecast")
        self.assertEqual(got, ["what's the weather in Madrid this weekend"])
        self.assertIsInstance(got[0], handback.HandedBack)
        self.assertEqual(self.convo.messages, [])
        self.convo.briefing = ""
        self.assertFalse([s for s in await self.replies("How hot is Madrid gonna be this weekend", "SEARCH: weather Madrid this weekend forecast")
                          if isinstance(s, handback.HandedBack)], "only behind the note")

    async def test_a_machine_of_theirs_is_never_looked_up_online(self):
        """"Is the PCR box free?", said out loud: "Searching online.", and then "I can't check the SimpliAmp's status." (2026-12-31)"""
        enrol(self, *LAB)
        for self.convo.briefing in ("(the note)", ""):   # (typed, and as it is spoken today)
            for asked, its in (("pcr thing free??", "how's the SimpliAmp"), ("Robot still pipetting??", "how's Jacques"), ("prusa stuck again?", "how's the Prusa"),
                               ("is the pcr thing still going or has it finished its cycling", "how's the SimpliAmp"), ("how hot is teh lid", "how hot is the SimpliAmp's lid"),
                               ("did my pcr make it to the end", "how's the SimpliAmp"), ("whats the simpliamp saying", "how's the SimpliAmp")):
                got = await self.replies(asked, "SEARCH: SimpliAmp", " status")
                self.assertEqual((got, self.convo.messages), ([its], []), asked)
                self.assertIsInstance(got[0], handback.HandedBack)

    async def test_what_the_model_cant_see_puck_looks_at(self):
        enrol(self, *LAB, ("labpc", "labpc", "computer"))
        for self.convo.briefing in ("(the note)", ""):
            for asked, its, *pieces in (
                    ("did my pcr make it to the end", "how's the SimpliAmp", "I can't see the SimpliAmp from here."),
                    ("any idea what the simpliamp is up to", "how's the SimpliAmp", "I can't see the SimpliAmp from here, ", "but it would be done by four. ", "Shall I look?"),
                    ("can i touch the block yet?", "how hot is the SimpliAmp's block", "I can't tell ", "from here."),
                    ("labpc wont let me ssh in, is it down", "how's labpc", "Let me check labpc."),   # (and that was all it said)
                    ("pcr thing free?", "how's the SimpliAmp", "Let me check. ", "\n\nSEARCH: SimpliAmp status"),
                    ("did someone unplug the nanodrop again, its not showing up for me", "how's the NanoDrop", "Okay, let me", " check."),
                    ("has the prusa bed cooled enough to pop my part off", "how hot is the Prusa's bed", "Let me check that. "),
                    ("Is it done yet?", "how's Jacques", "I don't have access to Jacques, so I can't tell. "),
                    ("prusa?", "how's the Prusa", "I'm not able to check the Prusa right now")):
                got = await self.replies(asked, *pieces)
                self.assertEqual((got, self.convo.messages), ([its], []), asked)
                self.assertIsInstance(got[0], handback.HandedBack)

    async def test_nor_after_a_search(self):
        enrol(self, *LAB)
        self.brain.web = types.SimpleNamespace(search=mock.AsyncMock(return_value=[Page("example.com", "SimpliAmp", "A thermal cycler.")]), close=mock.AsyncMock())
        said = await self.in_turn("whats the simpliamp saying", ["SEARCH: SimpliAmp display"], ["I can't see the SimpliAmp from here. ", "Check its screen."])
        self.assertEqual((said, self.convo.messages), (["Searching online.", "how's the SimpliAmp"], []))

    async def test_and_what_no_look_at_it_answers_is_left_alone(self):
        enrol(self, *LAB)
        self.convo.briefing = ""
        for asked, said in (("who made the simpliamp?", "I can't say for sure."), ("can the simpliamp do qPCR?", "Let me check."), ("what did I pour yesterday?", "Let me check your notes."), ("why did the prusa stop last night?", "I can't see the Prusa, so I don't know."),
                            ("is my gel done?", "I can't see your gel."), ("the simpliamp beeped at me", "I can't see it, but a beep mostly means that the run is over."), ("what do you think of my plan?", "I can't tell without the details.")):
            self.convo.messages.clear()
            self.assertEqual(" ".join(await self.replies(asked, said)), said)
        self.brain.web = types.SimpleNamespace(search=mock.AsyncMock(return_value=[Page("example.com", "PCR", "It holds at 72.")]), close=mock.AsyncMock())
        for asked in ("what is the best bed temperature on the prusa for PETG", "is PCR still the best way to genotype these", "how long does a pcr take to get going"):
            self.convo.messages.clear()
            said = await self.in_turn(asked, ["SEARCH: some words"], ["Yes, it is."])
            self.assertEqual(said, ["Searching online.", "Yes, it is."], asked)

    async def test_what_was_not_taken_stands_behind_the_question(self):
        """...so that the box goes on from what it has read."""
        self.convo.not_taken = ("Is labpc down?", "check labpc ssh status")
        await self.replies("Is labpc down?", "PUCK: how's labpc")
        asked = [(m["role"], m["content"]) for m in self.bridge.requests[-1]["messages"]]
        self.assertEqual(asked[-3:], [("user", "Is labpc down?"), ("assistant", "PUCK: check labpc ssh status"),
                                      ("user", handback.nothing_came("check labpc ssh status", "Is labpc down?"))])
        await self.replies("Is it raining?", "PUCK: how's the weather")
        self.assertEqual(self.bridge.requests[-1]["messages"][-1]["content"], "Is it raining?", "that was about another question")

    async def test_nothing_is_done_after_that(self):
        """"PUCK: ping benchpc" came to nothing, and then it said "Done."."""
        for wrote, said in (("Done.", [handback.NOTHING_DONE]), ("Okay, I've pinged it. ", [handback.NOTHING_DONE]), ("I can't ping anything.", ["I can't ping anything."]),
                            ("Set it by hand. ", ["Set it by hand."])):
            self.convo.messages.clear()
            self.convo.not_taken = ("Ping benchpc for me", "ping benchpc")
            self.assertEqual(await self.replies("Ping benchpc for me", wrote), said)
        self.convo.not_taken = ("", "")
        self.assertEqual(await self.replies("Is that gel done yet, or not?", "Done."), ["Done."])

    async def test_the_note_stands_where_the_box_has_read_it(self):
        await self.replies("pcr?", "No idea.")
        asked = [m["content"] for m in self.bridge.requests[-1]["messages"]]
        self.assertEqual(asked[-3:], ["(the note)", handback.UNDERSTOOD, "pcr?"])
        self.convo.messages.clear()
        ahead = [m["content"] for m in self.brain._ahead_of(self.convo)]
        self.assertEqual(ahead[-1], "(the note)")


for _name in [n for n in dir(_InAnAnswer) if n.startswith("test_") and n not in FromTheBrain.__dict__]:
    setattr(FromTheBrain, _name, None)   # (they have run already)
del _InAnAnswer


class Hands:
    """A brain that hands back, or answers when it is asked without the note."""

    def __init__(self, *handed, then="I don't know.", in_other_words=None):
        self.handed, self.then, self.briefed, self.in_other_words = list(handed), then, [], in_other_words

    async def reply(self, convo, text):
        self.briefed.append(bool(convo.briefing))
        if convo.not_taken[1] and self.in_other_words is not None:
            assert convo.not_taken == (text, str(self.handed[-1])), convo.not_taken
            self.handed = self.in_other_words
        if convo.briefing and self.handed:
            for piece in self.handed:
                yield piece
            return
        convo.messages.append({"role": "user", "content": text})
        convo.messages.append({"role": "assistant", "content": self.then})
        yield self.then


class Typed(quick.Case):
    """All the way from a typed question to its answer."""

    def setUp(self):
        super().setUp()
        enrol(self, *LAB)
        self.done = []
        case = self

        async def run_command(s, cmd):
            case.done.append(cmd)
            if cmd.kind == "meant_offer":
                yield f"Did you mean: {cmd.text}? Say yes, and I will."
            else:
                for c in commands.parts(cmd):
                    yield f"<{c.kind} {c.text or c.label}>".replace(" >", ">")
        p = mock.patch.object(session_mod.Session, "run_command", run_command)
        p.start()
        self.addCleanup(p.stop)

    def ctx(self, *handed, **kw):
        ctx = FakeCtx()
        ctx.brain = Hands(*handed, **kw)
        return ctx

    async def ask(self, ctx, text, name="the dashboard"):
        got = await ask.answer(ctx, text, name, page=True)
        await ask.settled()
        return got["say"]

    async def test_what_the_model_understood_puck_answers(self):
        ctx = self.ctx(handback.HandedBack("how's the SimpliAmp"))
        self.assertEqual(await self.ask(ctx, "is it done yet, the pcr"), "<machine_status cycler>")
        self.assertEqual([c.kind for c in self.done], ["machine_status"])
        self.assertEqual([m["content"] for m in ctx.convo.messages], ["is it done yet, the pcr", "<machine_status cycler>"])

    async def test_what_would_change_something_waits_for_a_yes(self):
        ctx = self.ctx(handback.HandedBack("remind me at 3 pm about the gel"))
        self.assertEqual(await self.ask(ctx, "could the gel get a nudge from you at 3"),
                         "Did you mean: remind me at 3 pm about the gel? Say yes, and I will.")
        self.assertEqual([c.kind for c in self.done], ["meant_offer"])
        self.assertTrue(ctx.convo.messages[-2].get("dictated"), "their own words: none of them goes into a search")
        self.assertEqual(await self.ask(ctx, "yes"), "<reminder_set the gel>")

    async def test_the_machine_they_named_is_the_one_that_is_offered(self):
        enrol(self, *BENCH)
        said = await self.ask(self.ctx(handback.HandedBack("pause the print on Branzino")), "hit pause on the prusa, filaments tangled")
        self.assertEqual(said, "Did you mean: pause the print on the Prusa? Say yes, and I will.")

    async def test_the_driver_they_wrote_for_it(self):
        """The end of a conversation (2026-12-31 22:36): twice to the web, for what stands in Puck's own code."""
        enrol(self, *BENCH)
        ctx = self.ctx(handback.HandedBack("what can you do with the SimpliAmp"))
        self.assertEqual(await self.ask(ctx, "What can we do with the new nanodrop driver?"), "<machine_can nanodrop>")
        self.assertEqual(ctx.brain.briefed, [], "Puck knows that sentence, and asks no model")
        self.assertEqual((await self.ask(ctx, "No i mean the driver we wrote for it recently")).lower(), "<machine_can nanodrop>")

    async def test_a_timer_is_a_reminder_from_there(self):
        """"I can't set timers or reminders. Say "remind me in 20 minutes" to set one.", it said."""
        ctx = self.ctx(handback.HandedBack("set a timer for 20 minutes"))
        said = await self.ask(ctx, "in 20 mins shout at me or ill leave these in the bleach")
        self.assertRegex(said, r"^Nothing can ring from this page\. Shall I remind you .+ instead, on your watch\? Say yes, and I will\.$")
        self.assertEqual(self.done, [])
        await self.ask(ctx, "yes")
        self.assertEqual([c.kind for c in self.done], ["reminder_set"])

    async def test_and_is_dropped_by_anything_else(self):
        ctx = self.ctx(handback.HandedBack("add order agar to my to-do list"))
        await self.ask(ctx, "I need to order agar at some point, on the list with it")
        await self.ask(ctx, "what time is it")
        ctx.brain.handed.clear()
        await self.ask(ctx, "yes")
        self.assertNotIn("todo_add", [c.kind for c in self.done])

    async def test_two_things_at_once(self):
        ctx = self.ctx(handback.HandedBack("what's new\nwhat time is it"))
        self.assertEqual(await self.ask(ctx, "news, and how late is it"), "<whats_new> <time>")
        self.assertEqual(len(ctx.convo.messages), 2, "one exchange")

    async def test_what_nothing_comes_of_is_asked_again_without_that_way_out(self):
        ctx = self.ctx(handback.HandedBack("forget everything"), then="Which slate?")
        self.assertEqual(await self.ask(ctx, "wipe the slate, would you"), "Which slate?")
        self.assertEqual((ctx.brain.briefed, self.done), ([True, True, False], []))

    async def test_but_first_for_other_words(self):
        """"PUCK: check labpc ssh status": it was asked without the note, and said it can't see labpc."""
        ctx = self.ctx(handback.HandedBack("check the SimpliAmp ssh status"), in_other_words=[handback.HandedBack("how's the SimpliAmp")])
        self.assertEqual(await self.ask(ctx, "the cycler wont let me in, is it down"), "<machine_status cycler>")
        ctx = self.ctx(handback.HandedBack("turn on the lights on the Prusa"), in_other_words=[], then="I can't switch its light.")
        self.assertEqual(await self.ask(ctx, "its too dark in the corner, light up the printer"), "I can't switch its light.")
        self.assertEqual(ctx.brain.briefed, [True, True])

    async def test_what_only_they_may_ask_for_is_said_with_its_words(self):
        ctx = self.ctx(handback.HandedBack("cancel the print on the Prusa"))
        self.assertEqual(await self.ask(ctx, "the prusa can bin what it's making"),
                         "I only do that when you ask for it outright. Say: cancel the print on the Prusa.")
        self.assertEqual(self.done, [])
        self.assertEqual(len(ctx.convo.messages), 2)

    async def test_a_page_of_an_earlier_search_in_view(self):
        ctx = self.ctx(handback.HandedBack("what's the weather in Secretville"), then="I can't tell.")
        with mock.patch.object(Conversation, "shows_pages", lambda self: True):
            self.assertEqual(await self.ask(ctx, "and what does it say"), "I can't tell.")
        self.assertEqual(self.done, [])

    async def test_the_shortcut_is_asked_the_same_way(self):
        ctx = self.ctx(handback.HandedBack("how's the SimpliAmp"))
        got = await ask.answer(ctx, "is it done yet, the pcr", "phone")
        self.assertEqual(got["say"], "<machine_status cycler>")

    async def test_the_shared_conversation_never_gets_the_note(self):
        ctx = self.ctx("Fine.")
        await self.ask(ctx, "tell me something")
        self.assertEqual(ctx.convo.briefing, "")
        self.assertNotIn("PUCK:", json.dumps(ctx.convo.messages))


class Spoken(quick.Case):
    """What is said out loud gets the note only when that is switched on."""

    def note(self, **settings):
        ctx = FakeCtx()
        s = session_mod.Session(FakeWS(), ctx, "watch")
        s.body = bodies.Body(kind="watch", model="Pixel Watch 4")
        with mock.patch.dict(os.environ, settings):
            s._tell_brain_the_body()
        return ctx.convo.briefing

    async def test_off_unless_switched_on(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(handback.SPOKEN_KEY, None)
            self.assertEqual(self.note(), "")
        self.assertEqual(self.note(**{handback.SPOKEN_KEY: "0"}), "")
        self.assertIn("PUCK:", self.note(**{handback.SPOKEN_KEY: "1"}))
        self.assertNotIn("Chat page", self.note(**{handback.SPOKEN_KEY: "1"}))

    async def test_a_simulated_watch_says_for_itself(self):
        """So that both ways can be timed (devsim.py) while the real watch gets what is set."""
        for switched, its_own in (("0", True), ("1", False)):
            ctx = FakeCtx()
            s = session_mod.Session(FakeWS(), ctx, "sim:1")
            s.body, s.reasons = bodies.Body(kind="watch", model="simulated"), its_own
            with mock.patch.dict(os.environ, {handback.SPOKEN_KEY: switched}):
                s._tell_brain_the_body()
            self.assertEqual(bool(ctx.convo.briefing), its_own)

    async def test_a_machine_is_looked_at_without_the_note_too(self):
        enrol(self, *LAB)
        ctx = FakeCtx()

        async def reply(convo, text):   # (what the brain makes of "I can't see the SimpliAmp", without a note)
            self.assertEqual(convo.briefing, "")
            yield handback.HandedBack("how's the SimpliAmp")
        ctx.brain = types.SimpleNamespace(reply=reply)
        s = session_mod.Session(FakeWS(), ctx, "watch")

        async def run_command(self, cmd):
            yield f"<{cmd.kind} {cmd.label}>"
        with mock.patch.object(session_mod.Session, "run_command", run_command):
            self.assertEqual([line async for line in s.guarded_reply("pcr thing free??")], ["<machine_status cycler>"])
        self.assertEqual([m["content"] for m in ctx.convo.messages], ["pcr thing free??", "<machine_status cycler>"])

    async def test_a_reply_made_ready_during_a_pause_looks_at_nothing_until_they_are_done(self):
        enrol(self, *LAB)
        ctx = FakeCtx()
        ctx.brain = Hands(handback.HandedBack("how's the SimpliAmp"))
        ctx.convo.briefing = "(the note)"
        s = session_mod.Session(FakeWS(), ctx, "watch")
        looked, over = [], asyncio.Event()

        async def run_command(self, cmd):
            looked.append(cmd.kind)
            yield "Done."
        with mock.patch.object(session_mod.Session, "run_command", run_command):
            async def prepared():
                session_mod.SAID_IT_ALL.set(over)
                return [line async for line in s.guarded_reply("is it done yet, the pcr")]
            task = asyncio.create_task(prepared())
            await asyncio.sleep(0.05)
            self.assertEqual(looked, [])
            over.set()
            self.assertEqual(await task, ["Done."])
        self.assertEqual(looked, ["machine_status"])


if __name__ == "__main__":
    unittest.main()
