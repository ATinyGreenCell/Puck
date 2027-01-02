"""What a full audit found on 2026-12-22 in how Puck understands what it is asked: every test here failed on that morning's
code, but for the ones named "but ...", which hold the fixes back and passed then too."""

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import (ask, brain, commands, forget, machines, meaning, meant, memory, notebook, protocols, session,
                         todo)
from puck_server.commands import Command
from puck_server.session import Session
from puck_server.text import speakable

import quick
import test_brain
import test_realtime
from test_commands import PuckWS
from test_realtime import Recorder

setUpModule = test_realtime.setUpModule
tearDownModule = test_realtime.tearDownModule


class FastTalk(quick.Case):
    """A conversation in words, with timers on the puck and a notebook of its own: each sentence comes in as if it had just
    been written down. Without the model that finds things by meaning."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.object(notebook, "NOTEBOOK_DIR", Path(tmp.name) / "notebook"),
                      mock.patch.object(memory, "STATE_DIR", Path(tmp.name) / "state"),
                      mock.patch.object(session, "COMMAND_SETTLE_S", 0.01),   # (nobody goes on talking here, or listens)
                      mock.patch.object(session, "TAIL_MARGIN_S", 0.0), mock.patch.object(session, "MIN_START_GAP", 0.0),
                      mock.patch.object(session, "_SILENCE", np.zeros(0, np.int16)),
                      mock.patch.object(meaning, "available", lambda: False)):
            patch.start()
            self.addCleanup(patch.stop)
        self.begin()

    def begin(self, **ctx_kw):
        self.ws, self.ctx = PuckWS(), Recorder(**ctx_kw)
        self.s = self.ws.session = Session(self.ws, self.ctx, "test")
        self.s.listening = True
        self.addAsyncCleanup(self.s.close)

    async def say(self, text):
        """What Puck says to it."""
        self.ctx.stt.transcribe, mark = lambda audio: text, len(self.ws.sent)
        self.s.start(self.s.reply_to_audio(np.full(16000, 0.1, np.float32), endpoint_s=0.0, they_said_so=True))
        for _ in range(500):
            await asyncio.sleep(0.01)
            if not self.s.busy:
                break
        else:
            self.fail(f"still busy with {text!r}")
        return " ".join(o["text"] for _, k, o in self.ws.sent[mark:] if k == "json" and o.get("state") == "sentence_start")

    def running(self):
        """The timers on the puck: [(seconds, label)]."""
        return [(t["remaining"], t["label"]) for t in self.ws.timers]


class HummingAlong(unittest.TestCase):
    """Eighteen "mm-hmm" and then a word, caught by the watch, stopped the whole server for two seconds: every timer, every
    other conversation. One hum more doubled it."""

    def test_no_amount_of_humming_holds_anything_up(self):
        for text in ("Mm-hmm. " * 18 + "Okay, so.",    # (first the ones that only took seconds: the rest never came back)
                     "Mmm, " * 60 + "so good.", "Mmmmmm, " * 60 + "so good.", "Mm-hmm, yeah, " * 80 + "bye.", "Hmm. " * 200 + "What?"):
            with quick.at_most(0.2, text[:40]):
                self.assertFalse(commands.is_backchannel(text))

    def test_but_what_counts_as_agreeing_is_as_it_was(self):
        for text in ("Yeah, yeah.", "Mm-hm, right.", "mmhm", "Uh-huh.", "Hmm.", "Mmm, okay, sure.",
                     "Oh, I see. Got it.", "Makes sense, thanks.", "All right. Of course.", "Mm hmm", "No, no, no."):
            with self.subTest(text):
                self.assertTrue(commands.is_backchannel(text))
        for text in ("Yeah, so good.", "Mm-hmm, start the timer.", "Right hand.", "Okay, so.", "Hmmingbird.", "",
                     "No idea."):
            with self.subTest(text):
                self.assertFalse(commands.is_backchannel(text))


class SevenMachines(unittest.TestCase):
    """With one machine of every kind enrolled, every sentence took 0.4 s longer to understand, about them or not."""

    KINDS = {"jacques": ("Jacques", "opentrons"), "prusa": ("the Prusa", "prusalink"), "branzino": ("Branzino", "elegoo"),
             "incubator": ("the incubator", "reshape"), "nanodrop": ("the NanoDrop", "nanodrop"),
             "labpc": ("labpc", "computer"), "box": ("the box", "box")}

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        patched = mock.patch.dict("os.environ", {"PUCK_MACHINES": str(Path(d.name) / "machines.json")})
        patched.start()
        self.addCleanup(patched.stop)

    def enrol(self, n: int) -> None:
        for mid, (called, kind) in list(self.KINDS.items())[:n]:
            machines.save(machines.Machine(id=mid, called=called, kind=kind, scopes=("read", "act", "start")))

    def fastest(self, text: str) -> float:
        took = []
        for _ in range(5):
            t0 = time.perf_counter()
            self.assertIsNone(machines.parse(text))
            took.append(time.perf_counter() - t0)
        return min(took)

    def test_cost_a_sentence_no_more_than_three(self):
        self.enrol(3)
        three = self.fastest("What is the melting temperature of this primer?")
        self.enrol(7)
        self.assertLess(self.fastest("What is the melting temperature of this primer?"), 6 * three + 0.01)

    def test_but_a_machine_renamed_is_known_by_its_new_name_only(self):
        for called, other in (("Jacques", "Hector"), ("Hector", "Jacques")):
            machines.save(machines.Machine(id="ot2", called=called, kind="opentrons", scopes=("read",)))
            self.assertEqual(getattr(commands.parse(f"How's {called}?"), "label", None), "ot2")
            self.assertIsNone(machines.parse(f"How's {other}?"))


class OutOfTen(unittest.TestCase):
    """"Volume nine" was 90 percent and "volume ten" 10, the quietest there is; "turn the volume up two" went to 20."""

    def volume(self, text: str) -> tuple:
        cmd = commands.parse(text)
        return (cmd.kind, cmd.level, cmd.change) if cmd is not None else (None, 0, False)

    def test_ten_is_as_loud_as_it_goes(self):
        for text in ("Volume ten.", "Set the volume to ten.", "Turn the volume up to ten.", "Volume ten out of ten.",
                     "Turn the volume up to 10 out of 10."):
            with self.subTest(text):
                self.assertEqual(self.volume(text), ("volume", 100, False))

    def test_up_two_is_two_steps_up_from_where_it_is(self):
        for text, level in (("Turn the volume up two.", 20), ("Volume up 3.", 30), ("Turn the volume down two.", -20),
                            ("Turn yourself up by two.", 20), ("Turn the volume up 20.", 20), ("Volume down ten.", -100),
                            ("Turn the volume up by ten.", 10)):
            with self.subTest(text):
                self.assertEqual(self.volume(text), ("volume", level, True))

    def test_but_percent_and_to_are_as_they_were(self):
        for text, level, change in (("Volume ten percent.", 10, False), ("Set the volume to 10%.", 10, False),
                                    ("Turn the volume down to 10.", 10, False), ("Turn the volume up to 8.", 80, False),
                                    ("Turn the volume down to three.", 30, False), ("Volume seven out of ten.", 70, False),
                                    ("Volume 15.", 15, False), ("Volume 100.", 100, False), ("Volume 250.", 100, False),
                                    ("Volume down ten percent.", -10, True), ("Turn the volume up by 10 percent.", 10, True)):
            with self.subTest(text):
                self.assertEqual(self.volume(text), ("volume", level, change))
        for text in ("Volume up two microliters.", "Bring the volume up to 10 mL.", "The volume is up two.",
                     "Volume 10 microliters."):
            with self.subTest(text):
                self.assertNotEqual(self.volume(text)[0], "volume")


class MinusEightyIsNotEighty(unittest.TestCase):
    """A note, a fact, a to-do or a search that begins with a number lost its minus sign or its decimal point, and Puck said
    "Noted." to it. A timer "for .5 hours" was set for five."""

    def test_a_number_keeps_its_sign_and_its_point_wherever_it_begins_what_they_say(self):
        for text, kind, kept in (("Note that .5 microliters of the enzyme was enough.", "note", ".5 microliters of the enzyme was enough"),
                                 ("Take a note: -1.5 volts at the second peak.", "note", "-1.5 volts at the second peak"),
                                 ("Remember that -80 is where my cells live.", "remember", "-80 is where my cells live"),
                                 ("Forget that -80 is where my cells live.", "unremember", "-80 is where my cells live"),
                                 ("Add -20 freezer defrost to my to-do list.", "todo_add", "-20 freezer defrost"),
                                 ("Add to my to-do list: .2 micron filters.", "todo_add", ".2 micron filters"),
                                 ("Start a lab entry: -20 in the small freezer.", "note_start", "-20 in the small freezer."),
                                 ("Look up .22 micron filters.", "lookup", ".22 micron filters"),
                                 ("Think hard about .5 molar EDTA.", "think", ".5 molar EDTA")):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((getattr(cmd, "kind", None), getattr(cmd, "text", None)), (kind, kept))
        self.assertEqual(commands.split_dictation_end("-20 was the setting, end entry."), ("-20 was the setting", True))
        self.assertEqual(todo.clean("-20 freezer defrost."), "-20 freezer defrost")
        self.assertEqual(memory.tidy("- -80 is full of ice"), "-80 is full of ice")

    def test_a_timer_for_point_five_hours(self):
        for text, seconds in (("Set a timer for .5 hours.", 1800), ("Set a .5 hour timer.", 1800),
                              ("Remind me in .25 hours to flip the gel.", 900)):
            with self.subTest(text):
                self.assertEqual((commands.parse(text).kind, commands.parse(text).seconds), ("timer_set", seconds))

    def test_but_the_marks_around_what_they_say_still_go(self):
        for text, kept in (("Note that... the gel ran.", "The gel ran"), ("Note: - the gel ran", "The gel ran"),
                           ("Take a note. 5 tubes are left.", "5 tubes are left"), ("Take a note - 5 tubes left.", "5 tubes left"),
                           ("Take a note-5 tubes left.", "5 tubes left"), ("Note that 5-10 microliters was enough.", "5-10 microliters was enough")):
            with self.subTest(text):
                self.assertEqual(commands.parse(text).text, kept)
        for text, seconds in (("Set a timer. 5 minutes.", 300), ("Set a timer.5 minutes.", 300), ("Set a timer for 1.5 hours.", 5400)):
            with self.subTest(text):
                self.assertEqual(commands.parse(text).seconds, seconds)
        self.assertEqual(todo.clean('- "Pour plates." '), "Pour plates")
        self.assertEqual(memory.tidy("* - my plates are in drawer two"), "My plates are in drawer two")


class HalfTheWordsAreNotIt(unittest.TestCase):
    """"Cross off order tips", said once too often, crossed off "Order ethanol"; "Forget that my kinetin stock is at 1 mg/mL"
    forgot the TDZ stock. All of their words have to be in it; a letter, a number and a unit are words."""

    def test_nothing_is_taken_off_that_they_did_not_name(self):
        for asked, there in (("order tips", ["Order ethanol"]), ("order ampicillin", ["Order kanamycin"]),
                             ("email Tom", ["Email Kim about the gel"]), ("thaw plate B", ["Thaw plate A"]),
                             ("order 2 mL tubes", ["Order 5 mL tubes"]), ("make LB plates", ["Make MS plates"]),
                             ("the first gel", ["Run the second gel"]), ("defrost the -20 freezer", ["Defrost the -80 freezer"]),
                             ("pour plates", ["Pour LB plates", "Pour kanamycin plates"])):
            with self.subTest(asked), mock.patch.object(todo, "open_items", lambda: list(there)):
                self.assertNotEqual(todo.find(asked)[0], "one")

    def test_but_the_very_one_still_goes_before_one_that_only_has_its_words(self):
        for asked, there, meant in (("thaw plate B", ["Thaw plate A", "Thaw plate B"], "Thaw plate B"),
                                    ("order tips", ["Order tips for the robot", "Order tips"], "Order tips"),
                                    ("pour the plates", ["Pour kanamycin plates", "Pour plates"], "Pour plates")):
            with self.subTest(asked), mock.patch.object(todo, "open_items", lambda: list(there)):
                self.assertEqual(todo.find(asked), ("one", [meant]))

    def test_a_fact_that_shares_half_the_words_is_asked_about_instead(self):
        facts = [memory.Fact("My TDZ stock is at 1 mg/mL", "2026-12-20"), memory.Fact("Plasmid A is resistant to kanamycin", "2026-12-21"),
                 memory.Fact("My plates are in drawer two", "2026-12-21"), memory.Fact("I don't eat meat", "2026-12-21")]
        with mock.patch.object(memory, "read", lambda: list(facts)):
            for asked in ("my kinetin stock is at 1 mg/mL", "plasmid B is resistant to kanamycin",
                          "my tips are in drawer two", "I eat meat"):
                with self.subTest(asked):
                    self.assertIsNone(memory.find(asked))
                    self.assertIsNotNone(memory.find_loosely(asked))
            facts.append(memory.Fact("Plasmid B is resistant to kanamycin", "2026-12-20"))
            self.assertEqual(memory.find("plasmid B is resistant to kanamycin"), facts[-1])

    def test_other_forms_of_its_words_are_enough_beside_a_please(self):
        with mock.patch.object(todo, "open_items", lambda: ["Pour LB plates", "Email Kim about the gel"]):
            self.assertEqual(todo.find("pouring the plates, please"), ("one", ["Pour LB plates"]))

    def test_but_fewer_or_other_forms_of_its_words_are_enough(self):
        with mock.patch.object(todo, "open_items", lambda: ["Order more ampicillin", "Pour LB plates", "Email Kim about the gel"]):
            for asked, meant in (("the ampicillin one", "Order more ampicillin"), ("ordering ampicillin", "Order more ampicillin"),
                                 ("email Kim", "Email Kim about the gel"), ("number two", "Pour LB plates")):
                with self.subTest(asked):
                    self.assertEqual(todo.find(asked), ("one", [meant]))
            self.assertEqual(todo.find("autoclave"), ("none", []))
        facts = [memory.Fact("Grows tobacco in tray 4.", "2026-12-20"), memory.Fact("Prefers agarose beads over sepharose.", "2026-12-20")]
        with mock.patch.object(memory, "read", lambda: list(facts)):
            self.assertEqual(memory.find("I grow tobacco in tray four, please"), facts[0])
            self.assertEqual(memory.find("agarose beads"), facts[1])
            self.assertIsNone(memory.find("the tobacco"), "one word of a longer fact: asked first (2026-12-19)")


class AskedByName(FastTalk):
    async def test_what_nearly_fits_is_named_and_taken_off_on_a_yes(self):
        todo.add("Email Kim about the gel")
        self.assertEqual(await self.say("Cross off email Tom."), "That isn't on your list. Do you mean: Email Kim about the gel? Say yes, and I'll cross it off.")
        self.assertEqual(todo.open_items(), ["Email Kim about the gel"])
        self.assertEqual(await self.say("Yes."), "Crossed off: Email Kim about the gel.")
        self.assertEqual(todo.open_items(), [])


class LengthsInOnePiece(unittest.TestCase):
    """"One-and-a-half hours", with the hyphens a recognizer writes, was a timer of half an hour, and "a two-and-a-half minute
    timer" one of 30 seconds."""

    def test_the_hyphens_change_nothing(self):
        for text, seconds in (("Set a timer for one-and-a-half hours.", 5400), ("Set a two-and-a-half minute timer.", 150),
                              ("Set a one-hour-and-thirty-minute timer.", 5400), ("Set a half-hour timer.", 1800),
                              ("Remind me in an hour-and-a-half to check the gel.", 5400), ("Set a timer for a quarter-hour.", 900)):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.seconds), ("timer_set", seconds))

    def test_but_names_ranges_and_plain_numbers_keep_theirs(self):
        self.assertEqual(commands.parse("Set a half-life timer for 10 minutes.").label, "half-life")
        self.assertEqual(commands.parse("Set a 10-15 minute timer.").text, "Is that 10 minutes or 15 minutes?")
        self.assertEqual(commands.parse("Set a twenty-five-minute timer.").seconds, 1500)
        self.assertEqual(commands.parse("Set a 10-minute timer.").seconds, 600)


