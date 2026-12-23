"""The machines, the printers and their alerts, once the fixes of 2026-12-22 were put together: what a second review
found between them.

What these hold:
- what Puck knows of the printers lasts over restarts, as many as there are: a print that stopped meanwhile is told of,
  and their own pause isn't;
- a pause they asked for twice is no news either;
- a disk that is full, or a queue Puck can't write in, holds back no alert;
- of two printers, what goes wrong at one is said, also while the other one prints;
- "pause the print" is first of all the one whose file is still going up, and never another one nobody named;
- a yes said again is told what became of the print, not that nothing was started;
- a ringing timer they called "print" is turned off by "stop the print", unless a print is on its way;
- a yes to a print with something else in it starts nothing, and is never dropped without a word;
- a printer's or a print's name alone is an answer to "Which one?";
- "the instruments" are their machines when asked how they are doing, and not when asked what they are;
- another NanoDrop in the place of the one that was blanked gives no reading;
"""

import asyncio
import errno
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import fake_nanodrop  # noqa: E402
from test_audit_blind_machines import Lab, OnAWatch, Watch  # noqa: E402

from puck_server import ask, commands, machines, memory, notebook  # noqa: E402
from puck_server import session as session_mod  # noqa: E402
from puck_server.machines import alerts, instruments, nanodrop, prints  # noqa: E402

WATCH = "02:00:00:00:01:01"


class Alerts(Lab):
    async def told(self) -> list[str]:
        """What the watch is given to say after the next look at the printers."""
        await alerts.look_once()
        return [a.text for a in alerts.WATCHER.give(WATCH)]


class TheirOwnPause(Alerts):
    async def asyncSetUp(self):
        self.prusa.start("rack.gcode")
        await alerts.look_once()

    async def test_asked_for_twice_it_is_no_news(self):
        """To be sure, or since the watch lost the first answer: the watch woke with "The Prusa paused rack"."""
        self.assertIn("Paused. Resume it on the printer, or with prusalink resume.", await self.say("Pause the print."))
        self.assertIn("The Prusa isn't printing, so there was nothing to pause.", await self.say("Pause the Prusa."))
        self.assertEqual(await self.told(), [])

    async def test_asked_for_on_two_devices_at_once_it_is_no_news(self):
        """The one that began first gets to the printer second, and finds nothing to pause."""
        pause, paused, asked = instruments.PRUSA.act, asyncio.Event(), []

        async def act(*of):
            asked.append(of)
            if len(asked) == 1:
                await paused.wait()
            try:
                return await pause(*of)
            finally:
                paused.set()
        with mock.patch.object(instruments.PRUSA, "act", act):
            first, second = await asyncio.gather(self.say("Pause the Prusa."), self.say("Pause the Prusa."))
        self.assertEqual((first[1:], second[1][:7]), (["The Prusa isn't printing, so there was nothing to pause."],
                                                      "Paused."))
        self.assertEqual(await self.told(), [])

    async def test_one_that_didn_t_pause_it_holds_back_nothing(self):
        self.prusa.refuses_a_pause = 409
        for _ in range(2):
            self.assertIn("The Prusa didn't pause: it answered 409.", await self.say("Pause the Prusa."))
        self.prusa.state = "ATTENTION"
        self.assertIn("The Prusa needs you", "".join(await self.told()))


class OverRestarts(Alerts):
    async def start(self):
        """What app.py does as Puck starts. Its first look comes half a minute later."""
        alerts.WATCHER = alerts.Watcher()
        await alerts.take_up()

    async def restart(self):
        await alerts.keep()   # (what it does as Puck stops)
        await self.start()

    async def test_a_print_that_stops_while_puck_is_restarted_twice_is_told_of(self):
        """Two deploys within half a minute: the second start had nothing to hold its first look against."""
        self.prusa.start("rack.gcode")
        await alerts.look_once()
        for _ in range(3):
            await self.restart()
        self.prusa.state = "ATTENTION"
        self.assertEqual(await self.told(), ["The Prusa needs you: it stopped rack at 41 percent and is waiting at "
                                             "its screen."])

    async def test_their_own_pause_just_before_a_restart_is_no_news(self):
        for restarts in (1, 2):   # (the second one before the first look of the next Puck)
            with self.subTest(restarts):
                alerts.WATCHER = alerts.Watcher()
                self.prusa.start("rack.gcode")
                await alerts.look_once()
                self.assertIn("Paused.", " ".join(await self.say("Pause the print.")))
                for _ in range(restarts):
                    await self.restart()
                self.assertEqual(await self.told(), [])
                self.assertEqual(await self.told(), [])

    async def test_a_pause_of_before_a_longer_stop_holds_back_nothing(self):
        """Paused, resumed at the printer, and Puck was off for some minutes: what stops the print by then is news."""
        self.prusa.start("rack.gcode")
        await alerts.look_once()
        await self.say("Pause the print.")
        self.prusa.state = "PRINTING"
        await alerts.keep()
        later = time.time() + alerts.EXPECT_S + 1
        with mock.patch.object(alerts.time, "time", lambda: later):
            await self.start()
            self.prusa.state = "ATTENTION"
            self.assertIn("The Prusa needs you", "".join(await self.told()))


