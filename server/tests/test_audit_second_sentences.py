"""What a second look on 2026-12-22 found in how a sentence is taken apart, once the day's fixes had met: every test
here failed on the code it was given, but for those named "but ...", which hold the fixes back and passed then too."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import commands, machines, notebook, protocols
from puck_server.commands import LEFT_OUT

import test_audit_blind_asks as asks   # (FastTalk: a conversation in words, with timers, a list and a notebook)
import test_realtime

setUpModule = test_realtime.setUpModule
tearDownModule = test_realtime.tearDownModule


def enrol(case: unittest.TestCase) -> None:
    """One machine of every kind, for as long as this test runs."""
    d = tempfile.TemporaryDirectory()
    case.addCleanup(d.cleanup)
    patched = mock.patch.dict("os.environ", {"PUCK_MACHINES": str(Path(d.name) / "machines.json")})
    patched.start()
    case.addCleanup(patched.stop)
    for mid, called, kind in (("jacques", "Jacques", "opentrons"), ("prusa", "the Prusa", "prusalink"),
                              ("branzino", "Branzino", "elegoo"), ("incubator", "the incubator", "reshape"),
                              ("nanodrop", "the NanoDrop", "nanodrop"), ("labpc", "labpc", "computer"),
                              ("box", "the box", "box")):
        machines.save(machines.Machine(id=mid, called=called, kind=kind, scopes=("read", "act", "start")))


def does(cmd: commands.Command | None) -> list[str]:
    """What it comes to, in a word or two each: ["timer_set 300 gel", "todo_add tips"]."""
    return [" ".join(map(str, filter(None, (c.kind, c.seconds, c.label, "all" * c.every, c.place, c.text, c.level))))
            for c in commands.parts(cmd)]


class OneSentenceIsReadInAMoment(unittest.TestCase):
    """With seven machines enrolled, "Okay so cancel the gel timer, turn on the flashlight, ..." held up the voice and
    the alarms for 60 ms, and a long run of requests for a quarter of a second: every pattern cleaned the sentence anew,
    and every piece of it every machine's names."""

    def cleaned(self, text: str) -> int:
        """How often a sentence, or a name, was cleaned to read this."""
        with mock.patch.object(commands, "normalize", wraps=commands.normalize) as normalize:
            commands.parse(text)
        return normalize.call_count

    def test_however_many_things_are_asked_for_in_it(self):
        enrol(self)
        commands.parse("Hello.")
        for text in ("Okay so cancel the gel timer, turn on the flashlight, add tips to my list, and set a timer for "
                     "five minutes for the PCR please.", ("what time is it, " * 70)[:1190],
                     ("make it ten, " * 90)[:1190], ("cancel the gel timer and " * 45)[:1190]):
            with self.subTest(text[:40]):
                self.assertLess(self.cleaned(text), 100)

    def test_nor_for_one(self):
        enrol(self)
        commands.parse("Hello.")
        self.assertLess(self.cleaned("Set a timer for five minutes."), 20)


class Bench(asks.FastTalk):
    """A conversation in which a protocol may be open."""

    STEPS = "# Miniprep\n\n## Steps\n\n### Spin the culture\n### Add buffer P1\n### Add buffer P2\n### Load it\n"

    async def with_a_protocol(self):
        folder = Path(tempfile.mkdtemp(dir=notebook.NOTEBOOK_DIR.parent))
        (folder / "miniprep.md").write_text(self.STEPS)
        self.ctx.protocols = protocols.Runs(folder / "runs.json")
        patched = mock.patch.object(protocols, "PROTOCOLS_DIR", folder)
        patched.start()
        self.addCleanup(patched.stop)
        await self.say("Run the miniprep protocol.")

    def means(self, text):
        """What it comes to, said here and now."""
        return does(self.s.command_for(text))