def commands_in(text: str) -> list[Command]:
    """What a sentence has Puck do, one after the other."""
    out, cmd = [], commands.parse(text)
    while cmd is not None:
        out.append(cmd)
        cmd = cmd.then
    return out


def in_turn(text: str) -> list[tuple]:
    """... as (kind, seconds, label)."""
    return [(cmd.kind, cmd.seconds, cmd.label) for cmd in commands_in(text)]


class SeveralTimers(FastTalk):
    """"Set timers for 5 minutes and 10 minutes" was one timer of 15; "5 minutes for the gel and 10 minutes for the PCR" one of
    5 called "gel and 10 minutes for"; "cancel the gel timer and the PCR timer" cancelled the first."""

    async def test_each_length_is_a_timer_of_its_own(self):
        for text, want in (
                ("Set timers for 5 minutes and 10 minutes.", [300, 600]),
                ("Set timers for five minutes, ten minutes and fifteen minutes.", [300, 600, 900]),
                ("Set timers for 5, 10 and 15 minutes.", [300, 600, 900]), ("Set me timers for ten and twenty minutes.", [600, 1200]),
                ("Set a 5 minute and a 10 minute timer.", [300, 600]), ("Set a 5 and a 10 minute timer.", [300, 600]),
                ("Set a 5 minute timer, a 10 minute timer and a 15 minute timer.", [300, 600, 900]),
                ("Set a 30 second, a 1 minute and a 2 minute timer.", [30, 60, 120]),
                ("Set timers for 1 hour and 30 minutes.", [3600, 1800]), ("Remind me in 10 minutes and again in 20 minutes.", [600, 1200]),
                ("Set two timers, one for five minutes and one for ten minutes.", [300, 600])):
            with self.subTest(text):
                self.begin()
                await self.say(text)
                self.assertEqual([s for s, _ in self.running()], want)

    async def test_each_has_the_name_said_with_it(self):
        for text, want in (
                ("Set a timer for 5 minutes for the gel and 10 minutes for the PCR.", [(300, "gel"), (600, "PCR")]),
                ("Set a 5-minute timer for the gel and a 10-minute one for the PCR.", [(300, "gel"), (600, "PCR")]),
                ("Set a gel timer for 5 minutes and a PCR timer for 10 minutes.", [(300, "gel"), (600, "PCR")]),
                ("Set a timer for the gel for 5 minutes and for the PCR for 10 minutes.", [(300, "gel"), (600, "PCR")]),
                ("Remind me in 10 minutes to flip the gel and in 20 minutes to stop it.", [(600, "flip the gel"), (1200, "stop it")]),
                ("Remind me to flip the gel in 10 minutes and to stop it in 20 minutes.", [(600, "flip the gel"), (1200, "stop it")]),
                ("Remind me to check the gel in 10 minutes and in 20 minutes.", [(600, "check the gel"), (1200, "check the gel")])):
            with self.subTest(text):
                self.begin()
                await self.say(text)
                self.assertEqual(self.running(), want)

    async def test_what_it_does_not_set_it_says(self):
        said = await self.say("Set a timer for 10 minutes, then 5 minutes.")   # (both at once would ring in the wrong order)
        self.assertEqual([s for s, _ in self.running()], [600])
        self.assertIn("ask me for the 5 minutes", said)
        self.begin()
        said = await self.say("Set two timers for five minutes.")
        self.assertEqual([s for s, _ in self.running()], [300])
        self.assertIn("just one", said)
        self.begin()
        self.assertTrue((await self.say("Set a timer for 5 and 10 minutes.")).endswith("Is that 5 minutes or 10 minutes?"))
        self.assertEqual(self.running(), [])

    async def test_every_timer_named_is_cancelled(self):
        for text in ("Cancel the gel timer and the PCR timer.", "Cancel the gel and PCR timers.",
                     "Cancel both the gel and the PCR timer.", "Stop the gel timer and stop the PCR timer.",
                     "Cancel the timer for the gel and the timer for the PCR.", "Stop the gel timer and the PCR one."):
            with self.subTest(text):
                self.begin()
                for timer in ("a gel timer for 5 minutes", "a PCR timer for 10 minutes", "a wash timer for 20 minutes"):
                    await self.say(f"Set {timer}.")
                await self.say(text)
                self.assertEqual(self.running(), [(1200, "wash")])
        self.begin()
        for timer in ("5 minutes", "10 minutes", "15 minutes"):
            await self.say(f"Set a timer for {timer}.")
        await self.say("Cancel the 5 and the 10 minute timer.")
        self.assertEqual([s for s, _ in self.running()], [900])

    def test_a_new_one_set_in_the_same_breath_has_its_own_length_and_name(self):
        self.assertEqual(in_turn("Cancel the gel timer and start a 10 minute one."), [("timer_cancel", 0, "gel"), ("timer_set", 600, "gel")])
        self.assertEqual(in_turn("Cancel the gel timer and set a timer for the PCR for 10 minutes."),
                         [("timer_cancel", 0, "gel"), ("timer_set", 600, "PCR")])

    def test_but_one_length_in_two_words_is_one_timer(self):
        for text, seconds, label in (
                ("Set a timer for an hour and 20 minutes.", 4800, ""), ("Set a timer for 2 minutes and 30 seconds.", 150, ""),
                ("Set a timer for one hour, 20 minutes and 30 seconds.", 4830, ""), ("Set a timer for an hour and a half.", 5400, ""),
                ("Set a timer for half an hour and ten minutes.", 2400, ""), ("Set a 1 hour and 30 minute timer.", 5400, ""),
                ("Remind me to take the 2 hour digest out in 2 hours.", 7200, "take the 2 hour digest out"),
                ("Remind me to spin it for 5 minutes in 10 minutes.", None, "")):
            with self.subTest(text):
                each = in_turn(text)
                self.assertEqual(len(each), 1)
                if seconds is None:
                    self.assertEqual(each[0][0], "timer_ask")
                else:
                    self.assertEqual(each, [("timer_set", seconds, label)])

    def test_but_a_length_that_is_only_talked_of_is_no_timer(self):
        for text in ("Set a timer for 10 minutes for the wash and the 5 minute incubation.",
                     "Set a timer for 10 minutes for the wash and a 5 minute incubation."):
            with self.subTest(text):
                self.assertEqual([k for k, _, _ in in_turn(text)], ["timer_set"])
                self.assertEqual(commands.parse(text).seconds, 600)

    def test_but_what_is_no_timer_is_not_cancelled_as_one(self):
        for text in ("Turn off the light and stop the timer.", "Turn off the light and the timer.",
                     "Turn off the flashlight and the gel timer."):
            with self.subTest(text):
                self.assertFalse([1 for k, _, label in in_turn(text) if k == "timer_cancel" and "light" in label])