class WhatTheQueueCantTake(Alerts):
    async def test_a_disk_that_is_full_holds_back_no_alert(self):
        """A print in doubt is seen on the printer, and can't be taken out of the queue. Each look ended there."""
        prints.doubt(self.stage())
        self.prusa.start("p4_case.gcode")
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(prints.os, "replace", side_effect=full), \
                self.assertLogs("puck_server.machines.alerts", "WARNING"):
            self.assertEqual(await self.told(), [])
            self.prusa.state = "ATTENTION"
            self.assertIn("The Prusa needs you", "".join(await self.told()))
        self.prusa.state = "PRINTING"
        await alerts.look_once()
        self.assertEqual(prints.kept(), [], "taken out as soon as there is room")


class TwoPrinters(Lab):
    def setUp(self):
        super().setUp()
        self.mini = self.printer("mini", "the Mini")

    async def test_one_in_trouble_is_told_of_while_the_other_one_prints(self):
        """"The Mini is printing gear: 41 percent.", and nothing of the Prusa, whose print had failed."""
        self.mini.start("gear.gcode")
        for state, job, said in (("ERROR", "case.gcode", "The Prusa has an error."),
                                 ("ERROR", None, "The Prusa has an error."),
                                 ("ATTENTION", None, "The Prusa needs your attention.")):
            with self.subTest(state=state, job=job):
                self.prusa.state, self.prusa.job = state, job
                self.assertEqual(await self.say("How's the print going?"),
                                 [said, "The Mini is printing gear: 41 percent."])

    async def test_and_nothing_is_said_of_one_that_is_only_done(self):
        self.mini.start("gear.gcode")
        for state, job in (("IDLE", None), ("FINISHED", "case.gcode"), ("STOPPED", "case.gcode")):
            with self.subTest(state=state):
                self.prusa.state, self.prusa.job = state, job
                self.assertEqual(await self.say("How's the print going?"), ["The Mini is printing gear: 41 percent."])


