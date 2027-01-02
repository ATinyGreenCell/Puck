"""The emergency stop in a conversation (freezing.py): spoken into a scripted microphone, through the real Session, to
machines that are nowhere but here (fake_machines.py).

What these hold:
- a stop is on its way from the words themselves, before Puck has decided that the sentence is over;
- the first words of another sentence stop nothing, and where they did, it is said;
- it is anybody's, over a locked watch and into a lab entry too; what goes on, or ends for good, is only for the owner's
  own unlocked watch, asked first, and only to the very freeze it was asked about: a stop is never the yes to anything;
- what goes on is what Puck named, and "Paused." is said of what stands;
- a ringing timer, a protocol being read and a plain "Stop." stay what they were.
"""

import asyncio
import contextlib
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402,F401
import test_realtime  # noqa: E402
from test_freeze import Bench  # noqa: E402
from test_realtime import ClosableWS, Mic, Recorder  # noqa: E402

from puck_server import ask, bodies, commands, freezing, machines  # noqa: E402
from puck_server.machines import alerts, freeze, stop_words  # noqa: E402
from puck_server.session import Session  # noqa: E402

setUpModule, tearDownModule = test_realtime.setUpModule, test_realtime.tearDownModule


AT_ONCE_S = 1.5   # by the clock here, which runs forty times as fast with a machine's socket open: some 40 ms


class Talk(Bench):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        stop_words.warm()   # (as at Puck's start: the first sentence would make the patterns, 0.4 s of them)

    def conversation(self, own=True, locked=False, kind="watch") -> Session:
        self.ws, self.mic = ClosableWS(), Mic()
        self.ctx = Recorder(replies=("That's a question for the model.",))
        self.words = lambda seconds: ""
        self.ctx.stt.transcribe = lambda audio, **_: self.words(len(audio) / 16000)
        s = Session(self.ws, self.ctx, "watch-1", own_key=own)
        s.body = bodies.Body(kind=kind)
        s.listening, s._locked = True, locked
        self.addAsyncCleanup(self.over, s)
        return s

    async def over(self, s) -> None:
        with contextlib.suppress(Exception):
            await s.close()

    async def feed(self, s, ms, loud):
        for _ in range(round(ms / 60)):
            await s.handle_audio(self.mic.frame(loud))
            await asyncio.sleep(0.06)

    async def say(self, s, *parts, answered=True) -> list[str]:
        """parts: what the recognizer makes of all that was said so far, once for each stretch of speech, with the
        silence behind it in ms: ("Freeze", 420), ("Freeze the samples.", 1500). Gives back what Puck said to it."""
        before, spoken = len(self.ws.sent), 0.0
        parts = [(p, 1500) if isinstance(p, str) else p for p in parts]
        ends = []
        for text, quiet in parts:
            spoken += 0.9
            ends.append((spoken, text))
            self.words = lambda seconds, ends=tuple(ends): next((t for at, t in reversed(ends) if seconds >= at - 0.2), ends[0][1])
            await self.feed(s, 900, True)
            self.last_word = time.monotonic()
            await self.feed(s, quiet, False)
            spoken += quiet / 1000
        if answered:
            for _ in range(400):
                if not s.busy:
                    break
                await asyncio.sleep(0.05)
            self.assertFalse(s.busy, "still busy")
            s.listening = True
        return [o["text"] for _, k, o in self.ws.sent[before:] if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    def told_after(self, sim) -> float:
        return sim.told[0][0] - self.last_word


class PausedOnPurpose(Talk):
    """"Pause the print.": said calmly, done after a breath, and no emergency."""

    async def test_puck_lets_it_go_on_when_asked_to(self):
        """(It said "I can only let go on what I froze myself", of a print it had paused two minutes before.)"""
        prusa, resin = await self.prusa(), await self.resin()
        for sim, mid, name in ((prusa, "prusa", "the Prusa"), (resin, "branzino", "Branzino")):
            with self.subTest(name=name):
                s = self.conversation()
                said = await self.say(s, f"Pause the print on {name}.")
                self.assertEqual((sim.said(), said[-1]), (["pause"], "Paused. Say resume when you want it to go on."))
                self.assertFalse(self.f.on or machines.frozen(mid), "nothing is frozen by it")
                told = self.f.told()
                self.assertEqual((told["shown"], told["title"], told["can"]), (True, "Paused", {"resume": True, "kill": False, "release": False}))
                for _ in range(8):   # (a screen that is open looks, also while it ends its move)
                    self.f.look_in()
                    await asyncio.sleep(1)
                self.assertTrue(self.f.can_resume(mid), self.how())
                said = await self.say(s, "Resume the print.")
                self.assertEqual((said, sim.said()), ([f"Let {name} go on? Say yes if everything is clear."], ["pause"]))
                await self.say(s, "Yes.")
                self.assertEqual(sim.said(), ["pause", "go on"])
                await self.until(lambda: sim.moving and self.how()[mid] == "running", 60)

    async def test_a_freeze_and_its_resume_leave_it_paused(self):
        """Somebody has a hand in that printer: "resume" after a freeze was about the robot."""
        robot, prusa, _ = await self.all_three()
        s = self.conversation()
        await self.say(s, "Pause the print on the Prusa.")
        await self.say(s, "Stop everything!")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "paused before", "branzino": "paused"}, 20)
        said = await self.say(s, "Resume.")
        self.assertEqual(said, ["Let Jacques and Branzino go on? Say yes if everything is clear."])
        await self.say(s, "Yes.")
        await self.until(lambda: robot.moving, 10)
        await asyncio.sleep(12)
        self.assertEqual((prusa.said().count("go on"), prusa.moving, self.f.on), (0, False, False))
        self.assertEqual(await self.say(s, "Resume the Prusa."), ["Let the Prusa go on? Say yes if everything is clear."])
        await self.say(s, "Yes.")
        await self.until(lambda: prusa.moving, 60)

    async def test_on_a_screen_it_is_its_own_button_and_not_resume_all(self):
        robot, prusa, _ = await self.robot(), await self.prusa(), await self.resin(job="")
        await self.say(self.conversation(), "Pause the print on the Prusa.")
        self.f.freeze("the watch")
        await self.until(lambda: self.how()["jacques"] == "paused" and self.how()["prusa"] == "paused before", 20)
        rows = {m["id"]: (m["can"]["resume"], m["can"]["with_all"]) for m in self.f.told()["machines"]}
        self.assertEqual(rows, {"jacques": (True, True), "prusa": (True, False), "branzino": (False, False)})
        self.assertTrue(self.f.told()["can"]["resume"])
        self.f.resume("the watch")
        await self.until(lambda: robot.moving, 10)
        await asyncio.sleep(12)
        self.assertEqual((prusa.moving, self.f.told()["can"]), (False, {"resume": True, "kill": False, "release": False}))
        self.f.resume("the watch", only=["prusa"])
        await self.until(lambda: prusa.moving, 60)

    async def test_with_nothing_else_frozen_resume_asks_about_it(self):
        prusa = await self.prusa()
        s = self.conversation()
        await self.say(s, "Pause the print.")
        await self.say(s, "Stop everything!")
        await self.until(lambda: self.how() == {"prusa": "paused before"}, 10)
        self.assertEqual(await self.say(s, "Resume."), ["Let the Prusa go on? Say yes if everything is clear."])
        self.assertFalse(prusa.said("go on"))
        await self.say(s, "Yes.")
        await self.until(lambda: prusa.moving, 60)

    async def test_the_freeze_is_left_as_it_is_and_the_print_is_still_puck_s(self):
        """("Leave them as they are" gives back what the freeze paused. This one was paused before, and for a reason.)"""
        robot, prusa = await self.robot(), await self.prusa()
        s = self.conversation()
        await self.say(s, "Pause the print.")
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "paused before"}, 20)
        self.f.release("the watch")
        self.assertEqual((self.f.can_resume("jacques"), self.f.can_resume("prusa"), self.f.title()), (False, True, "Paused"))
        self.assertEqual(await self.say(s, "Resume."), ["Let the Prusa go on? Say yes if everything is clear."])
        await self.say(s, "Yes.")
        await self.until(lambda: prusa.moving, 60)
        self.assertEqual((prusa.said("go on"), robot.said()), (["taken"], ["pause"]))

    async def test_somebody_has_it_go_on_at_its_screen(self):
        """Then a freeze pauses it like any other, and its resume is that of any other."""
        prusa = await self.prusa()
        s = self.conversation()
        await self.say(s, "Pause the print.")
        await asyncio.sleep(12)
        prusa.goes("printing")
        await asyncio.sleep(5)
        self.assertEqual((prusa.moving, prusa.said()), (True, ["pause"]), "and nobody pauses it again")
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "paused"}, 20)
        self.assertEqual([it.id for it in self.f.would_go()], ["prusa"])

    async def test_what_was_frozen_before_isn_t_shown_with_it(self):
        robot, _ = await self.robot(), await self.prusa()
        self.f.freeze("the watch", only=["jacques"])
        await self.until(lambda: self.how().get("jacques") == "paused", 10)
        await asyncio.sleep(12)
        self.f.resume("the watch")
        await self.until(lambda: robot.moving, 10)
        await asyncio.sleep(150)
        await self.say(self.conversation(), "Pause the print.")
        self.assertEqual([m["id"] for m in self.f.told()["machines"]], ["prusa"])

    async def test_it_was_ended_at_its_own_screen(self):
        """Nobody has looked since: "resume" does, before it asks whether to let a print go on that is long gone."""
        prusa = await self.prusa()
        s = self.conversation()
        await self.say(s, "Pause the print.")
        await asyncio.sleep(600)
        prusa.goes("idle")
        self.assertEqual(await self.say(s, "Resume the Prusa."), ["I can only let go on what I froze myself. Resume it at the machine."])

    async def test_it_is_remembered_over_a_restart_of_puck(self):
        await self.prusa()
        await self.say(self.conversation(), "Pause the print.")
        kept = json.loads(json.dumps(self.f.kept()))
        again = freeze.Freezer()
        freeze._file().write_text(json.dumps(kept), encoding="utf-8")
        again.take_up()
        self.assertEqual((again.on, again.can_resume("prusa"), again.items["prusa"].calm), (False, True, True))
        for it in again.items.values():
            again._drop(it)