class NamesAndClocks(FastTalk):
    """A timer called "wash and stain" couldn't be cancelled by its name, "a timer for 3 pm" was asked how long, "cancel my timers"
    was for one of them, and "5 minutes for the gel and 10 minutes for the PCR", said first thing, went to the model."""

    async def test_a_timer_with_an_and_in_its_name_goes_by_that_name(self):
        await self.say("Set a wash and stain timer for 5 minutes.")
        await self.say("Set a gel timer for 10 minutes.")
        self.assertEqual(self.running(), [(300, "wash and stain"), (600, "gel")])
        await self.say("Cancel the wash and stain timer.")
        self.assertEqual(self.running(), [(600, "gel")])
        await self.say("Set a 5 minute timer for the wash and stain.")
        await self.say("Stop the wash and stain timer and the gel timer.")
        self.assertEqual(self.running(), [])

    def test_a_time_of_day_is_none_of_its_business_however_it_is_said(self):
        for text in ("Set a timer for 3 pm.", "Set an alarm for 3 pm.", "Set a timer until 3 pm.",
                     "Set a timer for 3 o'clock.", "Set an alarm for 7:30.", "Set an alarm for noon."):
            with self.subTest(text):
                self.assertEqual([k for k, _, _ in in_turn(text)], ["timer_clock"])
        self.assertEqual([k for k, _, _ in in_turn("Remind me at 3 PM to spin it for 5 minutes.")], ["reminder_set"])

    async def test_my_timers_are_all_of_them(self):
        for text in ("Cancel my timers.", "Cancel the timers.", "Stop the timers."):
            with self.subTest(text):
                self.begin()
                self.ws.timers = [{"label": "gel", "remaining": 300}, {"label": "PCR", "remaining": 900}]
                await self.say(text)
                self.assertEqual(self.ws.timers, [])

    async def test_but_while_some_ring_only_those_are_stopped(self):
        self.ws.timers = [{"label": "gel", "remaining": 0, "ringing": True}, {"label": "wash", "remaining": 0, "ringing": True},
                          {"label": "PCR", "remaining": 900}]
        await self.say("Stop the timers.")
        self.assertEqual([t["label"] for t in self.ws.timers], ["PCR"])
        await self.say("Cancel all timers.")
        self.assertEqual(self.ws.timers, [])

    def test_two_lengths_said_first_thing_are_two_timers(self):
        def lone(text):
            cmd, out = commands.parse_lone_duration(text), []
            while cmd is not None:
                out, cmd = [*out, (cmd.seconds, cmd.label)], cmd.then
            return out
        self.assertEqual(lone("5 minutes for the gel and 10 minutes for the PCR."), [(300, "gel"), (600, "PCR")])
        self.assertEqual(lone("5 minutes and 10 minutes."), [(300, ""), (600, "")])
        self.assertEqual(lone("5 minutes and 30 seconds."), [(330, "")])
        self.assertEqual(lone("Twenty minutes for the PCR."), [(1200, "PCR")])
        for text in ("10 minutes and 5 minutes is fifteen.", "5 minutes for the gel and 10 minutes for the PCR?",
                     "5 minutes ago and 10 minutes ago."):
            self.assertEqual(lone(text), [], text)

    def test_but_an_and_between_two_things_to_do_is_no_name(self):
        for text in ("Cancel the gel and start a timer.", "Cancel the run and reset the timer.",
                     "Turn off the light and timer.", "Stop the centrifuge and timer.",
                     "Stop talking and cancel the timer."):
            with self.subTest(text):
                self.assertNotIn("and", " ".join(label for _, _, label in in_turn(text)).split())
        self.assertEqual(in_turn("Start the PCR and set a timer for 2 hours"), [("timer_set", 7200, "")])
        self.assertEqual(in_turn("Cancel the flip the gel timer."), [("timer_cancel", 0, "flip the gel")])


class InOneBreath(FastTalk):
    """"Set a timer for 45 minutes and note that the gel started at 120 volts": "Timer set for 45 minutes.", and the note
    was dropped without a word. The other way round no timer ran, and the note said that one did."""

    def notes(self):
        return [line for f in sorted(notebook.NOTEBOOK_DIR.rglob("*.md")) for line in f.read_text().splitlines()
                if line and line[0] not in "#"]

    async def test_a_timer_and_a_note_are_both_done_in_the_order_said(self):
        self.assertEqual(await self.say("Set a timer for 45 minutes and note that the gel started at 120 volts."),
                         "Timer set for 45 minutes. Noted.")
        self.assertEqual(self.notes(), ["The gel started at 120 volts"])
        self.begin()
        self.assertEqual(await self.say("Note that lane 3 is the control and set a timer for 45 minutes."),
                         "Noted. Timer set for 45 minutes.")
        self.assertEqual(self.notes()[1:], ["Lane 3 is the control"])
        self.assertEqual(self.running(), [(2700, "45 minute")])

    async def test_more_than_two(self):
        self.assertEqual(await self.say("Set a timer for 5 minutes, note that the wash started, "
                                        "and add buffer to my to-do list."),
                         "Timer set for 5 minutes. Noted. Added: Buffer.")

    async def test_what_is_not_done_is_said(self):
        self.assertEqual(await self.say("Set a timer for 5 minutes and tell me a joke."),
                         "Timer set for 5 minutes. I left the rest: ask me that again.")
        self.assertEqual(await self.say("What's the boiling point of ethanol? Set a timer for 5 minutes."),
                         "Timer set for 5 minutes. I left the rest: ask me that again.")
        self.assertEqual(self.ctx.asked, [])

    async def test_a_question_behind_something_for_the_list_or_the_memory(self):
        self.assertEqual(await self.say("Add tips to my to-do list. What's the boiling point of ethanol?"),
                         "Added: Tips. I left the rest: ask me that again.")
        self.assertEqual(await self.say("Remember that the tips are in drawer two. Why is my gel smearing?"),
                         "I'll remember that. I left the rest: ask me that again.")
        self.assertEqual([f.text for f in memory.read()], ["The tips are in drawer two"])

    async def test_what_points_at_something_left_out_is_left_out_with_it(self):
        self.begin(replies=("At 78 degrees.",))
        await self.say("What does methanol boil at?")
        for said, does in (("Set a timer for 5 minutes, look up what agarose melts at and write it down.",
                            "Timer set for 5 minutes."),
                           ("Add tips to my to-do list. What does ethanol boil at? Make a note of that.",
                            "Added: Tips."),
                           ("What does ethanol boil at? Make a note of that. Set a timer for ten minutes.",
                            "Timer set for 10 minutes."),
                           ("I was wondering how big lambda is. Set a timer for an hour.", "Timer set for 1 hour.")):
            with self.subTest(said):
                self.assertEqual(await self.say(said), f"{does} I left the rest: ask me that again.")
        self.assertIsNone(notebook.last_entry())   # (it was what methanol boils at that got noted)
        self.assertEqual(await self.say("I need to know when it's done. Set a timer for 5 minutes."),
                         "Timer set for 5 minutes.")

    async def test_what_puck_has_to_ask_comes_last(self):
        said = "Set a timer for the PCR. Remember that the tips are in drawer two. Run the miniprep protocol."
        self.assertEqual(await self.say(said), "I'll remember that. I left the rest: ask me that again. For how long?")
        self.assertEqual(await self.say("Five minutes."), "Timer set for 5 minutes: PCR.")

    def test_what_a_reminder_is_for_ends_with_its_sentence(self):
        def reads(text):
            return [(c.kind, c.label or c.text) for c in commands_in(text)]
        left = ("not_done", "I left the rest: ask me that again.")
        for said, then in (("Remind me in 20 minutes to check the plates. What's the boiling point of ethanol?", left),
                           ("Remind me in 20 minutes to check the plates. Look up what agarose melts at.", left),
                           ("Remind me in 20 minutes to check the plates and add tips to my to-do list.",
                            ("todo_add", "tips")),
                           ("Remind me in 20 minutes to check the plates and note that lane 3 is empty.",
                            ("note", "Lane 3 is empty")),
                           ("Remind me in 20 minutes to check the plates, what time is it?", ("time", ""))):
            with self.subTest(said):
                self.assertEqual(reads(said), [("timer_set", "check the plates"), then])

    async def test_the_same_question_twice_is_answered_once(self):
        for said, kind in (("What time is it? What's the time?", "time"), ("Who are you? What are you?", "about"),
                           ("What was that? Say it again.", "repeat"), ("What's the date? What day is it?", "date"),
                           ("Can you say that again? Can you repeat it?", "repeat")):
            with self.subTest(said):
                self.assertEqual([c.kind for c in commands_in(said)], [kind])

    def test_two_questions_puck_answers_itself(self):
        for said, kinds in (("Who are you and what can you do?", ["about", "abilities"]),
                            ("What version are you running and what's new?", ["about_firmware", "whats_new"]),
                            ("How's your battery? How's your Wi-Fi?", ["battery", "wifi"]),
                            ("Can you repeat that, and make a note of it?", ["repeat", "note_that"])):
            with self.subTest(said):
                self.assertEqual([c.kind for c in commands_in(said)], kinds)
        asked = commands_in("How cold is it in Boston? Is it going to rain?")
        self.assertEqual([(c.label, c.place) for c in asked], [("", "Boston"), ("rain", "Boston")])

    def test_but_a_question_about_the_one_before_it_is_no_other(self):
        for said, kind in (("How long is left? When is it done?", "timer_query"),
                           ("Sorry, I didn't catch that. Could you say it again?", "repeat"),
                           ("What's your battery at, and is it charging?", "battery"),
                           ("What's on my to-do list? Is there anything left?", "todo_read"),
                           ("Did you set the timer? How long is left?", "timer_query")):
            with self.subTest(said):
                self.assertEqual([c.kind for c in commands_in(said)], [kind])
        self.assertIsNone(commands.parse("What's EDTA? Who are you?"))   # (the model knows both)

    async def test_a_note_that_only_tells_of_a_timer_says_that_none_runs(self):
        self.assertEqual(await self.say("Note that I loaded the gel and set a timer for 45 minutes."),
                         "Noted. I haven't set a timer for it.")

    async def test_but_it_stays_one_note(self):
        for said in ("I loaded the gel and set a timer for 45 minutes",
                     "We should spin it and add tips to my to-do list",
                     "The kit says to spin it. Set a timer for 5 minutes",
                     "The gel started and ran for 45 minutes, then smeared",
                     "I'm going to load it and set a timer for 45 minutes",
                     "We set a timer for 5 minutes and added buffer"):
            with self.subTest(said):
                await self.say(f"Note that {said}.")
                self.assertEqual(self.notes()[-1], said)
        self.assertEqual((self.running(), todo.open_items()), ([], []))

    def test_but_what_is_taught_wished_or_dictated_is_one_thing(self):
        for said in ("When I say gel time, set a 45-minute gel timer and note that the gel started.",
                     "I wish you could set a timer and note it down.",
                     "Start a lab entry, I set a timer and add buffer.",
                     "Add spin the tubes and set a timer to my to-do list.", "Set a timer for 5 minutes, can you?",
                     "Set a timer for 5 minutes and tell me when it's done.",
                     "Set a timer for 5 minutes and stir the tube.",
                     "Remind me in 5 minutes to check the gel and note the time.", "Set a, a timer for ten minutes."):
            with self.subTest(said):
                self.assertEqual(len(in_turn(said)), 1)

    def test_a_timer_is_named_after_what_it_is_to_remind_of(self):
        for said in ("Set a timer for 5 minutes and remind me to flip the gel.",
                     "Remind me to flip the gel and set a timer for 5 minutes."):
            with self.subTest(said):
                self.assertEqual(in_turn(said), [("timer_set", 300, "flip the gel")])

    async def test_a_length_or_a_thing_to_do_that_was_asked_for_and_then_something_else(self):
        self.assertEqual(await self.say("Set a timer for the gel."), "For how long?")
        self.assertEqual(await self.say("Five minutes. And note that it runs at 120 volts."),
                         "Timer set for 5 minutes: gel. Noted.")
        self.assertEqual(await self.say("Add something to my to-do list."), "What should I add?")
        self.assertEqual(await self.say("Order tips. And set a timer for ten minutes."),
                         "Added: Order tips. Timer set for 10 minutes.")

    async def test_the_question_for_a_length_comes_last(self):
        self.assertEqual(await self.say("Set a timer and note that the gel started."), "Noted. For how long?")
        self.assertEqual(await self.say("Five minutes."), "Timer set for 5 minutes.")

    async def test_typed_on_the_phone_too(self):
        got = await ask.answer(self.ctx, "Set a timer for 5 minutes and note that the gel started.", "phone")
        self.assertEqual((got["say"], got["timer"]["seconds"]), ("A timer for 5 minutes. Noted.", 300))
        self.assertEqual(self.notes(), ["The gel started"])
        got = await ask.answer(self.ctx, "Note that lane 3 is empty and set a timer for 5 minutes for the wash.",
                               "phone")
        self.assertEqual((got["say"], got["timer"]),
                         ("Noted. A timer for 5 minutes: wash.", {"seconds": 300, "label": "wash"}))

    async def test_but_behind_the_lock_screen_nothing_comes_along_with_a_stop(self):
        self.s._locked = True
        self.assertEqual(await self.say("Stop. What's on my to-do list?"), session.LOCKED_SAY)

    def test_what_was_kept_of_it_is_found_to_be_deleted(self):
        said = "Note that lane 3 is the control and set a timer for 45 minutes."
        own = forget.users_own_texts(mock.Mock(asked=lambda: [said], dictated=lambda: ""))
        self.assertIn(forget.norm("Lane 3 is the control"), own)
        # (as it was kept until today)
        self.assertIn(forget.norm("Lane 3 is the control and set a timer for 45 minutes"), own)

    async def test_the_next_step_and_then_something_else(self):
        folder = notebook.NOTEBOOK_DIR.parent
        (folder / "colony-cracking.md").write_text("# Colony Cracking\n\n## Steps\n\n### Pick a colony\n"
                                                   "### Leave it on the bench\n### Load it\n")
        self.ctx.protocols = protocols.Runs(folder / "runs.json")
        with mock.patch.object(protocols, "PROTOCOLS_DIR", folder):
            await self.say("Run the colony cracking protocol.")
            self.assertEqual(await self.say("Next. And set a timer for 5 minutes."),
                             "Step 2. Leave it on the bench. Timer set for 5 minutes.")


