"""The emergency stop (machines/freeze.py), on machines that are nowhere but here (fake_machines.py).

What these hold:
- a freeze is on its way to every machine at once, and one that is slow, away or deaf holds up none of the others;
- a machine is held when it says that it stands, not when it took the request; what starts again just after is held again;
- no freeze and no resume ever sends a stop, whatever goes wrong, and a kill ends the job that was on and no other;
- a resume lets go on what the freeze paused and only that, once, and never a run that hadn't been started, nor what
  somebody at the machine has paused since;
- what can't be stopped is said, with what to do about it; nothing is said to be still that isn't known to be;
- a restart of Puck forgets no freeze, and lets nothing go on by itself.
"""

import asyncio
import contextlib
import json
import math
import os
import random
import socket
import struct
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
from fake_machines import NotHere, Prusa, Resin, Robot, only_here, switched_off  # noqa: E402
from test_machines import Folder  # noqa: E402

from puck_server import machines  # noqa: E402
from puck_server.machines import alerts, freeze, halts  # noqa: E402
from puck_server.machines.kinds import halts_of  # noqa: E402


class Bench(Folder, quick.Case):
    """Machines on this computer, enrolled as the real ones are, and a freezer of its own."""

    def setUp(self):
        super().setUp()
        here = only_here()
        self.tried = here.__enter__()
        self.addCleanup(here.__exit__, None, None, None)
        self.addCleanup(switched_off.clear)
        for name, new in (("WATCHER", alerts.Watcher()),):
            patch = mock.patch.object(alerts, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        halts._challenges.clear()
        machines._STARTS.clear()
        self.f = freeze.FREEZER   # (one of this test's own: Folder)
        self.open = []

    async def asyncTearDown(self):
        for it in self.f.items.values():
            self.f._drop(it)
        for sim in self.open:
            await sim.close()
        for task in list(halts._leaving):
            await task
        self.assertEqual(self.tried, [], "it wanted to talk to something real")

    async def robot(self, run="run-1", scopes=("read", "act"), **kw) -> Robot:
        sim = await Robot(run, **kw).open()
        self.open.append(sim)
        self.enrol(address=sim.address, scopes=scopes)
        return sim

    async def prusa(self, job="cable_clip", scopes=("read", "act", "start"), **kw) -> Prusa:
        sim = await Prusa(job, **kw).open()
        self.open.append(sim)
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", address=sim.address, scopes=scopes, aliases=())
        machines.set_secret("prusa", {"user": "maker", "password": "pw"})
        return sim

    async def resin(self, job="hook", scopes=("read", "act"), **kw) -> Resin:
        sim = await Resin(job, **kw).open()
        self.open.append(sim)
        self.enrol(id="branzino", called="Branzino", kind="elegoo", address=sim.address, scopes=scopes, aliases=(),
                   extra={"brand_id": "b1", "mainboard": "abcd1234"})
        return sim

    async def all_three(self):
        return await self.robot(), await self.prusa(), await self.resin()

    def how(self) -> dict:
        return {mid: it.how for mid, it in self.f.items.items()}

    async def until(self, true, within_s=30.0, what=""):
        end = time.monotonic() + within_s
        while not true():
            self.assertLess(time.monotonic(), end, f"{what or 'it never came to that'}: {self.how()}")
            await asyncio.sleep(0.02)

    def no_stop(self, *sims):
        for sim in sims:
            self.assertEqual(sim.said("stop"), [], f"{type(sim).__name__} was sent a stop")


class Freezing(Bench):
    async def test_everything_stands_still_and_goes_on_again(self):
        robot, prusa, resin = await self.all_three()
        self.assertTrue(robot.moving and prusa.moving and resin.moving)
        pressed = time.monotonic()
        self.assertTrue(self.f.freeze("the watch"))
        self.assertTrue(self.f.on)
        self.assertTrue(await self.f.settled(1))
        self.assertLess(time.monotonic() - pressed, 0.5)   # (by then all three have taken it)
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "paused", "branzino": "paused"}, 10)
        for sim in (robot, prusa, resin):
            self.assertEqual(sim.said(), ["pause"], type(sim).__name__)   # one each: none is told twice for nothing
            self.assertLess(sim.told[0][0] - pressed, 0.3, type(sim).__name__)
        await asyncio.sleep(10)
        self.assertFalse(robot.moving or prusa.moving or resin.moving)
        self.assertTrue(self.f.can_resume())

        self.f.resume("the watch")
        self.assertFalse(self.f.on)
        await self.until(lambda: robot.moving and prusa.moving and resin.moving, 60)
        await self.until(lambda: set(self.how().values()) == {"running"}, 60)
        for sim in (robot, prusa, resin):
            self.assertEqual(sim.said(), ["pause", "go on"], type(sim).__name__)
        self.assertFalse(self.f.can_resume())
        self.no_stop(robot, prusa, resin)

    async def test_a_cycler_is_off_the_red_button_and_a_freeze_never_holds_it(self):
        """A thermal cycler stays off the emergency stop by choice -- a wifi hiccup mustn't abort a long run. A
        freeze-all holds the printer but never the cycler, so "Stop Seymour" or its tab still stops it."""
        prusa = await self.prusa()
        self.enrol(id="seymour", called="Seymour", kind="puckos", address="192.0.2.51",
                   scopes=("read", "act", "start"), aliases=())
        self.assertTrue(self.f.freeze("the watch"))   # everything
        self.assertTrue(await self.f.settled(2))
        self.assertTrue(self.f.on and machines.frozen("prusa"), "the printer is held")
        self.assertFalse(machines.frozen("seymour"), "the cycler is not: it is off the red button")
        self.assertNotIn("seymour", self.f.items, "a freeze never even reaches for the cycler")
        self.no_stop(prusa)

    async def test_running_counts_a_cycler_though_it_has_no_freeze_driver(self):
        """A cycler is off the red button (no halts driver), but a bare "Stop." must still know its run is on, so
        freeze.running counts it from what the alert watcher last saw it doing (no second line to the instrument)."""
        self.enrol(id="seymour", called="Seymour", kind="puckos", address="192.0.2.51",
                   scopes=("read", "act", "start"), aliases=())
        self.assertEqual(await freeze.running(), [], "nothing seen running yet")
        alerts.WATCHER.seen["seymour"] = alerts._Seen("printing", "colony-PCR-3")
        self.assertEqual(await freeze.running(), ["Seymour"])
        alerts.WATCHER.seen["seymour"] = alerts._Seen("idle")
        self.assertEqual(await freeze.running(), [], "a finished run isn't still running")

    async def test_what_stood_already_is_left_standing_by_a_resume(self):
        robot, prusa, resin = await self.all_three()
        robot.goes("paused")
        prusa.goes("paused")
        resin.goes("paused")
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(10))
        self.assertEqual(set(self.how().values()), {"paused before"})
        self.assertFalse(self.f.can_resume())
        self.f.resume("the watch")
        await asyncio.sleep(30)
        self.assertEqual([s.said() for s in (robot, prusa, resin)], [[], [], []])
        self.assertFalse(self.f.on)

    async def test_a_run_that_was_loaded_and_not_started_isn_t_started_by_a_resume(self):
        robot = await self.robot()
        robot.goes("loaded")
        self.f.freeze("the watch")
        await self.f.settled(10)
        self.assertEqual(self.how(), {"jacques": "nothing"})
        self.f.resume("the watch")
        await asyncio.sleep(20)
        self.assertEqual(robot.said(), [])

    async def test_the_guard_lets_nobody_out(self):
        with self.assertRaises(NotHere):
            await asyncio.open_connection("192.0.2.1", 80)
        self.assertEqual(len(self.tried), 1)
        self.tried.clear()

    async def test_a_pause_that_was_taken_and_whose_answer_was_lost_is_puck_s(self):
        robot, prusa, resin = await self.all_three()
        for sim in (robot, prusa, resin):
            sim.loses["pause"] = 1
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(10))
        await self.until(lambda: not resin.moving)
        await self.until(lambda: set(self.how().values()) == {"paused"})
        self.f.resume("the watch")
        await self.until(lambda: robot.moving and prusa.moving and resin.moving, 60)

    async def test_each_order_is_sent_once_and_not_once_more_by_the_library(self):
        """(aiohttp sends a PUT and a DELETE again by itself when the connection breaks behind it: two pauses went out, the second
        was refused, and the first was forgotten; and a "go on" went out a second time that nobody knew of.)"""
        for order in ("pause", "go on", "stop"):
            with self.subTest(order):
                self.f = freeze.Freezer()
                robot, prusa, resin = await self.all_three()
                if order != "pause":
                    self.f.freeze("the watch")
                    await self.until(lambda: set(self.how().values()) == {"paused"}, 10)
                    await asyncio.sleep(12)
                before = [len(sim.told) for sim in (robot, prusa, resin)]
                for sim in (robot, prusa, resin):
                    sim.loses[order] = 1
                {"pause": self.f.freeze, "go on": self.f.resume, "stop": self.f.kill}[order]("the watch")
                await self.until(lambda: all(len(sim.told) > n for sim, n in zip((robot, prusa, resin), before)), 5)
                await asyncio.sleep(0.05)
                self.assertEqual([[w for _, w, _ in sim.told[n:]] for sim, n in zip((robot, prusa, resin), before)], [[order]] * 3)
                for it in self.f.items.values():
                    self.f._drop(it)

    async def test_a_go_on_that_was_given_up_isn_t_delivered_later(self):
        """What hasn't got through when a connection is closed the computer goes on sending by itself, for minutes: a "go on"
        that had been given up got there when the Wi-Fi was back. So that one is closed hard; and nothing else is."""
        hard, close = [], socket.socket.close

        def closing(sock):
            if sock.fileno() >= 0:
                hard.append(struct.unpack("ii", sock.getsockopt(socket.SOL_SOCKET, socket.SO_LINGER, 8))[0])
            close(sock)
        for mid, make in (("jacques", self.robot), ("prusa", self.prusa), ("branzino", self.resin)):
            for answered in (True, False):
                with self.subTest(mid, answered=answered), mock.patch.object(socket.socket, "close", closing):
                    self.f = freeze.Freezer()
                    sim = await make()
                    self.f.freeze("the watch")
                    await self.until(lambda: self.how() == {mid: "paused"}, 5)
                    await asyncio.sleep(12)
                    self.assertEqual(set(hard), {0})
                    if not answered:
                        sim.late["go on"] = 500.0
                    self.f.resume("the watch")
                    await self.until(lambda: self.how() == {mid: "resuming" if answered else "unsure"}, 20)
                    await asyncio.sleep(1)
                    self.assertEqual(1 in hard, not answered, hard)
                self.f._drop(self.f.items[mid])
                machines.remove(mid)
                hard.clear()

    async def test_pressed_again_and_again(self):
        """As people do. Each press dropped the pause that was on its way there, and with a robot that took 0.4 s to answer it
        moved for as long as somebody pressed."""
        for answers_in, every in ((0.2, 0.1), (0.4, 0.1), (0.4, 0.25), (0.8, 0.5)):
            with self.subTest(answers_in=answers_in, every=every):
                self.f = freeze.Freezer()
                robot = await self.robot()
                robot.delay = answers_in
                pressed = time.monotonic()
                while time.monotonic() - pressed < 5:
                    self.f.freeze("the watch")
                    await asyncio.sleep(every)
                self.assertEqual([how for how in robot.said("pause")][:1], ["taken"])
                self.assertLess(robot.told[0][0] - pressed, 2 * answers_in + 0.15)
                await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
                self.f.resume("the watch")
                await self.until(lambda: robot.moving, 10)

    async def test_pressed_again_when_nothing_came_of_it(self):
        """...and after a few seconds a press is a new one: whatever hangs is dropped for it."""
        robot = await self.robot()
        robot.swallows_all = True
        self.f.freeze("the watch")
        await asyncio.sleep(freeze.AGAIN_S + 0.2)
        robot.swallows_all = False
        pressed = time.monotonic()
        self.f.freeze("the watch")
        await self.until(lambda: robot.told, 2)
        self.assertLess(robot.told[0][0] - pressed, 0.3)

    async def test_a_second_press_keeps_what_the_first_paused(self):
        robot, prusa, _ = await self.all_three()
        self.f.freeze("the watch")
        await self.f.settled(10)
        freeze_id = self.f.id
        self.f.freeze("the dashboard")
        await self.f.settled(10)
        self.assertEqual(self.f.id, freeze_id)
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))
        self.f.resume("the watch")
        await self.until(lambda: robot.moving and prusa.moving, 60)

    async def test_one_press_that_comes_by_two_roads_is_one(self):
        robot = await self.robot()
        self.assertTrue(self.f.freeze("the watch", press="abc"))
        await self.f.settled(10)
        self.f.resume("the watch")
        await self.until(lambda: self.how() == {"jacques": "running"})
        self.assertFalse(self.f.freeze("the watch", press="abc"))   # the same press, by the slow road, after the resume
        await asyncio.sleep(5)
        self.assertTrue(robot.moving)
        self.assertFalse(self.f.on)

    async def test_only_one_machine(self):
        robot, prusa, _ = await self.all_three()
        self.f.freeze("a voice", only=["jacques"])
        await self.f.settled(10)
        self.assertEqual((robot.said(), prusa.said()), (["pause"], []))
        self.assertTrue(self.f.holds("jacques") and not self.f.holds("prusa") and self.f.on)
        self.f.freeze("a voice")
        await self.f.settled(10)
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))
        self.f.resume("a voice", only=["jacques"])
        await self.until(lambda: robot.moving)
        self.assertTrue(self.f.on and self.f.holds("prusa") and not self.f.holds("jacques"))
        self.assertEqual(prusa.said(), ["pause"])
        self.f.resume("a voice")
        self.assertFalse(self.f.on)
        await self.until(lambda: prusa.moving, 60)

    async def test_frozen_isn_t_said_over_one_that_runs(self):
        """A print that was paused when somebody asked for that, and that went on at its own screen: with only the Branzino
        frozen after that, "Frozen" stood over "The Prusa: running again". (Seed 50013.)"""
        prusa, _ = await self.prusa(), await self.resin()
        prusa.goes("paused")
        self.f.paused("prusa", "7", "an agent")
        prusa.goes("printing")
        self.f.freeze("an agent", ["branzino"])
        await self.until(lambda: self.how()["branzino"] == "paused", 8)
        await asyncio.sleep(1)
        await self.f.looked(1)
        self.assertEqual((self.how(), self.f.title()), ({"prusa": "running", "branzino": "paused"}, "Partly frozen"))
        self.no_stop(prusa)
        self.assertEqual(prusa.said(), [])

    async def test_with_nothing_frozen_one_that_was_ended_is_what_it_says(self):
        prusa, resin = await self.prusa(), await self.resin()
        prusa.goes("paused")
        self.f.paused("prusa", "7", "an agent")
        self.f.kill("an agent", ["branzino"])
        await self.until(lambda: resin.now() == "stopped" and not self.f.on, 15)
        prusa.goes("printing")   # (at its own screen)
        await self.until(lambda: self.f.look_in() is not None and self.how()["prusa"] == "running", 5)
        self.assertEqual((self.how(), self.f.title()), ({"prusa": "running", "branzino": "ended"}, "Stopped"))

    async def test_nor_over_one_that_was_taken_out_of_it_again(self):
        """Everything frozen, and "resume the Prusa" a moment later, before its pause had got there: it prints on, as they want,
        and only the others are frozen. (Seed 50304.)"""
        prusa, _ = await self.prusa(), await self.robot()
        prusa.crashes(20)   # (it takes no pause just now)
        self.f.freeze("the watch")
        await asyncio.sleep(1)
        self.f.resume("the watch", ["prusa"])
        await self.until(lambda: self.f.title() != "Freezing", 15)
        how = self.how()
        # ("runs", if a pause was on its way there at that very moment: then Puck looks whether it got there after all)
        self.assertIn(how.pop("prusa"), ("left", "runs"))
        self.assertEqual((how, self.f.title()), ({"jacques": "paused"}, "Partly frozen"))
        await asyncio.sleep(30)
        self.assertTrue(prusa.moving)
        self.assertNotIn("taken", prusa.said("pause"))

    async def test_with_the_last_one_let_go_on_the_freeze_is_over(self):
        """(Somebody who had let go on the only one that had been running thought that was all; Puck would have refused to
        start a print an hour later.)"""
        robot, prusa, _ = await self.all_three()
        self.f.freeze("the watch")
        await self.f.settled(10)
        self.assertTrue(self.f.holds("nanodrop"), "everything is: also what has nothing to stop")
        self.f.resume("the watch", only=["jacques"])
        self.assertEqual((self.f.on, self.f.holds("nanodrop"), self.f.holds("branzino")), (True, True, True))
        self.f.kill("the watch", only=["branzino"])
        await self.until(lambda: self.how()["branzino"] == "ended", 30)
        self.assertTrue(self.f.on)
        self.f.resume("the watch", only=["prusa"])
        self.assertEqual((self.f.on, self.f.holds("nanodrop"), self.f.holds("branzino")), (False, False, False))
        await self.until(lambda: prusa.moving and robot.moving, 60)

    async def test_only_the_robot_was_running(self):
        robot, prusa, _ = await self.robot(), await self.prusa(job=""), await self.resin(job="")
        self.f.freeze("the watch")
        await self.f.settled(10)
        self.f.resume("the watch", only=["prusa"])
        self.assertTrue(self.f.on and self.f.holds("jacques"), "(nothing was let go on there)")
        self.f.resume("the watch", only=["jacques"])
        self.assertFalse(self.f.on)
        await self.until(lambda: robot.said() == ["pause", "go on"] and robot.moving)
        self.assertEqual(prusa.said(), [])

    async def test_one_that_never_answered_is_still_held(self):
        robot, prusa, _ = await self.all_three()
        prusa.swallows_all = True
        self.f.freeze("the watch")
        await self.until(lambda: self.how()["jacques"] == "paused" and self.how()["prusa"] == "away", 20)
        self.f.resume("the watch", only=["jacques", "branzino"])
        self.assertTrue(self.f.on and self.f.holds("prusa"))
        prusa.swallows_all = False
        await self.until(lambda: self.how()["prusa"] == "paused", 30)