class GettingReady(Talk):
    async def test_a_printer_that_heats_up_again_isn_t_waiting_for_anybody(self):
        """It has taken its "go on", and says PAUSED for as long as it heats up. (On the watch that was "Machines are
        paused", with a Resume to press.)"""
        prusa, _ = await self.prusa(), await self.robot(run="")
        s = self.conversation()
        self.f.freeze("the watch")
        await self.until(lambda: self.how()["prusa"] == "paused", 20)
        await asyncio.sleep(9)
        self.f.resume("the watch")
        await self.until(lambda: self.how()["prusa"] == "resuming", 5)
        told = self.f.told()
        self.assertEqual((told["title"], told["shown"], told["can"]["resume"]), ("Going on", True, False))
        self.assertFalse([m for m in told["machines"] if m["can"]["resume"]])
        for words in ("Resume.", "Resume the Prusa.", "Resume the print."):
            self.assertEqual(await self.say(s, words), ["The Prusa is going on."], words)
        self.assertEqual(await self.say(s, "What's frozen?"), ["The Prusa is going on.", "Jacques isn't running anything."][:1], "what's frozen")
        self.assertEqual(prusa.said().count("go on"), 1)
        self.f.freeze("the watch")   # (and it is frozen again like any other)
        await self.until(lambda: prusa.now() == "paused", 60)
        self.assertTrue(self.f.can_resume("prusa"))

    async def test_a_restart_of_puck_while_it_heats_up(self):
        prusa = await self.prusa()
        self.f.freeze("the watch")
        await self.until(lambda: self.how()["prusa"] == "paused", 20)
        await asyncio.sleep(9)
        self.f.resume("the watch")
        await self.until(lambda: self.how()["prusa"] == "resuming", 5)
        freeze._file().write_text(json.dumps(self.f.kept()), encoding="utf-8")
        self.f._drop(self.f.items["prusa"])
        self.f = freeze.Freezer()
        self.f.take_up()
        self.assertTrue(self.f.shown, "somebody has to be able to see to it, if it never goes on")
        await self.until(lambda: prusa.now() == "printing", 60)   # (it says PAUSED until then, while its head comes back too)
        self.f.look_in()   # (as every screen that shows it does, every few seconds, and "what's frozen?")
        await self.until(lambda: self.how()["prusa"] == "running", 5, "it went on by itself, and that is seen")
        self.assertEqual(prusa.said().count("go on"), 1)