class ThanksFirst(FastTalk):
    """"Great, set a timer for ten minutes" went to the model, which can only talk."""

    async def test_an_order_after_a_word_of_thanks_or_a_remark_is_done(self):
        for said in ("Thanks. Set a timer for ten minutes.", "Great, set a timer for ten minutes.",
                     "Hmm, okay, set a timer for ten minutes.", "The gel is running. Set a timer for ten minutes.",
                     "The gel is running, set a timer for ten minutes.",
                     "I just loaded the gel, so set a timer for ten minutes.",
                     "I'm loading the gel now, can you set a timer for ten minutes?"):
            with self.subTest(said):
                self.assertEqual(await self.say(said), "Timer set for 10 minutes.")
        self.assertEqual(await self.say("Before I forget, note that lane 3 is the control."), "Noted.")
        self.assertEqual(await self.say("We're out of tips. Put tips on my to-do list."), "Added: Tips.")
        self.assertEqual(self.ctx.asked, [])

    def test_but_what_is_read_out_or_told_is_no_order(self):
        for said in ("The protocol says: set a timer for 5 minutes.",
                     "The kit says to spin it. Set a timer for 5 minutes.", "Dave said, set a timer for 5 minutes.",
                     "We loaded the gel and set a timer for 45 minutes.",
                     "I just loaded the gel and set a timer for 45 minutes.",
                     "When the gel is done, set a timer for 5 minutes.",
                     "You need to spin it and set a timer for 5 minutes.",
                     "How do I pour a gel and set a timer for 5 minutes?",
                     "Did I note that and set a timer for 5 minutes?", "Dave, set a timer for 5 minutes."):
            with self.subTest(said):
                self.assertIsNone(commands.parse(said))


class ToARingingTimer(FastTalk):
    """"Stop. Set a timer for ten minutes": the gel's rang on, an earlier one was cancelled, and none was set."""

    def ring(self, at_wake=False, more=()):
        self.begin()
        self.ws.timers[:] = [{"label": "gel", "remaining": 0, "ringing": True}, *more]
        self.s._alarm_session, self.s._ringing_at_wake = not at_wake, at_wake

    async def test_it_is_turned_off_and_the_new_one_is_set(self):
        for said in ("Stop. Set a timer for ten minutes.", "Stop, set a ten minute timer.",
                     "Thanks. Set a timer for ten minutes.", "Stop talking and set a timer for ten minutes.",
                     "Cancel that. Set a timer for ten minutes."):
            for at_wake in (False, True):
                with self.subTest(said, at_wake=at_wake):
                    self.ring(at_wake, [{"label": "10 minute", "remaining": 400}])
                    self.assertEqual(await self.say(said), "Timer stopped. Timer set for 10 minutes.")
                    self.assertEqual(self.running(), [(400, "10 minute"), (600, "10 minute")])

    async def test_ten_more_minutes(self):
        for said in ("Okay, ten more minutes.", "Another ten minutes, please.", "Ten minutes longer.",
                     "Snooze for ten minutes.", "Give it ten more minutes.", "Set another one for ten minutes."):
            for at_wake in (False, True):
                with self.subTest(said, at_wake=at_wake):
                    if at_wake and "one" in said:
                        continue   # (woken for something else, "another one" may be a second)
                    self.ring(at_wake)
                    self.assertEqual(await self.say(said), "Timer stopped. Timer set for 10 minutes.")
                    self.assertEqual(self.running(), [(600, "10 minute")])

    async def test_said_twice_it_is_still_only_the_one_that_rings(self):
        for said in ("Stop! Stop the timer!", "Stop it. Turn off the timer.", "Thanks. Cancel the timer.",
                     "Stop, turn it off, turn it off."):
            for at_wake in (False, True):
                with self.subTest(said, at_wake=at_wake):
                    self.ring(at_wake, [{"label": "PCR", "remaining": 400}])
                    await self.say(said)
                    self.assertEqual(self.running(), [(400, "PCR")])

    async def test_a_name_behind_the_stop_may_be_the_one_that_rings(self):
        self.ring(more=[{"label": "PCR", "remaining": 400}])
        self.assertEqual(await self.say("Stop. Cancel the gel timer."), "Cancelled the gel timer.")
        self.assertEqual(self.running(), [(400, "PCR")])
        self.ring(more=[{"label": "PCR", "remaining": 400}])
        await self.say("Stop. Cancel the PCR timer.")
        self.assertEqual(self.running(), [])

    async def test_once_more(self):
        for said in ("Restart the timer.", "Start it again, please.", "Restart it."):
            with self.subTest(said):
                self.ring()
                self.assertEqual(await self.say(said), "Timer stopped. For how long?")
                self.assertEqual(await self.say("Ten minutes."), "Timer set for 10 minutes.")
                self.assertEqual(self.running(), [(600, "10 minute")])

    async def test_one_without_its_length(self):
        for said, asked, name in (("Set a timer for the PCR.", "For how long?", "PCR"),
                                  ("Remind me to check the plates.", "When?", "check the plates"),
                                  ("Set a timer for the PCR for five minutes, no, ten.",
                                   "Is that 5 minutes or 10 minutes?", "PCR")):
            with self.subTest(said):
                self.ring()
                self.assertEqual(await self.say(said), f"Timer stopped. {asked}")
                await self.say("Ten minutes.")
                self.assertEqual(self.running(), [(600, name)])

    async def test_a_question_behind_the_stop(self):
        self.ring()
        self.assertEqual(await self.say("Stop. What's the boiling point of ethanol?"),
                         "Timer stopped. I left the rest: ask me that again.")
        self.assertFalse(self.s._end_after_reply)   # (it stays, to hear it)

    def test_but_talk_beside_it_is_none_of_that(self):
        for said in ("Can you hand me ten more tubes?", "We need ten more minutes on the gel.", "Is that the gel?",
                     "Note that lane 3 is empty."):
            with self.subTest(said):
                self.assertEqual(commands.parse_alarm_reply(said).kind, "alarm_ignore")
        self.assertEqual(commands.parse_alarm_reply("Okay, how long is left on the PCR timer?").kind, "timer_query")
        self.assertEqual(commands.parse_alarm_reply("Okay, thanks."), Command("stop"))
        for echo in ("The gel timer is done. Say stop to turn it off.",
                     "Did you mean: flashlight off? Say yes, and I will."):
            self.assertEqual(commands.parse_alarm_reply(echo).kind, "alarm_ignore", echo)   # (Puck's own voice)

    async def test_what_was_just_set_is_taken_back_and_another_set(self):
        await self.say("Set a timer for 20 minutes for the gel.")
        self.assertEqual(await self.say("Cancel that. Set a timer for ten minutes for the PCR."),
                         "Cancelled the gel timer. Timer set for 10 minutes: PCR.")
        self.assertEqual(self.running(), [(600, "PCR")])
        await self.say("Set a timer for 20 minutes for the gel.")
        await self.say("No, make it ten. And note that it runs hot.")
        self.assertEqual(self.running(), [(600, "PCR"), (600, "gel")])


class MakeANoteOfThat(FastTalk):
    """"Make a note of that.": "Noted.", and the notebook said "Of that". "Note that down." wrote "Down", and "Remember
    that for next time." kept "For next time"."""

    ASKED, ANSWER = "How much of the miniprep do I load?", ("Load 4.2 microliters.", "That is 500 nanograms.")

    def written(self):
        last = notebook.last_entry()
        return last[1] if last else None

    async def test_the_answer_is_written_down_with_its_question_and_said(self):
        for said in ("Make a note of that.", "Note that down.", "Note that please.", "Can you note that for me?",
                     "Write that down.", "Write it down, please.", "Write down the answer.", "Note that number.",
                     "Put that in my notebook.", "Great, make a note of that.",
                     "That's really useful. Write that down."):
            with self.subTest(said):
                self.begin(replies=self.ANSWER)
                await self.say(self.ASKED)
                self.assertEqual(await self.say(said),
                                 "Noted, with your question: Load 4.2 microliters. That is 500 nanograms.")
                self.assertEqual(self.written(), " ".join((self.ASKED, *self.ANSWER)))
        await self.say("What time is it?")   # (Puck's own answers say all by themselves)
        self.assertRegex(await self.say("Make a note of that."), r"^Noted: It's [\d:]+ [AP]M\.$")

    async def test_what_they_had_told_puck_is_what_they_mean(self):
        await self.say("Lane 3 is empty.")
        self.assertEqual(await self.say("Make a note of that."), "Noted: Lane 3 is empty.")
        self.assertEqual(await self.say("The gel ran at 120 volts. Write that down."), "Noted.")
        self.assertEqual(self.written(), "The gel ran at 120 volts")
        self.assertEqual(await self.say("What time is it? Make a note of that."), f"{self.written()} Noted.")

    async def test_the_memory_keeps_it_the_same_way(self):
        self.begin(replies=self.ANSWER)
        await self.say(self.ASKED)
        self.assertEqual(await self.say("Remember that for next time."),
                         "I'll remember, with your question: Load 4.2 microliters. That is 500 nanograms.")
        self.assertEqual([f.text for f in memory.read()], [" ".join((self.ASKED, *self.ANSWER))])
        self.assertEqual(await self.say("Make a note of that too."),   # (the same that, not "I'll remember, with ...")
                         "Noted, with your question: Load 4.2 microliters. That is 500 nanograms.")
        self.assertEqual(await self.say("Note that lane 3 is empty and remember that for next time."),
                         "Noted. I'll remember that.")
        self.assertEqual((self.written(), memory.read()[-1].text), ("Lane 3 is empty", "Lane 3 is empty"))

    def test_why_they_want_it_is_not_what_is_written_down(self):
        for said in ("Make a note of that, it's important.", "Write that down so I don't forget it.",
                     "Write it down, I'll need it tomorrow.", "Make a note of that, okay?",
                     "Note that, it's important.", "Can you make a note of that for me? I'll need it later.",
                     "Write that down because Dave has to know."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said), Command("note_that"))
        for said in ("Remember that, it's important.", "Remember that. I'll need it later.",
                     "Remember that so I don't forget."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said), Command("remember_that"))

    def test_what_follows_is_what_to_write_down(self):
        for said in ("Make a note of this. The gel is running.", "Make a note of that. The gel is running.",
                     "Make a note of this, the gel is running."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said), Command("note", text="The gel is running"))

    async def test_what_is_looked_up_has_to_be_there_first(self):
        async def look_up(convo, text, query):
            queries.append(query)
            convo.messages += [{"role": "user", "content": text}, {"role": "assistant", "content": "At 88 degrees."}]
            yield "At 88 degrees."
        queries = []
        with mock.patch.object(self.ctx.brain, "web", True, create=True), \
                mock.patch.object(self.ctx.brain, "look_up", look_up, create=True):
            self.assertEqual(await self.say("Look up what agarose melts at and write it down."),
                             "At 88 degrees. Now say make a note of that, and I will.")
            self.assertEqual(queries, ["what agarose melts at"])
            self.assertIsNone(self.written())
            self.assertEqual(await self.say("Make a note of that."), "Noted, with your question: At 88 degrees.")
            got = await ask.answer(self.ctx, "Look up what agarose melts at and write it down.", "phone")
            self.assertEqual(got["say"], "At 88 degrees. Now say make a note of that, and I will.")

    async def test_and_so_has_what_the_model_is_asked(self):
        """"What does ethanol boil at? Make a note of that." was answered, and nothing said that no note was made."""
        async def reply(convo, text):
            convo.messages += [{"role": "user", "content": text}, {"role": "assistant", "content": answers[0]}]
            yield answers[0]
        with mock.patch.object(self.ctx.brain, "reply", reply):
            answers = ["At 78 degrees."]
            for behind, then in ((" Make a note of that.", " Now say make a note of that, and I will."),
                                 (" And write that down, please.", " Now say make a note of that, and I will."),
                                 (" Remember that.", " Now say remember that, and I will."), ("", ""),
                                 (" I want to note that.", ""), (" It's for Kim.", "")):
                with self.subTest(behind):
                    self.assertEqual(await self.say("What does ethanol boil at?" + behind), "At 78 degrees." + then)
                    self.assertIsNone(self.written())
                    got = await ask.answer(self.ctx, "What does ethanol boil at?" + behind, "phone")
                    self.assertEqual(got["say"], "At 78 degrees." + then)
            self.assertEqual(await self.say("Make a note of that."), "Noted, with your question: At 78 degrees.")
            answers = ["I've made a note of that."]   # (what the model claims is put right, and that is enough)
            said = await self.say("What does ethanol boil at? Make a note of that.")
            self.assertNotIn("Now say", said)
            self.assertNotIn("I've made", said)

    async def test_nothing_said_yet_it_asks_what(self):
        self.assertIn("I'm writing", await self.say("Make a note of that."))   # (an entry is opened for it)
        self.assertIsNone(self.written())
        self.begin()
        self.assertIn("don't know what to remember", await self.say("Remember that for next time."))
        self.assertEqual(memory.read(), [])
        got = await ask.answer(self.ctx, "Make a note of that.", "phone")
        self.assertIn("don't know what to write", got["say"])

    def test_but_what_has_words_of_its_own_is_noted_as_it_was(self):
        for said, text in (("Note that it is hot.", "It is hot"), ("Note that the answer is 42.", "The answer is 42"),
                           ("Write down that the OD was 0.6.", "The OD was 0.6"),
                           ("Write that down: the OD was 0.6.", "The OD was 0.6"),
                           ("Remember that that one is mine.", "That one is mine"),
                           ("Remember this: the tips are in drawer two.", "The tips are in drawer two")):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).text, text)
        for said, text in (("Note that I need it tomorrow.", "I need it tomorrow"),
                           ("Note that, because of the heat, the gel ran fast.",
                            "Because of the heat, the gel ran fast"),
                           ("Remember that before lunch the hood is booked.", "Before lunch the hood is booked"),
                           ("Write this down before I forget: the hood is booked.",
                            "Before I forget: the hood is booked"),
                           ("Write that down: it's important to spin first.", "It's important to spin first")):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).text, text)
        for said in ("Take a note.", "Note that.", "Log that.", "Write this down.", "Put this in my notebook."):
            with self.subTest(said):   # (the words may be about to come)
                self.assertEqual(commands.parse(said), Command("note_start"))
        for said in ("Should I write that down?", "Did you write that down?", "Do you remember that?",
                     "Remember that one?", "Don't write that down.", "Put that in the freezer.",
                     "Write that number on the tube.", "Write down the recipe for LB.",
                     "What does ethanol boil at? Make a note of that."):
            with self.subTest(said):
                self.assertIsNone(commands.parse(said))