class WhoRuns(Bench):
    """freeze.running, for what had better wait until an arm stands still (watchapp.not_now)."""

    async def test_of_which_kind_and_however_slow_to_answer(self):
        from puck_server import watchapp
        robot, prusa, resin = await self.all_three()
        self.assertEqual(sorted(await freeze.running()), ["Branzino", "Jacques", "the Prusa"])
        self.assertEqual(await freeze.running(kinds=watchapp.ARMS), ["Jacques"])
        self.assertEqual(await watchapp.not_now(), "Jacques is running")
        robot.delay = 1.0
        self.assertEqual(await freeze.running(0.3, watchapp.ARMS), [], "not known by then")
        self.assertEqual(await watchapp.not_now(), "Jacques is running")
        robot.goes("paused")
        self.assertEqual(await watchapp.not_now(), "", "prints go on for hours")
        robot.goes("running")
        robot.switch_off()
        began = time.monotonic()
        self.assertEqual(await watchapp.not_now(), "")
        self.assertLess(time.monotonic() - began, 3)
        self.assertEqual([s.said() for s in (robot, prusa, resin)], [[], [], []], "asked, and told nothing")

    async def test_nor_while_something_is_frozen(self):
        from puck_server import watchapp
        await self.robot(run="")
        self.assertEqual(await watchapp.not_now(), "")
        await self.prusa()
        self.f.freeze("the watch")
        await self.until(lambda: self.how().get("prusa") == "paused", 20)
        self.assertEqual(await watchapp.not_now(), "something is frozen")


class Network(Bench):
    """What a Wi-Fi does, and small computers."""

    async def test_a_lost_request_costs_a_third_of_a_second(self):
        robot, prusa, resin = await self.all_three()
        prusa.nonces.clear()
        for sim in (robot, prusa, resin):
            sim.swallows = 1
        pressed = time.monotonic()
        self.f.freeze("the watch")
        await self.until(lambda: robot.told and prusa.told and resin.told, 5)
        for sim in (robot, prusa, resin):
            self.assertLess(sim.told[0][0] - pressed, freeze.HEDGE_S + 0.35, type(sim).__name__)

    async def test_one_that_hangs_holds_up_none_of_the_others(self):
        robot, prusa, resin = await self.all_three()
        robot.swallows_all = True
        pressed = time.monotonic()
        self.f.freeze("the watch")
        await self.until(lambda: prusa.told and resin.told, 5)
        for sim in (prusa, resin):
            self.assertLess(sim.told[0][0] - pressed, 0.3)
        await self.until(lambda: self.how()["jacques"] == "away", 5)
        self.assertLess(time.monotonic() - pressed, freeze.UNREACHED_S + 0.3)
        self.assertLessEqual(robot.most_at_once, freeze.MOST_GOES)
        self.assertTrue(self.f.told()["trouble"])
        self.assertEqual(self.f.told()["machines"][0]["id"], "jacques")   # what they have to see to comes first
        self.assertIn("by hand", freeze.spoken(self.f.items.values())[0])

    async def test_one_that_is_switched_off_is_told_when_it_comes_back(self):
        robot, prusa = await self.robot(), await self.prusa()
        prusa.switch_off()
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(10))
        self.assertEqual(self.how(), {"jacques": "paused", "prusa": "away"})
        await asyncio.sleep(40)
        self.assertEqual([a.kind for a in alerts.WATCHER.alerts], ["freeze"])
        self.assertIn("I can't reach the Prusa", alerts.WATCHER.alerts[0].text)
        prusa.switch_on()
        await self.until(lambda: self.how()["prusa"] == "paused", 10)
        self.assertEqual(prusa.said(), ["pause"])
        self.assertTrue(all(a.over for a in alerts.WATCHER.alerts))   # "stop it by hand" isn't so any more

    async def test_a_printer_that_is_off_and_had_nothing_on_is_no_alarm(self):
        prusa = await self.prusa(job="")
        prusa.switch_off()
        alerts.WATCHER.known["prusa"] = False, time.time()
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(10))
        self.assertEqual(self.how(), {"prusa": "quiet"})
        await asyncio.sleep(20)
        self.assertEqual(list(alerts.WATCHER.alerts), [])
        self.assertEqual(freeze.spoken(self.f.items.values()),
                         ["Nothing was running, as far as I know: the Prusa doesn't answer."])

    async def test_a_printer_that_isn_t_answering_is_idle_only_if_it_was_when_last_heard_from(self):
        """(One whose Wi-Fi had dropped out three hours into a print "wasn't printing", as nobody had seen it since. And so
        said a Puck that had just been started, of a printer it had never seen.)"""
        hours = 3600.0
        for known, how, says in (
                (None, "away", "I can't reach the Prusa! Stop it by hand."),
                ((True, 5.0), "away", "I can't reach the Prusa! Stop it by hand."),
                ((True, 3 * hours), "away", "I can't reach the Prusa! It was printing when I last heard from it, three hours ago: if it "
                                            "still is, stop it by hand."),
                ((False, 3 * hours), "quiet", "The Prusa isn't answering, but it wasn't printing when I last heard from it, three hours ago."),
                ((True, 100 * hours), "quiet", None)):
            with self.subTest(known=known):
                prusa, robot = await self.prusa(), await self.robot()
                prusa.switch_off()
                alerts.WATCHER.known.clear()
                alerts.WATCHER.alerts.clear()
                if known is not None:
                    alerts.WATCHER.known["prusa"] = known[0], time.time() - known[1]
                self.f = freeze.Freezer()
                self.f.freeze("the watch")
                self.assertTrue(await self.f.settled(10))
                self.assertEqual(self.how(), {"prusa": how, "jacques": "paused"})
                if says is not None:
                    self.assertIn(says, freeze.spoken(self.f.items.values()))
                await asyncio.sleep(12)
                self.assertFalse(robot.moving)
                self.assertEqual((self.f.title(), self.f.told()["trouble"]), ("Not all stopped", True) if how == "away" else ("Frozen", False))
                self.assertEqual([a.text for a in alerts.WATCHER.alerts], [f"{says} I keep trying."] if how == "away" else [])
                for it in self.f.items.values():
                    self.f._drop(it)

    async def test_it_isn_t_given_up_too_soon_nor_never(self):
        self.assertEqual(freeze.COMES_BACK_S, 3600.0)
        robot = await self.robot()
        robot.switch_off()
        self.f.freeze("the watch")
        await asyncio.sleep(freeze.COMES_BACK_S - 20)
        self.assertFalse(self.f._tasks["jacques"].done())
        await asyncio.sleep(40)
        self.assertTrue(self.f._tasks["jacques"].done())
        self.assertEqual(self.how(), {"jacques": "away"})

    async def test_an_answer_that_takes_a_second_is_still_an_answer(self):
        robot, prusa, _ = await self.all_three()
        robot.delay = prusa.delay = 1.0
        self.f.freeze("the watch")
        await self.until(lambda: not robot.moving and not prusa.moving, 12)
        self.assertNotIn("away", self.how().values())
        self.no_stop(robot, prusa)

    async def test_hung_up_on(self):
        robot, prusa, resin = await self.all_three()
        for sim in (robot, prusa, resin):
            sim.hangs_up = 4
        pressed = time.monotonic()
        self.f.freeze("the watch")
        await self.until(lambda: robot.told and prusa.told and resin.told, 5)
        self.assertLess(max(s.told[0][0] for s in (robot, prusa, resin)) - pressed, 1.5)

    async def test_an_error_is_said_and_tried_on(self):
        robot = await self.robot()
        robot.broken = 500
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(5))
        self.assertEqual(self.how(), {"jacques": "odd"})
        self.assertIn("answers with an error (500), so I can't stop it. Stop it by hand!",
                      freeze.spoken(self.f.items.values())[0])
        robot.broken = 0
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)

    async def test_the_wrong_password(self):
        prusa = await self.prusa()
        prusa.password = "changed at its screen"
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(5))
        self.assertEqual(self.how(), {"prusa": "odd"})
        self.assertIn("turned my password away", freeze.spoken(self.f.items.values())[0])

    async def test_a_sign_in_number_that_has_run_out(self):
        prusa = await self.prusa()
        prusa.good_for = 1
        for _ in range(3):
            self.f.freeze("the watch")
            await self.until(lambda: self.how() == {"prusa": "paused"}, 5)
        self.f.resume("the watch")
        await self.until(lambda: prusa.moving, 60)