class Shouted(Talk):
    async def test_every_machine_is_told_from_the_words_themselves(self):
        robot, prusa, resin = await self.all_three()
        s = self.conversation()
        said = await self.say(s, "Stop everything!")
        for sim in (robot, prusa, resin):
            self.assertEqual(sim.said(), ["pause"], type(sim).__name__)
            self.assertLess(self.told_after(sim), AT_ONCE_S, "that waited for the end of the sentence")
        self.assertEqual(said[0], "Frozen.")
        self.assertIn("Say resume", said[-1])
        self.assertTrue(self.f.on and self.f.can_resume())
        self.assertFalse(s.closed, "they stay, to say what comes next")
        self.assertEqual(self.ctx.asked, [])

    async def test_one_machine_by_its_name(self):
        robot, prusa, _ = await self.all_three()
        said = await self.say(self.conversation(), "Stop Jacques he's crashing into the rack")
        self.assertEqual((robot.said(), prusa.said()), (["pause"], []))
        self.assertLess(self.told_after(robot), AT_ONCE_S)
        self.assertNotIn("Prusa", " ".join(said))

    async def test_a_bare_freeze_waits_until_nothing_more_comes(self):
        robot = await self.robot()
        await self.say(self.conversation(), "Freeze!")
        self.assertEqual(robot.said(), ["pause"])
        self.assertGreater(self.told_after(robot), freezing.BARE_WAITS_S - 0.1)
        self.assertLess(self.told_after(robot), freezing.BARE_WAITS_S + AT_ONCE_S)

    async def test_the_beginning_of_another_sentence_stops_nothing(self):
        robot, prusa, resin = await self.all_three()
        await self.say(self.conversation(), ("Freeze.", 420), ("Freeze the samples at minus eighty.", 1500))
        self.assertEqual([x.said() for x in (robot, prusa, resin)], [[], [], []])
        self.assertFalse(self.f.on)

    async def test_what_was_frozen_by_half_a_sentence_is_said(self):
        robot = await self.robot()
        said = await self.say(self.conversation(), ("Stop everything.", 420), ("Stop everything in tube four from growing.", 1500))
        self.assertEqual(robot.said(), ["pause"])
        self.assertIn("I froze your machines, because I heard", said[0])
        self.assertTrue(len(said) > 1, "and what they asked is answered")

    async def test_more_said_behind_it_is_one_stop(self):
        robot, prusa, _ = await self.all_three()
        await self.say(self.conversation(), ("Stop Jacques!", 420), ("Stop Jacques and the Prusa!", 1500))
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))

    async def test_the_rest_is_told_of_when_the_whole_was_about_one(self):
        robot, prusa, _ = await self.all_three()
        said = await self.say(self.conversation(), ("Stop everything.", 420), ("Stop everything. No, only Jacques, stop Jacques!", 1500))
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))
        self.assertTrue(any("Prusa" in line or "rest" in line for line in said), said)

    async def test_a_shout_while_puck_thinks_about_a_question(self):
        robot = await self.robot()
        s = self.conversation()
        self.ctx.brain.delay = 4.0
        await self.say(s, ("What melts at sixty degrees?", 1100), ("What melts at sixty degrees? Stop everything!", 1500))
        self.assertEqual(robot.said(), ["pause"])

    async def test_what_else_was_asked_for_is_done_too(self):
        robot = await self.robot()
        s = self.conversation()
        await self.say(s, "Stop Jacques. And what time is it?")
        self.assertEqual(robot.said(), ["pause"])
        self.assertEqual([c.kind for c in s._understood], ["machine_freeze", "time"])

    async def test_stop_it_with_nothing_running_is_an_ordinary_stop(self):
        robot = await self.robot(run="")
        s = self.conversation()
        said = await self.say(s, "Stop it!")
        self.assertEqual(said, ["Okay."])
        self.assertFalse(self.f.on, "nothing is held for it")
        self.assertTrue(s.closed)
        self.no_stop(robot)

    async def test_stop_it_takes_back_only_its_own(self):
        """Said to nothing that runs, in the second that somebody else presses the red button: that freeze was gone with it."""
        robot, prusa = await self.robot(run=""), await self.prusa(job="")
        robot.delay = prusa.delay = 0.5
        said = asyncio.create_task(self.say(self.conversation(), "Stop it!"))
        await self.until(lambda: self.f.on, 5)
        self.f.freeze("the watch", press="somebody's")
        await said
        self.assertTrue(self.f.on)

    async def test_frozen_is_said_of_what_stands(self):
        """(Of an arm on its way home, and of a print that would move in a minute.)"""
        robot = await self.robot(home_s=30)
        robot._do("stop", "run-1")   # (in its app)
        self.assertEqual(await self.say(self.conversation(), "Stop everything!"), ["Jacques is coming to an end by itself."])
        machines.remove("jacques")
        self.f = freeze.FREEZER = freeze.Freezer()
        prusa = await self.prusa(warm_s=60)
        prusa.cools_s = 0
        prusa.goes("paused")
        prusa.goes("warming")
        said = " ".join(await self.say(self.conversation(), "Stop everything!"))
        self.assertIn("I pause it then!", said)
        self.assertNotIn("Frozen", said)

    async def test_it_is_still_moving(self):
        robot = await self.robot(move_s=20)
        s = self.conversation()
        await self.say(s, "Stop Jacques!")
        said = await self.say(s, "It's still moving!")
        self.assertEqual(said[-1], "If Jacques still moves, switch it off at its own switch!")
        self.assertEqual(robot.said(), ["pause"], "it has taken that, and ends its move")
        self.assertTrue(self.f.on)

    async def test_stop_it_with_something_running(self):
        robot = await self.robot()
        said = await self.say(self.conversation(), "Stop, stop, stop!")
        self.assertEqual(robot.said(), ["pause"])
        self.assertEqual(said[0], "Frozen.")

    async def test_a_calm_stop_says_what_still_runs(self):
        robot, prusa, resin = await self.all_three()
        s = self.conversation()
        said = await self.say(s, "Stop.")
        self.assertEqual([x.said() for x in (robot, prusa, resin)], [[], [], []])
        self.assertEqual(said, ["Branzino, Jacques and the Prusa are still running. If you meant that, say freeze."])
        self.assertFalse(s.closed)
        self.assertEqual(await self.say(s, "Stop listening."), ["Okay."])
        self.assertTrue(s.closed)

    async def test_a_calm_stop_says_what_stops_a_cycler(self):
        """No freeze stops one. With a run on the SimpliAmp Puck said to say "stop the SimpliAmp", and then that it doesn't
        do that by voice (2026-12-31)."""
        prusa = await self.prusa()
        for mid, called, kind in (("simpliamp", "the SimpliAmp", "simpliamp"), ("seymour", "Seymour", "puckos")):
            self.enrol(id=mid, called=called, kind=kind, address="192.0.2.51", scopes=("read", "act", "start"), aliases=())
        its_tab = "stop it in its tab, or on its own screen."
        for running, prints, told in (
                (("simpliamp",), False, f"The SimpliAmp is still running. If you meant that, {its_tab}"),
                (("seymour",), False, "Seymour is still running. If you meant that, say stop Seymour."),
                (("simpliamp", "seymour"), False, "Seymour and the SimpliAmp are still running. If you meant that, say stop Seymour and "
                                                  f"{its_tab.replace('stop it', 'stop the SimpliAmp')}"),
                (("simpliamp",), True, "The SimpliAmp and the Prusa are still running. If you meant that, say freeze and "
                                       f"{its_tab.replace('stop it', 'stop the SimpliAmp')}")):
            prusa.goes("printing" if prints else "idle")
            with mock.patch.dict(alerts.WATCHER.seen, {mid: alerts._Seen("printing", "Colony PCR") for mid in running}, clear=True):
                self.assertEqual(" ".join(await self.say(self.conversation(), "Stop.")), told)
        # (and what it says to say is done: machines._act asks the same)
        self.assertEqual([m.id for m in machines.read() if m.kind in machines.CYCLERS and machines.stops_by_voice(m)], ["seymour"])

    async def test_a_machine_that_can_t_be_reached_is_said_first(self):
        robot, prusa = await self.robot(), await self.prusa()
        prusa.switch_off()
        said = await self.say(self.conversation(), "Emergency stop!")
        self.assertEqual(robot.said(), ["pause"])
        self.assertNotIn("Frozen.", said)
        self.assertIn("The Prusa hasn't answered yet! If it still moves, stop it by hand.", " ".join(said[:2]))

    async def test_two_stops_in_one_breath_are_one(self):
        """(It said "Frozen." twice, and "The rest is paused as well, for now." in between.)"""
        robot, prusa = await self.robot(), await self.prusa()
        said = await self.say(self.conversation(), "Stop Jacques and stop the Prusa!")
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))
        self.assertEqual(said, ["Frozen.", "Jacques and the Prusa finish the move they're in, then they stand.", "Say resume when it's clear to go on."])

    async def test_nobody_has_to_say_stop(self):
        for shout in ("Jacques is crashing!", "My hand is stuck!", "Turn the robot off!"):
            with self.subTest(shout):
                robot = await self.robot()
                said = await self.say(self.conversation(), shout)
                self.assertEqual((robot.said(), said[0]), (["pause"], "Frozen."))
                self.assertLess(self.told_after(robot), AT_ONCE_S)
                self.assertEqual("I can't switch it off, though: that's at its own switch." in said, "off" in shout)
                self.f.release("the test")
                machines.remove("jacques")

    async def test_the_power(self):
        await self.robot()
        said = await self.say(self.conversation(), "Cut the power!")
        self.assertTrue(" ".join(said).startswith("I can't cut the power: that's at the plug."), said)