class InOtherWords(FastTalk):
    """Requests that no pattern took: the model said that it had set the timer, or deleted the note."""

    def test_a_timer(self):
        for said, seconds, label in (
                ("Can you time ten minutes for me?", 600, ""), ("Time ten minutes for the gel.", 600, "gel"),
                ("Time the gel for 45 minutes.", 2700, "gel"), ("Put ten minutes on the clock.", 600, ""),
                ("Set ten minutes on the timer.", 600, ""),
                ("Tell me in half an hour to check the gel.", 1800, "check the gel"),
                ("Tell me to check the gel in half an hour.", 1800, "check the gel"),
                ("Tell me in ten minutes.", 600, ""),
                ("Remind me in 2 hours that the gel is done.", 7200, "gel"),
                ("Remind me in 20 minutes that my bus leaves.", 1200, "bus leaves"),
                ("Remind me in an hour that I need to feed the cells.", 3600, "feed the cells")):
            with self.subTest(said):
                self.assertEqual(in_turn(said), [("timer_set", seconds, label)])
        self.assertEqual(commands.parse("Restart the timer."), Command("timer_extend"))   # (it can't, and says so)

    async def test_a_note_can_not_be_deleted_and_it_says_where_it_can(self):
        self.assertEqual(await self.say("Can you delete my last note?"),
                         "I can't delete a note. You can take one out on the dashboard, under Notebook.")
        await self.say("Note that lane 3 is empty.")
        for said in ("Delete my last note.", "Take that note out of my notebook.", "Erase the last entry.",
                     "Delete the note I just made."):
            with self.subTest(said):
                self.assertRegex(await self.say(said),
                                 r"^I can't delete a note\. Your last one is from today at [\d:]+ [AP]M\. ")
        self.assertEqual(notebook.last_entry()[1], "Lane 3 is empty")

    def test_but_talk_of_the_same_words_is_none(self):
        for said in ("Tell me in a minute.", "Tell me in two sentences what PCR is.", "Time flies.",
                     "Time ten samples.", "The first ten minutes on the clock were fine.", "How do I delete a note?",
                     "Erase the board.", "Tell me in detail how a gel works."):
            with self.subTest(said):
                self.assertIsNone(commands.parse(said))
        for said, kind in (("Put five more minutes on the timer.", "timer_extend"),
                           ("Delete that for good.", "forget_last"),
                           ("Remove the last item from my to-do list.", "todo_remove"), ("Take a note.", "note_start"),
                           ("Delete the last timer.", "timer_cancel")):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, kind)


class PutRight(FastTalk):
    """"No, fifteen.", right after "Timer set for 50 minutes": only with a unit or a "make it" was it put right, and the
    timer went on for fifty."""

    async def after(self, first, then, *running):
        self.begin()
        await self.say(first)
        said = await self.say(then)
        self.assertEqual(self.running(), list(running), f"{first} {then} -> {said}")
        return said

    async def test_in_the_next_breath(self):
        for said in ("No, fifteen.", "Fifteen, not fifty.", "Not fifty, fifteen.", "Actually, fifteen minutes.",
                     "Sorry, fifteen.", "No wait, fifteen.", "I said fifteen, not fifty.", "Fifteen minutes, sorry.",
                     "That's wrong, it's fifteen.", "Hang on, make it fifteen please.", "Not fifty minutes. Fifteen."):
            with self.subTest(said):
                self.assertEqual(await self.after("Set a timer for 50 minutes.", said, (900, "15 minute")),
                                 "Timer set for 15 minutes.")

    async def test_a_bare_number_is_in_the_unit_they_used(self):
        await self.after("Set a timer for 45 seconds.", "No, thirty.", (30, "30 second"))
        await self.after("Set a timer for 6 hours for the digest.", "Sixteen, not six.", (57600, "digest"))
        await self.after("Set a timer for 60 minutes.", "No, sixteen.", (960, "16 minute"))   # (Puck says "1 hour")
        await self.after("Set a timer for 5 hours.", "No, minutes!", (300, "5 minute"))
        await self.after("Set a timer for 5 hours.", "No, six.", (21600, "6 hour"))
        self.assertEqual(await self.say("No, sixteen."), "Timer set for 16 hours.")
        self.assertEqual(await self.say("No, sixty."), "The longest timer I can set is 24 hours.")

    async def test_no_and_then_all_of_it_again(self):
        await self.after("Set a timer for 50 minutes.", "No, set a timer for fifteen minutes.", (900, "15 minute"))
        await self.after("Set a timer for 50 minutes for the gel.", "No, set a timer for 15 minutes.", (900, "gel"))
        self.assertEqual(await self.after("Set a timer for the gel for 50 minutes.",
                                          "No, set a 15 minute timer for the PCR.", (900, "PCR")),
                         "Cancelled the gel timer. Timer set for 15 minutes: PCR.")
        await self.after("Set a timer for 50 minutes.", "No, set another one for fifteen minutes.",
                         (3000, "50 minute"), (900, "15 minute"))

    async def test_taken_back(self):
        for said in ("Actually, don't.", "No, don't.", "Actually, no.", "Don't set it."):
            with self.subTest(said):
                await self.after("Set a timer for 50 minutes.", said)

    async def test_in_the_same_breath(self):
        for said, *timer in (("Set a timer for five minutes. Actually make it ten.", 600, "10 minute"),
                             ("Set a 5 minute timer for the gel. No, make it 10.", 600, "gel"),
                             ("Set a timer for 45 seconds, I mean thirty.", 30, "30 second"),
                             ("Set a timer for 5 minutes. Make it 10. And note that it ran.", 600, "10 minute")):
            with self.subTest(said):
                self.begin()
                await self.say(said)
                self.assertEqual(self.running(), [tuple(timer)])
        self.begin()
        await self.say("Set a timer for five minutes. Actually, don't.")
        self.assertEqual(self.running(), [])
        for said in ("Set a timer for the gel for five minutes, no, ten.",
                     "Remind me in 5 minutes, sorry, 10, to check the gel."):
            self.assertEqual(await self.say(said), "Is that 5 minutes or 10 minutes?")   # (as for "no, ten minutes")

    async def test_but_talk_leaves_it_alone(self):
        for said in ("Sorry, one second.", "No, wait a minute.", "Hang on, 5 minutes.", "Wait 15 minutes.",
                     "No, two bands.", "Sorry, fifteen?", "Ten, not five.", "Actually, 15 samples.", "Fifteen of them.",
                     "No."):
            with self.subTest(said):
                await self.after("Set a timer for 50 minutes.", said, (3000, "50 minute"))
        self.assertEqual(in_turn("Set a timer for 5 minutes for sample no. 10."), [("timer_set", 300, "sample no 10")])
        for_the_next = commands.parse("Set a timer for 5 minutes, and then make it 10 for the next one.")
        self.assertEqual(for_the_next.seconds, 300)


class TheUnitOnce(unittest.TestCase):
    """"5 minutes for the gel and 10 for the PCR" was one timer, called "gel and 10 for the"."""

    def test_said_with_the_first_it_is_every_ones(self):
        gel, pcr, blot = ("timer_set", 300, "gel"), ("timer_set", 600, "PCR"), ("timer_set", 900, "blot")
        for said, timers in (
                ("Set a timer for 5 minutes for the gel and 10 for the PCR.", [gel, pcr]),
                ("Set a timer for 5 minutes for the gel, 10 for the PCR and 15 for the blot.", [gel, pcr, blot]),
                ("Set a timer for the gel for 5 minutes and the PCR for 10.", [gel, pcr]),
                ("Set a timer for the gel for 5 minutes, the PCR for 10 and the blot for 15.", [gel, pcr, blot]),
                ("Remind me to run the gel in 5 minutes and the PCR in 10.", [("timer_set", 300, "run the gel"), pcr]),
                ("Set a timer for 5 minutes for the gel and one for 10 for the PCR.", [gel, pcr])):
            with self.subTest(said):
                self.assertEqual(in_turn(said), timers)

    def test_a_list_with_names(self):
        for said in ("Set a timer for 5 minutes for the gel, 10 minutes for the PCR and 15 minutes for the blot.",
                     "Set three timers: 5 minutes for the gel, 10 minutes for the PCR and 15 for the blot.",
                     "Set a timer for the gel, 5 minutes, one for the PCR, 10 minutes, and one for the blot for 15."):
            with self.subTest(said):
                self.assertEqual(in_turn(said), [("timer_set", 300, "gel"), ("timer_set", 600, "PCR"),
                                                 ("timer_set", 900, "blot")])

    def test_but_other_numbers_are_no_minutes(self):
        for said, *timer in (
                ("Remind me in an hour to thaw 3 vials for the gel and 2 for the rest.", 3600, "thaw 3 vials for the gel and 2 for the rest"),
                ("Remind me in 10 minutes to dilute the culture 1 in 10.", 600, "dilute the culture 1 in 10"),
                ("Set a timer for 5 minutes for the gel and 10 microliters for it.", 300, "gel and 10 microliters for it"),
                ("Set a timer for 5 minutes for lanes 3 and 10 for the blot.", 300, "lanes 3 and 10 for the blot"),
                ("Set a timer for the next 5 minutes.", 300, ""), ("Set a timer for the length of 5 minutes.", 300, ""),
                ("Set a timer for 5 minutes and 10 for the PCR.", 310, "PCR")):
            with self.subTest(said):
                self.assertEqual(in_turn(said), [("timer_set", *timer)])
        which = commands.parse("Set a timer for the gel for 5 minutes and the gel runs for 10 minutes.")
        self.assertEqual(which.kind, "timer_ask")
        without_a_name = commands.parse("Set a timer for 5 minutes and another for 10.")
        self.assertEqual(without_a_name.kind, "timer_multi")   # (which asks)