class Starting(Bench):
    """A machine that starts, or goes on, just as everything was to stand still."""

    async def test_a_print_that_was_just_being_loaded(self):
        prusa = await self.prusa(job="")
        prusa.start("cable_clip", after_s=2.5)
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(5))
        self.assertEqual(self.how(), {"prusa": "nothing"})
        await self.until(lambda: prusa.said() == ["pause"], 10)
        await self.until(lambda: not prusa.moving and self.how() == {"prusa": "paused"}, 10)
        self.f.resume("the watch")
        await self.until(lambda: prusa.moving, 60)

    async def test_a_go_on_that_was_under_way(self):
        """A Prusa says PAUSED for as long as it warms up, and then goes on."""
        prusa = await self.prusa(warm_s=45)
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(5)
        self.f.resume("the watch")
        await self.until(lambda: prusa.now() == "warming")
        self.f.freeze("the watch")
        await self.f.settled(5)
        self.assertEqual(self.how(), {"prusa": "warming"})
        await self.until(lambda: prusa.now() == "printing", 70)
        await self.until(lambda: prusa.now() == "paused", 10)
        self.assertEqual(prusa.said(), ["pause", "go on", "pause"])
        self.assertEqual(self.how(), {"prusa": "paused"})
        self.f.resume("the watch")
        await self.until(lambda: prusa.moving, 70)

    async def test_a_go_on_that_arrives_after_the_next_freeze(self):
        robot = await self.robot()
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(3)
        robot.late["go on"] = 3.0
        self.f.resume("the watch")
        await asyncio.sleep(0.2)
        self.f.freeze("the watch")
        await self.until(lambda: robot.said() == ["pause", "go on", "pause"], 15)
        await self.until(lambda: not robot.moving, 5)
        self.assertEqual(self.how(), {"jacques": "paused"})

    async def test_a_go_on_that_is_pending_isn_t_forgotten_by_a_freeze_of_another(self):
        """Told to go on while it was still pausing (a Prusa remembers that), then one other machine frozen, then all."""
        prusa, resin = await self.prusa(pause_s=6, warm_s=8), await self.resin()
        self.f.freeze("the watch")
        await self.f.settled(1)
        self.f.resume("the watch")
        await self.until(lambda: prusa.said() == ["pause", "go on"], 2)
        self.f.freeze("a voice", only=["branzino"])
        await asyncio.sleep(0.5)
        self.f.freeze("the watch")
        await self.until(lambda: prusa.said() == ["pause", "go on", "pause"], 30)
        await self.until(lambda: prusa.now() == "paused", 10)
        self.f.resume("the watch")
        await self.until(lambda: prusa.moving and resin.moving, 60)

    async def test_somebody_who_starts_a_machine_later_has_the_say(self):
        robot, prusa, _ = await self.all_three()
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(30)
        prusa.goes("printing")
        robot.goes("running")
        await asyncio.sleep(60)
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))
        self.f.look_in()
        await self.until(lambda: self.how()["prusa"] == self.how()["jacques"] == "went on")   # ...and it is said
        self.f.resume("the watch")
        await asyncio.sleep(10)
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))

    async def test_after_done_nothing_is_held_any_more(self):
        robot = await self.robot(run="")
        self.f.freeze("the watch")
        await self.f.settled(5)
        self.f.release("the watch")
        robot.start("run-9")
        await asyncio.sleep(30)
        self.assertEqual(robot.said(), [])


KINDS = (("jacques", "robot"), ("prusa", "prusa"), ("branzino", "resin"))


class SomebodysPause(Bench):
    """Somebody at the machine pauses it too, and may have a hand in it. Theirs is told from Puck's by how far the job has
    got since Puck's own (halts.Seen.mark)."""

    async def frozen(self, make: str, mid: str, **kw):
        """One that Puck has paused, for so long that nothing of that is still on its way."""
        for it in self.f.items.values():
            self.f._drop(it)
        self.f = freeze.Freezer()
        for m in machines.read():
            machines.remove(m.id)
        sim = await getattr(self, make)(**(kw | ({"warm_s": 2.0} if mid == "prusa" else {})))
        self.f.freeze("the watch")
        await self.until(lambda: self.how().get(mid) == "paused" and not sim.moving, 15)
        await asyncio.sleep(sum(freeze.CHECKS_S) + 1)
        return sim

    async def test_right_after_it_went_on(self):
        """(For six seconds after a Resume any pause was taken for a late one of Puck's, and undone: into their hand.)"""
        for mid, make in KINDS:
            for after in (0.3, 5.5):
                with self.subTest(mid=mid, after=after):
                    sim = await self.frozen(make, mid)
                    self.f.resume("the watch")
                    await self.until(lambda: sim.now() in ("running", "printing"), 60)
                    await asyncio.sleep(after)
                    sim.goes("paused")
                    await asyncio.sleep(8)
                    self.assertEqual((sim.said(), sim.moving), (["pause", "go on"], False))

    async def test_a_late_one_of_puck_s_own_is_taken_back(self):
        """The first pause got no answer, a second one did; everything was let go on; and then the first got there."""
        for mid, make in KINDS:
            with self.subTest(mid=mid):
                sim = await getattr(self, make)(**({"warm_s": 2.0} if mid == "prusa" else {}))
                sim.late["pause"] = 4.0
                self.f.freeze("the watch", only=[mid])
                await asyncio.sleep(1.0)
                self.f.resume("the watch", only=[mid])
                await asyncio.sleep(25)
                self.assertEqual((sim.moving, self.how()[mid]), (True, "running"))
                self.assertIn("go on", sim.said())
                sim.late.clear()

    async def test_what_stands_there_a_little_later_is_left_standing(self):
        """...but only right after the Resume. It went on and couldn't be reached for a while; as it can be again it stands,
        and that may be somebody's own pause: they are at it."""
        for mid, make, word in (("jacques", "robot", "paused"), ("branzino", "resin", "paused")):
            for away_s, goes_on in ((4.0, True), (freeze.UNDOES_FOR_S, False)):
                with self.subTest(mid=mid, away_s=away_s):
                    sim = await getattr(self, make)()
                    self.f.freeze("the watch", only=[mid])
                    await self.until(lambda: self.how()[mid] == "paused", 40)
                    self.f.freeze("the watch", only=[mid])
                    self.f.items[mid].out["lost"] = time.monotonic()      # (a pause that nobody has answered: it may get there yet)
                    self.f.resume("the watch", only=[mid])
                    await self.until(lambda: "go on" in sim.said(), 5)
                    sim.switch_off()
                    sim.goes(word)
                    before = sim.said().count("go on")
                    await asyncio.sleep(away_s)
                    sim.switch_on()
                    await asyncio.sleep(12)
                    self.assertEqual(sim.said().count("go on") > before, goes_on)
                    self.assertEqual(sim.moving, goes_on)

    async def test_after_somebody_had_it_go_on_there(self):
        """Frozen; let go on at its own screen; paused there again, because of something they have seen; and then Resume."""
        for mid, make in KINDS:
            with self.subTest(mid=mid):
                sim = await self.frozen(make, mid)
                sim.goes("running" if mid == "jacques" else "printing")
                await asyncio.sleep(12)
                sim.goes("paused")
                self.f.resume("the watch")
                await asyncio.sleep(6)
                self.assertEqual((sim.said(), sim.moving, self.how()[mid]), (["pause"], False, "paused before"))

    async def test_the_app_s_button_is_seen_however_short_it_ran(self):
        robot = await self.frozen("robot", "jacques")
        robot.goes("running")
        robot.its_protocol_pauses()   # ("Put the next plate in.")
        self.f.look_in()
        await self.until(lambda: self.how() == {"jacques": "paused before"}, 5)
        self.assertFalse(self.f.can_resume())
        self.f.resume("the watch")
        await asyncio.sleep(5)
        self.assertEqual(robot.said(), ["pause"])

    async def test_a_screen_that_looks_all_the_time_loses_no_pause_of_puck_s(self):
        """The mark is of how far it was as it came to stand, also with a slow pause and somebody looking on."""
        for mid, make in KINDS:
            with self.subTest(mid=mid):
                kw = {"move_s": 6.0} if mid == "jacques" else {"pause_s": 9.0}
                sim = await self.frozen(make, mid, **kw)
                for _ in range(15):
                    self.f.look_in()
                    await asyncio.sleep(1)
                self.assertTrue(self.f.can_resume(mid), self.how())
                self.f.resume("the watch")
                await self.until(lambda: sim.moving, 60)


class HeatingUp(Bench):
    """In a long pause a Prusa lets its nozzle go cold. Told to go on it heats up, for minutes, says PAUSED all the while,
    takes no pause -- and then moves."""

    async def cold(self, warm_s=90.0, resumed=True, **kw):
        prusa = await self.prusa(warm_s=warm_s, **kw)
        prusa.cools_s = 15.0
        if resumed:
            self.f.freeze("the watch")
            await self.until(lambda: self.how() == {"prusa": "paused"} and not prusa.moving, 15)
        else:
            prusa.goes("paused")
        await asyncio.sleep(25)
        self.assertEqual(prusa.nozzle, (60.0, 0.0))
        return prusa

    def row(self) -> dict:
        return self.f.told()["machines"][0]

    async def test_a_freeze_in_the_middle_of_it(self):
        """(It said "Frozen", and a minute later the head came down and went on printing.)"""
        prusa = await self.cold()
        self.f.resume("the watch")
        await self.until(lambda: self.how() == {"prusa": "resuming"}, 5)
        await asyncio.sleep(20)
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(5))
        self.assertEqual((self.how(), self.f.title(), self.row()["still"], self.f.told()["going"]), ({"prusa": "warming"}, "Freezing", False, True))
        self.assertEqual(self.row()["words"], "heats up: I pause it as it moves")
        self.assertEqual(freeze.spoken(self.f.items.values()), [
            "The Prusa is heating up to go on, and takes no pause before it moves. I pause it then! If that can't wait, end its print."])
        await self.until(lambda: prusa.now() == "printing", 100)
        began = time.monotonic()
        await self.until(lambda: prusa.now() == "paused", 10)
        self.assertLess(time.monotonic() - began, 4.0)
        await self.until(lambda: self.how() == {"prusa": "paused"} and self.row()["still"], 15)
        self.assertEqual((prusa.said(), self.f.title()), (["pause", "go on", "pause"], "Frozen"))
        self.f.resume("the watch")
        await self.until(lambda: prusa.now() == "warming", 5)

    async def test_somebody_had_just_pressed_resume_at_its_own_screen(self):
        prusa = await self.cold(resumed=False)
        prusa.goes("warming")
        await asyncio.sleep(20)
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(5))
        self.assertEqual((self.how(), self.row()["still"]), ({"prusa": "warming"}, False))
        await self.until(lambda: prusa.now() == "paused", 100)
        await self.until(lambda: self.how() == {"prusa": "paused"}, 15)
        self.assertEqual(prusa.said(), ["pause"])

    async def test_it_can_be_ended_meanwhile_or_let_go_on(self):
        for what in ("kill", "resume"):
            with self.subTest(what):
                self.f = freeze.Freezer()
                prusa = await self.cold()
                self.f.resume("the watch")
                await asyncio.sleep(10)
                self.f.freeze("the watch")
                await self.until(lambda: self.how() == {"prusa": "warming"}, 5)
                getattr(self.f, what)("the watch")
                if what == "kill":
                    await self.until(lambda: self.how() == {"prusa": "ended"}, 20)
                    self.assertEqual((prusa.now(), prusa.said("stop")[0]), ("stopped", "taken"))
                else:
                    await self.until(lambda: prusa.now() == "printing" and self.how() == {"prusa": "running"}, 110)
                    self.assertNotIn("pause", prusa.said()[1:])

    async def test_one_that_doesn_t_show_it(self):
        """Its nozzle is hot, and it takes four minutes all the same (a file on a slow stick): whatever Puck has let go on
        and not seen move yet is looked at until it does."""
        prusa = await self.prusa(warm_s=240)
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "paused"}, 5)
        await asyncio.sleep(20)
        self.f.resume("the watch")
        await asyncio.sleep(20)
        self.f.freeze("the watch")
        await self.until(lambda: prusa.now() == "printing", 260)
        began = time.monotonic()
        await self.until(lambda: prusa.now() == "paused", 15)
        self.assertLess(time.monotonic() - began, 9.0)
        self.assertEqual(prusa.said(), ["pause", "go on", "pause"])

    async def test_what_puck_has_let_go_on_is_known_to_move_whatever_came_in_between(self):
        """Resume, Done, a freeze and another resume, all while it got ready. With the freeze over Puck had forgotten that the
        print had stood because of Puck, and "was paused already" stood over one that was about to move. (Seed 50055.)"""
        prusa = await self.prusa(warm_s=12)   # (its nozzle is hot: it doesn't show what it is at)
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "paused"} and not prusa.moving, 15)
        self.f.resume("the watch")
        await self.until(lambda: self.how() == {"prusa": "resuming"}, 5)
        self.f.release("the watch")
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "warming"}, 5)
        self.f.resume("the watch")
        await self.until(lambda: self.how() != {"prusa": "asking"}, 5)
        self.assertEqual((self.how(), self.row()["still"], self.f.title()), ({"prusa": "resuming"}, False, "Going on"))
        await self.until(lambda: prusa.now() == "printing" and self.how() == {"prusa": "running"}, 30)
        self.assertEqual(prusa.said(), ["pause", "go on"])

    async def test_a_print_that_is_paused_while_it_first_heats_up_is_paused(self):
        """(No "go on" of anybody's: its nozzle is on its way up because the print has only just begun. It said PAUSED, and Puck
        "heats up to go on: I pause it as it moves", for ten minutes.)"""
        class Cold(type(prusa := await self.prusa())):
            @property
            def nozzle(self):
                return min(215.0, 30 + 1.5 * (time.monotonic() - began)), 215.0
        prusa.__class__, began, prusa.printing_s = Cold, time.monotonic(), 5
        await asyncio.sleep(5)
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "paused"}, 5)
        for _ in range(20):
            await self.f.looked(1)
            await asyncio.sleep(3)
            self.assertEqual((self.how(), prusa.moving, self.row()["words"]), ({"prusa": "paused"}, False, "may still be levelling its bed"))
        self.assertEqual(prusa.said(), ["pause"])
        # (let go on, it does heat up to go on)
        self.f.resume("the watch")
        await self.until(lambda: self.how() == {"prusa": "resuming"}, 5)

    async def test_it_can_t_be_reached_any_more_while_it_heats_up(self):
        """("I pause it as it moves" stood there, and it printed for a minute and a half behind a Wi-Fi that was gone.)"""
        prusa = await self.cold(warm_s=40)
        self.f.resume("the watch")
        await self.until(lambda: self.how() == {"prusa": "resuming"}, 5)
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "warming"}, 5)
        prusa.switch_off()
        await self.until(lambda: self.how() == {"prusa": "away"}, 15)
        self.assertEqual((self.f.title(), self.row()["words"]), ("Not all stopped", "no answer: stop it by hand"))
        await self.until(lambda: [a.text for a in alerts.WATCHER.alerts if not a.over] == ["I can't reach the Prusa! Stop it by hand. I keep trying."], 10)
        await self.until(lambda: prusa.now() == "printing", 60)
        prusa.switch_on()
        await self.until(lambda: self.how() == {"prusa": "paused"}, 10)

    async def test_left_as_they_are_it_is_paused_once_as_it_moves(self):
        """Done, or a resume that wasn't about it, and it would go on by itself in a minute: "they stay as they are" was a print
        that went on."""
        for what in ("release", "resume the robot"):
            with self.subTest(what):
                self.f = freeze.Freezer()
                robot = await self.robot()
                prusa = await self.cold(warm_s=30, resumed=False)
                prusa.goes("warming")   # (somebody at its screen)
                self.f.freeze("the watch")
                await self.until(lambda: self.how() == {"prusa": "warming", "jacques": "paused"}, 5)
                await asyncio.sleep(3)
                self.f.release("the watch") if what == "release" else self.f.resume("the watch")
                await self.until(lambda: prusa.now() == "printing", 60)
                await self.until(lambda: prusa.now() == "paused", 10)
                self.assertEqual((prusa.said(), robot.said()), (["pause"], ["pause"] + ["go on"] * (what != "release")))
                if what == "release":   # (once. After that, whoever has it go on has the say)
                    await asyncio.sleep(5)
                    prusa.goes("printing")
                    await asyncio.sleep(30)
                    self.assertEqual((prusa.said(), prusa.moving), (["pause"], True))
                for mid in ("jacques", "prusa"):
                    self.f._drop(self.f.items[mid])
                    machines.remove(mid)