class SaidToSomebodyElse(Bench):
    """"Next, put the tubes on ice.", with a protocol open, moved it on: the "next" was carried out, and what stood
    behind it wasn't looked at. "Never mind, take the other one.", right after a timer was set, cancelled that timer."""

    async def test_the_open_protocol_stays_where_it_is(self):
        await self.with_a_protocol()
        for said in ("Next, put the tubes on ice.", "Next, add 500 microliters of buffer.", "Okay, next, open the lid.",
                     "Next! Take the blue tube.", "Done, next. Give me the P20.", "Go back, read the label.",
                     "Go back. Put it in the rack.", "Next, how much P1 do I add?", "Next. Are you coming to lunch?",
                     "Next. Can you hold this?"):
            with self.subTest(said):
                self.assertEqual(self.means(said), [])
        await self.say("Next, put the tubes on ice.")
        self.assertEqual(self.ctx.protocols.open("test").step, 1)

    async def test_but_what_is_asked_of_puck_behind_a_step_is_done(self):
        await self.with_a_protocol()
        for said, *comes_to in (("Next. And set a timer for five minutes.", "protocol_next", "timer_set 300"),
                                ("Next, please, and note that it's pink.", "protocol_next", "note It's pink"),
                                ("Go back. What time is it?", "protocol_back", "time"),
                                ("Next, next.", "protocol_next"),
                                ("Next. How much P1 do I add?", "protocol_next", f"not_done {LEFT_OUT}"),
                                ("Next. Can you tell me how much P1 I add?", "protocol_next", f"not_done {LEFT_OUT}"),
                                ("Go to the next step. Put the tubes on ice.", "protocol_next")):
            with self.subTest(said):
                self.assertEqual(self.means(said), comes_to)

    async def test_the_timer_just_set_runs_on(self):
        await self.say("Set a timer for five minutes for the gel.")
        for said in ("Never mind, take the other one.", "Never mind. How was your weekend?", "Stop it, put that down.",
                     "Forget it, take my gloves.", "Don't do that, take the blue one.", "No, don't. Put it back.",
                     "Wait, no, put that one on the left.", "Actually ten, and take the blue ones.",
                     "No, ten, put ten in there.", "No, ten. Are you coming to lunch?"):
            with self.subTest(said):
                self.assertEqual(self.means(said), [])
        await self.say("Never mind, take the other one.")
        self.assertEqual(self.running(), [(300, "gel")])

    async def test_but_what_can_only_be_the_timer_is(self):
        await self.say("Set a timer for five minutes for the gel.")
        undone, ten = "timer_cancel gel undo", "timer_change 600 gel"
        for said, *comes_to in (("Never mind.", undone),
                                ("Never mind. Set a timer for ten minutes for the PCR.", undone, "timer_set 600 PCR"),
                                ("Cancel that. What does agarose melt at?", undone, f"not_done {LEFT_OUT}"),
                                ("Cancel the timer, put the gel on ice.", undone),
                                ("No, make it ten. And note that it runs hot.", ten, "note It runs hot"),
                                ("Make it ten, and what does ethanol boil at?", ten, f"not_done {LEFT_OUT}"),
                                ("Make it ten minutes. Put the gel on ice.", ten)):
            with self.subTest(said):
                self.assertEqual(self.means(said), comes_to)


def asked(text: str) -> list[str]:
    """What it comes to, said out of the blue."""
    return does(commands.parse(text))


class WhatStandsInFrontOfAnOrder(unittest.TestCase):
    """An order behind a remark is done since this morning ("The gel is running. Set a timer ..."), and nearly anything
    passed for a remark: "After the gel is done, cancel the timer." cancelled it at once, and "Hey Dave, the gel is
    done, cancel the timer.", said to Dave, was carried out."""

    def test_what_is_for_later_is_not_done_now(self):
        for said in ("After the gel is done, cancel the timer.", "Before the gel is done, cancel the timer.",
                     "Whenever the gel is done, cancel the timer.", "In case it's done, cancel the timer.",
                     "Wait till the gel is done, then cancel the timer.", "When the gel is done. Cancel the timer.",
                     "Make sure the gel is done, then cancel the timer.", "Check the gel. Then cancel the timer.",
                     "After the spin. Set a timer for ten minutes.", "Once it's done. Add tips to my list.",
                     "When the gel is done. Puck, cancel the timer."):
            with self.subTest(said):
                self.assertEqual(asked(said), [])

    def test_what_is_said_to_somebody_else_or_explained_is_not_done(self):
        for said in ("Dave, the gel is running, set a timer for ten minutes.", "Kim, it's done. Cancel the timer.",
                     "Hey Dave, the gel is done, cancel the timer.", "Dave the gel is done, cancel the timer.",
                     "Hey Dave. Cancel the timer.", "Thanks, Dave. Set a timer for ten minutes.",
                     "Dave, lane 3 is empty. Make a note of that.", "This is how you do it. Cancel the timer.",
                     "It's easy, just set a timer for five minutes.", "Here's the plan. Set a timer for five minutes.",
                     "In the protocol it's written, set a timer for ten minutes."):
            with self.subTest(said):
                self.assertEqual(asked(said), [])

    def test_but_an_order_behind_a_remark_is_done(self):
        for said in ("The gel is done, cancel the timer.", "Now that the gel is finally done, cancel the timer.",
                     "Puck, the gel is done, cancel the timer.", "Hey Buck, the gel is done, cancel the timer.",
                     "Okay so it's done, cancel the timer.", "Damn, the gel is melting, cancel the timer.",
                     "I think it's done, cancel the timer.", "Loaded the wrong gel. Cancel the timer.",
                     "Done, the gel is out. Cancel the timer.", "Dave's gel is done. Cancel the timer.",
                     "Dave, the gel is done. Puck, cancel the timer.", "We're at the park, cancel the timer."):
            with self.subTest(said):
                self.assertEqual(asked(said), ["timer_cancel"])
        self.assertEqual(asked("Before I forget. Note that lane 3 is empty."), ["note Lane 3 is empty"])
        self.assertEqual(asked("We need more tips. Put tips on my list."), ["todo_add tips"])
        self.assertEqual(asked("Make sure to set a timer for ten minutes."), ["timer_set 600"])