class Whose(Talk):
    async def test_over_a_locked_watch_a_stop_is_a_stop_and_nothing_goes_on(self):
        robot = await self.robot()
        s = self.conversation(locked=True)
        await self.say(s, "Stop everything!")
        self.assertEqual(robot.said(), ["pause"])
        for text in ("Resume.", "Yes."):
            await self.say(s, text)
        await asyncio.sleep(5)
        self.assertEqual(robot.said(), ["pause"])

    async def test_over_a_locked_watch_a_kill_is_a_pause(self):
        prusa = await self.prusa()
        s = self.conversation(locked=True)
        said = await self.say(s, "Kill the print!")
        self.assertEqual(prusa.said(), ["pause"])
        self.assertIn("only for your own watch, unlocked", " ".join(said))
        await self.say(s, "Yes.")
        self.assertEqual(prusa.said(), ["pause"])

    async def test_from_anybody_s_device_too(self):
        robot = await self.robot()
        s = self.conversation(own=False)
        await self.say(s, "Freeze everything!")
        self.assertEqual(robot.said(), ["pause"])
        self.assertEqual(" ".join(await self.say(s, "Resume.")), freezing.ONLY_YOURS)
        await self.say(s, "Yes.")
        await asyncio.sleep(5)
        self.assertEqual(robot.said(), ["pause"])