class Awkward(Bench):
    """What the machines themselves do."""

    async def test_a_printer_that_won_t_pause_yet_is_asked_until_it_does(self):
        prusa = await self.prusa()
        prusa.crashes(9)
        self.f.freeze("the watch")
        self.assertFalse(await self.f.settled(1.5))
        self.assertEqual(self.how(), {"prusa": "refusing"})
        self.assertIn("won't pause yet", freeze.spoken(self.f.items.values())[0])
        await asyncio.sleep(5)
        self.assertEqual([a.kind for a in alerts.WATCHER.alerts], ["freeze"])
        await self.until(lambda: self.how() == {"prusa": "paused"}, 15)
        self.assertFalse([a for a in alerts.WATCHER.alerts if not a.over])

    async def test_a_bed_that_is_being_probed(self):
        """It says PAUSED at once, and probes on: that is said, and not that it stands."""
        prusa = await self.prusa()
        prusa.printing_s, prusa.percent = 100, 0
        prusa.probes_its_bed(90)
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(5))
        self.assertTrue(prusa.moving)
        self.assertEqual(freeze.short(self.f.items["prusa"]), "may still be levelling its bed")
        self.assertTrue(any("switch it off" in s for s in freeze.spoken(self.f.items.values())))
        self.assertEqual((self.f.title(), self.f.told()["machines"][0]["still"]), ("Freezing", False))
        self.assertTrue(self.f.can_resume("prusa"))
        await asyncio.sleep(40)   # (much longer than any move it could be ending)
        self.assertTrue(prusa.moving)
        self.assertEqual((self.f.title(), self.f.told()["machines"][0]["still"]), ("Freezing", False))
        await asyncio.sleep(460)   # (ten minutes into a print that is over, whatever it was)
        self.assertFalse(self.f.told()["machines"][0]["still"], "nobody has looked at it for minutes")
        await self.f.looked(1)
        self.assertEqual((prusa.moving, self.f.title(), self.f.told()["machines"][0]["still"]), (False, "Frozen", True))
        self.assertEqual(freeze.spoken(self.f.items.values()), ["The Prusa is paused."])

    async def test_it_isn_t_said_to_stand_while_it_ends_its_move(self):
        robot, prusa = await self.robot(), await self.prusa()
        self.f.freeze("the watch")
        await self.f.settled(5)
        self.assertTrue(robot.moving)
        self.assertEqual(freeze.spoken(self.f.items.values()),
                         ["Jacques and the Prusa finish the move they're in, then they stand."])
        await asyncio.sleep(12)
        self.assertEqual(freeze.spoken(self.f.items.values()), ["Jacques and the Prusa are paused."])

    async def test_a_print_that_ends_as_it_is_told_to_pause(self):
        prusa = await self.prusa()
        prusa._to("finishing", 4.0)
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "over"}, 10)
        self.assertFalse(self.f.can_resume())
        self.no_stop(prusa)

    async def test_the_app_has_the_robot_in_hand(self):
        robot = await self.robot(run="")
        robot.maintenance = True
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(5))
        self.assertEqual(self.how(), {"jacques": "theirs"})
        self.assertIn("the Opentrons app has it in hand", freeze.spoken(self.f.items.values())[0])
        self.assertEqual(robot.said(), [])

    async def test_a_robot_that_waits_for_somebody(self):
        robot = await self.robot()
        for state in ("door", "recovery"):
            with self.subTest(state=state):
                robot.goes(state)
                self.f.freeze("the watch")
                self.assertTrue(await self.f.settled(5))
                self.assertEqual(self.how(), {"jacques": "waits"})
                self.f.resume("the watch")
                await asyncio.sleep(5)
                self.assertEqual(robot.said(), [])

    async def test_a_resin_printer_that_is_busy_for_a_moment(self):
        resin = await self.resin()
        resin.refuses[129], resin.chats = 2, 3
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"branzino": "paused"}, 15)
        self.assertEqual(resin.said("pause"), ["refused", "refused", "taken"])

    async def test_a_resin_printer_that_still_checks_its_file(self):
        resin = await self.resin(job="")
        resin.start("hook", checks_s=6)
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"branzino": "paused"}, 20)

    async def test_one_puck_may_only_look_at(self):
        robot, prusa = await self.robot(scopes=("read",)), await self.prusa()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "only look", "prusa": "paused"}, 5)
        self.assertEqual(robot.said(), [])
        self.assertIn("I may only look at Jacques, and it's running. Stop it by hand!",
                      freeze.spoken(self.f.items.values()))
        self.f.kill("the watch")
        await asyncio.sleep(10)
        self.assertEqual(robot.said(), [])

    async def test_nothing_on_anywhere(self):
        robot, prusa, resin = await self.robot(run=""), await self.prusa(job=""), await self.resin(job="")
        self.f.freeze("the watch")
        self.assertTrue(await self.f.settled(5))
        self.assertEqual(freeze.spoken(self.f.items.values()), ["Nothing was running."])
        self.assertTrue(self.f.on)          # Puck starts nothing until they say so
        self.assertFalse(self.f.can_resume() or self.f.can_kill())
        self.f.resume("the watch")
        self.assertFalse(self.f.on)
        await asyncio.sleep(10)
        self.assertEqual([s.said() for s in (robot, prusa, resin)], [[], [], []])


class Resuming(Bench):
    async def test_one_that_can_t_be_reached_is_given_up_and_never_goes_on_by_itself(self):
        robot, prusa = await self.robot(), await self.prusa()
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(15)
        prusa.switch_off()
        self.f.resume("the watch")
        await self.until(lambda: robot.moving)
        await self.until(lambda: self.how()["prusa"] == "stuck", 12)
        prusa.switch_on()
        await asyncio.sleep(200)
        self.assertEqual(prusa.said(), ["pause"])
        self.assertTrue(self.f.can_resume() and self.f.shown and not self.f.on)
        self.assertIn("didn't go on. Resume it at its screen.", freeze.spoken(self.f.items.values())[0])
        self.f.resume("the watch")          # ...but when they ask again, it does
        await self.until(lambda: prusa.moving, 60)

    async def test_another_job_than_the_one_that_was_paused_is_left_alone(self):
        prusa = await self.prusa()
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(30)
        prusa.start("another")
        prusa.goes("paused")
        self.f.resume("the watch")
        await asyncio.sleep(20)
        self.assertEqual(prusa.said(), ["pause"])
        self.assertEqual(self.how(), {"prusa": "paused before"})

    async def test_a_job_that_was_ended_at_the_machine_meanwhile(self):
        robot, prusa = await self.robot(), await self.prusa()
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(30)
        prusa.goes("stopped")
        robot.ends("stopped")
        self.f.resume("the watch")
        await asyncio.sleep(10)
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))
        self.assertEqual(set(self.how().values()), {"over"})

    async def test_a_door_opened_meanwhile(self):
        robot = await self.robot()
        self.f.freeze("the watch")
        await self.f.settled(5)
        robot.goes("door")
        self.f.resume("the watch")
        await self.until(lambda: self.how() == {"jacques": "stuck"}, 5)
        self.assertEqual(robot.said(), ["pause"])

    async def test_right_after_the_freeze(self):
        """Pressed by mistake, and taken back at once: a Prusa is still pausing then, and remembers it."""
        robot, prusa, resin = await self.all_three()
        self.f.freeze("the watch")
        await asyncio.sleep(0.2)
        self.f.resume("the watch")
        await self.until(lambda: set(self.how().values()) == {"running"}, 60)
        await asyncio.sleep(20)
        self.assertTrue(robot.moving and prusa.moving and resin.moving)
        self.no_stop(robot, prusa, resin)

    async def test_before_the_freeze_has_got_there(self):
        robot, prusa, _ = await self.all_three()
        robot.delay = prusa.delay = 0.5
        self.f.freeze("the watch")
        await asyncio.sleep(0.1)
        self.f.resume("the watch")
        await asyncio.sleep(60)
        self.assertTrue(robot.moving and prusa.moving, self.how())

    async def test_what_has_come_to_stand_since_isn_t_let_go_with_what_was_shown(self):
        """They were sent to the Prusa to stop it by hand. It comes back, and is paused; and then their yes to "Let Jacques
        go on?" had both of them move."""
        robot, prusa = await self.robot(), await self.prusa()
        prusa.switch_off()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "away"}, 5)
        shown = [it.id for it in self.f.would_go()]
        prusa.switch_on()
        await self.until(lambda: self.how()["prusa"] == "paused", 10)
        self.f.resume("the watch", shown=shown)
        await self.until(lambda: robot.moving, 10)
        await asyncio.sleep(20)
        self.assertEqual((prusa.said(), prusa.moving, self.f.holds("prusa"), self.f.on), (["pause"], False, True, True))
        self.assertEqual([it.id for it in self.f.would_go()], ["prusa"])
        self.f.resume("the watch", only=["prusa"], shown=[])   # (nor by its name, if that wasn't on the screen)
        await asyncio.sleep(3)
        self.assertEqual(prusa.said(), ["pause"])
        self.f.resume("the watch", shown=["prusa"])
        await self.until(lambda: prusa.moving and not self.f.on, 60)

    async def test_nobody_is_told_to_stop_by_hand_what_was_let_go(self):
        """(The alert outlived the freeze: "Stop it by hand", of a robot that was to run, an hour later.)"""
        for what in ("resume", "release", "kill"):
            with self.subTest(what):
                self.f = freeze.Freezer()
                alerts.WATCHER.alerts.clear()
                robot = await self.robot()
                robot.switch_off()
                self.f.freeze("the watch")
                await asyncio.sleep(8)
                pending = lambda: [a.text for a in alerts.WATCHER.alerts if not a.over]
                self.assertEqual(pending(), ["I can't reach Jacques! Stop it by hand. I keep trying."])
                getattr(self.f, what)("the watch")
                self.assertEqual(pending(), [])

    async def test_a_go_on_that_gets_there_after_it_was_given_up(self):
        """(It moved, and "didn't go on: resume it in the Opentrons app" stayed on the watch.)"""
        robot = await self.robot()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
        await asyncio.sleep(12)
        robot.late["go on"] = 30.0
        self.f.resume("the watch")
        await self.until(lambda: self.how() == {"jacques": "stuck"}, 12)
        self.assertEqual(self.f.title(), "Not all went on")
        await self.until(lambda: robot.moving, 40)
        await self.until(lambda: self.how() == {"jacques": "running"}, 5)
        self.assertEqual(robot.said(), ["pause", "go on"])

    async def test_somebody_paused_the_robot_the_moment_it_went_on(self):
        """It is told right away that it stands, and not after ten minutes of "going on"."""
        robot = await self.robot()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
        await asyncio.sleep(12)
        self.f.resume("the watch")
        await self.until(lambda: robot.now() == "running", 5)
        robot.goes("paused")
        await self.until(lambda: self.how() == {"jacques": "stuck"}, 30)
        self.assertEqual((robot.said(), robot.moving), (["pause", "go on"], False))
        self.assertEqual([a.text for a in alerts.WATCHER.alerts if not a.over], ["Jacques didn't go on. Resume it in the Opentrons app."])

    async def test_a_go_on_is_sent_once(self):
        robot, prusa, resin = await self.all_three()
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(10)
        for sim in (robot, prusa, resin):
            sim.delay = 0.9
        self.f.resume("the watch")
        await asyncio.sleep(60)
        self.assertEqual([s.said("go on") for s in (robot, prusa, resin)], [["taken"]] * 3)


    async def test_a_go_on_to_a_slow_machine_is_one_go_at_a_time(self):
        """A second go beside the first gets a pause there sooner. With a "go on" it could arrive after the next freeze."""
        robot, prusa, resin = await self.all_three()
        self.f.freeze("the watch")
        await self.f.settled(10)
        await asyncio.sleep(12)
        for sim in (robot, prusa):
            sim.delay, sim.most_at_once = 1.2, 0
        self.f.resume("the watch")
        await self.until(lambda: robot.moving and prusa.moving, 60)
        for sim in (robot, prusa):
            self.assertEqual((sim.said("go on"), sim.most_at_once), (["taken"], 1), type(sim).__name__)

    async def test_a_look_that_comes_back_just_as_it_is_called_off_sends_nothing(self):
        """The machine's answer is in, and "Done" is pressed, in the same instant: no pause may still go out, which nobody
        would ever take back."""
        for kind, mid, make in (("OT2", "jacques", self.robot), ("Prusa", "prusa", self.prusa), ("Elegoo", "branzino", self.resin)):
            with self.subTest(kind=kind):
                sim = await make()
                line = getattr(halts, kind)
                look, over = line.look, []

                async def and_then(self_, more=False, look=look, over=over):
                    seen = await look(self_, more)
                    if not over:
                        over.append(seen.how)
                        self.f.release("the dashboard")
                    return seen
                with mock.patch.object(line, "look", and_then):
                    self.f.freeze("the watch")
                    await self.until(lambda: over, 5)
                    await asyncio.sleep(3)
                self.assertEqual((over, sim.said(), sim.moving), ([halts.RUNS], [], True))
                machines.remove(mid)


