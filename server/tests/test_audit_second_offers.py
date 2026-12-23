"""What they say to something Puck has just told them or offered, as a second review of the fixes of 2026-12-22 found it.

What these hold:
- thanks for a protocol that was found are no yes to it;
- a reminder's own offer is asked again in words that make sense;
- "Cancel the print." is a no to the question about the bed, and to no other;
- what they say to a printer's alert goes to the printer, also in the middle of a lab entry or a training;
- "Got it.", to an alert, moves no protocol on, and wants no answer;
- a yes to going on with a lab entry, with something else in the same breath, does both."""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_audit_blind_asks  # noqa: E402
import test_dictation  # noqa: E402
import test_protocol_session  # noqa: E402
from test_machines import Folder  # noqa: E402
from test_realtime import setUpModule, tearDownModule  # noqa: E402,F401 (a fake voice detector)

from puck_server import brain, commands, machines, todo  # noqa: E402

ALERT = "The Prusa needs you: the first layer of the gear doesn't stick."


class ToAnOffer(unittest.TestCase):
    PROTOCOL, PAUSE = ("protocol_start", ""), ("machine_act", "pause the print on the Prusa")
    BED = ("machine_print_go", "start the P4 case on the Prusa")

    def read(self, offer, answer, *said):
        for text in said:
            with self.subTest(offer=offer[0], said=text):
                self.assertEqual(commands.answer_to_offer(text, *offer), answer)

    def test_thanks_for_a_protocol_that_was_found_don_t_run_it(self):
        """"I found Miniprep: 12 steps. Say run it to start." -- "Okay, thanks." -- "Step 1. Pellet the cells." """
        self.read(self.PROTOCOL, "", "Okay, thanks.", "Great, thanks.", "Perfect, thank you.", "Fine, thanks.",
                  "Thanks.", "Okay, thank you very much.", "Good, thanks a lot, Puck.")
        self.read(self.PROTOCOL, "yes", "Okay.", "Great.", "Sounds good.", "Yes, thanks.", "Sure, thank you.",
                  "Run it, thanks.", "Thanks, run it.", "Okay, start it, thank you.")

    def test_thanks_say_nothing_of_other_offers(self):
        self.read(self.BED, "unsure", "Okay, thanks.", "Great, thank you.")
        self.read(self.BED, "yes", "Yes, thanks.", "Thanks, yes.", "It's clear, thank you.")
        self.read(self.BED, "no", "No thanks.", "Thanks, no.")
        self.read(self.PAUSE, "yes", "Yes, thanks.")

    def test_cancel_the_print_is_a_no_to_the_bed_and_to_nothing_else(self):
        """"Did you mean: pause the print on the Prusa?" -- "Cancel the print." -- "Okay, I'll leave it.", and it printed
        on."""
        self.read(self.BED, "no", "Cancel the print.", "No, cancel the print.", "Cancel it.")
        for text in ("Cancel the print.", "No, cancel the print."):
            with self.subTest(text):
                self.assertNotIn(commands.answer_to_offer(text, *self.PAUSE), ("yes", "no"))
        self.read(self.PAUSE, "no", "Cancel it.", "Cancel that.", "Don't pause it.", "Don't pause the print on the Prusa.",
                  "No, don't pause it.")
        self.read(self.PAUSE, "yes", "Pause it.")


class ToAReminder(test_audit_blind_asks.FastTalk):
    async def test_what_it_offered_is_asked_again_in_words_that_make_sense(self):
        """"Say yes, and I'll Remind me every ten minutes to check the gel.." """
        for said, length in (("Remind me every ten minutes to check the gel.", "10 minutes"),
                             ("Set a repeating timer for an hour.", "1 hour")):
            with self.subTest(said):
                self.begin()
                await self.say(said)
                self.assertEqual(await self.say("I guess so."), f"Shall I set it, for {length}? Say yes, and I will.")
                self.assertEqual(self.running(), [])
                await self.say("Yes.")
                self.assertEqual(len(self.running()), 1)