class AtFortyTwoDegrees(unittest.TestCase):
    """A timer "for the heat shock at 42 degrees" was refused: "I can only set timers for a length of time"."""

    def test_what_is_measured_is_no_hour(self):
        for said, *timer in (("Set a 45 second timer for the shock at 42 degrees.", 45, "shock at 42 degrees"),
                             ("Set a 45 minute timer for the gel at 120 volts.", 2700, "gel at 120 volts"),
                             ("Set a 10 minute timer for the spin at 4000 rpm.", 600, "spin at 4000 rpm"),
                             ("Set a 10 minute timer for the spin at 4.", 600, "spin at 4"),
                             ("Set a 30 minute timer at 37 degrees.", 1800, ""),
                             ("Set a 20 minute timer for this morning's gel.", 1200, "morning's gel")):
            with self.subTest(said):
                self.assertEqual(in_turn(said), [("timer_set", *timer)])
        self.assertEqual(commands.parse("Remind me to check the gel at 120 volts.").text, "In how long?")

    def test_but_an_hour_is_one(self):
        for said in ("Set a 10 minute timer at 3.", "Set a 10 minute timer for the meeting at 3 pm.",
                     "Set a timer at 3.", "Set an alarm at 7 30.", "Set an alarm at 7:30.",
                     "Set a 20 minute timer this afternoon."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, "timer_clock")
        for said in ("Remind me at 5 I need to leave.", "Remind me to flip the plates at 3.",
                     "Remind me to check the plates at 10 in the morning.", "Remind me at noon to eat."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, "reminder_set")   # (reminders.py, 2026-12-24)


class RingsOnce(FastTalk):
    """"Set a repeating timer for 10 minutes." -- "Timer set for 10 minutes: repeating." -- and it rang once."""

    async def test_it_says_so_and_offers_the_first(self):
        for said, length, timer in (
                ("Set a repeating timer for 10 minutes.", "10 minutes", (600, "10 minute")),
                ("Remind me every 10 minutes to flip the tube for an hour.", "10 minutes", (600, "flip the tube")),
                ("Every half hour, remind me to check the pH.", "30 minutes", (1800, "check the pH")),
                ("Set a timer for 5 minutes, three times.", "5 minutes", (300, "5 minute")),
                ("Set a recurring reminder to swirl every hour.", "1 hour", (3600, "swirl"))):
            with self.subTest(said):
                self.begin()
                self.assertEqual(await self.say(said), f"I can only ring once. Shall I set the first, for {length}?")
                self.assertEqual(self.running(), [])
                await self.say("Yes.")
                self.assertEqual(self.running(), [timer])

    async def test_another_length_is_an_answer_too(self):
        await self.say("Remind me every 10 minutes to flip the tube.")
        self.assertEqual(await self.say("No, twenty minutes."), "Timer set for 20 minutes: flip the tube.")
        self.assertEqual(await self.say("Set a repeating timer."), "I can only ring once. For how long?")

    async def test_days_are_no_length(self):
        for said in ("Remind me every morning to feed the cells.", "Remind me every other day to split the cells."):
            with self.subTest(said):
                self.assertEqual(await self.say(said), "I can only remind you once at a time. When first?")

    def test_but_every_is_a_word_like_others(self):
        for said, *timer in (("Set a timer for 5 minutes for every sample.", 300, "every sample"),
                             ("Set a timer for 5 minutes to invert it 3 times.", 300, "invert it 3 times"),
                             ("Set a timer for 5 minutes for the repeat PCR.", 300, "repeat PCR"),
                             ("Remind me in ten minutes to swirl it every minute.", 600, "swirl it every minute"),
                             ("Remind me in an hour to feed the cells every day.", 3600, "feed the cells every day")):
            with self.subTest(said):
                self.assertEqual(in_turn(said), [("timer_set", *timer)])
        for said in ("We swirl it every 10 minutes.", "The timer rings every 10 minutes.",
                     "How do I set a repeating timer?"):
            with self.subTest(said):
                self.assertIsNone(commands.parse(said))


class HoldsOn(FastTalk):
    """Puck asks something, and they need a moment: "Just a second" was a timer of one second, and "Hold on, let me
    think" a thing to do."""

    async def test_a_moment_to_think_is_no_answer(self):
        for moment in ("Just a second.", "Hold on, let me think.", "Wait a minute.", "Um.", "I don't know yet."):
            with self.subTest(moment):
                self.begin()
                self.assertEqual(await self.say("Set a timer for the gel."), "For how long?")
                self.assertEqual(await self.say(moment), "Take your time.")
                self.assertEqual(self.running(), [])
                self.assertEqual(await self.say("Ten minutes."), "Timer set for 10 minutes: gel.")
                await self.say("Add something to my to-do list.")
                self.assertEqual(await self.say(moment), "Take your time.")
                self.assertEqual(todo.open_items(), [])
                self.assertEqual(await self.say("Order tips."), "Added: Order tips.")
                self.assertIn("Removed", await self.say("Remove order tips from my to-do list."))

    async def test_nor_is_it_part_of_the_answer(self):
        await self.say("Add something to my to-do list.")
        self.assertEqual(await self.say("Hold on, let me think. Order tips."), "Added: Order tips.")
        await self.say("Set a timer.")
        self.assertEqual(await self.say("Just a second. Five minutes."), "Timer set for 5 minutes.")

    async def test_five_to_ten_minutes_is_not_ten(self):
        await self.say("Set a timer for the gel.")
        self.assertEqual(await self.say("Five to ten minutes."), "Is that 5 minutes or 10 minutes?")
        self.assertEqual(await self.say("Ten."), "Timer set for 10 minutes: gel.")

    async def test_a_bare_number_is_in_the_unit_puck_asked_in(self):
        await self.say("Set a timer for 45 or 30 seconds.")
        self.assertEqual(await self.say("Thirty."), "Timer set for 30 seconds.")

    async def test_a_time_of_day_is_not_a_length(self):
        for asked, when in (("Set an alarm.", "7:30."), ("Set a timer.", "Until 3 pm.")):
            with self.subTest(when):
                self.begin()
                await self.say(asked)
                self.assertIn("length of time", await self.say(when))
                self.assertEqual(self.running(), [])
                self.assertEqual(await self.say("Twenty minutes."), "Timer set for 20 minutes.")

    async def test_but_a_minute_is_a_length_and_checking_the_freezer_a_thing_to_do(self):
        for said, seconds in (("A minute.", 60), ("One minute.", 60), ("Wait 5 minutes.", 300), ("1:30.", 90), ("Five.", 300)):
            with self.subTest(said):
                self.begin()
                await self.say("Set a timer.")
                await self.say(said)
                self.assertEqual([s for s, _ in self.running()], [seconds])
        await self.say("Add something to my to-do list.")
        self.assertEqual(await self.say("Wait for the gel."), "Added: Wait for the gel.")
        await self.say("Add something to my to-do list.")
        self.assertIn("Added: Let me check the freezer.", await self.say("Let me check the freezer."))


class WhichOne(FastTalk):
    """Puck asked "Which one?" of timers, of the to-do list and of protocols, and the answer went to the model, which
    can't cancel, cross off or start any of them."""

    PROTOCOLS = "Agrobacterium transformation", "Protoplast transformation", "Miniprep"

    def begin(self, timers=(("gel", 300), ("PCR", 900)), things=("Order tips", "Order tubes")):
        super().begin()
        self.ws.timers = [{"label": label, "remaining": s, "duration": s} for label, s in timers]
        folder = Path(tempfile.mkdtemp(dir=Path(notebook.NOTEBOOK_DIR).parent))
        for title in self.PROTOCOLS:
            (folder / f"{title.split()[0]}.md").write_text(f"# {title}\n\n## Steps\n\n### Thaw the cells\n\n### Wait\n")
        self.ctx.protocols = protocols.Runs(folder / "runs.json")
        patch = mock.patch.object(protocols, "PROTOCOLS_DIR", folder)
        patch.start()
        self.addCleanup(patch.stop)
        for item in todo.open_items():
            todo.remove(item)
        for item in things:
            todo.add(item)

    async def test_the_timer_they_name_is_cancelled(self):
        for answer, left in (("The gel one.", ["PCR"]), ("PCR, please.", ["gel"]), ("The second one.", ["gel"]),
                             ("The five minute one.", ["PCR"]), ("Cancel the gel one.", ["PCR"]), ("Both.", []),
                             ("Um, all of them.", []), ("Neither.", ["gel", "PCR"])):
            with self.subTest(answer):
                self.begin()
                self.assertIn("Which one?", await self.say("Cancel the timer."))
                self.assertRegex(await self.say(answer), "Cancelled" if len(left) < 2 else "Okay")
                self.assertEqual([label for _, label in self.running()], left)

    async def test_the_thing_they_name_is_crossed_off(self):
        for answer, left in (("Order tips.", ["Order tubes"]), ("The tubes.", ["Order tips"]), ("The first one.", ["Order tubes"]),
                             ("Both of them.", []), ("Tips and tubes.", []), ("Never mind.", ["Order tips", "Order tubes"])):
            with self.subTest(answer):
                self.begin()
                self.assertEqual(await self.say("Cross off order."), "Which one: Order tips, or Order tubes?")
                await self.say(answer)
                self.assertEqual(todo.open_items(), left)

    async def test_the_protocol_they_name_is_started(self):
        for asked, answer, title in (("Run the transformation protocol.", "The Agrobacterium one.", "Agrobacterium"),
                                     ("Run the transformation protocol.", "Run the second one.", "Protoplast"),
                                     ("What protocols do you have?", "The miniprep.", "Miniprep"),
                                     ("Start the protocol.", "Miniprep.", "Miniprep")):
            with self.subTest(asked + " " + answer):
                self.begin()
                await self.say(asked)
                self.assertRegex(await self.say(answer), f"^{title}.*Step 1. Thaw the cells.")

    async def test_the_question_stays_open_until_there_is_an_answer(self):
        await self.say("What protocols do you have?")
        self.assertEqual(await self.say("The transformation."),
                         "Which one: Agrobacterium transformation, or Protoplast transformation?")
        self.assertEqual(await self.say("Both."), "One at a time: which one first?")
        self.assertEqual(await self.say("Let me think."), "Take your time.")
        self.assertRegex(await self.say("The second one."), "^Protoplast.* Step 1")

    async def test_both_are_the_two_it_asked_about_last(self):
        self.begin(timers=(("gel 1", 300), ("gel 2", 600), ("PCR", 900)))
        await self.say("Cancel the timer.")
        self.assertEqual(await self.say("The gel one."), "Which one: gel 1, or gel 2?")
        await self.say("Both of them.")
        self.assertEqual(self.running(), [(900, "PCR")])

    async def test_nor_did_it_hear_the_second_of_two_lengths(self):
        self.begin(timers=())
        self.assertEqual(await self.say("Set a timer for five or ten minutes."), "Is that 5 minutes or 10 minutes?")
        self.assertEqual(await self.say("The second one."), "Timer set for 10 minutes.")

    async def test_but_what_is_no_answer_is_what_it_always_was(self):
        for said, timers in (("Set a timer for the gel for five minutes.", 3), ("That's all.", 2), ("What time is it?", 2),
                             ("What did the gel show?", 2), ("Not the gel one.", 2)):
            with self.subTest(said):
                self.begin()
                await self.say("Cancel the timer.")
                self.assertNotIn("Cancelled", await self.say(said))
                self.assertEqual(len(self.running()), timers)
        self.begin(things=("Stop the pump", "Stop the shaker"))
        await self.say("Cross off stop.")
        await self.say("Stop.")
        self.assertEqual(todo.open_items(), ["Stop the pump", "Stop the shaker"])

    async def test_but_the_question_is_over_once_something_else_was_said(self):
        async def another_answer():
            await self.say("How do I pour a gel?")

        async def an_alert():
            await self.s.alert(["The Prusa needs you."])
            while self.s.busy:
                await asyncio.sleep(0.01)

        async def a_tap():
            await self.s.handle_text('{"type": "abort"}')

        for between in (another_answer, an_alert, a_tap):
            with self.subTest(between.__name__):
                self.begin()
                await self.say("Cancel the timer.")
                await between()
                await self.say("The gel one.")
                self.assertEqual(len(self.running()), 2)
                self.assertEqual(self.ctx.asked[-1], "The gel one.")