class LongGone(Bench):
    """Out of reach for minutes, in the middle of a print, and whoever pressed the red button is far from home. (A
    printer has been off the network for half an hour, and printed on.)"""

    def news(self) -> list[str]:
        return [a.text for a in alerts.WATCHER.alerts if not a.over]

    async def gone(self, sim, mid: str, do: str = "freeze", for_s: float = 150.0) -> None:
        sim.switch_off()
        getattr(self.f, do)("the watch")
        await self.until(lambda: self.how()[mid] == "away", 5)
        await asyncio.sleep(for_s)
        self.assertEqual((self.how()[mid], self.f.title()), ("away", "Not all stopped"))

    async def test_it_is_paused_when_it_is_back(self):
        for mid, make in (("jacques", self.robot), ("prusa", self.prusa), ("branzino", self.resin)):
            with self.subTest(mid):
                self.f = freeze.Freezer()
                alerts.WATCHER.alerts.clear()
                sim = await make()
                await self.gone(sim, mid)
                self.assertEqual(len(self.news()), 1)
                self.assertTrue(self.news()[0].endswith("Stop it by hand. I keep trying."), self.news())
                asked = self.f.items[mid].goes
                await asyncio.sleep(60)
                self.assertLess(self.f.items[mid].goes - asked, 25, "now and then is enough by now")
                sim.switch_on()
                await self.until(lambda: not sim.moving, 20)
                await self.until(lambda: self.how()[mid] == "paused", 5)
                self.assertEqual(sim.said(), ["pause"])
                called = self.f.items[mid].said
                self.assertEqual(self.news(), [f"{called} answers again, and I've paused it. Say resume when it's clear there."])
                self.assertEqual(self.f.told()["machines"][0]["words"].split(": ")[-1], "is anybody at it?" if not freeze._ends_a_move(
                    self.f.items[mid]) else "ends its move")
                # (they were sent there, and somebody may have gone: only by its name, or as the only one there is)
                self.assertTrue(self.f.items[mid].sent_there)
                machines.remove(mid)

    async def test_nor_is_it_what_somebody_has_begun_there_since(self):
        prusa = await self.prusa()
        await self.gone(prusa, "prusa")
        prusa.printing_s = 0
        prusa.start("the next one")
        prusa.ran_s = 0.0
        await asyncio.sleep(30)
        prusa.switch_on()
        await self.until(lambda: self.how() == {"prusa": "went on"}, 10)
        await asyncio.sleep(30)
        self.assertEqual((prusa.said(), prusa.moving, self.f.title()), ([], True, "Not all frozen"))
        self.f.freeze("the watch")   # (and once more is once more)
        await self.until(lambda: self.how() == {"prusa": "paused"}, 5)

    async def test_nor_another_run_than_the_one_that_was_on(self):
        robot = await self.robot()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
        await asyncio.sleep(12)
        await self.gone(robot, "jacques")
        robot.ends("stopped")
        robot.start("run-2")
        robot.switch_on()
        await self.until(lambda: self.how() == {"jacques": "went on"}, 10)
        await asyncio.sleep(30)
        self.assertEqual((robot.said(), robot.moving), (["pause"], True))

    async def test_a_kill_is_a_freeze_by_then(self):
        """A job that ends for good by itself, minutes after somebody asked for that, is nobody's wish any more. (Given up as
        a kill it stood in the way of every freeze after it: pressed again and again, nothing was sent.)"""
        robot = await self.robot()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
        await asyncio.sleep(12)
        robot.switch_off()
        self.f.kill("the watch")
        await self.until(lambda: self.how() == {"jacques": "away"}, 5)
        row = lambda: self.f.told()["machines"][0]["words"]
        self.assertEqual((row(), self.f.told()["hands"]), ("no answer: keep your hands out",
                                                           "Jacques may home itself any moment: keep your hands out."))
        self.assertNotIn("by hand", freeze.sentence(self.f.items["jacques"]))
        await asyncio.sleep(freeze.AWAY_FOR_S + 5)
        self.assertEqual((row(), self.f.told()["hands"]), ("no answer: stop it by hand", ""))
        self.assertIn("jacques", self.f.can_end(), "asked for once more, it is told once more")
        await asyncio.sleep(40)
        robot.goes("running")   # (somebody had it go on in its app meanwhile)
        robot.switch_on()
        await self.until(lambda: self.how() == {"jacques": "paused"} and not robot.moving, 15)
        self.assertEqual(robot.said(), ["pause", "pause"])
        self.no_stop(robot)

    async def test_nor_does_a_freeze_make_a_kill_new_again(self):
        """Kill, and Freeze a minute and a half later, and the robot was back after two and a half: its run was ended for good,
        with Freeze pressed last."""
        robot = await self.robot()
        robot.switch_off()
        self.f.kill("the watch")
        await asyncio.sleep(90)
        self.f.freeze("the watch")
        await asyncio.sleep(40)
        self.assertEqual(self.f.items["jacques"].want, "end")
        self.f.items["jacques"].at -= 130    # (time.time() isn't this test's)
        await asyncio.sleep(10)
        robot.switch_on()
        await self.until(lambda: self.how() == {"jacques": "paused"}, 15)
        self.assertEqual(robot.said(), ["pause"])

    async def test_what_was_on_as_freeze_was_pressed_is_held_whatever_was_on_at_the_kill(self):
        """(The same, with a print that somebody had begun between the two: "begun since", said Puck, as of the kill.)"""
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.f = freeze.Freezer()
                prusa = await self.prusa()
                prusa.switch_off()
                self.f.kill("the watch")
                await asyncio.sleep(50)
                prusa.printing_s = 0
                prusa.start("the next one")
                prusa.ran_s = 0.0
                await asyncio.sleep(50)
                self.f.freeze("the watch")
                await asyncio.sleep(60)
                it = self.f.items["prusa"]
                it.at, it.hold_at = it.at - 230, it.hold_at - 130
                if restart:
                    freeze._file().write_text(json.dumps(self.f.kept()), encoding="utf-8")
                    self.f._drop(it)
                    self.f = freeze.Freezer()
                    self.f.take_up()
                await asyncio.sleep(70)
                prusa.switch_on()
                await self.until(lambda: self.how() == {"prusa": "paused"}, 15)
                self.assertEqual(prusa.said(), ["pause"])
                self.f._drop(self.f.items["prusa"])
                machines.remove("prusa")

    async def test_nor_does_a_restart_make_a_kill_new_again(self):
        """Killed out of reach, and Puck was restarted a few minutes later: that kill counted from the restart, and ended the
        print when the printer was back."""
        prusa = await self.prusa()
        prusa.switch_off()
        self.f.kill("the watch")
        await self.until(lambda: self.how() == {"prusa": "away"}, 5)
        kept = self.f.kept()
        self.f._drop(self.f.items["prusa"])
        for ago, does in ((30, "stop"), (300, "pause")):
            with self.subTest(ago=ago):
                for m in kept["machines"]:
                    m["at"] = time.time() - ago    # (time.time() isn't this test's)
                freeze._file().write_text(json.dumps(kept), encoding="utf-8")
                prusa.switch_off()
                prusa.goes("printing")
                prusa.told.clear()
                self.f = freeze.Freezer()
                self.f.take_up()
                await asyncio.sleep(3)
                before = prusa.said()
                prusa.switch_on()
                await self.until(lambda: not prusa.moving, 15)
                self.f._drop(self.f.items["prusa"])
                self.assertEqual((before, set(prusa.said())), ([], {does}))    # (a stop is repeated: it says PRINTING meanwhile)

    async def test_a_printer_that_is_off_with_nothing_on_stays_no_alarm(self):
        for do in ("freeze", "kill"):
            with self.subTest(do):
                self.f = freeze.Freezer()
                prusa = await self.prusa(job="")
                prusa.switch_off()
                alerts.WATCHER.known["prusa"] = False, time.time()
                getattr(self.f, do)("the watch")
                await asyncio.sleep(freeze.COMES_BACK_S + 60)
                self.assertEqual((self.how(), self.news(), self.f.told()["trouble"]), ({"prusa": "quiet"}, [], False))

    async def test_a_restart_in_the_middle_of_it(self):
        prusa = await self.prusa()
        await self.gone(prusa, "prusa")
        kept = self.f.kept()
        for it in self.f.items.values():
            self.f._drop(it)
        for m in kept["machines"]:
            m["at"] -= 700    # (time.time() isn't this test's)
        freeze._file().write_text(json.dumps(kept), encoding="utf-8")
        for what, on in (("the same print", True), ("one begun since", False)):
            with self.subTest(what):
                freeze._file().write_text(json.dumps(kept), encoding="utf-8")
                prusa.switch_off()
                prusa.goes("printing")
                prusa.printing_s = 4090 if on else 100
                prusa.ran_s = 0.0
                prusa.told.clear()
                self.f = freeze.Freezer()
                self.f.take_up()
                await asyncio.sleep(60)
                prusa.switch_on()
                await self.until(lambda: self.how() == {"prusa": "paused" if on else "went on"}, 15)
                self.assertEqual(prusa.said(), ["pause"] if on else [])
                for it in self.f.items.values():
                    self.f._drop(it)

    async def test_nor_is_one_of_hours_ago_taken_up_after_a_restart(self):
        """Puck was off, over night, with a freeze that hadn't got there: that press is over. (Nor one of tomorrow: the clock was
        put back, and nobody knows how long ago it is.) It is said that it still runs, and nothing is sent."""
        for do in ("freeze", "kill"):
            for ago in (2 * freeze.COMES_BACK_S, -500.0):
                with self.subTest(do, ago=ago):
                    self.f = freeze.Freezer()
                    prusa = await self.prusa()
                    prusa.switch_off()
                    getattr(self.f, do)("the watch")
                    await asyncio.sleep(5)
                    kept = self.f.kept()
                    self.f._drop(self.f.items["prusa"])
                    for m in kept["machines"]:
                        m["at"] -= ago
                    freeze._file().write_text(json.dumps(kept), encoding="utf-8")
                    prusa.switch_on()
                    self.f = freeze.Freezer()
                    self.f.take_up()
                    for _ in range(100):
                        self.f.look_in()   # (a screen is open on it)
                        await asyncio.sleep(0.2)
                    self.assertEqual((prusa.said(), prusa.moving, self.how(), self.f.title()), ([], True, {"prusa": "runs on"}, "Not all stopped"))
                    machines.remove("prusa")

    async def test_let_go_meanwhile_it_isn_t_paused_when_it_is_back(self):
        for what in ("resume", "release"):
            with self.subTest(what):
                self.f = freeze.Freezer()
                prusa = await self.prusa()
                await self.gone(prusa, "prusa")
                getattr(self.f, what)("the watch")
                prusa.switch_on()
                await asyncio.sleep(20)
                self.assertEqual((prusa.said(), prusa.moving, self.f.on), ([], True, False))
                machines.remove("prusa")


class BackAgain(Bench):
    """A machine that couldn't be reached for so long that Puck gave up on it, and then answers after all."""

    async def given_up(self, **print_):
        prusa = await self.prusa(**print_)
        prusa.switch_off()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "away"}, 5)
        await asyncio.sleep(freeze.COMES_BACK_S + 5)
        self.assertEqual([a.text[:27] for a in alerts.WATCHER.alerts if not a.over],
                         ["I can't reach the Prusa! St", "I still can't reach the Pru"])
        self.assertIn("I've stopped trying", alerts.WATCHER.alerts[-1].text)
        return prusa

    async def test_it_has_been_running_all_along(self):
        """(It was said to be "running again: somebody started it there". It never stood.)"""
        prusa = await self.given_up()
        prusa.switch_on()
        await self.f.looked(2)
        told = self.f.told()
        self.assertEqual((told["title"], told["trouble"], told["machines"][0]["still"]), ("Not all stopped", True, False))
        self.assertEqual(told["machines"][0]["words"], "still running: freeze it again")
        self.assertIn("still running! I had given up on it", freeze.spoken(self.f.items.values())[0])
        self.assertEqual(prusa.said(), [], "and nobody pauses it hours after they were sent there themselves")
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "paused"}, 5)
        self.assertEqual((prusa.said(), self.f.title()), (["pause"], "Freezing"))

    async def test_they_have_stopped_it_by_hand(self):
        prusa = await self.given_up()
        prusa.goes("paused")
        prusa.switch_on()
        await self.f.looked(2)
        self.assertEqual((self.how(), self.f.told()["machines"][0]["still"], self.f.title()), ({"prusa": "paused before"}, True, "Frozen"))
        self.assertFalse(self.f.can_resume(), "it isn't Puck's to let go on")
        self.assertFalse([a for a in alerts.WATCHER.alerts if not a.over], "and nobody has to stop it by hand any more")

    async def test_a_printer_that_never_goes_on(self):
        """It takes its "go on", heats up, and that is all: whoever asked for it has gone back to work."""
        prusa = await self.prusa(warm_s=5000)
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "paused"}, 5)
        await asyncio.sleep(12)
        self.f.resume("the watch")
        await self.until(lambda: self.how() == {"prusa": "resuming"}, 5)
        await asyncio.sleep(freeze.WARMING_S - 30)
        self.assertFalse(alerts.WATCHER.alerts, "a nozzle and a bed that have gone cold take their time")
        await self.until(lambda: self.how() == {"prusa": "stuck"}, 60)
        self.assertEqual([a.text for a in alerts.WATCHER.alerts], ["The Prusa didn't go on. Resume it at its screen."])
        self.assertTrue(self.f.can_resume("prusa"), "or once more from here")
        self.assertEqual(prusa.said(), ["pause", "go on"])


