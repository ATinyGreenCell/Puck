"""How single sentences are read, as a second review of the fixes of 2026-12-22 found it: eleven patterns that took too much
along or too little (its 07 to 10, 14 to 17 and 22 to 24). Beside each what must stay as it was.

What these hold:
- the to-do list is read out when it is what they ask for, not when it is mentioned;
- what only points at something ("them") is no item, a thing pointed at ("record that gel") is no note;
- a timer whose name has an "and" in it is cancelled by all of its name;
- "make a note of that" is that, in whatever words it is wrapped;
- "Hold on," "Also," and "Would you mind ...ing" in front of an order don't send it to the model;
- to a ringing timer, a "stop" with its reason behind it is one, and what is said of a print isn't;
- steps and sleep aren't looked for in the notebook;
- a "please" is no part of what is written down."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_audit_blind_asks  # noqa: E402
import test_machines  # noqa: E402

from puck_server import commands, memory, todo  # noqa: E402


def read(text: str) -> tuple[str, str] | None:
    """What it asks for, and of what."""
    cmd = commands.parse(text)
    return None if cmd is None else (cmd.kind, cmd.text or cmd.label)


class Reading(unittest.TestCase):
    def reads(self, kind, *said):
        """Each is a sentence, or (sentence, of what)."""
        for text, what in ((s, None) if isinstance(s, str) else s for s in said):
            with self.subTest(text):
                got = read(text) or (None, "")
                self.assertEqual(got if what is not None else got[0], kind if what is None else (kind, what))


class TheList(Reading):
    def test_is_read_out_when_it_is_asked_for(self):
        self.reads("todo_read", "What's on my list?", "What do I still have to do on my list?", "Read me my list.",
                   "Read my to-do list out loud.", "Show me my to-do list, please.", "Is there anything else on my list?",
                   "Do I have anything on my list for tomorrow?", "What's the first thing on my list?", "List my to-dos.",
                   "Tell me everything on my list.", "How many things are on my list?", "What did I put on my list?",
                   "Can you tell me what I have on my to-do list for this week?", "What items are left on my to-do list?")

    def test_and_not_when_it_is_mentioned(self):
        """"What's the concentration of Triton in my list?" -- "You have 9 things to do. 1, Order tips. 2, ..." """
        for text in ("What's the concentration of Triton in my list?", "Tell me about Dave, he's on my list.",
                     "What's the best way to pour a gel, it's on my list.", "Read the protocol that is on my list.",
                     "Show the gel to the person on my list.", "What's the difference between my list and yours?"):
            with self.subTest(text):
                self.assertNotEqual((read(text) or ("",))[0], "todo_read")

    def test_what_only_points_is_no_item(self):
        self.reads("todo_ask", "Add them to my list.", "Add those to my list.", "Add these to my to-do list, please.",
                   "Add that to my list.", "Add something to my list.", "Add another item to my list.")
        self.reads("todo_add", ("Add those tips to my list.", "those tips"), ("Add more tips to my list.", "more tips"),
                   ("Add to my list that I need to order tips.", "order tips"),
                   ("Add to my list that the centrifuge is due for service.", "the centrifuge is due for service"),
                   ("Add one more thing to my list: order tips.", "order tips"),
                   ("Add a new item to my to-do list: gloves.", "gloves"))

    def test_politeness_is_no_part_of_an_item(self):
        self.reads("todo_done", ("Cross off tips, thanks.", "tips"), ("Cross off tips please.", "tips"),
                   ("Cross off tips, okay?", "tips"), ("Cross off number two, please.", "number two"),
                   ("Cross off thank Dave.", "thank Dave"))
        self.reads("todo_remove", ("Remove tips from my list, thank you.", "tips"))


class Notes(Reading):
    def test_a_thing_pointed_at_is_no_note(self):
        """The lab notebook said "Gel"."""
        for text in ("Record that gel.", "Record that conversation.", "Can you record that video?", "Log this gel.",
                     "Record that whole run."):
            with self.subTest(text):
                self.assertNotEqual((read(text) or ("",))[0], "note")
        self.reads("note", ("Record that the gel ran.", "The gel ran"), ("Record that it failed.", "It failed"),
                   ("Record that lane 3 is empty.", "Lane 3 is empty"), ("Record that OD was 0.6.", "OD was 0.6"),
                   ("Record that the video is on the drive.", "The video is on the drive"),
                   ("Log that we started the gel.", "We started the gel"), ("Log this: gel.", "Gel"),
                   ("Note that the gel ran.", "The gel ran"))

    def test_make_a_note_of_that_as_people_say_it(self):
        """"Go ahead and make a note of that." opened a lab entry, "Make a note of that right now." wrote "That right now"."""
        self.reads("note_that", "Make a note of that.", "Go ahead and make a note of that.", "Let's make a note of that.",
                   "I want to make a note of that.", "Make a note of that right now.", "Make a note of that real quick.",
                   "Write that down for tomorrow.", "Make a note of that if you can.", "Maybe write that down.",
                   "Oh, we should make a note of that somewhere.")
        self.reads("remember_that", "Remember that for tomorrow.", "Remember that right now.")
        self.reads("note_start", "Make a note.", "Let's make a note.", "I want to make a note.")
        self.reads("note", ("I want to make a note that the gel ran.", "The gel ran"),
                   ("Note that right now the gel is running.", "Right now the gel is running"),
                   ("Note that today we ran a gel.", "Today we ran a gel"))

    def test_a_please_is_not_written_down(self):
        self.reads("note", ("Take a note please, the gel ran at 120 volts.", "The gel ran at 120 volts"),
                   ("Take a note for me, the gel ran at 120 volts.", "The gel ran at 120 volts"),
                   ("Could you note that the gel ran please?", "The gel ran"),
                   ("Write this down please: gel at 120 volts.", "Gel at 120 volts"),
                   # but where it is what they say
                   ("Note that please is a word.", "Please is a word"),
                   ("Note that Dave said please.", "Dave said please"))
        self.reads("note_start", "Take a note please.", "Take a note for me.")

    def test_a_fact_without_its_that(self):
        self.reads("remember", ("Remember the tips are in drawer two.", "The tips are in drawer two"),
                   ("Remember: the tips are in drawer two.", "The tips are in drawer two"),
                   ("Remember there is a meeting on Friday.", "There is a meeting on Friday"))
        for text in ("Remember the gel.", "Remember the meeting?", "Remember the tips are in drawer two?",
                     "Do you remember the tips are in drawer two?", "Remember when the gel is done.",
                     "Remember the plates that were contaminated.", "Remember to call Dave."):
            with self.subTest(text):
                self.assertNotEqual((read(text) or ("",))[0], "remember")


class Timers(Reading):
    def test_a_name_with_and_in_it(self):
        """"Cancel the timer for the wash and stain." cancelled the wash timer, which ran beside it."""
        self.reads("timer_cancel", ("Cancel the timer for the wash and stain.", "wash and stain"),
                   ("Cancel the timer called wash and stain, please.", "wash and stain"),
                   ("Stop the timer for the spin and wash now.", "spin and wash"),
                   ("Cancel the timer for the gel.", "gel"))

    def test_but_no_other_order_is_taken_for_a_name(self):
        for text, then in (("Cancel the timer for the gel and set one for ten minutes.", ("timer_set", "gel", 600)),
                           ("Cancel the timer for the gel and add tips to my list.", ("todo_add", "", 0)),
                           ("Cancel the timer for the gel and turn on the flashlight.", ("flashlight", "", 0)),
                           ("Cancel the timer for the gel and the PCR.", ("timer_cancel", "PCR", 0))):
            with self.subTest(text):
                first, second = commands.parts(commands.parse(text))
                self.assertEqual((first.kind, first.label), ("timer_cancel", "gel"))
                self.assertEqual((second.kind, second.label if then[1] else "", second.seconds), then)

    def test_hold_on(self):
        """"Hold on, cancel the timer." -- "I can't change a running timer." """
        self.reads("timer_cancel", "Hold on, cancel the timer.", "Just a minute, cancel the gel timer.")
        self.reads("timer_set", "Hold on, set a timer for five minutes.", "One second, set a timer for five minutes.")
        self.reads("timer_extend", "Hold the timer.", "Hold on the timer.", "Hold my gel timer.")
        self.assertEqual(commands.parse("Wait five minutes."), commands.parse("wait five minutes"))


class InFront(test_machines.Folder, Reading):
    def test_what_people_say_before_the_next_thing(self):
        """"Also, set a timer for five minutes." went to the model, which can't."""
        for order, kind in (("set a timer for five minutes.", "timer_set"), ("note that the gel started.", "note"),
                            ("turn on the flashlight.", "flashlight"), ("add tips to my list.", "todo_add"),
                            ("cancel the gel timer.", "timer_cancel"), ("what time is it?", "time"),
                            ("remember that the tips are in drawer two.", "remember")):
            for front in ("Also, ", "Also ", "Oh, also ", "Oops, ", "Yep, ", "Hello Puck, ", "Hello, ", "Anyway, ", "Park, ",
                          "Do me a favor and ", "Can you do me a favor and ", "While you're at it, ", "Plus, "):
                with self.subTest(front + order):
                    self.assertEqual((read(front + order) or ("",))[0], kind)

    def test_would_you_mind(self):
        self.reads("flashlight", "Would you mind turning on the flashlight?")
        self.reads("timer_set", "Would you mind setting a timer for five minutes?")
        self.reads("time", "Do you mind telling me the time?")
        self.reads("todo_add", ("Would you mind adding tips to my list, please?", "tips"))
        self.reads("note", ("Would you mind making a note that the gel ran?", "The gel ran"))
        for text in ("Would you mind?", "Would you mind waiting?", "Do you mind the noise?", "Would you mind being quiet?"):
            with self.subTest(text):
                self.assertIsNone(read(text))

    def test_but_alone_they_ask_for_nothing(self):
        for text in ("Also.", "Oops.", "Yep.", "Park.", "Also the gel is done.", "Park the car.", "Plus five.",
                     "Do me a favor.", "Anyway, the gel is done.", "Hold on a second."):
            with self.subTest(text):
                self.assertIn(read(text), (None, ("hold_on", "")))