class Asked(Talk):
    async def test_resume_is_asked_first(self):
        robot, prusa, _ = await self.all_three()
        s = self.conversation()
        await self.say(s, "Stop everything!")
        said = await self.say(s, "Resume.")
        self.assertIn("Say yes if everything is clear.", " ".join(said))
        self.assertEqual(robot.said(), ["pause"])
        await self.say(s, "Okay.")
        self.assertEqual(robot.said(), ["pause"], "that is what people say while they think")
        await self.say(s, "Yes, it's clear.")
        await self.until(lambda: robot.moving and prusa.moving, 60)
        self.assertEqual((robot.said(), prusa.said()), (["pause", "go on"], ["pause", "go on"]))
        self.assertFalse(self.f.on)

    async def test_what_it_didn_t_name_stays_frozen(self):
        """The Prusa couldn't be reached, so they went to stop it by hand. Then it could, and was paused; and their yes to
        "Let Jacques go on?" had the Prusa go on as well, with a hand in it."""
        robot, prusa = await self.robot(), await self.prusa(warm_s=2)
        prusa.switch_off()
        s = self.conversation()
        await self.say(s, "Stop everything!")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "away"}, 10)
        self.assertEqual(await self.say(s, "Resume."), ["Let Jacques go on? Say yes if everything is clear."])
        prusa.switch_on()
        await self.until(lambda: self.how()["prusa"] == "paused", 10)
        self.assertEqual(await self.say(s, "Yes."), [
            "Jacques is going on.", "The Prusa stays frozen, in case somebody is at it. Say resume again when it's clear there."])
        await asyncio.sleep(8)
        self.assertEqual((robot.moving, prusa.said(), prusa.moving, self.f.holds("prusa")), (True, ["pause"], False, True))
        self.assertEqual(await self.say(s, "Resume."), ["Let the Prusa go on? Say yes if nobody is at it."])
        await self.say(s, "Yes.")
        await self.until(lambda: prusa.moving and not self.f.on, 30)

    async def test_what_can_t_be_reached_is_told_on_whoever_else_goes_on(self):
        """"Let Jacques go on?" "Yes." With that Puck let go of the Prusa as well, which it hadn't reached yet, and said
        nothing of it: back on the network, that one printed on."""
        robot, prusa = await self.robot(), await self.prusa()
        prusa.switch_off()
        s = self.conversation()
        await self.say(s, "Stop everything!")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "away"}, 10)
        self.assertEqual(await self.say(s, "Resume."), ["Let Jacques go on? Say yes if everything is clear."])
        said = await self.say(s, "Yes.")
        self.assertEqual(said, ["Jacques is going on.", "I can't reach the Prusa! Stop it by hand. I keep trying to pause it."])
        await self.until(lambda: robot.moving, 10)
        self.assertTrue(self.f.holds("prusa"))
        prusa.switch_on()
        await self.until(lambda: self.how()["prusa"] == "paused", 10)
        self.assertEqual((robot.said(), prusa.said()), (["pause", "go on"], ["pause"]))
        self.assertEqual(await self.say(s, "Resume."), ["Let the Prusa go on? Say yes if nobody is at it."])

    async def test_the_same_asked_once_more_is_the_yes_and_nothing_else_is(self):
        """("Let Jacques go on?" "Resume the print." And the arm moved.)"""
        for first, again, asked, goes in (
                ("Resume Jacques.", "Resume the print.", "Let the Prusa go on?", ()), ("Resume Jacques.", "Resume Jacques.", "", ("jacques",)),
                ("Resume the print.", "Resume the run.", "Let Jacques go on?", ()), ("Resume the print.", "Continue the print!", "", ("prusa",)),
                ("Resume Jacques.", "Resume everything.", "Let Jacques and the Prusa go on?", ()), ("Resume.", "Resume everything.", "", ("jacques", "prusa")),
                ("Resume everything.", "Resume.", "", ("jacques", "prusa")), ("Resume.", "Resume the print.", "Let the Prusa go on?", ()),
                ("Resume Jacques.", "Resume Jacques?", "Let Jacques go on?", ())):
            with self.subTest(first=first, again=again):
                self.f = freeze.FREEZER = freeze.Freezer()
                sims = {"jacques": await self.robot(), "prusa": await self.prusa(warm_s=1)}
                s = self.conversation()
                await self.say(s, "Stop everything!")
                await self.until(lambda: set(self.how().values()) == {"paused"}, 10)
                self.assertIn("go on? Say yes", " ".join(await self.say(s, first)))
                said = " ".join(await self.say(s, again))
                await asyncio.sleep(3)
                self.assertEqual(tuple(mid for mid, sim in sims.items() if "go on" in sim.said()), goes, said)
                self.assertIn(asked, said)

    async def test_who_stays_is_said(self):
        """Three of them: one frozen, one that was paused on purpose before, and one that heats up at somebody else's word."""
        robot, prusa, resin = await self.all_three()
        s = self.conversation()
        await self.say(s, "Pause the Prusa.")
        await self.until(lambda: self.how() == {"prusa": "paused"}, 20)
        resin.switch_off()
        await self.say(s, "Stop everything!")
        await self.until(lambda: self.how() == {"prusa": "paused before", "jacques": "paused", "branzino": "away"}, 10)
        self.assertEqual(await self.say(s, "Resume."), ["Let Jacques go on? Say yes if everything is clear."])
        self.assertEqual(await self.say(s, "Yes."), ["Jacques is going on.", "The Prusa stays paused, as before.",
                                                     "I can't reach Branzino! Stop it by hand. I keep trying to pause it."])
        await asyncio.sleep(5)
        self.assertEqual((prusa.said(), resin.said(), self.f.holds("prusa"), self.f.holds("branzino")), (["pause"], [], False, True))

    async def test_one_that_nobody_reached_isn_t_told_any_more_and_that_is_said(self):
        prusa = await self.prusa()
        prusa.switch_off()
        s = self.conversation()
        await self.say(s, "Stop the Prusa!")
        await self.until(lambda: self.how() == {"prusa": "away"}, 5)
        self.assertEqual(" ".join(await self.say(s, "Resume.")), "I've stopped telling the Prusa to pause. It was never seen to stand, so look at it.")
        prusa.switch_on()
        await asyncio.sleep(10)
        self.assertEqual((prusa.said(), prusa.moving, self.f.on), ([], True, False))

    async def test_not_yet_leaves_it(self):
        robot = await self.robot()
        s = self.conversation()
        await self.say(s, "Stop everything!")
        await self.say(s, "Resume.")
        await self.say(s, "No, it's not clear yet.")
        await asyncio.sleep(5)
        self.assertEqual(robot.said(), ["pause"])

    async def test_a_false_alarm(self):
        robot = await self.robot()
        s = self.conversation()
        await self.say(s, "Stop Jacques!")
        self.assertIn("Let Jacques go on?", (await self.say(s, "False alarm."))[0])
        await self.say(s, "Yes.")
        await self.until(lambda: robot.moving, 20)

    async def test_a_kill_pauses_at_once_and_asks(self):
        robot, prusa, _ = await self.all_three()
        s = self.conversation()
        said = await self.say(s, "Cancel the print on the Prusa.")
        self.assertEqual((robot.said(), prusa.said()), ([], ["pause"]))
        self.assertLess(self.told_after(prusa), AT_ONCE_S)
        self.assertIn("for good?", " ".join(said))
        self.no_stop(robot, prusa)
        await self.say(s, "Yes, end it.")
        await self.until(lambda: self.how()["prusa"] == "ended", 60)
        self.assertEqual(set(prusa.said()), {"pause", "stop"})   # (it takes a stop while it is still pausing, and ignores it)
        self.assertEqual(robot.said(), [])
        self.assertFalse(machines.frozen("prusa"), "one print that was ended keeps nobody from starting the next")

    async def test_a_stop_is_a_new_stop_and_never_the_yes(self):
        """The print was asked about, then the arm hit something: "Abort the run!" ended the print, and the arm went on."""
        for first, then, also in (("Cancel the print on the Prusa.", "Abort the run!", "jacques"), ("Kill Jacques!", "Stop the print!", "prusa"),
                                  ("Cancel the print on the Prusa.", "Stop the run!", "jacques"), ("Kill Jacques!", "Abort!", "prusa"),
                                  ("Kill the print!", "Stop the print!", "prusa"), ("Kill Jacques!", "Stop it!", "prusa")):
            with self.subTest(first=first, then=then):
                self.f = freeze.FREEZER = freeze.Freezer()
                sims = {"jacques": await self.robot(), "prusa": await self.prusa()}
                s = self.conversation()
                self.assertIn("for good?", " ".join(await self.say(s, first)))
                await self.say(s, then)
                await asyncio.sleep(3)
                self.no_stop(*sims.values())
                self.assertIn("pause", sims[also].said())

    async def test_the_same_once_more_is_the_yes(self):
        for first, again, which in (("Kill Jacques!", "Kill Jacques!", "jacques"), ("Kill the print!", "End the print!", "prusa"),
                                    ("Kill the print!", "Kill it!", "prusa")):
            with self.subTest(first=first, again=again):
                self.f = freeze.FREEZER = freeze.Freezer()
                sims = {"jacques": await self.robot(), "prusa": await self.prusa()}
                s = self.conversation()
                await self.say(s, first)
                self.no_stop(*sims.values())
                await self.say(s, again)
                await self.until(lambda: self.how()[which] == "ended", 40)
                self.assertEqual([mid for mid, sim in sims.items() if sim.said()], [which])

    async def test_another_kill_is_a_question_of_its_own_and_no_yes(self):
        for first, then, asked in (("Kill Jacques!", "Kill the print!", "print on the Prusa"),
                                   ("Kill the print!", "Kill Jacques!", "what Jacques is doing"),
                                   ("Kill the print!", "Kill everything!", "print on the Prusa, at 41 percent, and what Jacques is doing"),
                                   ("Kill everything!", "Kill Jacques!", "what Jacques is doing")):
            with self.subTest(first=first, then=then):
                self.f = freeze.FREEZER = freeze.Freezer()
                sims = [await self.robot(), await self.prusa()]
                s = self.conversation()
                await self.say(s, first)
                said = " ".join(await self.say(s, then))
                await asyncio.sleep(5)
                self.no_stop(*sims)
                self.assertIn(asked, said)
                self.assertIn("for good?", said)

    async def test_paused_is_said_of_what_stands(self):
        """(Of a printer that was off, and of a robot that took two seconds to answer and moved on: "Paused. End it for good?")"""
        robot = await self.robot()
        robot.delay = 1.6
        said = await self.say(self.conversation(), "Kill Jacques!")
        self.assertEqual(" ".join(said), "Jacques hasn't answered yet! If it still moves, stop it by hand. End what Jacques is doing for good? "
                                         "Jacques homes itself after that, so keep your hands out. Say yes to end it.")
        machines.remove("jacques")
        self.f = freeze.FREEZER = freeze.Freezer()
        prusa = await self.prusa()
        s = self.conversation()
        self.assertEqual(" ".join(await self.say(s, "Kill the print!")),
                         "Paused. End the print on the Prusa, at 41 percent for good? Say yes to end it.")
        await self.say(s, "No, leave it paused.")
        self.assertEqual(" ".join(await self.say(s, "Kill the print!")),
                         "End the print on the Prusa, at 41 percent for good? Say yes to end it.", "it had stood for a while")
        self.assertEqual(prusa.said(), ["pause"])

    async def test_the_yes_ends_what_was_asked_about(self):
        """The print it was about is stopped at the printer, and the next one started, before they have said yes."""
        for looked in (True, False):
            with self.subTest(looked=looked):
                self.f = freeze.FREEZER = freeze.Freezer()
                prusa = await self.prusa()
                s = self.conversation()
                await self.say(s, "Stop everything!")
                await self.until(lambda: self.how() == {"prusa": "paused"}, 10)
                await self.say(s, "Kill the print!")
                prusa.goes("stopped")
                prusa.start("the next one")
                prusa.goes("paused")
                if looked:
                    await asyncio.sleep(freeze.LOOK_IN_S)
                    await self.f.looked(1)
                said = " ".join(await self.say(s, "Yes."))
                self.assertIn("so I did nothing" if looked else "", said)
                await asyncio.sleep(5)
                self.no_stop(prusa)

    async def test_long_after_the_freeze_it_is_what_is_on_by_then(self):
        """(It asked about the print that had been frozen, at 41 percent, while the next one printed on.)"""
        prusa = await self.prusa()
        s = self.conversation()
        await self.say(s, "Stop everything!")
        await self.until(lambda: self.how() == {"prusa": "paused"}, 10)
        await asyncio.sleep(freeze.KNOWN_FOR_S + 15)
        prusa.goes("stopped")
        prusa.start("the next one")
        prusa.percent = 3
        said = await self.say(s, "Kill the print!")
        self.assertEqual((prusa.said(), " ".join(said)), (["pause", "pause"], "Paused. End the print on the Prusa, at 3 percent for good? Say yes to end it."))
        self.assertLess(self.told_after(prusa), AT_ONCE_S)
        await self.say(s, "Yes.")
        await self.until(lambda: prusa.now() == "stopped", 20)

    async def test_as_it_is_being_ended(self):
        robot = await self.robot(home_s=40)
        s = self.conversation()
        await self.say(s, "Kill Jacques!")
        await self.say(s, "Yes.")
        self.assertEqual(await self.say(s, "Kill Jacques!"), ["Jacques is stopping.", "Jacques homes itself now: keep your hands out."])
        self.assertEqual(robot.said("stop").count("taken"), 1)

    async def test_cancel_that_right_after_a_freeze_does_neither(self):
        robot = await self.robot()
        s = self.conversation()
        await self.say(s, "Stop everything!")
        self.assertEqual(" ".join(await self.say(s, "Cancel that.")), "Say resume to let it go on, or kill it to end it for good.")
        await self.say(s, "Yes.")
        await asyncio.sleep(3)
        self.assertEqual(robot.said(), ["pause"])

    async def test_cancel_that_is_the_timer_with_a_print_paused_on_purpose(self):
        """(It asked whether to end the print for good. "Yes.")"""
        prusa = await self.prusa()
        s = self.conversation()
        await self.say(s, "Pause the print.")
        await self.say(s, "Set a timer for ten minutes.")
        self.assertNotIn("for good", " ".join(await self.say(s, "Cancel that.")))
        await self.say(s, "Yes.")
        await asyncio.sleep(3)
        self.assertEqual(prusa.said(), ["pause"])

    async def test_cancel_it_is_no_yes_to_a_kill(self):
        prusa = await self.prusa()
        s = self.conversation()
        await self.say(s, "Kill the print.")
        await self.say(s, "Cancel it.")
        self.no_stop(prusa)
        await self.say(s, "No, leave it paused.")
        await asyncio.sleep(5)
        self.no_stop(prusa)
        self.assertTrue(self.f.holds("prusa"))

    async def test_a_yes_that_comes_too_late_ends_nothing(self):
        prusa = await self.prusa()
        s = self.conversation()
        await self.say(s, "Kill the print.")
        self.f.resume("the dashboard")   # (somebody else let it go on in the meantime)
        await self.until(lambda: prusa.moving, 60)
        await self.until(lambda: self.how() == {"prusa": "running"}, 60)
        self.f.changed -= 600
        said = await self.say(s, "Yes.")
        self.no_stop(prusa)
        self.assertIn("so I did nothing", " ".join(said))

    async def test_nothing_to_end_holds_nothing(self):
        await self.prusa(job="")
        said = await self.say(self.conversation(), "Cancel the print.")
        self.assertIn("nothing to end", " ".join(said))
        self.assertFalse(self.f.on)

    async def test_asked_how_it_stands(self):
        await self.all_three()
        s = self.conversation()
        await self.say(s, "Stop everything!")
        self.assertIn("finish the move they're in", " ".join(await self.say(s, "Did everything stop?")))
        await asyncio.sleep(12)
        said = " ".join(await self.say(s, "Is everything still paused?"))
        self.assertIn("are paused", said)
        self.assertIn("I froze them just now", said)