class ByHand(Bench):
    """They were told to stop it by hand, and somebody may be at it."""

    async def test_a_resume_that_doesn_t_name_it_leaves_it(self):
        robot, prusa = await self.robot(), await self.prusa(warm_s=2)
        prusa.switch_off()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "away"}, 5)
        await asyncio.sleep(5)
        prusa.switch_on()
        await self.until(lambda: self.how()["prusa"] == "paused", 10)
        await asyncio.sleep(12)
        rows = {m["id"]: (m["words"], m["can"]) for m in self.f.told()["machines"]}
        self.assertEqual(rows["prusa"], ("paused at 41%: is anybody at it?", {"resume": True, "with_all": False, "kill": True}))
        self.assertEqual(rows["jacques"][1], {"resume": True, "with_all": True, "kill": True})
        self.f.resume("the watch")
        await self.until(lambda: robot.moving, 10)
        await asyncio.sleep(10)
        self.assertEqual((prusa.said(), self.f.holds("prusa"), self.f.on), (["pause"], True, True))
        # (now it's the only one there is, and its name stands on the button)
        self.assertEqual([it.id for it in self.f.would_go()], ["prusa"])
        self.f.resume("the watch")
        await self.until(lambda: prusa.moving and not self.f.on, 30)

    async def test_nor_one_that_was_paused_by_hand_while_it_refused(self):
        prusa = await self.prusa()
        prusa.crashes(30)
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "refusing"}, 5)
        await asyncio.sleep(3)
        prusa.goes("paused")
        await self.until(lambda: self.how() == {"prusa": "paused before"}, 5)
        self.assertFalse(self.f.can_resume("prusa"), "whoever paused it, it wasn't Puck")
        self.f.resume("the watch")
        await asyncio.sleep(5)
        self.assertNotIn("go on", prusa.said())

    async def test_what_was_said_out_loud_counts(self):
        """("Jacques hasn't answered yet! If it still moves, stop it by hand." A second later it had, and went on with the rest.)"""
        robot = await self.robot()
        robot.delay = 1.0
        self.f.freeze("a voice")
        await asyncio.sleep(0.5)
        self.f.said(self.f.items.values())
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
        self.assertTrue(self.f.items["jacques"].sent_there)
        self.f.freeze("a voice")   # (nor does another freeze make that undone)
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
        self.assertTrue(self.f.items["jacques"].sent_there)

    async def test_an_arm_that_goes_home_may_be_too_busy_to_answer(self):
        """It has taken the stop: that is no "I can't reach Jacques! Stop it by hand", with the arm on its way."""
        for silent_s, how in ((12.0, "ending"), (halts.OT2.HOMES_S + 10, "away")):
            with self.subTest(silent_s=silent_s):
                self.f = freeze.Freezer()
                robot = await self.robot(home_s=silent_s)
                self.f.kill("the watch")
                await self.until(lambda: self.how() == {"jacques": "ending"}, 5)
                robot.swallows_all = True
                await asyncio.sleep(silent_s - 1)
                self.assertEqual((self.how(), self.f.told()["trouble"]), ({"jacques": how}, how == "away"))
                self.assertIn("keep your hands out", self.f.told()["hands"])
                self.assertNotIn("by hand", " ".join([self.f.told()["machines"][0]["words"], *freeze.spoken(self.f.items.values())]))
                robot.swallows_all = False
                await self.until(lambda: self.how() == {"jacques": "ended"}, 15)
                machines.remove("jacques")

    async def test_nobody_is_sent_to_an_arm_that_is_about_to_home_itself(self):
        robot = await self.robot(home_s=8)
        robot.delay = 0.3
        self.f.kill("the watch")
        said = set()
        end = time.monotonic() + 12
        while time.monotonic() < end:
            told = self.f.told()
            words = [told["machines"][0]["words"], *freeze.spoken(self.f.items.values())]
            if self.how() != {"jacques": "ended"}:
                self.assertIn("homes itself now: keep your hands out", told["hands"])
                self.assertNotIn("by hand", " ".join(words))
            said.add(told["machines"][0]["words"])
            await asyncio.sleep(0.05)
        self.assertEqual(said, {"asking it to stop", "stopping", "stopped for good"})
        self.assertEqual(self.f.told()["hands"], "")


class NobodyKnows(Bench):
    async def test_a_go_on_whose_answer_never_came(self):
        """(The arm moved, and it said "Jacques didn't go on. Resume it in the Opentrons app.")"""
        for mid, make in (("jacques", self.robot), ("prusa", self.prusa)):
            with self.subTest(mid):
                self.f = freeze.Freezer()
                sim = await make(**({"warm_s": 5} if mid == "prusa" else {}))
                self.f.freeze("the watch")
                await self.until(lambda: self.how() == {mid: "paused"}, 5)
                await asyncio.sleep(12)
                line = halts_of(next(m.kind for m in machines.read() if m.id == mid))
                tell = line.tell

                async def cut_off(self_, what, seen, sim=sim, tell=tell):
                    taken = await tell(self_, what, seen)
                    if what == "go on":
                        sim.switch_off()
                        raise ConnectionResetError
                    return taken
                with mock.patch.object(line, "tell", cut_off):
                    self.f.resume("the watch")
                    await self.until(lambda: self.how() == {mid: "unsure"}, 12)
                self.assertTrue(sim.moving)
                told = self.f.told()
                self.assertEqual((told["title"], told["trouble"], told["machines"][0]["words"]), ("May be going on", True, "may be going on: keep clear"))
                self.assertEqual(told["hands"], "Jacques may be moving: keep your hands out." if mid == "jacques" else "")
                self.assertEqual(freeze.spoken(self.f.items.values()), [f"I can't tell whether {self.f.items[mid].called} goes on! Keep clear of it."])
                sim.switch_on()
                await self.until(lambda: self.how() == {mid: "running"}, 10)
                self.assertEqual(sim.said(), ["pause", "go on"])
                machines.remove(mid)

    async def test_what_nobody_has_looked_at_isn_t_said_to_stand(self):
        robot, prusa = await self.robot(), await self.prusa(job="")
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "nothing"}, 5)
        await asyncio.sleep(freeze.KNOWN_FOR_S + 15)
        rows = lambda: {m["id"]: (m["words"], m["still"]) for m in self.f.told()["machines"]}
        self.assertEqual(rows()["jacques"], ("was paused", False))
        self.assertEqual(self.f.title(), "Frozen")   # (nobody has asked it anything)
        robot.switch_off()
        await self.f.looked(0.6)
        self.assertEqual((rows()["jacques"], self.f.title()), (("no answer, was paused", False), "No answer"))
        self.assertFalse(self.f.told()["trouble"])
        resin = await self.resin()
        self.f.freeze("the watch", only=["branzino"])
        await self.until(lambda: self.how()["branzino"] == "paused", 10)
        self.assertEqual(self.f.title(), "Not all answer")
        self.assertFalse(resin.moving)

    async def test_which_run_it_was_is_known_after_a_second_press(self):
        """(Frozen, out of reach, pressed once more, then killed: whatever ran on it by the time it was back was ended.)"""
        for presses in (1, 2):
            with self.subTest(presses=presses):
                self.f = freeze.Freezer()
                robot = await self.robot()
                self.f.freeze("the watch")
                await self.until(lambda: self.how() == {"jacques": "paused"}, 5)
                await asyncio.sleep(12)
                robot.switch_off()
                for _ in range(presses - 1):
                    self.f.freeze("the watch")
                    await asyncio.sleep(4)
                self.f.kill("the watch")
                await asyncio.sleep(20)
                robot.ends("stopped")
                robot.start("run-2")
                robot.switch_on()
                await self.until(lambda: self.how() == {"jacques": "went on"}, 10)
                self.no_stop(robot)
                machines.remove("jacques")


class Silent(Bench):
    async def test_one_that_stood_and_then_answers_nobody(self):
        """(It said "paused" for as long as the printer was off, or its Wi-Fi was: nobody could know that any more.)"""
        _, prusa, _ = await self.all_three()
        self.f.freeze("the watch")
        await self.until(lambda: set(self.how().values()) == {"paused"}, 10)
        await asyncio.sleep(12)   # (it has been looked at again for the last time by itself)
        row = lambda: next(m for m in self.f.told()["machines"] if m["id"] == "prusa")

        async def looked_at(words, still):
            end = time.monotonic() + 15
            while (row()["words"], row()["still"]) != (words, still):
                self.assertLess(time.monotonic(), end, row())
                self.f.look_in()
                await asyncio.sleep(0.2)
        await looked_at("paused at 41%", True)
        prusa.swallows_all = True
        await looked_at("no answer, was paused at 41%", False)
        self.assertEqual(freeze.spoken(self.f.items.values()), [
            "The Prusa was paused when I last heard from it, but it isn't answering now.", "Jacques and Branzino are paused."])
        self.assertTrue(self.f.can_resume("prusa"))
        prusa.swallows_all = False
        await looked_at("paused at 41%", True)
        self.assertEqual(prusa.said(), ["pause"])


    async def test_one_that_hangs_isn_t_asked_again_every_second(self):
        """A screen is open, and the robot takes seven seconds for each answer: every second another look went out to it all the
        same, six and eight of them at once, and the next freeze came on top of that. (Seed 91185.)"""
        robot, prusa = await self.robot(), await self.prusa()
        self.f.freeze("the watch")
        await self.until(lambda: set(self.how().values()) == {"paused"} and not robot.moving and not prusa.moving, 15)
        await asyncio.sleep(12)
        robot.delay, robot.most_at_once = 7.0, 0
        for _ in range(150):
            self.f.look_in()
            await asyncio.sleep(0.2)
            self.assertFalse(self.how()["jacques"] != "paused" or self.f.items["jacques"].silent)   # (it does answer)
        self.assertEqual(robot.most_at_once, 2)
        # The next freeze has it to itself: nobody waits for those looks any more. (Not one of the printer alone.)
        await self.until(lambda: self.f.look_in() and robot.at_once > 0, 5)
        self.f.freeze("the watch", ["prusa"])
        await asyncio.sleep(0.1)
        self.assertGreater(robot.at_once, 0)
        self.f.freeze("the watch")
        await asyncio.sleep(0.1)
        self.assertEqual(robot.at_once, 1)
        self.f.look_in()
        await asyncio.sleep(3)
        self.assertEqual(robot.most_at_once, freeze.MOST_GOES)

    async def test_nor_is_it_said_not_to_answer_for_one_look_that_got_lost(self):
        robot = await self.robot()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused"} and not robot.moving, 15)
        await asyncio.sleep(12)
        robot.swallows = 1
        for _ in range(100):
            self.f.look_in()
            await asyncio.sleep(0.2)
            self.assertFalse(self.f.items["jacques"].silent)