class ASayAgainWithAReason(unittest.TestCase):
    """"Say that again, the centrifuge is loud." went to the model while a protocol was open, though "Repeat that, the
    centrifuge is loud." was read: the loose words Puck also uses elsewhere were read as nobody's when a remark came with
    them, even right after a step."""

    def test_it_is_the_step_again(self):
        for said in ("Say that again, the centrifuge is loud.", "Say that again, I missed it.",
                     "Say that again. The hood is loud.", "Repeat that, the centrifuge is loud."):
            with self.subTest(said):
                self.assertEqual(commands.parse_protocol_step(said, after_step=True),
                                 commands.Command("protocol_repeat"), said)

    def test_but_only_where_puck_has_just_read_one(self):
        for said in ("Say that again, the centrifuge is loud.", "Go on, the gel is loaded."):
            with self.subTest(said):
                self.assertIsNone(commands.parse_protocol_step(said))

    def test_and_never_what_is_said_to_somebody(self):
        for said in ("Next step, the centrifuge is loud.", "Go back, the tubes are still spinning.",
                     "Say that again, Dave was talking.", "Next, put the tubes on ice."):
            with self.subTest(said):
                self.assertIsNone(commands.parse_protocol_step(said, after_step=True))


class HoweverPolitely(unittest.TestCase):
    """"Turn on the flashlight, would you?", "Cancel the gel timer, thanks a lot." and "Pause the print when you can." went
    to the model, which can do none of it; "Remember that the tips are in drawer two. Thank you." kept the thanks for good,
    "Cross off tips. Thank you." looked for "tips. Thank you", and "Make a note of that, thanks a lot." wrote the thanks."""

    ENDS = (". Thank you.", ", thank you very much.", ", thanks a lot.", ", would you?", ", will you?", ", please, Puck.",
            ", when you can.", ", if you can.", ". Thank you, Puck.")

    def test_it_is_the_same_order(self):
        enrol(self)
        for order in ("Set a timer for ten minutes", "Cancel the gel timer", "Turn on the flashlight", "Turn the volume down",
                      "Pause the print", "Open the miniprep protocol", "Add tips to my list", "Remove tips from my list",
                      "Cross off tips", "Delete my last note", "Make a note of that", "Note that the gel failed",
                      "Remember that the tips are in drawer two", "Forget that the tips are in drawer two", "Stop",
                      "Look up the melting point of agarose", "What time is it", "Say that again"):
            plain = commands.parse(order + ".")
            self.assertIsNotNone(plain, order)
            for end in self.ENDS:
                with self.subTest(order + end):
                    self.assertEqual(commands.parse(order + end), plain)

    def test_so_is_a_name_on_the_list_with_no_pause_behind_it(self):
        for said in ("Cross off tips real quick.", "Cross off tips right now.", "Cross off tips for me.",
                     "Cross off tips when you get a chance."):
            with self.subTest(said):
                self.assertEqual(asked(said), ["todo_done tips"])
        self.assertEqual(asked("Look up the melting point of agarose right now."), ["lookup the melting point of agarose"])

    def test_but_what_they_write_down_is_theirs(self):
        for said, kept in (("Note that Dave said thank you.", "Dave said thank you"),
                           ("Note that the gel failed again.", "The gel failed again"),
                           ("Note that I need the tips right now.", "I need the tips right now"),
                           ("Note that they ask when you can come.", "They ask when you can come")):
            with self.subTest(said):
                self.assertEqual(asked(said), [f"note {kept}"])