class WhileOneGoesUp(OnAWatch):
    """They said yes to a print on the Prusa, its file is going up, and they see the last part still on the plate."""

    def setUp(self):
        super().setUp()
        self.mini = self.printer("mini", "the Mini")
        self.stage(extra=bytes(6_000_000))
        self.prusa.bytes_per_s = 3_000_000

    async def on_its_way(self) -> None:
        self.prusa.receiving.clear()
        await self.watch.ask("Print the P4 case on the Prusa.")
        self.watch.hears("Yes.")
        await self.watch.until(self.prusa.receiving.is_set)
        await self.watch.leave()
        self.watch = Watch(self.ctx)

    FIRST = ("I'm starting the P4 case on the Prusa: its file has to go up first. Say cancel the print, and it won't.")

    async def test_pause_the_print_means_that_one_first_and_no_other_print_is_paused(self):
        self.mini.start("gear.gcode")
        await alerts.look_once()
        await self.on_its_way()
        self.assertEqual(await self.watch.ask("Pause the print!"),
                         self.FIRST + " Or say pause the Mini, if you mean that one.")
        self.assertEqual(self.mini.pauses, 0, "nobody named it")
        self.assertIn("I stopped sending it: the P4 case won't print.", await self.watch.ask("Cancel the print."))
        self.assertIn("Paused.", await self.watch.ask("Pause the Mini."))

    async def test_it_doesn_t_wait_for_another_printer_that_is_switched_off(self):
        """...and that one alone was spoken of: "I couldn't reach the Mini, so I can't tell whether it's printing"."""
        await self.on_its_way()

        async def status(m, quiet=False):
            await asyncio.sleep(5)
            return machines.Reading(["I can't reach it."], ok=False)
        with mock.patch.object(machines, "status", status):
            began = time.monotonic()
            self.assertEqual(await self.watch.ask("Pause the print!"), self.FIRST)
        self.assertLess(time.monotonic() - began, 2)

    async def test_one_that_was_lost_as_it_printed_may_be_the_one_they_mean(self):
        self.mini.start("gear.gcode")
        await alerts.look_once()
        self.mini.unreachable = True
        await alerts.look_once()
        await self.on_its_way()
        self.assertEqual(await self.watch.ask("Pause the print!"),
                         self.FIRST + " Or say pause the Mini, if you mean that one.")

    async def test_by_its_printer_s_name_only_that_one_is_spoken_of(self):
        self.mini.start("gear.gcode")
        await alerts.look_once()
        await self.on_its_way()
        self.assertEqual(await self.watch.ask("Pause the Prusa!"), self.FIRST)

    async def test_the_yes_said_again_is_told_what_became_of_the_print(self):
        """The watch was out of range when the answer came. "I didn't start anything", of a print going up, and then of
        one that ran."""
        await self.on_its_way()
        self.assertEqual(await self.watch.ask("Yes, the bed is clear."), self.FIRST.removesuffix(
            " Say cancel the print, and it won't."))
        await self.watch.until(lambda: self.prusa.printed and not machines._STARTS)
        self.assertEqual(await self.watch.ask("Yes, the bed is clear."),
                         "I've started the P4 case on the Prusa already.")
        self.assertEqual(self.prusa.printed, ["p4_case.gcode"], "and once only")

    async def test_the_yes_said_again_to_a_print_nobody_can_tell_of_says_that(self):
        def gone(name):
            self.prusa.unreachable = True
        self.prusa.after_upload, self.prusa.lose_answer_to = gone, "upload"
        await self.on_its_way()
        await self.watch.until("Look at its screen.")   # (told by itself, in the conversation open by then)
        await asyncio.sleep(0.5)
        self.assertIn("I can't say whether it started. Look at its screen.",
                      await self.watch.ask("Yes, the bed is clear."))

    async def test_what_wasn_t_started_is_said_so_as_before(self):
        """Stopped by them, refused by the printer, or another print altogether."""
        await self.on_its_way()
        self.assertIn("won't print", await self.watch.ask("Cancel the print."))
        self.assertEqual(await self.watch.ask("Yes, the bed is clear."), session_mod.PRINT_LAPSED)
        self.prusa.refuses = 507
        await self.watch.ask("Print the P4 case on the Prusa.")
        self.assertIn("The Prusa has no room for the P4 case", await self.watch.ask("Yes."))
        self.assertEqual(await self.watch.ask("Yes, the bed is clear."), session_mod.PRINT_LAPSED)

    async def test_a_yes_too_late_to_one_print_isn_t_told_of_another(self):
        self.prusa.bytes_per_s = 0
        await self.on_its_way()
        await self.watch.until(lambda: self.prusa.printed and not machines._STARTS)
        self.stage("the rack", "rack.gcode", extra=b"; other\n")
        await self.watch.ask("Print the rack on the Mini.")
        what, asked, how = self.watch._meant
        self.watch._meant = (what, asked - session_mod.PRINT_OFFER_S - 5, how)
        self.assertEqual(await self.watch.ask("Yes, the bed is clear."), session_mod.PRINT_LAPSED)

    async def test_stop_the_print_to_a_ringing_timer_is_that_one_while_there_is(self):
        self.prusa.bytes_per_s = 200_000
        await self.on_its_way()
        self.watch._ringing_at_wake = True
        self.assertIn("the P4 case won't print", await self.watch.ask("Stop the print!"))