class ToAPrinterInAnEntry(test_dictation.Entry, Folder):
    """They are dictating, and the printer calls for them. What they said to it was written into the notebook, and it went
    on with a print that didn't stick."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", address="127.0.0.1:9", scopes=("read", "act"),
                   aliases=())
        self.asked = []

        async def speak(cmd, **kw):
            self.asked.append((cmd.kind, cmd.text))
            yield "Paused."
        patch = mock.patch.object(machines, "speak", speak)
        patch.start()
        self.addCleanup(patch.stop)

    async def alert(self):
        self.assertTrue(await self.s.alert([ALERT]))
        await self.settle()

    async def test_goes_to_the_printer_and_not_into_the_notebook(self):
        await self.say("Start a lab entry.")
        await self.say("I loaded the ladder.")
        for words, order in (("Pause the Prusa.", ("machine_act", "pause")), ("Pause it.", ("machine_act", "pause")),
                             ("Okay, pause the print, please.", ("machine_act", "pause")),
                             ("How's the Prusa doing?", ("machine_status", ""))):
            with self.subTest(words):
                self.asked.clear()
                await self.alert()
                await self.say(words)
                self.assertEqual(self.asked, [order])
        await self.say("The gel runs at 120 volts.")
        await self.say("End entry.")
        self.assertEqual(self.entries(), ["I loaded the ladder. The gel runs at 120 volts."])

    async def test_with_more_in_the_same_breath(self):
        await self.say("Start a lab entry.")
        await self.alert()
        await self.say("Pause the Prusa.", "I added the ligase.")
        await self.say("End entry.")
        self.assertEqual((self.asked, self.entries()), ([("machine_act", "pause")], ["I added the ligase."]))

    async def test_but_with_no_alert_it_is_the_entry_s(self):
        await self.say("Start a lab entry.")
        await self.say("Pause the Prusa.")
        await self.alert()
        self.s._alerted_at -= brain.UNASKED_FOR_S + 1
        await self.say("Pause it.")
        await self.say("End entry.")
        self.assertEqual((self.asked, self.entries()), ([], ["Pause the Prusa. Pause it."]))

    async def test_nor_is_what_is_only_about_it(self):
        await self.say("Start a lab entry.")
        await self.alert()
        for words in ("I paused the Prusa at layer 40.", "The Prusa stopped by itself.", "Blank the NanoDrop."):
            await self.say(words)
        await self.say("End entry.")
        self.assertEqual((self.asked, len(self.entries())), ([], 1))
        self.assertIn("I paused the Prusa at layer 40. The Prusa stopped by itself.", self.entries()[0])

    async def test_nor_a_recording_of_a_training(self):
        self.s._training = "their_voice"
        self.assertNotEqual(getattr(self.s.command_for("Pause the Prusa."), "kind", ""), "machine_act")
        await self.alert()
        self.assertEqual(self.s.command_for("Pause the Prusa.").kind, "machine_act")


class OnWithAnEntryAndSomethingElse(test_dictation.CutOff):
    for _name in [n for n in dir(test_dictation.CutOff) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    def test_both(self):
        for said, first in (("Yes, and add gloves to my to-do list.", ("todo_add", "gloves")),
                            ("Yes. Set a timer for five minutes.", ("timer_set", "")),
                            ("Yeah, and turn on the flashlight.", ("flashlight", "")),
                            ("Yes, what time is it?", ("time", ""))):
            with self.subTest(said):
                self.assertEqual([(c.kind, c.text) for c in commands.parts(commands.answer_to_go_on(said))],
                                 [first, ("note_go_on", "")])

    def test_what_is_to_be_noted_goes_into_the_entry(self):
        cmd = commands.answer_to_go_on("Yes, and note that the gel ran at 120 volts.")
        self.assertEqual((cmd.kind, cmd.text, cmd.then), ("note_go_on", "The gel ran at 120 volts", None))

    def test_but_an_okay_in_front_of_a_request_is_no_yes(self):
        for said in ("Okay, set a timer for five minutes.", "Okay, what time is it?", "No, but add gloves to my list.",
                     "No. Set a timer for five minutes.", "Yes, how do I make LB?", "Yeah, I think so, give me a second."):
            with self.subTest(said):
                self.assertIsNone(commands.answer_to_go_on(said))

    async def test_said_to_puck(self):
        """The gloves were on the list, and the entry was never opened: what they dictated went to the model."""
        with mock.patch.object(todo, "add", side_effect=lambda text: added.append(text) or len(added)):
            added: list[str] = []
            await self.cut_off("I poured plates one and two.")
            await self.back()
            await self.say("Yes, and add gloves to my to-do list.")
        self.assertEqual((added, self.spoken()[-1]), (["gloves"], "Go ahead."))
        await self.say("Then plates three and four.")
        await self.say("End entry.")
        self.assertTrue(self.entries()[0].endswith("\n\nThen plates three and four."), self.entries())


class GotIt(test_protocol_session.Walking):
    for _name in [n for n in dir(test_protocol_session.Walking) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    async def on_step_2(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        return s

    async def test_to_an_alert_moves_no_protocol_on(self):
        s = await self.on_step_2()
        s.conversation.unasked = s.conversation.last_said = ALERT
        for text in ("Got it.", "Okay, got it.", "I got it.", "Got it, thanks."):
            with self.subTest(text):
                self.assertNotEqual(getattr(s.command_for(text), "kind", ""), "protocol_next")
        self.assertEqual(s.command_for("Done.").kind, "protocol_next", "the step is")
        self.assertEqual(s.command_for("Next.").kind, "protocol_next")
        s.conversation.unasked = ""
        self.assertEqual(s.command_for("Got it.").kind, "protocol_next", "to a step, as before")

    async def test_and_wants_no_answer(self):
        """The model was asked what "Got it." means, and talked on about something else."""
        s = self.puck()
        s.conversation.unasked = s.conversation.last_said = ALERT
        s.conversation.spoke_at = time.monotonic()
        for text in ("Got it.", "Okay, thanks.", "Oh, okay."):
            self.assertTrue(s._overheard(text), text)
        self.assertFalse(s._overheard("Got it. Is it out of filament?"))
        s.conversation.last_said = s.conversation.unasked = "Shall we pick up where we left off on the lab note?"
        self.assertFalse(s._overheard("Sure."), "that is an answer")
        s.conversation.last_said, s.conversation.unasked = "Keep them frozen.", ""
        self.assertFalse(s._overheard("Sure."), "nor is anything said to an answer")


if __name__ == "__main__":
    unittest.main()