class SaidTwice(unittest.TestCase):
    """"It's too loud, turn the volume down." went down two steps, "Set a timer for five minutes. Can you set a timer
    for five minutes?" started two, and "Pause the print, pause it." left something, Puck said."""

    def test_is_done_once(self):
        enrol(self)
        for said, *comes_to in (
                ("It's too loud, turn the volume down.", "volume -15"),
                ("I can't hear you, turn the volume up.", "volume 15"),
                ("Turn the volume up. Turn it up.", "volume 15"),
                ("Turn it up! Turn the volume up.", "volume 15"),
                ("Set a timer for five minutes. Set a timer for five minutes.", "timer_set 300"),
                ("Set a timer for five minutes. Can you set a five minute timer?", "timer_set 300"),
                ("Set a timer for the gel. Set a timer for the gel for five minutes.", "timer_set 300 gel"),
                ("Remind me to check the gel. Remind me in five minutes to check the gel.",
                 "timer_set 300 check the gel"),
                ("Set a timer for five or ten minutes. Set a timer for ten minutes.", "timer_set 600"),
                # (and of two, it doesn't say "They'd ring together, so I set just one.")
                ("Set two timers, a five minute timer and a ten minute timer.", "timer_set 300", "timer_set 600"),
                ("Add tips to my list. Can you add tips to my list?", "todo_add tips"),
                ("Cross off tips. Cross tips off my list.", "todo_done tips"),
                ("Cancel the gel timer, cancel the gel timer, cancel the PCR timer.", "timer_cancel gel",
                 "timer_cancel PCR"),
                ("Pause the print. Pause the print.", "machine_act pause"),
                ("Pause the print, pause it.", "machine_act pause"),
                ("Open the miniprep protocol. Start the miniprep protocol.", "protocol_start miniprep")):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)

    def test_but_more_of_it_is_more(self):
        five = "timer_set 300"
        for said, *comes_to in (
                ("Louder, louder.", "volume 15", "volume 15"),
                ("Volume up, volume up.", "volume 15", "volume 15"),
                ("Set a timer for five minutes. Set another timer for five minutes.", five, five),
                ("Set a timer for five minutes and one more for five minutes.", five, five),
                ("Set a timer for five minutes. Set a timer for five minutes for the gel.", five, "timer_set 300 gel"),
                ("Set a 5 and a 10 minute timer.", five, "timer_set 600"),
                ("Cancel the timer. Cancel the other timer.", "timer_cancel", "timer_cancel"),
                ("Add tips to my list. Add more tips to my list.", "todo_add tips", "todo_add more tips")):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)


class TakenBackInTheSameBreath(unittest.TestCase):
    """"Cross off tips. No, cross off gloves." crossed off both, "... for the gel. No, set a timer for ten minutes for
    the gel." started two timers (one called "gel no set"), and a light turned on and off again was "left"."""

    def test_what_stands_behind_the_no_is_done_instead(self):
        enrol(self)
        for said, *comes_to in (
                ("Cross off tips. No, cross off gloves.", "todo_done gloves"),
                ("Cross off tips, sorry, cross off gloves.", "todo_done gloves"),
                ("Add tips to my list. No, add gloves to my list.", "todo_add gloves"),
                ("Remove tips from my list. No, remove gloves from my list.", "todo_remove gloves"),
                ("Note that lane 3 is empty. No, note that lane 4 is empty.", "note Lane 4 is empty"),
                ("Set a timer for five minutes for the gel. No, set a timer for ten minutes for the gel.",
                 "timer_set 600 gel"),
                ("Set a timer for five minutes for the gel. Sorry, set a timer for ten minutes.", "timer_set 600 gel"),
                ("Set a timer for five minutes, no, set it for ten.", "timer_set 600"),
                ("Set a five minute timer, no, a ten minute timer.", "timer_set 600"),
                ("Cancel the gel timer. No, cancel the PCR timer.", "timer_cancel PCR"),
                ("Cancel that. No, cancel the PCR timer.", "timer_cancel PCR"),
                ("Cancel the print. No, pause the print.", "machine_act pause"),
                ("Turn on the flashlight, no, turn off the flashlight.", "flashlight off"),
                ("Set a timer for five minutes. Never mind, what time is it?", "time")):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)

    def test_what_is_taken_back_with_nothing_instead_is_not_done(self):
        for said in ("Cross off tips. No, don't.", "Cross off tips, never mind.", "Cross off tips. No, not tips.",
                     "Set a timer for five minutes. Never mind, I'll do it."):
            with self.subTest(said):
                self.assertEqual(asked(said), [])

    def test_but_what_only_occurs_to_them_is_done_as_well(self):
        five = "timer_set 300"
        for said, *comes_to in (
                ("Set a timer for five minutes. Oh wait, and note that the gel is running.", five,
                 "note The gel is running"),
                ("Set a timer for five minutes. Actually, add tips to my list.", five, "todo_add tips"),
                ("Set a timer for five minutes. No, set another one for ten minutes.", five, "timer_set 600"),
                ("Set a timer for five minutes. No rush.", five),
                ("Set a timer for 5 minutes for sample no. 10.", "timer_set 300 sample no 10"),
                ("Remind me in 5 minutes to scratch that plate.", "timer_set 300 scratch that plate"),
                ("Note that there was no signal. Set a timer for five minutes.", "note There was no signal", five),
                ("Note that lane 3 is empty. No wait, lane 4 is.", "note Lane 3 is empty. No wait, lane 4 is"),
                ("Cross off stop solution.", "todo_done stop solution"),
                ("Cross off call the shop, no answer.", "todo_done call the shop, no answer"),
                ("Cancel the gel timer. Oh, and cancel the PCR timer.", "timer_cancel gel", "timer_cancel PCR")):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)