class Gone(Talk):
    async def test_a_stop_that_had_nothing_to_stop_is_taken_back_all_the_same(self):
        """Typed "stop it" freezes at once, looks what was running, and lets go again when nothing was. Whoever closed the page in
        between left everything frozen, and was never told (a second review, 2027-01-01)."""
        await self.robot(run="")
        settled = freeze.FREEZER.settled

        async def slowly(within_s):
            await asyncio.sleep(2 * ask.STILL_THERE_S)
            return await settled(within_s)
        self.conversation()
        began = time.monotonic()
        with mock.patch.object(freeze.FREEZER, "settled", slowly), self.assertRaises(ask.Gone):
            await ask.answer(self.ctx, "stop it", "the dashboard", lambda: time.monotonic() - began < 0.2, page=True)
        self.assertFalse(freeze.FREEZER.on)


class Beside(Talk):
    """What else may be going on."""

    async def test_into_a_lab_entry(self):
        robot = await self.robot()
        s = self.conversation()
        await s._open_entry()
        await self.say(s, ("I loaded the gel.", 1800), answered=False)
        await self.say(s, "Stop everything!", answered=False)
        await self.until(lambda: robot.said() == ["pause"], 10)
        self.assertIsNotNone(s._dictation, "the entry goes on")
        await asyncio.sleep(3)
        s._dictation.over = True

    async def test_a_line_of_an_entry_is_no_stop(self):
        robot = await self.robot()
        s = self.conversation()
        await s._open_entry()
        for text in ("Freeze.", "Pause the robot.", "Stop the reaction."):
            await self.say(s, (text, 1800), answered=False)
        await asyncio.sleep(2)
        self.assertEqual(robot.said(), [])
        s._dictation.over = True

    async def test_tubes_and_cells_are_frozen_and_killed_too(self):
        robot, prusa = await self.robot(), await self.prusa()
        s = self.conversation()
        await s._open_entry()
        for text in ("I split the culture into two tubes.", "Freeze both.", "The rest got bleach. Kill them all.", "Then I labelled the box."):
            await self.say(s, (text, 1800), answered=False)
            await asyncio.sleep(2)
        await asyncio.sleep(6)
        self.assertEqual((robot.said(), prusa.said(), self.f.on), ([], [], False))
        self.assertEqual(s._dictation.text, "I split the culture into two tubes. Freeze both. The rest got bleach. Kill them all. Then I labelled the box.")
        s._dictation.over = True

    async def test_a_stop_that_may_be_a_line_is_written_down_as_well(self):
        robot = await self.robot()
        s = self.conversation()
        await s._open_entry()
        for text in ("I loaded the gel.", "Freeze everything.", "It ran for an hour."):
            await self.say(s, (text, 1800), answered=False)
            await asyncio.sleep(2)
        await asyncio.sleep(6)
        self.assertEqual(robot.said(), ["pause"])
        self.assertEqual(s._dictation.text, "I loaded the gel. Freeze everything. It ran for an hour.")
        s._dictation.over = True

    async def test_nothing_but_pronouns_is_about_what_rings_or_what_puck_does(self):
        """("Shut them both off!", as two timers rang, froze the machines.)"""
        robot = await self.robot()
        s = self.conversation()
        for words in ("Shut it off.", "Stop both.", "Turn them both off.", "Stop them all!", "Kill them all."):
            s._ringing_at_wake, s._rings = True, ["gel", "plates"]
            self.assertEqual([c.kind for c in commands.parts(s.command_for(words))], ["stop"], words)
            s._ringing_at_wake = False
            with mock.patch.object(machines, "under_way", lambda mid="": True):
                self.assertEqual([c.kind for c in commands.parts(s.command_for(words))], ["stop"], words)
            self.assertIn(s.command_for(words).kind, ("machine_freeze", "machine_kill"), words)
        s._ringing_at_wake, s._rings = True, ["gel", "plates"]
        await self.say(s, "Shut them both off!")
        self.assertEqual((robot.said(), self.f.on), ([], False))
        self.f.freeze("the watch")   # (also what is said of what is frozen: "Kill it.")
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
        s._ringing_at_wake = True
        self.assertEqual(s.command_for("Kill it.").kind, "stop")

    async def test_with_a_timer_ringing(self):
        robot, prusa = await self.robot(), await self.prusa()
        s = self.conversation()
        s._ringing_at_wake, s._rings = True, ["gel"]
        cmd = s.command_for("Stop everything!")
        self.assertEqual([c.kind for c in commands.parts(cmd)], ["machine_freeze", "stop"])
        self.assertEqual([c.kind for c in commands.parts(s.command_for("Stop it!"))], ["stop"])
        for said in ("I forgot the lid, stop it!", "It's going to hit the lid, stop it!", "He's in the rack, stop him!"):   # (no timer is)
            self.assertEqual([c.kind for c in commands.parts(s.command_for(said))], ["machine_freeze", "stop"], said)
        self.assertEqual([c.kind for c in commands.parts(s.command_for("It's making that noise, stop it!"))], ["stop"])
        self.assertEqual(s.command_for("Stop the print!").kind, "machine_freeze")
        s._rings = ["print"]
        self.assertEqual([c.kind for c in commands.parts(s.command_for("Stop the print!"))], ["stop"])
        self.assertEqual([c.kind for c in commands.parts(s.command_for("Stop the Prusa!"))], ["machine_freeze", "stop"])
        self.assertEqual((robot.said(), prusa.said()), ([], []))

    async def test_a_recording_of_the_wake_word(self):
        robot = await self.robot()
        s = self.conversation()
        s._training = "not_wake_word"
        self.assertEqual(s.command_for("Freeze.").kind, "training_sample")
        self.assertEqual(s.command_for("Stop everything!").kind, "machine_freeze")
        self.assertEqual(robot.said(), [])

    async def test_the_button_in_an_open_conversation(self):
        robot = await self.robot()
        s = self.conversation()
        await s.handle_text(json.dumps({"type": "freeze", "press": "p1"}))
        await self.until(lambda: robot.said() == ["pause"], 5)
        self.f.resume("the watch")
        await self.until(lambda: robot.moving, 10)
        await s.handle_text(json.dumps({"type": "freeze", "press": "p1"}))   # the same press, by a slower road
        await asyncio.sleep(3)
        self.assertEqual(robot.said(), ["pause", "go on"])
        for junk in ({"type": "freeze", "machines": "jacques"}, {"type": "freeze", "machines": [1, None]}, {"type": "freeze", "press": {"a": 1}}):
            await s.handle_text(json.dumps(junk))   # (in doubt, everything)
        await self.until(lambda: robot.said()[-1] == "pause", 5)

    async def test_the_watch_is_told_whoever_pressed(self):
        def told():
            return [o for _, k, o in self.ws.sent if k == "json" and o.get("type") == "freeze"]
        s = self.conversation()
        s._show_freezes()
        await asyncio.sleep(0.5)
        self.assertEqual([(o["on"], o["none"]) for o in told()], [(False, True)], "no machine: no red button on the watch")
        await self.robot()
        s._show_freezes()
        await asyncio.sleep(0.5)
        self.assertEqual([(o["on"], o["none"]) for o in told()[1:]], [(False, False)])
        self.f.freeze("the dashboard")
        await asyncio.sleep(0.5)
        self.assertTrue(told()[2]["on"] and told()[2]["id"] == self.f.id)
        self.assertLess(len(told()), 7, "not a message for every word of it")
        await s.close()
        self.assertEqual(self.f.on_change, [])

    async def test_an_act_puck_has_just_announced_isn_t_done(self):
        robot = await self.robot()
        s = self.conversation()
        task = asyncio.create_task(self.say(s, "Turn on the lights on Jacques."))
        await asyncio.sleep(2.0)
        self.f.freeze("the dashboard")
        await task
        self.assertNotIn("lights", " ".join(robot.said()))

    async def test_nothing_is_started_while_frozen(self):
        await self.prusa(job="")
        s = self.conversation()
        await self.say(s, "Freeze everything!")
        said = " ".join(await self.say(s, ("Start a print on the Prusa.", 2400)))   # (it may go on: "... the case")
        self.assertIn("is frozen, so I won't", said)


if __name__ == "__main__":
    unittest.main()