class NotTheirNotebook(Reading):
    def test_steps_and_sleep_and_things_in_general(self):
        """"How far did I walk today?" -- "I couldn't find that in your notes. Say search online ..." """
        for text in ("How far did I walk today?", "How well did I sleep?", "How many calories did I burn?",
                     "What is in the agarose gel loading dye?", "Where are the seeds stored in the plant?"):
            with self.subTest(text):
                self.assertNotEqual((read(text) or ("",))[0], "lookup_own")
        self.reads("lookup_own", "How long did I run the gel?", "What did I add to the plates?", "Where are my seeds?",
                   "How much timentin is in the selection plates?", "What was in the selection medium?",
                   "What was in the gel loading dye?", "What is in my gel loading dye?", "Where's the gel loading dye?",
                   "Where are the seeds in the plant room?", "What pulse did I use for the electroporation?")


class PutRight(unittest.TestCase):
    def test_an_amount_is_kept_and_not_what_was_done_with_it_just_now(self):
        """"I'll remember that.", for good, to "No, I already added 250 microliters." """
        for heard, asked, answer, kept in (
                ("No, the begonias get ten micromolar TDZ.", "How much TDZ do the begonias get?", "5 micromolar.", True),
                ("No, I moved it to rack 14.", "Where are the glycerol stocks?", "In rack 12.", True),
                ("No, I poured ten plates.", "When did I pour the plates?", "On Tuesday, twelve plates.", True),
                ("No, I already added 250 microliters.", "How much P2 do I add?", "Add 250 microliters of P2.", False),
                ("No, I spilled 250 microliters of it.", "How much P2 do I add?", "Add 250 microliters of P2.", False),
                ("No, I only have 100 microliters left.", "How much P2 do I add?", "Add 250 microliters.", False),
                ("No, Kim threw ten plates out.", "How many plates did I pour?", "Twelve plates.", False),
                ("No, hand me ten plates.", "How many plates did I pour?", "Twelve plates.", False)):
            with self.subTest(heard):
                self.assertEqual(memory.says_what_is_right(heard, asked, answer), kept)