class TakenBackInAConversation(Bench):
    """The same behind words that only mean something here and now."""

    async def test_a_step_or_a_length_with_a_no_behind_it(self):
        await self.with_a_protocol()
        self.assertEqual(self.means("Next. No, set a timer for five minutes."), ["timer_set 300"])
        await self.say("Set a timer for the PCR.")
        self.assertEqual(self.means("Five minutes. No, set a timer for ten minutes."), ["timer_set 600 PCR"])

    async def test_the_timer_just_set(self):
        await self.say("Set a timer for five minutes for the gel.")
        for said in ("No, a ten minute one.", "Scratch that, ten minutes.", "Never mind, make it ten."):
            with self.subTest(said):
                self.assertEqual(self.means(said), ["timer_change 600 gel"])


class NothingIsLostOnTheWay(unittest.TestCase):
    """Of two things asked for in one breath one was dropped without a word: the second, behind "um", "okay" or "hey
    Puck", with a verb that wasn't known to begin a request, or where the recognizer had dropped the comma; and the
    first, where it was no command ("Note the gel started at 3.") or what followed made it none."""

    FIVE = "timer_set 300"

    def test_the_second_of_them(self):
        started = "note The gel started"
        for said, *comes_to in (
                (" and record that the gel started.", started), (". Okay, note that the gel started.", started),
                (" and um note that the gel started.", started), (", hey Puck, note that the gel started.", started),
                (" and save a note that the gel started.", started), (" note that the gel started", started),
                (" please note that the gel started", started), (" add tips to my list", "todo_add tips"),
                (" turn on the flashlight", "flashlight white"), (" and brighten the screen.", "screen_brightness 20"),
                (" and get rid of the gel timer.", "timer_cancel gel"),
                (" and let me know how long is left.", "timer_query"),
                (" and walk me through the miniprep.", f"not_done {LEFT_OUT}"),
                (" and lower the volume.", f"not_done {LEFT_OUT}"), (" and note the time.", f"not_done {LEFT_OUT}")):
            with self.subTest(said):
                self.assertEqual(asked("Set a timer for five minutes" + said), [self.FIVE, *comes_to])

    def test_where_no_comma_was_heard(self):
        for said, *comes_to in (
                ("Set a timer for five minutes for the gel add tips to my list", "timer_set 300 gel", "todo_add tips"),
                ("Set a timer for five minutes remind me to flip the gel", "timer_set 300 flip the gel"),
                ("Turn on the flashlight set a timer for five minutes", "flashlight white", self.FIVE),
                ("Add tips to my list set a timer for five minutes", "todo_add tips", self.FIVE),
                ("Cancel the gel timer no cancel the PCR timer", "timer_cancel PCR")):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)

    def test_the_first_of_them(self):
        for said, *comes_to in (
                ("Note the gel started at 3. Set a timer for five minutes.", "note The gel started at 3", self.FIVE),
                ("Log lane 3 is empty, and set a timer for five minutes.", "note Lane 3 is empty", self.FIVE),
                ("Note the time. Set a timer for five minutes.", self.FIVE, f"not_done {LEFT_OUT}"),
                ("Add tips to my list and add gloves and set a timer for five minutes.", "todo_add tips",
                 "todo_add gloves", self.FIVE),
                ("Add tips to my list and gloves, and set a timer for five minutes.", self.FIVE,
                 f"not_done {LEFT_OUT}"),
                ("Cancel the gel timer, how was your weekend, and set a timer for five minutes.", "timer_cancel gel",
                 self.FIVE, f"not_done {LEFT_OUT}"),
                ("Note that I loaded the gel. Okay, set a timer for five minutes.", "note I loaded the gel",
                 self.FIVE)):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)

    def test_but_a_note_a_name_or_an_errand_of_their_own_is_left_whole(self):
        for said, *comes_to in (
                ("Note that lane 3 is empty set a timer for five minutes",
                 "note Lane 3 is empty set a timer for five minutes"),
                ("Note: raise the pH and lower the volume.", "note Raise the pH and lower the volume"),
                ("Set a timer for five minutes to add tips to my list.", "timer_set 300 add tips to my list"),
                ("Remind me in five minutes to check the gel and note the time.",
                 "timer_set 300 check the gel and note"),   # (five words of it)
                ("Set a timer for ten minutes before I set the other timer.", "timer_set 600 before I set the other"),
                ("Add cancel the gel timer to my list.", "todo_add cancel the gel timer"),
                ("Set a timer for five minutes and stir the tube.", self.FIVE),
                ("Set a timer for five minutes and record the absorbance.", self.FIVE),
                ("Set a timer for five minutes and tell me when it's done.", self.FIVE),
                ("Add the enzyme. Set a timer for five minutes.", self.FIVE),
                ("Note the purified DNA.",), ("Log in first.",), ("Note the time.",), ("Did you note the gel ran?",),
                ("Add tips to my list and put the gel on ice.",), ("How do I set a timer",)):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)