class Killing(Bench):
    async def test_what_begins_just_after_it_isn_t_ended_with_it(self):
        """(With nothing on it as it was pressed: a run that began in the second after was ended. Seed 40434.)"""
        for mid, make in (("jacques", self.robot), ("prusa", self.prusa), ("branzino", self.resin)):
            with self.subTest(mid):
                self.f = freeze.Freezer()
                sim = await (self.robot(run="") if mid == "jacques" else make(job=""))
                self.f.kill("an agent")
                await self.until(lambda: self.how() == {mid: "nothing"}, 5)
                sim.start("another")
                await self.until(lambda: self.how() == {mid: "went on"}, 5)
                await asyncio.sleep(20)
                self.assertEqual((sim.said(), sim.moving), ([], True))
                self.f._drop(self.f.items[mid])
                machines.remove(mid)

    async def test_a_freeze_after_it_holds_what_it_doesn_t_end(self):
        """Kill, and Freeze right behind it, with another job begun there a moment before: that one isn't ended, for nobody
        meant it, and it ran on, with Freeze pressed last. (Seed 60320.)"""
        for mid, make in (("jacques", self.robot), ("prusa", self.prusa), ("branzino", self.resin)):
            for later in (0.0, 0.5, freeze.AGAIN_S + 1):   # (at once; as it still isn't answering; and long after that)
                with self.subTest(mid, later=later):
                    self.f = freeze.Freezer()
                    sim = await make()
                    self.f.kill("an agent")
                    await self.until(lambda: self.how() == {mid: "ended"}, 30)
                    self.assertEqual(set(sim.said()), {"stop"})   # (a Prusa is told until it says STOPPED)
                    before = len(sim.said())
                    sim.start("another")
                    if later:
                        sim.switch_off()
                    self.f.kill("an agent")
                    await asyncio.sleep(later)
                    self.f.freeze("the watch")
                    await asyncio.sleep(later and 0.5)
                    sim.switch_on()
                    await self.until(lambda: self.how() == {mid: "paused"} and not sim.moving, 20)
                    self.assertEqual(set(sim.said()[before:]), {"pause"})
                    self.f.resume("the watch")   # (Puck's own pause, as after any freeze)
                    await self.until(lambda: sim.moving, 40)
                    self.f._drop(self.f.items[mid])
                    machines.remove(mid)

    async def test_nor_with_that_freeze_taken_back(self):
        """Kill, Freeze, and then Resume, or Done, with the machine still out of reach: what somebody has begun there is theirs."""
        for what in ("resume", "release"):
            with self.subTest(what):
                self.f = freeze.Freezer()
                prusa = await self.prusa()
                self.f.kill("an agent")
                await self.until(lambda: self.how() == {"prusa": "ended"}, 30)
                prusa.start("another")
                prusa.switch_off()
                self.f.kill("an agent")
                self.f.freeze("the watch")
                await asyncio.sleep(1)
                getattr(self.f, what)("the watch")
                before = len(prusa.said())
                prusa.switch_on()
                await self.until(lambda: self.how() == {"prusa": "went on"}, 10)
                await asyncio.sleep(20)
                self.assertEqual((prusa.said()[before:], prusa.moving), ([], True))
                self.f._drop(self.f.items["prusa"])
                machines.remove("prusa")

    async def test_nor_is_it_said_to_be_pausing_before_it_takes_that(self):
        """The stop was taken, for the print before; the next one is busy, and takes no pause yet."""
        prusa = await self.prusa()
        self.f.kill("an agent")
        await self.until(lambda: self.f.items["prusa"].taken, 5)
        self.f.freeze("the watch")
        prusa.start("another")
        prusa.crashes(6)
        await self.until(lambda: self.how() != {"prusa": "ending"}, 2)
        await asyncio.sleep(1)
        self.assertEqual((self.how(), self.f.title()), ({"prusa": "refusing"}, "Not all stopped"))
        await self.until(lambda: self.how() == {"prusa": "paused"}, 10)

    async def test_and_that_freeze_is_over_with_the_kill_it_came_after(self):
        robot = await self.robot()
        self.f.kill("an agent")
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "ended"}, 30)
        robot.start("another")
        self.f.kill("an agent")   # (of what they knew of: nothing)
        await self.until(lambda: self.how() == {"jacques": "went on"}, 5)
        await asyncio.sleep(20)
        self.assertEqual((set(robot.said()), robot.moving), ({"stop"}, True))

    async def test_nor_is_that_forgotten_over_a_restart(self):
        robot = await self.robot()
        self.f.kill("an agent")
        await self.until(lambda: self.how() == {"jacques": "ended"}, 30)
        robot.start("another")
        robot.switch_off()
        self.f.kill("an agent")
        await asyncio.sleep(0.2)
        self.f.freeze("the watch")
        await asyncio.sleep(1)
        await self.f.let_go(0.5)
        self.f = freeze.Freezer()
        self.f.take_up()
        robot.switch_on()
        await self.until(lambda: self.how() == {"jacques": "paused"}, 10)
        self.assertEqual(robot.said(), ["stop", "pause"])

    async def test_all_of_it_ends_for_good(self):
        robot, prusa, resin = await self.all_three()
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(10)
        self.assertEqual(self.f.told()["before_kill"], "After a kill Jacques homes itself: keep your hands out.")
        self.assertEqual(self.f.told()["hands"], "")
        self.f.kill("the watch")
        await self.until(lambda: robot.said() == ["pause", "stop"] and self.how()["jacques"] == "ending", 5)
        self.assertEqual(self.f.told()["hands"], "Jacques homes itself now: keep your hands out.")
        await self.until(lambda: set(self.how().values()) == {"ended"}, 40)
        self.assertEqual(self.f.told()["hands"], "")
        self.assertEqual((robot.status, prusa.now(), resin.now()), ("stopped", "stopped", "stopped"))
        self.assertTrue(self.f.on)
        self.assertFalse(self.f.can_resume() or self.f.can_kill())
        self.f.release("the watch")
        self.assertFalse(self.f.on)
        for sim in (robot, prusa, resin):   # (said again until it is so: one that is at it takes no notice)
            self.assertEqual(sim.said("stop").count("taken"), 1, type(sim).__name__)
            self.assertLess(len(sim.said("stop")), 20, type(sim).__name__)

    async def test_a_prusa_that_takes_the_stop_and_ignores_it(self):
        """While it is pausing: 204, and nothing comes of it."""
        prusa = await self.prusa(pause_s=5)
        self.f.freeze("the watch")
        await self.f.settled(5)
        self.f.kill("the watch")
        await self.until(lambda: self.how() == {"prusa": "ended"}, 30)
        self.assertEqual(prusa.now(), "stopped")
        self.assertEqual((prusa.said("stop")[0], prusa.said("stop").count("taken")), ("ignored", 1))

    async def test_it_is_told_for_as_long_as_the_printer_answers(self):
        """A bed that is being probed for three minutes, and a stop that comes to nothing until that is over: it is ended then,
        and not only paused. (After two minutes without an answer a kill is a freeze. This one does answer.)"""
        prusa = await self.prusa()
        prusa.probes_its_bed(180)
        self.f.freeze("the watch")
        await asyncio.sleep(2)
        self.f.kill("the watch")
        await self.until(lambda: self.how() == {"prusa": "ended"}, 220)
        self.assertEqual((prusa.now(), set(prusa.said("stop"))), ("stopped", {"ignored", "taken"}))

    async def test_what_was_paused_before_ends_too(self):
        prusa = await self.prusa()
        prusa.goes("paused")
        self.f.freeze("the watch")
        await self.f.settled(5)
        self.f.kill("the watch")
        await self.until(lambda: prusa.now() == "stopped", 20)

    async def test_the_next_job_isn_t_ended_for_the_last_one(self):
        prusa = await self.prusa()
        self.f.kill("the watch")
        await self.until(lambda: prusa.now() == "stopped", 20)
        prusa.start("the next one")
        said = len(prusa.said())
        await asyncio.sleep(30)
        self.assertEqual(len(prusa.said()), said)
        self.assertTrue(prusa.moving)

    async def test_a_job_that_was_begun_before_the_printer_could_be_reached_again(self):
        """Frozen, its Wi-Fi gone, Kill held down. Somebody stops the print by hand and starts the next. Then the Wi-Fi is
        back, and the kill that was still on its way ended that one."""
        prusa = await self.prusa()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"prusa": "paused"}, 5)
        await asyncio.sleep(12)
        prusa.switch_off()
        self.f.kill("the watch")
        await self.until(lambda: self.how() == {"prusa": "away"}, 5)
        self.assertEqual((self.f.title(), self.f.told()["trouble"]), ("Not all stopped", True))
        prusa.start("the next one")
        await asyncio.sleep(20)
        prusa.switch_on()
        await self.until(lambda: self.how() == {"prusa": "went on"}, 10)
        await asyncio.sleep(20)
        self.no_stop(prusa)
        self.assertTrue(prusa.moving)
        self.assertEqual((self.f.title(), self.f.can_kill()), ("Not all stopped", False), "that one is to be frozen first")

    async def test_nor_one_begun_since_when_nobody_knew_what_was_on(self):
        prusa = await self.prusa()
        prusa.printing_s = 0
        prusa.switch_off()
        self.f.kill("the watch")
        await asyncio.sleep(80)
        prusa.start("the next one")
        prusa.ran_s = 0.0
        await asyncio.sleep(10)
        prusa.switch_on()
        await self.until(lambda: self.how() == {"prusa": "went on"}, 10)
        self.no_stop(prusa)

    async def test_one_ended_and_the_others_only_stand(self):
        """(Over all of it stood "Stopped", with a print that waited to be let go on.)"""
        robot, prusa, _ = await self.robot(), await self.prusa(), await self.resin(job="")
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "paused", "branzino": "nothing"}, 10)
        await asyncio.sleep(10)
        self.f.kill("the watch", only=["jacques"])
        self.assertEqual(self.f.title(), "Stopping")
        await self.until(lambda: self.how()["jacques"] == "ended", 30)
        self.assertEqual((self.f.title(), self.f.can_resume("prusa")), ("Frozen", True))
        self.f.kill("the watch", only=["prusa"])
        await self.until(lambda: self.how()["prusa"] == "ended", 30)
        self.assertEqual((self.f.title(), robot.status, prusa.now()), ("Stopped", "stopped", "stopped"))

    async def test_a_stop_whose_answer_was_lost(self):
        robot, prusa, resin = await self.all_three()
        for sim in (robot, prusa, resin):
            sim.loses["stop"] = 1
        self.f.kill("the watch")
        await self.until(lambda: set(self.how().values()) == {"ended"}, 40)

    async def test_a_freeze_doesn_t_take_back_a_kill(self):
        robot = await self.robot()
        self.f.kill("the watch")
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "ended"}, 40)
        self.assertEqual(robot.said("go on"), [])


class Restarting(Bench):
    def again(self) -> freeze.Freezer:
        """Puck ended and started again."""
        for it in self.f.items.values():
            self.f._drop(it)
        self.f = freeze.Freezer()
        self.f.take_up()
        return self.f

    async def written(self):
        await self.until(lambda: self.f._saving is not None and self.f._saving.done(), 5, "written")

    async def test_what_was_frozen_is_and_can_be_let_go(self):
        robot, prusa, _ = await self.all_three()
        self.f.freeze("the watch")
        await self.until(lambda: set(self.how().values()) == {"paused"}, 10)
        await self.written()
        was = self.f.id
        self.again()
        self.assertTrue(self.f.on and self.f.can_resume() and self.f.holds("nanodrop"))
        self.assertEqual(self.f.id, was)
        await asyncio.sleep(10)
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))
        self.f.resume("the watch")
        await self.until(lambda: robot.moving and prusa.moving, 60)

    async def test_one_that_wasn_t_held_yet_is_told_on(self):
        robot = await self.robot()
        robot.switch_off()
        self.f.freeze("the watch")
        await asyncio.sleep(3)
        await self.written()
        robot.switch_on()
        self.again()
        await self.until(lambda: self.how() == {"jacques": "paused"}, 5)

    async def test_what_still_moves_is_known_to(self):
        """(For a robot that ended its move, and for a bed that was being probed, it said "Frozen" after the restart.)"""
        for mid, make, kw in (("jacques", self.robot, {"move_s": 5.0}), ("prusa", self.prusa, {"pause_s": 3.0})):
            with self.subTest(mid):
                self.f = freeze.Freezer()
                sim = await make(**kw)
                if mid == "prusa":
                    sim.probes_its_bed(30)
                self.f.freeze("the watch", only=[mid])
                await self.until(lambda: self.how() == {mid: "paused"}, 5)
                await self.written()
                self.again()
                await asyncio.sleep(0.5)
                row = self.f.told()["machines"][0]
                self.assertEqual((sim.moving, row["still"], self.f.title()), (True, False, "Freezing"), row)
                machines.remove(mid)

    async def test_while_it_heats_up_to_go_on(self):
        for frozen_again in (False, True):
            with self.subTest(frozen_again=frozen_again):
                self.f = freeze.Freezer()
                prusa = await self.prusa(warm_s=40)
                prusa.cools_s = 12.0
                self.f.freeze("the watch")
                await self.until(lambda: self.how() == {"prusa": "paused"}, 5)
                await asyncio.sleep(20)
                self.f.resume("the watch")
                await self.until(lambda: self.how() == {"prusa": "resuming"}, 5)
                await asyncio.sleep(10)
                if frozen_again:
                    self.f.freeze("the watch")
                    await self.until(lambda: self.how() == {"prusa": "warming"}, 5)
                await self.written()
                self.again()
                await asyncio.sleep(3)
                self.assertEqual(self.how(), {"prusa": "warming" if frozen_again else "resuming"})
                await self.until(lambda: prusa.now() == "printing", 60)
                if frozen_again:
                    await self.until(lambda: self.how() == {"prusa": "paused"} and prusa.now() == "paused", 15)
                    self.assertEqual(prusa.said(), ["pause", "go on", "pause"])
                else:
                    await self.until(lambda: self.how() == {"prusa": "running"}, 10)
                    self.assertEqual(prusa.said(), ["pause", "go on"])

    async def test_puck_stopped_in_the_same_breath(self):
        """A freeze, and the server is stopped right then (a new version going on): it knew of no freeze after that, and could
        let nothing go on."""
        robot, prusa = await self.robot(), await self.prusa()
        self.f.freeze("the watch")
        await self.f.let_go()
        self.assertEqual((robot.said(), prusa.said()), (["pause"], ["pause"]))
        self.again()
        self.assertTrue(self.f.on)
        await self.until(lambda: set(self.how().values()) == {"paused"}, 10)
        self.assertTrue(self.f.can_resume("jacques") and self.f.can_resume("prusa"))

    async def test_a_go_on_isn_t_taken_up(self):
        prusa = await self.prusa()
        self.f.freeze("the watch")
        await self.f.settled(5)
        await asyncio.sleep(10)
        prusa.switch_off()
        self.f.resume("the watch")
        await asyncio.sleep(1)
        await self.written()
        prusa.switch_on()
        self.again()
        await asyncio.sleep(60)
        self.assertEqual(prusa.said(), ["pause"])
        self.assertTrue(self.f.can_resume())

    async def test_a_kill_is(self):
        prusa = await self.prusa()
        prusa.switch_off()
        self.f.kill("the watch")
        await asyncio.sleep(1)
        await self.written()
        prusa.switch_on()
        self.again()
        await self.until(lambda: prusa.now() == "stopped", 20)

    async def test_a_file_that_makes_no_sense(self):
        for text in ("", "{", "[]", '{"id": 1}', '{"id": "x", "at": 1, "by": "", "all": true, "machines": [{"id": "a"}]}'):
            with self.subTest(text=text):
                freeze._file().write_text(text)
                with self.assertLogs("puck_server.machines.freeze", "ERROR"):
                    self.again()
                self.assertFalse(self.f.on)