class AYesWithMore(OnAWatch):
    AGAIN = "Is the bed clear? Say yes to start it."

    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name) / "notebook"),
                      mock.patch.object(memory, "STATE_DIR", Path(self.tmp.name) / "memory"),   # (else the real one is written)
                      mock.patch.dict(ask._ASKED, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)

    async def offered(self) -> None:
        self.watch = Watch(self.ctx)
        self.stage()
        self.assertIn("Say yes to start it.", await self.watch.ask("Print the P4 case on the Prusa."))

    async def test_what_comes_with_it_is_done_and_the_question_asked_once_more(self):
        """The timer was set, the print wasn't started, and nothing said so."""
        await self.offered()
        self.assertEqual(await self.watch.ask("Yes, start it, and set a timer for 28 minutes."),
                         "Timer set for 28 minutes. " + self.AGAIN)
        self.assertEqual(self.prusa.printed, [], "never by a yes with something else in it")
        self.assertIn("It's under way", await self.watch.ask("Yes."))
        self.assertEqual(self.prusa.printed, ["p4_case.gcode"])

    async def test_it_waits_from_then(self):
        await self.offered()
        what, asked, how = self.watch._meant
        self.watch._meant = (what, asked - session_mod.PRINT_OFFER_S + 5, how)
        await self.watch.ask("Yes. What time is it?")
        self.assertGreater(self.watch._meant[1], asked)

    async def test_which_is_done_and_which_is_left(self):
        await self.offered()
        cmd = commands.Command
        for said, first in (("The bed is clear. Set a timer for 28 minutes.", cmd("timer_set", seconds=1680)),
                            ("Yes, but set a timer for five minutes first.", cmd("timer_set", seconds=300)),
                            ("Go ahead, and note that it's PETG.", cmd("note", text="It's PETG")),
                            ("Yes, and what time is it?", cmd("time")),
                            ("Yes, start it, and set a timer.", cmd("not_done", text=commands.LEFT_OUT))):
            with self.subTest(said):
                every = commands.parts(self.watch.command_for(said))
                self.assertEqual((every[0], [c.kind for c in every[1:]]), (first, ["offer_again"]))
        for said, kinds in (("Yes, pause the Prusa.", ["machine_act"]),
                            ("Set a timer for 28 minutes.", ["timer_set"]), ("Yes.", ["machine_print_go"])):
            with self.subTest(said):
                self.assertEqual([c.kind for c in commands.parts(self.watch.command_for(said))], kinds)

    async def test_a_yes_taken_back_starts_nothing_and_the_next_one_neither(self):
        for said in ("Yes. No, stop.", "Yes. Oh no, stop!", "Yes, no, stop it."):
            with self.subTest(said):
                await self.offered()
                self.assertEqual(await self.watch.ask(said), "Okay.")
                self.assertIsNone(self.watch.command_for("Yes."))
                await self.watch.leave()
        self.assertEqual(self.prusa.printed, [])

    async def test_the_act_on_offer_in_other_words_is_done_once(self):
        """No "Timer set for 5 minutes. Did you mean: set a timer for 5 minutes?" """
        five = commands.Command("timer_set", seconds=300)
        self.watch._meant = (five, time.monotonic(), "set a timer for 5 minutes")
        self.assertEqual(self.watch.command_for("Yes. Set a five minute timer."), five)

    async def test_after_the_offer_has_lapsed_that_is_told(self):
        await self.offered()
        what, asked, how = self.watch._meant
        self.watch._meant = (what, asked - session_mod.PRINT_OFFER_S - 5, how)
        self.assertEqual(await self.watch.ask("Yes, start it, and set a timer for 28 minutes."),
                         "Timer set for 28 minutes. " + session_mod.PRINT_LAPSED)

    async def test_typed_on_the_phone_too(self):
        memory.add("My begonias are Moneymaker")
        say = [(await ask.answer(self.ctx, text, "My iPhone"))["say"] for text in (
            "Forget what I told you about begonias", "Yes, and note that it's PETG", "Yes")]
        await ask.settled()
        self.assertEqual(say[1], "Noted. Say yes, and I'll forget it.")
        self.assertIn("Forgotten", say[2])


class WhichOne(OnAWatch):
    """Asked by Puck, and "The Prusa." went to the language model, which can pause nothing, while the print went on."""

    def setUp(self):
        super().setUp()
        self.mini = self.printer("mini", "the Mini")

    async def asked(self, words: str, locked: bool = False) -> None:
        await self.watch.leave()
        self.watch = Watch(self.ctx)
        self.watch._locked = locked
        for printer in (self.prusa, self.mini):
            printer.start("rack.gcode")
            printer.pauses = 0
        await alerts.look_once()
        self.assertIn("which one?", (await self.watch.ask(words)).lower())

    async def test_of_two_that_print_their_answer_is_paused(self):
        for answer, paused in (("The Prusa.", (1, 0)), ("The Mini, please.", (0, 1)), ("Both.", (1, 1)),
                               ("Neither.", (0, 0)), ("Not the Prusa.", (0, 0)), ("How's the Prusa?", (0, 0))):
            with self.subTest(answer):
                await self.asked("Pause the print.")
                await self.watch.ask(answer)
                self.assertEqual((self.prusa.pauses, self.mini.pauses), paused)

    async def test_over_the_lock_screen_too(self):
        await self.asked("Pause the print.", locked=True)
        self.assertIn("Paused.", await self.watch.ask("The Mini."))

    async def test_one_that_can_t_be_reached_just_now_is_one_of_them(self):
        self.prusa.start("rack.gcode")
        self.mini.start("gear.gcode")
        await alerts.look_once()
        self.mini.unreachable = True
        await alerts.look_once()
        self.assertIn("Which one?", await self.watch.ask("Pause the print."))
        self.assertIn("Paused.", await self.watch.ask("The Prusa."))
        self.assertEqual(self.prusa.pauses, 1)

    async def test_of_two_prints_that_wait_the_one_they_name_is_described_and_asked_about(self):
        self.stage()
        self.stage("the rack", "rack.gcode", extra=b"; other\n")
        self.assertEqual(await self.watch.ask("Print it on the Prusa."),
                         "Which one? Waiting: the P4 case or the rack.")
        self.assertEqual(await self.watch.ask("Both."), "One at a time: which one first?")
        said = await self.watch.ask("The second one.")
        self.assertRegex(said, r"^The rack: .* on the Prusa\. Is the bed clear\? Say yes to start it\.$")
        self.assertEqual(self.prusa.printed, [])