class WhatIsTheirsStaysHome(unittest.TestCase):
    """"Look up what I told you about Dave's grant" went to a web search service, word for word, and "Find my draft
    paper about the grant" to the paper catalogues."""

    def test_what_they_said_did_or_wrote_is_looked_for_here(self):
        for said in ("Look up what I told you about the competent cell prep.", "Look up what we said about Dave's grant.",
                     "Look up yesterday's notes.", "Look up which primers we used for the knockout.",
                     "Can you look up how much spectinomycin I used?", "Search for the recipe I used for the MS plates.",
                     "Look up what did I use for the electroporation.", "Look up what Dave told me about the grant.",
                     "Look up my experiment from last week.", "Look up my appointment with the dentist.",
                     "Look up where I put the glycerol stocks.", "Look up which enzymes we have.",
                     "Look up the paper I saved about glycerol.", "What did I tell you about the grant? Look it up.",
                     "Find the paper I wrote with Dave.", "Send me the paper I told you about yesterday.",
                     "Can you find my draft paper about the grant?", "Find my PDF about the LucZ3 construct.",
                     "Find the manuscript I'm writing with Rivera.", "Find the paper Dave sent me."):
            with self.subTest(said):
                self.assertEqual(getattr(commands.parse(said), "kind", None), "lookup_own")

    def test_but_what_anybody_may_ask_is_looked_up_online(self):
        for said in ("Look up what I need for a Gibson.", "Look up the battery life of my phone.",
                     "Look up how much agar I should put in a liter.", "Look up what I have to do to clone a gene.",
                     "Look up yesterday's weather.", "Look up how we know the age of the universe.",
                     "Look up why my gel is smearing.", "Look up when we landed on the moon.",
                     "Look up my boss's papers.", "Look up what people used before Taq."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, "lookup")
        for said, about in (("Send me the Mullis 1987 paper.", "mullis 1987"), ("Send me that paper.", ""),
                            ("Find me the latest papers on glycerol.", "glycerol")):
            with self.subTest(said):
                self.assertEqual((commands.parse(said).kind, commands.parse(said).text), ("paper", about))


class ASumWithSomethingOfTheirs(unittest.TestCase):
    """"How much of my 100 micromolar primer do I need for 10 micromolar in 50 microliters?" was looked for in their
    notes, and not found; without "of my" it was worked out."""

    def test_it_is_worked_out(self):
        for said in ("How much of my 100 micromolar primer do I need for 10 micromolar in 50 microliters?",
                     "How much of our 100 micromolar primer stock do I need for 10 micromolar in 50 microliters?"):
            with self.subTest(said):
                self.assertIsNone(commands.parse(said))   # (for the calculators, which read it before the model does)

    def test_but_what_only_their_notes_know_is_looked_for_there(self):
        for said in ("How much of my primer is in the freezer?", "How much did my notes say about agarose?",
                     "Is AB1234 in my plasmid list?",
                     "Search my notes for how to get 10 micromolar from 100 micromolar primer."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, "lookup_own")


class HeardRightIsNotMisheard(unittest.TestCase):
    """"What do you know about CRISPR?" sounds, as a line, like "what do you know about my work": it was answered with
    what Puck remembers about its user, read out to whoever stood there. "Do you know what EDTA is?" was told the
    time."""

    def guessed(self, said: str):
        self.assertIsNone(commands.parse(said), f"{said!r} parses now: use a sentence that doesn't")
        with mock.patch.object(meant.meaning, "available", lambda: False):   # (by its sound alone)
            return meant.guess(said, on_watch=True)

    def test_an_ordinary_question_is_not_the_nearest_command(self):
        for said in ("What do you know about Mars?", "What do you know about CRISPR?", "What have you learned today?",
                     "What have you learned about my boss?", "Do you know what EDTA is?", "Do you know what I mean?",
                     "Do you know what an epoxide is?", "Can you change your mind?", "Which antibiotic are you using?",
                     "What pH are you using?", "How are you?", "What are you up to?", "What's your problem?",
                     "How strong is my voice?", "What's the time limit?", "Speak more or less as loudly as I do."):
            with self.subTest(said):
                self.assertIsNone(self.guessed(said))

    def test_but_a_misheard_command_still_is(self):
        for said, kind in (("Tim the screen.", "screen_brightness"), ("Cane voice guitars.", "voice_set"),
                           ("come back to normal voice.", "voice_set"), ("Check your WiFi stream.", "wifi"),
                           ("What model are you rending?", "about"), ("How's your batteries?", "battery"),
                           ("What's the noise leave all?", "noise"), ("Oh pug, how loud is it in there?", "noise"),
                           ("How is you're wife I signal?", "wifi"), ("What voice is hiss?", "voice_ask")):
            with self.subTest(said):
                self.assertEqual((self.guessed(said) or [None])[0], kind)
        with mock.patch.object(meant.meaning, "available", lambda: False):
            self.assertEqual(meant.guess("increase might gain to maximum.")[0], "mic_gain")   # (on the bench's puck)


class TheOfferGoesTheWayTheyAsked(unittest.TestCase):
    """"Shut off blackout mode." got "Did you mean: blackout mode?", "You're too quiet" got "quieter" and "The screen is
    too bright" got "brighten the screen" -- and the yes did it."""

    def offered(self, said: str, kind: str) -> str | None:
        """What Puck offers once it has found out what `said` is about."""
        self.assertNotEqual(getattr(commands.parse(said), "kind", None), kind, f"{said!r} parses now: no offer needed")
        ways = {phrasing for phrasing, _ in meant.asked(kind)}
        with mock.patch.multiple(meant.meaning, available=lambda: True,
                                 likeness=lambda q, others, wait_s=None: [o in ways for o in others]), \
                mock.patch.object(meant, "SOUNDS", 2.0):   # (found by its meaning)
            got = meant.guess(said)
        self.assertTrue(got is None or got[0] == kind and got[3], got)
        return got and got[3]

    def check(self, kind: str, *cases: tuple[str, str | None]) -> None:
        for said, offer in cases:
            with self.subTest(said):
                self.assertEqual(self.offered(said, kind), offer)

    def test_the_light_and_blackout_mode(self):
        self.check("screen_mode", ("I don't want blackout mode anymore.", "back to normal colours"),
                   ("How do I turn off blackout mode?", "back to normal colours"),
                   ("You're in blackout mode, turn it off.", "back to normal colours"),
                   ("Go back to blackout mode.", "blackout mode"), ("Put yourself in blackout mode.", "blackout mode"))
        for said in ("Enough of the blackout mode.", "I'm done with blackout mode."):   # (done at once, since 2027-01-01)
            self.assertEqual(commands.parse(said), commands.Command("screen_mode", label="normal"), said)
        self.check("flashlight", ("I don't need the flashlight.", "flashlight off"), ("Enough of that flashlight.", "flashlight off"),
                   ("The flashlight, can you turn it off?", "flashlight off"),
                   ("You can turn the flashlight off now.", "flashlight off"),
                   ("I can't see a thing, can I have the flashlight?", "flashlight on"),
                   ("Give me some light, would you?", "flashlight on"),
                   ("Turn on your red flashlight, the one I just edited.", "red flashlight"))

    def test_brighter_louder_and_faster(self):
        self.check("screen_brightness", ("The screen is too bright.", "dim the screen"),
                   ("Your screen is too dim.", "brighten the screen"), ("Make the screen less bright.", "dim the screen"),
                   ("Undim the screen.", "brighten the screen"), ("The screen isn't bright enough.", "brighten the screen"),
                   ("Don't make the screen so bright.", "dim the screen"), ("Why is the screen so dim?", "brighten the screen"),
                   ("Lower your brightness.", "dim the screen"), ("Could the screen be a little darker?", "dim the screen"))
        self.check("volume", ("You're not loud enough.", "louder"), ("You're very quiet.", "louder"), ("You're so loud.", "quieter"),
                   ("Your volume is too low.", "louder"), ("Don't be so loud, Puck.", "quieter"), ("You need not shout.", "quieter"))
        self.check("voice_speed", ("You talk too fast.", "talk slower"), ("You speak so slowly.", "talk faster"),
                   ("Don't talk so fast, Puck.", "talk slower"), ("Speak less quickly.", "talk slower"))
        self.check("mic_gain", ("Your mic is too sensitive.", "turn your mic down"),
                   ("Your mic isn't sensitive enough.", "turn your mic up"))
        self.check("persona_step", ("Be less honest.", "turn your honesty down"), ("You're too serious.", "turn your humor up"),
                   ("Don't be so blunt, Puck.", "turn your honesty down"), ("Turn off your jokes.", "turn your humor down"))
        self.check("voice_set", ("Stop using the TARS voice.", "go back to your normal voice"))

    def test_nothing_is_offered_when_it_is_to_stay_or_is_only_asked_about(self):
        self.check("screen_mode", ("Don't leave blackout mode.", None), ("Are you in blackout mode?", None),
                   ("What does blackout mode do?", None), ("Blackout mode isn't working.", None))
        self.check("flashlight", ("Is the flashlight on?", None), ("Don't turn off the flashlight.", None),
                   ("The flashlight is not working.", None))
        self.check("screen_brightness", ("Don't dim the screen.", None), ("How bright is your screen?", None),
                   ("Can you change the brightness?", None))
        self.check("volume", ("You're loud enough.", None), ("Your volume is good.", None))
        self.check("voice_speed", ("Don't slow down.", None), ("How fast can you talk?", None))
        self.check("persona_step", ("You're so funny.", None))

    def test_the_number_in_it_is_theirs(self):
        """"Put the volume of your speaker to 30 percent" was offered as "set your volume to 50 percent"."""
        self.check("volume", ("Put the volume of your speaker to 30 percent.", "set your volume to 30 percent"),
                   ("Somewhere between 40 and 50 percent, your volume.", None))
        self.check("voice_speed",
                   ("change tabling speed to one hundred ten per cent.", "set your speed to 110 percent"))
        self.check("persona_set", ("Lower your honesty to 50.", "set your honesty to 50 percent"),
                   ("Raise your humor by 10 percent.", None), ("More jokes from you please.", None))

    def test_leaving_blackout_mode_and_speaking_up_are_commands_of_their_own(self):
        for said in ("Shut off blackout mode.", "Kill blackout mode.", "No more blackout mode.", "Quit blackout mode.",
                     "Get out of blackout mode.", "Turn blackout mode off."):
            with self.subTest(said):
                self.assertEqual((commands.parse(said).kind, commands.parse(said).label), ("screen_mode", "normal"))
        self.assertGreater(commands.parse("Speak more loudly.").level, 0)

    def test_but_what_was_offered_right_still_is(self):
        self.check("flashlight", ("Light flashlight.", "flashlight on"))
        self.check("voice_speed", ("See this case but double the speed.", "double your speed"), ("Speak of it faster.", "talk faster"),
                   ("Speak a little slowly.", "talk slower"))
        self.check("persona_step", ("be more tactful with them", "turn your honesty down"))