class Asked(test_audit_blind_asks.FastTalk):
    async def test_the_answers_to_what_and_how_long(self):
        added: list[str] = []
        with mock.patch.object(todo, "add", side_effect=lambda text: added.append(text) or len(added)):
            await self.say("Add something to my list.")
            await self.say("Tips, please.")
        self.assertEqual(added, ["Tips"])
        for answer, name in (("Five minutes for the gel.", "gel"), ("Five minutes.", "5 minute"),
                             ("Five minutes, please.", "5 minute")):
            with self.subTest(answer):
                self.begin()
                await self.say("Set a timer.")
                await self.say(answer)
                self.assertEqual(self.running(), [(300, name)])
        self.begin()
        await self.say("Set a timer for the PCR.")
        await self.say("Five minutes.")
        self.assertEqual(self.running(), [(300, "PCR")])

    def ring(self, at_wake=False):
        self.begin()
        self.ws.timers[:] = [{"label": "gel", "remaining": 0, "ringing": True}]
        self.s._alarm_session, self.s._ringing_at_wake, self.s._rings = not at_wake, at_wake, ["gel"] if at_wake else []

    async def test_a_ringing_timer_and_the_reason_to_stop_it(self):
        """It rang on through "Stop, I heard you, I'm coming over right now." """
        for at_wake in (False, True):
            for said in ("Stop, I heard you, I'm coming over right now.", "Can you turn that off? I'm on the phone.",
                         "Stop, it's done.", "Turn it off, please, I'm talking to somebody here.", "Stop."):
                with self.subTest(said, at_wake=at_wake):
                    self.ring(at_wake)
                    await self.say(said)
                    self.assertEqual(self.ws.timers, [])
            self.ring(at_wake)
            await self.say("Five more minutes, it's not done yet.")
            self.assertEqual([t["remaining"] for t in self.ws.timers], [300])

    async def test_but_talk_beside_it_is_none(self):
        for said in ("I told him to stop, he didn't listen.", "The gel timer is done. Say stop to turn it off.",
                     "We can't stop now, the plates are still wet."):
            with self.subTest(said):
                self.ring()
                await self.say(said)
                self.assertEqual(len(self.ws.timers), 1)


class APrintWhileAnotherTimerRings(test_machines.Folder):
    def test_is_the_print(self):
        """Woken as the gel's rang: "Cancel the print, it failed." -- "Timer stopped.", and it printed on."""
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", address="127.0.0.1:9", scopes=("read", "act"), aliases=())
        s = test_audit_blind_asks.Session(test_audit_blind_asks.PuckWS(), test_audit_blind_asks.Recorder(), "test")
        s._ringing_at_wake = True
        for rings, said, kind in ((["gel"], "Cancel the print, it failed.", "machine_kill"), (["gel"], "Pause the print.", "machine_act"),
                                  (["print"], "Cancel the print.", "stop"), (["gel"], "Cancel the timer, it failed.", "stop"),
                                  (["gel"], "Stop.", "stop"), ([], "Stop the print.", "stop")):
            with self.subTest(said, rings=rings):
                s._rings = rings
                self.assertEqual(s.command_for(said).kind, kind)


if __name__ == "__main__":
    unittest.main()