class ATimerCalledPrint(OnAWatch):
    async def test_is_turned_off_by_that_name(self):
        """It rang on, and the answer was about the Prusa."""
        for said in ("Stop the print.", "Cancel the print, thanks.", "Stop the printer."):
            self.watch = Watch(self.ctx)         # (a "stop" ends the conversation)
            self.watch._ringing_at_wake = True   # (it rang as they said the wake word)
            self.watch.ringing = [{"label": "print", "remaining": 0, "ringing": True}]
            with self.subTest(said):
                self.assertEqual(await self.watch.ask(said), "Timer stopped.")
        for at_wake in (True, False):
            self.watch._ringing_at_wake, self.watch._alarm_session = at_wake, not at_wake
            self.assertEqual(self.watch.command_for("Stop the print. Set a timer for ten minutes."),
                             commands.Command("stop", then=commands.Command("timer_set", seconds=600)))


class Theirs(Lab):
    async def test_the_instruments_are_theirs_when_asked_how_they_are_and_not_when_asked_what_they_are(self):
        """Two decisions, of 2026-12-20 and 2026-12-22: each held in a test of its own, and one of the two failed."""
        for words in ("What are the instruments?", "Check the computers.", "How are the printers?",
                      "What are all of the instruments?"):
            self.assertIsNone(commands.parse(words), words)
        for words, which in (("How are the instruments doing?", "instruments"), ("Are the machines well?", "machines"),
                             ("What are the printers up to?", "printers"), ("Status of the printers.", "printers"),
                             ("What are my instruments?", "instruments"), ("Check on our computers.", "computers")):
            self.assertEqual(commands.parse(words), commands.Command("machine_all", text=which), words)


class AnotherNanoDrop(Lab):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name) / "notebook"),
                      mock.patch.multiple(nanodrop, SETTLE_S=0.0, PRESS_S=0.0, DRAW_S=0.0)):
            patch.start()
            self.addCleanup(patch.stop)
        self.enrol(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="stick:bench", aliases=(),
                   extra={"usb": "2457:1002"})

    async def act(self, instrument, what) -> str:
        with mock.patch.object(nanodrop.NANODROP, "_link", lambda m: instrument):
            return (await self.say(commands.Command("machine_act", label="nanodrop", text=what)))[1]

    async def test_in_its_place_after_the_blank_gives_no_reading(self):
        """The stick's cable put into the one beside it: 99 ng/µL was 91 there, by the first one's calibration."""
        here = fake_nanodrop.FakeND(ng_ul=100.0)
        self.assertIn("Blanked", await self.act(here, "blank"))
        here.on_sample = True
        self.assertRegex(await self.act(here, "measure"), r"^(9[0-9]|10[0-9]) nanograms")
        with mock.patch.object(fake_nanodrop, "COEFFS", (186.0, 0.352, -1.4e-5, -1e-9)):
            other = fake_nanodrop.FakeND(ng_ul=100.0)
            other.on_sample = True
            self.assertEqual(await self.act(other, "measure"),
                             "That blank came from another instrument's calibration: blank again.")
            other.on_sample = False
            self.assertIn("Blanked", await self.act(other, "blank"))
            other.on_sample = True
            self.assertRegex(await self.act(other, "measure"), r"^(9[0-9]|10[0-9]) nanograms")


if __name__ == "__main__":
    unittest.main()