class TheSecondThingToCancel(unittest.TestCase):
    """"Cancel the gel timer and the PCR." cancelled one, "Cancel the timer and the print." too, and "Cancel the timer
    and set it to ten minutes." set none: nothing said that this was all."""

    def test_is_cancelled_too_or_said_to_be_left(self):
        for said, *comes_to in (
                ("Cancel the gel timer and the PCR.", "timer_cancel gel", "timer_cancel PCR"),
                ("Cancel the gel timer, the PCR and the wash.", "timer_cancel gel", "timer_cancel PCR",
                 "timer_cancel wash"),
                ("Cancel the timer and the print.", "timer_cancel", f"not_done {LEFT_OUT}"),
                ("Cancel the gel timer and the print.", "timer_cancel gel", f"not_done {LEFT_OUT}"),
                ("Cancel the timer and set it to ten minutes.", "timer_cancel", f"not_done {LEFT_OUT}"),
                ("Cancel the timer and start it again.", "timer_cancel", f"not_done {LEFT_OUT}")):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)

    def test_but_nothing_is_said_to_be_left_that_isnt(self):
        for said, *comes_to in (
                ("Cancel the gel timer and the PCR timer.", "timer_cancel gel", "timer_cancel PCR"),
                ("Cancel the wash and stain timer.", "timer_cancel wash and stain"),
                ("Cancel the timer and set a new one for ten minutes.", "timer_cancel", "timer_set 600"),
                ("Cancel the timer and put the gel on ice.", "timer_cancel"),
                ("Cancel the timer and the alarm.", "timer_cancel")):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)


class AnOrderBehindARemark(Bench):
    """"Thanks. Remember that the tips are in drawer two.", "It's dark in here, turn on the flashlight." and "Done with
    that one. Next." went to the model, which can do none of it."""

    def test_is_done(self):
        enrol(self)
        for said, order in (
                ("Thanks. Remember that the tips are in drawer two.", "remember The tips are in drawer two"),
                ("Before I forget, remember that the tips are in drawer two.", "remember The tips are in drawer two"),
                ("Great, turn on the flashlight.", "flashlight white"),
                ("Perfect. Pause the print.", "machine_act pause"),
                ("Got it, turn the volume up.", "volume 15"), ("Cool, blackout mode.", "screen_mode blackout"),
                ("My hands are full, turn on the flashlight.", "flashlight white"),
                ("It's dark in here, turn on the flashlight.", "flashlight white"),
                ("I can't see anything. Turn on the flashlight.", "flashlight white"),
                ("The print is failing, stop the print.", "machine_freeze branzino,prusa print"), ("That's enough, stop.", "stop"),
                ("The gel is running. Open the miniprep protocol.", "protocol_start miniprep"),
                ("I forgot, add agar to my list.", "todo_add agar"),
                ("Gel's loaded. Twenty minute timer.", "timer_set 1200"),
                ("Incubation started, set a timer for 30 minutes.", "timer_set 1800"),
                ("Plates are poured, set a timer for 30 minutes.", "timer_set 1800"),
                ("The lights went out, turn on the flashlight.", "flashlight white"),
                ("I'm heading home. What's the weather like?", "weather")):
            with self.subTest(said):
                self.assertEqual(asked(said), [order])

    def test_but_not_what_is_told_said_to_somebody_else_or_meant_for_later(self):
        for said in ("Dave said it's dark, turn on the flashlight.", "If it's dark, turn on the flashlight.",
                     "Dave the gel is done, cancel the timer.", "Great, Dave, turn on the flashlight.",
                     "Thanks Dave, turn on the flashlight.", "Tell Dave he is late, set a timer for five minutes.",
                     "All you have to do is, set a timer for five minutes.", "Perhaps it's done, cancel the timer.",
                     "Your gel is done, cancel the timer.", "Cool the tubes, set a timer for five minutes.",
                     "You need a gel, five minute timer.", "Cancel the five minute timer, ten minute timer.",
                     "Perfect. The gel ran at 90 volts.", "Thanks. The tips are in drawer two."):
            with self.subTest(said):
                self.assertEqual(asked(said), [])

    async def test_a_step_of_the_open_protocol(self):
        await self.with_a_protocol()
        for said, step in (
                ("Done with that one. Next.", "next"), ("Okay, that's spinning. Next.", "next"),
                ("The tubes are spinning, next step.", "next"), ("Next step. The tubes are spinning.", "next"),
                ("Next. That one's done.", "next"), ("Great, next step.", "next"), ("Go back, I missed that.", "back"),
                ("Go back, I missed something.", "back"), ("I missed that, go back.", "back")):
            with self.subTest(said):
                self.assertEqual(self.means(said), [f"protocol_{step}"])
        self.assertEqual(self.means("Set a timer for five minutes. Next."), ["timer_set 300", f"not_done {LEFT_OUT}"])
        self.assertEqual(self.means("Repeat that step, it was loud."), ["protocol_repeat"])
        self.assertEqual(self.means("Repeat. And note that it's pink."), ["protocol_repeat", "note It's pink"])

    async def test_but_talk_moves_no_step(self):
        await self.with_a_protocol()
        for said in ("Next, the gel is stained.", "Next step, the gel is stained.", "Next, we need the blue tube.",
                     "Next, please, Dave.", "Dave is done, next!", "When it's done. Next.", "I'm on my way, back.",
                     "Put the tubes on ice, next step.", "Go back to the bench and get the tubes."):
            with self.subTest(said):
                self.assertEqual(self.means(said), [])