class AtRandom(Bench):
    """Any order of presses, faults and people at the machines. What must be so, whatever happened:

    - no machine is ever sent a stop that nobody asked for;
    - none goes on that somebody else paused, or that nobody asked to, and one that was paused on purpose not with the rest;
    - once everything is frozen and the network is back, everything stands (what Puck may stop);
    - after a resume, what Puck had paused goes on, or it is said that it didn't;
    - and to whoever looks at a screen all the while: nothing is said to stand that was moving when it last answered, and
      nobody is sent to an arm that is about to home itself."""

    async def scenario(self, seed: int):
        r = random.Random(seed)
        robot = await self.robot(run=r.choice(["run-1", "run-1", ""]), move_s=r.choice([0.3, 1.5, 6.0]),
                                 home_s=r.choice([3.0, 12.0]))
        prusa = await self.prusa(job=r.choice(["cable_clip", "cable_clip", ""]), pause_s=r.choice([0.5, 3.0, 9.0]),
                                 warm_s=r.choice([2.0, 25.0]))
        resin = await self.resin(job=r.choice(["hook", "hook", ""]), pause_s=r.choice([0.5, 5.0]))
        sims = {"jacques": robot, "prusa": prusa, "branzino": resin}
        prusa.good_for = r.choice([1, 3, 50])
        prusa.cools_s = r.choice([0.0, 1e9])
        # (one that heats up and doesn't show it, or probes its bed in the middle of a print, is none there is: what Puck can't
        # see of it stays below Prusa.GETS_READY_S here, all of it together)
        if prusa.cools_s:
            prusa.warm_s = min(prusa.warm_s, 15.0)
        story: list[str] = []
        since = dict.fromkeys(sims, 0)   # (how much each had been told when it last began to move)
        killed: set[str] = set()
        theirs: set[str] = set()       # stands because somebody at the machine had it stand
        calm: set[str] = set()         # ...because somebody asked Puck to pause that one print, and hasn't had it go on since
        stood_since: dict[str, float] = {}   # when either of them had it stand
        checked = {mid: 0 for mid in sims}
        ordered = -math.inf            # when anything was last asked of Puck

        def look() -> None:
            """What was told since the last look, held against who asked for what."""
            for mid, sim in sims.items():
                for n in range(checked[mid], len(sim.told)):
                    _, what, how = sim.told[n]
                    if what == "go on" and sim.came[n] < stood_since.get(mid, 0.0):
                        # (sent while it was Puck's to send, and carried out only after somebody had it stand: nobody can call that
                        # back. It goes on, then, and is paused again if anything is frozen: by Puck)
                        theirs.discard(mid)
                        calm.discard(mid)
                        since[mid] = n + 1
                    self.assertFalse(what == "stop" and mid not in killed, f"{seed}: {mid} was sent a stop: {story}")
                    self.assertFalse(what == "go on" and mid in theirs, f"{seed}: {mid} went on that wasn't ours: {story}")
                    self.assertFalse(what == "go on" and mid in calm, f"{seed}: {mid} went on with the rest: {story}")
                    self.assertNotEqual(how, "STARTED", f"{seed}: a run was started: {story}")
                checked[mid] = len(sim.told)
                # (one at the bench too: whoever else may ask at the same time)
                self.assertLessEqual(sim.most_at_once, freeze.MOST_GOES + 1, f"{seed}: {mid}")

        def well() -> None:
            for sim in sims.values():
                sim.switch_on()
                sim.delay, sim.swallows, sim.swallows_all, sim.hangs_up, sim.broken = 0.0, 0, False, 0, 0
                sim.loses.clear()
                sim.late.clear()

        def trouble() -> None:
            mid = r.choice(list(sims))
            sim = sims[mid]
            what = r.choice(["delay", "swallows", "hangs_up", "loses", "late", "off", "broken", "busy"])
            story.append(f"{mid} {what}")
            if what == "delay":
                sim.delay = r.choice([0.2, 0.6, 1.4])
            elif what == "swallows":
                sim.swallows = r.randint(1, 4)
            elif what == "hangs_up":
                sim.hangs_up = r.randint(1, 5)
            elif what == "loses":
                sim.loses[r.choice(["pause", "go on", "stop"])] = r.randint(1, 3)
            elif what == "late":
                sim.late[r.choice(["pause", "go on", "stop"])] = r.choice([0.5, 2.0, 5.0])
            elif what == "off":
                sim.switch_off()
            elif what == "broken":
                sim.broken = 500
            elif prusa.now() == "printing":   # (nothing but the printer has anything of the kind)
                does, for_s = r.choice([prusa.crashes, prusa.probes_its_bed]), r.choice([2.0, 8.0, 25.0])
                does(min(for_s, 8.0) if prusa.cools_s and does == prusa.probes_its_bed else for_s)

        far = {"jacques": lambda: len(robot.actions), "prusa": lambda: int(prusa.printing_s + prusa.at_it_s), "branzino": lambda: resin.layer + int(resin.at_it_s / 9)}

        def looks_like_puck_s(mid: str, it) -> bool:
            """Is there nothing to tell this pause by from the last one of Puck's: the job is as far as it was then, or a
            pause of Puck's may still be on its way?"""
            sim = sims[mid]
            if it is None or it.asked != (sim.runs[-1] if mid == "jacques" else str(sim.id)):
                return False
            pauses = [how for _, what, how in sim.told[since[mid]:] if what == "pause"]
            if pauses and set(pauses) == {"refused"} and not it.loose:   # (Puck was told that none of them was taken)
                return False
            return it.mark is None or it.loose or far[mid]() - it.mark <= halts_of(it.kind).SLACK[it.rests]

        def somebody() -> None:
            """At the machine itself: a pause at any time, and the rest when Puck isn't in the middle of anything there."""
            mid = r.choice(list(sims))
            sim, it = sims[mid], self.f.items.get(mid)
            task = self.f._tasks.get(mid)
            busy = it is not None and task is not None and not task.done()
            state = sim.now()
            on = mid == "jacques" and sim.current or mid != "jacques"
            if state in ("running", "printing"):
                sim.goes("paused")
                if not looks_like_puck_s(mid, it):
                    theirs.add(mid)
                    stood_since[mid] = time.monotonic()
                story.append(f"somebody pauses {mid}{'' if mid in theirs else ' (as Puck would)'}")
            elif busy:
                return
            elif state == "paused" and on:
                sim.goes("running" if mid == "jacques" else "printing")
                theirs.discard(mid)
                calm.discard(mid)
                since[mid] = len(sim.told)
                story.append(f"somebody has {mid} go on")
            elif state in ("idle", "over", "stopped", "finished"):
                sim.start(f"job-{r.randint(2, 99)}")
                theirs.discard(mid)
                calm.discard(mid)
                killed.discard(mid)
                since[mid] = len(sim.told)
                story.append(f"somebody starts {mid}")

        def calmly() -> None:
            """"Pause the print.": Puck's ordinary pause, done and seen to be (instruments.act)."""
            mid = r.choice(["prusa", "branzino"])
            sim, task = sims[mid], self.f._tasks.get(mid)
            if sim.now() != "printing" or self.f.holds(mid) or task is not None and not task.done():
                return
            sim.goes("paused")
            nonlocal ordered
            ordered = time.monotonic()
            sim.answered = ordered, "paused"   # (that is how it was seen to be)
            self.f.paused(mid, str(sim.id), "test")
            calm.add(mid)
            stood_since[mid] = ordered
            story.append(f"{mid} paused when asked to")

        def press() -> str:
            nonlocal ordered
            ordered = time.monotonic()
            only = [r.choice(list(sims))] if r.random() < 0.25 else []
            what = r.choices(["freeze", "resume", "kill", "release"], [6, 5, 1, 1])[0]
            story.append(f"{what} {' '.join(only) or 'all'}")
            if what == "freeze":
                self.f.freeze("test", only)
            elif what == "resume":
                # (one that was paused on purpose goes on with the rest only when there is no rest: then its name is what
                # stands on the button)
                can = [row["id"] for row in self.f.told()["machines"] if row["can"]["resume"]]
                calm.difference_update(only or (sims if not self.f.on or len(can) == 1 else ()))
                self.f.resume("test", only)
            elif what == "kill":
                killed.update(only or sims)
                self.f.kill("test", only)
            else:
                self.f.release("test")
            return what

        wrong: list[str] = []

        def screen() -> None:
            """What a watch shows: held against how each machine was as it last answered (and Puck has had half a second to
            hear of it. An answer that crossed with an order counts for nothing: it is asked again, within a second)."""
            told, now = self.f.told(), time.monotonic()
            self.assertLessEqual(len(told["title"]), 15)
            moved = {mid for mid, sim in sims.items() if sim.answered and sim.answered[1] in ("running", "printing", "crash", "unparking") and
                     now - sim.answered[0] > (0.5 if sim.answered[0] - ordered > 1.5 else 1.7)}
            rows = {row["id"]: row for row in told["machines"]}
            stand = {mid for mid, row in rows.items() if row["still"]}
            if stand & moved:
                wrong.append(f"{sorted(stand & moved)} said to stand")
            if told["title"] == "Frozen" and moved & set(rows):
                wrong.append(f"\"Frozen\", and {sorted(moved)} moved")
            it, row = self.f.items.get("jacques"), rows.get("jacques")
            if row and it.want == "end" and not it.done:
                if not told["hands"] or "by hand" in " ".join([row["words"], *freeze.spoken([it])]):
                    wrong.append(f"somebody is sent to the robot as it goes home: {row['words']}")

        async def look_on() -> None:
            while not wrong:
                self.f.look_in()
                screen()
                await asyncio.sleep(0.2)
        looking = asyncio.create_task(look_on())
        self.addAsyncCleanup(asyncio.wait, [looking], timeout=1)
        self.addCleanup(looking.cancel)

        def fine() -> None:
            self.assertFalse(wrong, f"{seed}: {self.how()}, {({mid: sim.now() for mid, sim in sims.items()})}: {story}")
            if looking.done():
                looking.result()

        for _ in range(r.randint(3, 8)):
            for _ in range(r.randint(0, 2)):
                trouble()
            press()
            # (once in a while longer than Puck goes on asking all the time)
            await asyncio.sleep(r.choices([0.0, 0.05, 0.4, 2.0, 12.0, freeze.AWAY_FOR_S + 15], [10, 10, 10, 10, 10, 1])[0])
            fine()
            look()
            if r.random() < 0.4:
                well()
                story.append("well")
            if r.random() < 0.4:
                somebody()
            if r.random() < 0.4:
                calmly()
        # The end: all of it frozen, the network back
        story.append("FREEZE")
        self.f.freeze("test")
        await asyncio.sleep(r.choice([0.0, 0.3, 3.0]))
        well()
        story.append("well")

        def stands() -> bool:
            return not any(sim.moving for sim in sims.values())
        end = time.monotonic() + 60
        while not (stands() and all(it.done for it in self.f.items.values())):
            self.assertLess(time.monotonic(), end, f"{seed}: not still: {self.how()}, "
                            f"{ {mid: sim.now() for mid, sim in sims.items()} }: {story}")
            await asyncio.sleep(0.1)
        runs_on = dict.fromkeys(sims, 0.0)   # (one that was told to go on just before may do so yet: not for long)
        for _ in range(80):
            await asyncio.sleep(0.5)
            look()
            for mid, sim in sims.items():
                runs_on[mid] = runs_on[mid] + 0.5 if sim.now() in ("running", "printing") else 0.0
                self.assertLess(runs_on[mid], 4.0, f"{seed}: {mid} runs on: {self.how()}: {story}")
        await self.until(stands, 20, f"{seed}: {story}")
        # (a "go on" that was cut off half way may have got there: that is looked at for a while)
        await self.until(lambda: "warming" not in self.how().values(), 15, f"{seed}: {self.how()}: {story}")
        fine()
        for mid, it in self.f.items.items():
            if it.how in ("paused", "paused before"):
                self.assertIn(sims[mid].now(), ("paused", "warming"), f"{seed}: {mid} said to be paused: {story}")
            self.assertIn(it.how, ("paused", "paused before", "waits", "nothing", "over", "ended"), f"{seed}: {mid}: {story}")
        # ...and let go on: at once, but for what somebody was sent to, or paused on purpose. That goes by its own name
        alone = set(self.f.only_by_name())
        ours = [it.id for it in self.f.would_go()]
        self.assertFalse(theirs.intersection(ours), f"{seed}: somebody else's: {story}")
        for names in ([], sorted(alone.difference(ours))):
            if names or ours:
                story.append(f"RESUME {' '.join(names)}")
                calm.difference_update(names or ours)
                self.f.resume("test", names)
                for mid in names or ours:
                    await self.until(lambda mid=mid: sims[mid].moving, 60, f"{seed}: {mid} didn't go on: {self.how()}: {story}")
        await asyncio.sleep(3)
        look()
        fine()
        looking.cancel()
        if not ours and not alone:
            self.f.resume("test")
        self.assertFalse(self.f.on, f"{seed}: {self.how()}: {story}")

    async def some(self, first: int, count: int):
        if "FREEZE_SEEDS" in os.environ:   # (so that whoever asked for more can see that they were run)
            print(f"scenarios {first} to {first + count - 1}", file=sys.__stderr__, flush=True)
        for seed in range(first, first + count):
            with self.subTest(seed=seed):
                await self.scenario(seed)
            for sim in self.open:
                await sim.close()
            self.open.clear()
            for it in self.f.items.values():
                self.f._drop(it)
            await asyncio.sleep(0.2)
            switched_off.clear()
            halts._challenges.clear()
            alerts.WATCHER.alerts.clear()
            self.f = freeze.Freezer()


# (FREEZE_SEEDS="5000:200": other ones, and as many as you have time for. Not PUCK_...: run.py takes those away)
_first, _, _count = os.environ.get("FREEZE_SEEDS", "0:48").partition(":")
for _part in range(8):
    def _some(self, _part=_part, count=max(1, int(_count or 48) // 8), first=int(_first)):
        return self.some(first + _part * count, count)

    async def _test(self, some=_some):
        await some(self)
    setattr(AtRandom, f"test_whatever_happens_{_part}", _test)



if __name__ == "__main__":
    unittest.main()