class OpenTheNotes(unittest.TestCase):
    """"Open the notes from yesterday." started a lab entry, and the question after it was silently written down."""

    def test_the_notes_are_opened_to_be_read(self):
        for said in ("Open my notes.", "Open the last entry.", "Can you open my lab notes?",
                     "Open the lab entry, please."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, "note_read")
        for said in ("Open the notes from yesterday.", "Open my notes on agarose.",
                     "Can you open the entry from Monday?"):
            with self.subTest(said):
                self.assertEqual((commands.parse(said).kind, commands.parse(said).text), ("lookup_own", said))

    def test_but_a_new_one_is_opened_to_be_written(self):
        for said in ("Open a lab entry.", "Open a new entry.", "Open another note.", "Open the new entry.",
                     "Open lab entry.", "Start the lab entry.", "Take notes.", "Let's record a lab note."):
            with self.subTest(said):
                self.assertEqual((commands.parse(said).kind, commands.parse(said).text), ("note_start", ""))
        self.assertEqual(commands.parse("Open a new lab note about the tobacco.").text, "About the tobacco.")


class MovingInAProtocol(unittest.TestCase):
    """"Go to the next step.", "Done, next." and "Go back one step." went to the model, and the protocol stayed where it
    was. "And then?" and "Then what?" were in the lists and could never match."""

    def test_a_step_is_named_in_more_ways_than_one(self):
        for said, kind in (("Go to the next step.", "protocol_next"), ("Next one.", "protocol_next"),
                           ("Done, next.", "protocol_next"), ("Got it, next.", "protocol_next"),
                           ("Skip this step.", "protocol_next"), ("I'm done with this step.", "protocol_next"),
                           ("Read me the next step.", "protocol_next"), ("One step back.", "protocol_back"),
                           ("Go back one step.", "protocol_back"), ("Go back to the previous step.", "protocol_back"),
                           ("Read this step again.", "protocol_repeat")):
            with self.subTest(said):
                self.assertEqual(getattr(commands.parse_protocol_step(said), "kind", None), kind)
        self.assertEqual(commands.parse_protocol_step("Repeat step two."), Command("protocol_goto", level=2))
        self.assertEqual(commands.parse_protocol_step("Skip to step 5."), Command("protocol_goto", level=5))

    def test_right_after_a_step_more_will_do(self):
        for said in ("And then?", "Then what?", "What now?", "Now what?", "What do I do next?", "Skip it."):
            with self.subTest(said):
                self.assertEqual(getattr(commands.parse_protocol_step(said, after_step=True), "kind", None),
                                 "protocol_next")

    def test_but_not_later_on_nor_in_a_longer_sentence(self):
        for said in ("And then?", "What now?", "Skip it."):
            with self.subTest(said):
                self.assertIsNone(commands.parse_protocol_step(said))
        for said in ("And then we add the bacteria.", "The next one goes in the incubator.", "Go to the next room.",
                     "One step at a time.", "Skip the gel this time.", "I'm done with the leaves.", "What's step 2?",
                     "Then what happened?", "Okay."):
            with self.subTest(said):
                self.assertIsNone(commands.parse_protocol_step(said, after_step=True))


class ANumberThatIsTheAnswer(quick.Case):
    """"How many wells are there on a standard plate?" "96. That's the standard plate." was said without the 96: every
    number on its own was taken for the number of something in a list."""
    asyncSetUp, asyncTearDown, ask = test_brain.Brain.asyncSetUp, test_brain.Brain.asyncTearDown, test_brain.Brain.ask

    async def written(self, *pieces):
        """What is said when the model writes this, a piece at a time."""
        self.bridge.lines = [*map(test_brain.chunk, pieces), test_brain.chunk("", True, "stop")]
        return await self.ask("What do I use here?")

    async def test_it_is_said(self):
        self.assertEqual(await self.written("96.", " That's the", " standard plate."),
                         ["96.", "That's the standard plate."])
        self.assertEqual(await self.written("3. ", "More than that loses DNA."), ["3.", "More than that loses DNA."])
        self.assertEqual(await self.written("B.", " It has more GC."), ["B. It has more GC."])   # ("A or B?")
        self.assertEqual(speakable("30. More than 35 gives artifacts."), "30. More than 35 gives artifacts.")

    async def test_but_a_list_is_read_without_its_numbers(self):
        steps = ["Thaw the cells.", "Add the DNA.", "Heat them."]
        self.assertEqual(await self.written("1. Thaw", " the cells.\n2", ". Add the DNA.\n", "3. Heat them."), steps)
        self.assertEqual(await self.written("Do this: 1. ", "Thaw the cells. ", "2. Add the DNA."),
                         ["Do this: 1.", "Thaw the cells.", "Add the DNA."])
        self.assertEqual(speakable("1. Thaw the cells.\n2. Add the DNA.\n3. Heat them."), " ".join(steps))

        class Claudes:
            """What Claude writes, as its library hands it over."""
            __aenter__ = mock.AsyncMock(side_effect=lambda: Claudes)
            __aexit__ = mock.AsyncMock(return_value=False)
            get_final_message = mock.AsyncMock(return_value=mock.Mock(content=[], stop_reason="end_turn"))

            async def text_stream():
                for piece in ("1. Thaw the cells.\n2.", " Add the DNA.\n3. ", "Heat them."):
                    yield piece
            text_stream = text_stream()

        client = mock.Mock(**{"beta.messages.stream.return_value": Claudes()})
        with mock.patch.object(brain, "_connect", lambda: client):
            claude = brain.Brain(mock.Mock(model="any", effort="any"))
        self.assertEqual([s async for s in claude.reply(brain.Conversation(), "How do I transform them?")], steps)


class ATemperatureForSomething(unittest.TestCase):
    """"What's the temperature for EcoRI?" was looked up as the weather in a town called EcoRI."""

    def test_an_enzyme_is_no_town(self):
        for said in ("What's the temperature for EcoRI?", "What's the temp for BsaI?",
                     "What's the temperature for Gibson assembly?", "What are the temperatures for T4 ligase?",
                     "What's the temperature in the lab?", "What's the temperature in the heat block?"):
            with self.subTest(said):
                self.assertIsNone(commands.parse(said))

    def test_but_a_town_is_still_one(self):
        for said, place, when in (("What's the temperature in Boston?", "Boston", ""),
                                  ("What's the temperature near Denver tomorrow?", "Denver", "tomorrow"),
                                  ("What's the temperature for Boston tomorrow?", "Boston", "tomorrow"),
                                  ("What's the forecast for Boston?", "Boston", ""),
                                  ("What's the temperature for today?", "", "today")):
            with self.subTest(said):
                self.assertEqual(commands.parse(said), Command("weather", place=place, text=when))


class AQuestionAboutTheWork(unittest.TestCase):
    """"What do I need to do to make competent cells?" was answered with the to-do list, and "What protocol did they use
    in the paper?" with the names of the protocols Puck has."""

    def test_it_is_not_answered_with_a_list(self):
        for said in ("What do I need to do to make competent cells?", "What do I need to do if the gel smiles?",
                     "What do I need to do now that the gel is done?", "What's left to do on the transformation?",
                     "What protocol did they use in the paper?", "What procedure did they follow?",
                     "How many protocols did they try?", "Tell me the protocol they used in the paper."):
            with self.subTest(said):
                self.assertIsNone(commands.parse(said))

    def test_but_the_lists_are_there_for_the_asking(self):
        for said in ("What do I need to do?", "What do I need to do today?", "What do I need to do in the lab today?",
                     "So what do I need to do next, please?", "What's left to do this week?",
                     "What's on my to-do list?"):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, "todo_read")
        for said in ("What protocols do you have?", "Which protocols can I run?", "How many protocols are there?",
                     "What protocols?", "What protocol is this?", "List my protocols.",
                     "Tell me the protocols that you know."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, "protocol_list")


class WhatIsAskedOverTheGreeting(test_realtime.Realtime):
    """"Hey Puck, what do I need?" in one breath got silence: made only of words that some greeting or other has, it was
    taken for Puck's own voice in the microphone."""

    for _name in [n for n in dir(test_realtime.Realtime) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    async def test_it_is_answered(self):
        ctx = Recorder(text="What do I need?")
        s = self.session(ctx)
        await s.handle_text('{"type": "listen", "state": "detect", "text": "hi puck"}')
        await self.feed(s, 900, True, realtime=False)
        await self.feed(s, 600, False, realtime=False)
        await self.settle(s)
        self.assertEqual(ctx.asked, ["What do I need?"])

    def test_a_question_the_greeting_did_not_ask_is_theirs(self):
        for said, played in (("What do I need?", "Hey there! What do you need?"), ("Go ahead.", "Puck here. What's up?"),
                             ("What do you do?", "Hey there! What do you need?"), ("What's up?", "Hi! I'm listening."),
                             ("You there?", "Listening."), ("What timer?", "Your gel timer is done. What do you need?")):
            with self.subTest(said):
                self.assertFalse(session._is_greeting_echo(said, played))

    def test_but_the_greeting_itself_is_not_answered(self):
        for said, played in (("Go ahead.", "Go ahead."), ("What do you need?", "Hey there! What do you need?"),
                             ("Here. What's up?", "Puck here. What's up?"), ("Puck here. What's up?",) * 2,
                             ("Hey, I'm listening.", "Hi! I'm listening."), ("Puck here.", "Puck here. Standing by."),
                             ("Timer is done.", "Your gel timer is done. Say stop to turn it off.")):
            with self.subTest(said):
                self.assertTrue(session._is_greeting_echo(said, played))


class ATimerIsNotCalledA(unittest.TestCase):
    """"Cancel a timer." looked for one with the name "a", and "Set 10 minutes on the timer for the gel." made one with
    the name "on the"."""

    def test_the_little_words_are_no_name(self):
        for said in ("Cancel a timer.", "Stop an alarm.", "Cancel any timer."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said), Command("timer_cancel"))
        for said in ("Set 10 minutes on the timer for the gel.", "Put 10 minutes on the clock for the gel."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said), Command("timer_set", seconds=600, label="gel"))

    def test_but_a_real_one_is(self):
        self.assertEqual(commands.parse("Cancel the A timer."), Command("timer_cancel", label="a"))
        self.assertEqual(commands.parse("Cancel a gel timer."), Command("timer_cancel", label="gel"))
        self.assertEqual(commands.parse("Set 10 minutes on the gel timer.").label, "gel")


class AToDoListIsNotAnItem(unittest.TestCase):
    """"Make a to-do list." put "list" on it."""

    def test_puck_asks_what_goes_on_it(self):
        for said in ("Make a to-do list.", "Can you create a new to-do list for me?", "New to-do list, please.",
                     "Make a to-do list for tomorrow.", "Add a task for me, please, Puck."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said).kind, "todo_ask")
        for said in ("Make a to-do list: order tips.", "Make a to-do list with order tips."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said), Command("todo_add", text="order tips"))

    def test_but_what_is_to_be_listed_goes_on_it(self):
        for said in ("Add a task: list the primers.", "Make a to-do to list the primers.",
                     "New to-do: list the primers.", "Add list the primers to my to-do list."):
            with self.subTest(said):
                self.assertEqual(commands.parse(said), Command("todo_add", text="list the primers"))


class ALostPowerOfTen(unittest.TestCase):
    """"5 x 10-3 M", as a page has it whose raised "-3" came down in the copying, was said as "10 to 3 molar"."""

    def test_it_is_said_as_one(self):
        for written, said in (("Use 5 x 10-3 M.", "Use 5 times 10 to the minus 3 molar."),
                              ("About 1.5×10−6 g.", "About 1.5 times 10 to the minus 6 grams.")):
            self.assertEqual(speakable(written), said)

    def test_but_a_range_is_a_range(self):
        self.assertEqual(speakable("Wash 3 x 5-10 min."), "Wash 3 x 5 to 10 minutes.")
        self.assertEqual(speakable("Do 3 x 10-15 min."), "Do 3 x 10 to 15 minutes.")
        self.assertEqual(speakable("Do 2 x 10-minute washes."), "Do 2 x 10-minute washes.")


if __name__ == "__main__":
    unittest.main()