class AnOrderWithItsReason(Bench):
    """"Cancel the gel timer, it's done.", "Turn on the flashlight, it's dark in here.", "Pause the print, something is
    wrong.": with its reason behind it an order went to the model, and "Cross off tips, they came today." looked for an
    entry of that name."""

    def test_is_done(self):
        enrol(self)
        for said, *comes_to in (
                ("Cancel the gel timer, it's done.", "timer_cancel gel"),
                ("Cancel the gel timer it's done.", "timer_cancel gel"),
                ("Cancel the gel timer because I don't need it.", "timer_cancel gel"),
                ("Cancel the gel timer, the gel failed.", "timer_cancel gel"),
                ("Turn on the flashlight, it's dark in here.", "flashlight white"),
                ("Turn on the flashlight so I can see.", "flashlight white"),
                ("Can you turn on the flashlight? It's dark in here.", "flashlight white"),
                ("Turn the volume up, I can't hear you.", "volume 15"),
                ("Turn the volume down, it's too loud.", "volume -15"),
                ("Turn the volume down, you're too loud.", "volume -15"),
                ("Pause the print, something is wrong.", "machine_act pause"),
                ("Pause the print, I think it's failing.", "machine_act pause"),
                ("Stop the print, the nozzle jammed.", "machine_freeze branzino,prusa"),
                ("Delete my last note, that was wrong.", "note_delete"), ("Delete my last note, I said it wrong.", "note_delete"),
                ("Never mind, I found it.", "stop"),
                ("Add gloves to my list, we're out.", "todo_add gloves"),
                ("Cross off tips, they came today.", "todo_done tips"),
                ("What time is it? I have to catch a train.", "time"), ("Stop, I'm on the phone.", "stop"),
                ("Cancel the gel timer, it's done, and add gloves to my list, we're out.", "timer_cancel gel",
                 "todo_add gloves")):
            with self.subTest(said):
                self.assertEqual(asked(said), comes_to)

    def test_but_not_where_what_follows_changes_it(self):
        enrol(self)
        for said in ("Cancel the gel timer, I mean the PCR timer.", "Cancel the gel timer, no, the PCR one.",
                     "Cancel the gel timer, it's the PCR one that I need.", "Cancel the gel timer, just kidding.",
                     "Cancel the gel timer if it's done.", "Cancel the gel timer once it's done.",
                     "Cancel the gel timer, I'm not sure.", "Cancel the gel timer, I want ten more minutes.",
                     "Pause the print, if it's failing.", "Pause the print, he said.", "Pause the print, Dave.",
                     "Dave, pause the print, it's failing.", "Don't cancel the gel timer, it's not done.",
                     "I told Dave to cancel the gel timer, it's done.", "Take the gel out, it's done.",
                     "Done, the gel is loaded.", "That's it, the gel is loaded.", "Cancel the gel timer, that was wrong."):
            with self.subTest(said):
                self.assertEqual(asked(said), [])
        self.assertEqual(asked("Note that the gel failed, it was too hot."), ["note The gel failed, it was too hot"])

    async def test_the_timer_just_set(self):
        await self.say("Set a timer for five minutes for the gel.")
        for said, comes_to in (
                ("Cancel that, I changed my mind.", "timer_cancel gel undo"),
                ("Never mind, I don't need it.", "timer_cancel gel undo"),
                ("Never mind the timer.", "timer_cancel gel undo"),
                ("Undo that, I said the wrong number.", "timer_cancel gel undo"),
                ("Make it ten minutes, it's a thick gel.", "timer_change 600 gel"),
                ("It's a thick gel, make it ten minutes.", "timer_change 600 gel"),
                ("Cancel that, the gel failed.", "timer_cancel gel undo")):
            with self.subTest(said):
                self.assertEqual(self.means(said), [comes_to])

    async def test_but_it_runs_on_where_something_else_may_be_meant(self):
        await self.say("Set a timer for five minutes for the gel.")
        for said in ("Never mind, take the other one.", "Never mind, I've got it.", "No, it's fine.",
                     "Make it ten, he said.", "Dave, make it ten minutes, it's a thick gel.",
                     "The label is wrong, make it ten.", "The pump is leaking, stop it.",
                     "Dave said it's a thick gel, make it ten minutes."):
            with self.subTest(said):
                self.assertFalse([order for order in self.means(said) if order.startswith("timer_")])



class WhatIsHeld(unittest.TestCase):
    """What a look for new faults found in order, and is to stay so."""

    AT_THE_BENCH = """
        Can you hand me the tips? / Can you turn that off? / Can you turn it down? / Can you turn that down? / Can you
        turn off the hood? / Can you turn off the lights? / Turn off the lights. / Turn on the light. / Turn on the
        lights. / Turn on the lamp. / Turn on the hood. / Turn it off. / Turn it on. / Turn it up. / Turn it down. /
        Turn that off. / Turn that up. / Lights on. / Light. / Lights. / Lower the temperature. / Lower the stage. /
        Lower the power. / Lower. / Higher. / Keep it down to a minimum. / Keep it quiet. / Say it louder. / Shh. /
        Too loud. / It's too loud in here. / It's too dark. / It's too dark in here. / It's too bright. / It's too
        bright in here. / That's too bright. / The screen is too bright. / I can't hear anything. / I can't see
        anything. / I can't see. / Volume at 50 microliters. / The volume is 50 microliters. / What's the volume? /
        What volume do I need? / Set the volume to 50 microliters. / Set the volume to 250 microliters. / Increase the
        volume to 50 microliters. / Increase the volume. / Reduce the volume. / Reduce the volume to 50 microliters. /
        Bring the volume up to 50 microliters. / Bring the volume up to 1 milliliter with water. / Bring it up to
        volume. / Double the volume. / Maximum volume of the tip is 200. / Pause. / Pause it. / Pause for a second. /
        Pause for a minute. / Resume. / Resume it. / Continue. / Go on. / Go ahead. / Next. / Next one. / Skip. / Skip
        it. / Back. / Go back. / Stop that. / Stop there. / Stop right there. / Stop the pump. / Stop the shaker. /
        Stop the centrifuge. / Stop the reaction. / Stop the reaction with EDTA. / Stop the gel. /
        Stop the water. / Stop the music. / Cancel it. / Cancel that. / Cancel the order. / Cancel
        the meeting. / Cancel the gel. / Cancel the job. / Clear. / Clear it. /
        Clear the bench. / Delete it. / Delete that. / Delete the file. / Start. / Start it. / Start the gel. / Start
        the run. / Start the pump. / Start the centrifuge. / Start over. / Start again. / Restart. / Restart it. /
        Print the label. / Print the labels. / Print the protocol. / Print another one. / Run it. / Run it again. /
        Run the gel. / Run the PCR. / Run. / Take a look at this. / Take a picture. / Take a break. / Take this. /
        Take that. / Take it off. / Take the lid off. / Take the timer off. / Take five. / Take ten. / Give me five. /
        Give me five minutes. / Give me a minute. / Give me a second. / Give me a sec. / Give me ten more minutes. /
        Give it a minute. / Give it five minutes. / Give it five more minutes. / Wait. / Wait a minute. / Wait a
        second. / Wait five minutes. / Wait for five minutes. / Hold on. / Hold on a second. / Hang on. / One second.
        / One minute. / One sec. / Just a sec. / Just a minute. / In a minute. / In five minutes. / Five minutes. /
        Five more minutes. / Ten minutes left. / Ten minutes. / Two minutes. / Thirty seconds."""

    def test_but_these_are_the_emergency_stop_now(self):
        """(Since 2026-12-25. Said about a gel, with no machine running, they hold nothing: test_freezing.)"""
        enrol(self)
        for said, comes_to in (("Stop everything.", "machine_freeze"), ("Stop the run.", "machine_freeze jacques run"),
                               ("Cancel the run.", "machine_kill jacques run"), ("Cancel everything.", "machine_kill it")):
            with self.subTest(said):
                self.assertEqual(asked(said), [comes_to])

    def test_but_talk_at_the_bench_is_no_command(self):
        enrol(self)
        for said in (" ".join(phrase.split()) for phrase in self.AT_THE_BENCH.split("/")):
            with self.subTest(said):
                self.assertEqual(asked(said), [])

    def test_but_what_people_wrap_an_order_in_changes_nothing(self):
        enrol(self)
        for order in ("cancel the gel timer", "set a timer for five minutes for the gel", "add tips to my list",
                      "turn on the flashlight", "volume up", "what time is it", "pause the print", "cancel all timers",
                      "what's on my list"):
            for wrapped in ("Okay so {}.", "Hey Puck, {}.", "Buck, {}", "Um, {}.", "{}, please.", "Please {}.",
                            "{} for me.", "{} real quick.", "Okay, {}, thanks.", "Can you {}?", "Go ahead and {}.",
                            "Puck, could you please {}?", "{}, Puck.", "{} right now.", "{}. Thank you.", "Also, {}."):
                said = wrapped.format(order)
                with self.subTest(said):
                    self.assertEqual(asked(commands.without_the_call(said)), asked(order))
