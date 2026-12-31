"""A machine's tab on the dashboard (machines/panel.py, dash/panels.py), and the NanoDrop's (machines/nanodrop_panel.py).

What these hold:
- what is asked of a machine is checked before the machine hears of it: a setting that isn't there, out of its range, or
  that doesn't go with the others is refused, never quietly dropped;
- one thing at a time on each machine, whoever asks, by voice or on the page; what is under way can be stopped, and a
  driver that goes wrong never keeps its machine taken;
- nothing is done where Puck may only look, nor while it stands down; and "stand down" stops what is under way, as a tap or
  "stop" does what was asked for out loud, and Puck's own end everything;
- every kind with a panel has one that the page can draw, and whose own settings it would take itself;
- the NanoDrop: with the arm up nothing is flashed, and lifted in the middle nothing more; stopped, its lamp is out, its arm
  up and nothing is kept, also in the middle of a second try; a protein, a culture and a dye come out as what was put in, and
  a drop that breaks as nothing; one path alone costs half the flashes, and none is made that isn't needed.
"""

import asyncio
import json
import re
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

import numpy as np

import quick
import test_audit_blind_machines as conversations
from fake_nanodrop import SERIAL, FakeND
from puck_server import commands, machines, notebook
from puck_server import session as session_mod
from puck_server.machines import Machine, Reading, assays, kinds, nanodrop, nanodrop_panel, panel, usb
from puck_server.machines.panel import Bad, Choice, Control, Field, Job, settle
from test_dash import Dash
from test_nanodrop import Folder

BREW = Control("brew", "Brew", "Makes it.", (
    Field("what", "What", "choice", (Choice("tea", "Tea"), Choice("coffee", "Coffee")), "tea"),
    Field("minutes", "Minutes", "number", value=4, low=1, high=10, unit="min", when=("what", ("tea",))),
    Field("marks", "Marks", "numbers", value=(1.0, 2.0), low=0, high=99),
    Field("name", "Name", most=12), Field("loud", "Loud", "switch", value=False),
    Field("grams", "Grams", "number", value=None, low=1, high=40, when=("what", ("coffee",)))))


class Settled(unittest.TestCase):
    def test_what_isn_t_given_is_the_control_s_own(self):
        self.assertEqual(settle(BREW, {}), {"what": "tea", "minutes": 4.0, "marks": (1.0, 2.0), "name": "", "loud": False})
        self.assertEqual(settle(BREW, None), settle(BREW, {}))

    def test_what_is_given_is_taken_as_it_is_typed(self):
        got = settle(BREW, {"minutes": "2,5", "marks": "3, 4 5;6", "name": "  a\tb\n c ", "loud": True})
        self.assertEqual((got["minutes"], got["marks"], got["name"], got["loud"]), (2.5, (3.0, 4.0, 5.0, 6.0), "a b c", True))
        self.assertEqual(settle(BREW, {"marks": [7, 7, 8]})["marks"], (7.0, 8.0))

    def test_what_makes_no_sense_is_refused_in_words(self):
        for given, words in (({"what": "beer"}, "What: one of tea, coffee"), ({"minutes": 11}, "Minutes: from 1 to 10 min"),
                             ({"minutes": "soon"}, "Minutes: a number"), ({"minutes": float("nan")}, "Minutes: a number"),
                             ({"minutes": True}, "Minutes: a number"), ({"minutes": [1]}, "Minutes: a number"),
                             ({"marks": "1 2 3 4 5 6 7 8 9"}, "up to 8 numbers"), ({"marks": "1 x"}, "Marks: a number"),
                             ({"marks": 5}, "up to 8 numbers"), ({"name": "x" * 13}, "at most 12 letters"),
                             ({"name": 5}, "Name: some words"), ({"loud": "yes"}, "Loud: true or false"),
                             ({"sugar": 1}, "no setting called 'sugar'"), ({"what": "coffee"}, "Grams: it needs one"),
                             ({"what": ["tea"]}, "one of tea, coffee")):
            with self.subTest(given=given), self.assertRaises(Bad) as e:
                settle(BREW, given)
            self.assertIn(words, str(e.exception))

    def test_a_setting_that_doesn_t_go_with_the_rest_is_refused_not_dropped(self):
        with self.assertRaises(Bad) as e:
            settle(BREW, {"what": "coffee", "grams": 18, "minutes": 3})
        self.assertEqual(str(e.exception), "Minutes goes with tea only")
        self.assertNotIn("minutes", settle(BREW, {"what": "coffee", "grams": 18}))

    def test_nothing_that_can_t_be_printed_gets_into_a_name(self):
        self.assertEqual(settle(BREW, {"name": "a\u202e\x00\x07b\u2028c"})["name"], "a b c")


class Jobs(unittest.TestCase):
    def setUp(self):
        panel._now.clear()

    def test_one_at_a_time_on_each_machine(self):
        first = panel.begin(Job("a", "blank", "Blanking"))
        panel.begin(Job("b", "blank"))
        with self.assertRaises(panel.Busy) as e:
            panel.begin(Job("a", "measure"))
        self.assertIs(e.exception.job, first)
        self.assertIs(panel.current("a"), first)
        panel.end(first, Reading(["Done."]))
        self.assertIsNone(panel.current("a"))
        self.assertIs(panel.last("a"), first)
        panel.begin(Job("a", "measure"))

    def test_one_that_is_nearly_done_is_waited_for(self):
        first = panel.begin(Job("a", "blank"))
        threading.Timer(0.1, lambda: panel.end(first, Reading([]))).start()
        at = time.monotonic()
        panel.begin(Job("a", "measure"), wait_s=5.0)
        self.assertLess(time.monotonic() - at, 2.0)

    def test_it_says_how_far_it_is_and_never_goes_back(self):
        job = Job("a", "blank", "Blanking", {"buffer": "TE"}, "the dashboard")
        job.at("One", 0.3)
        job.at("Two", 0.1)
        self.assertEqual((job.step, job.share), ("Two", 0.3))
        job.at("Three", 7.0)
        self.assertEqual(job.share, 1.0)
        told = job.told()
        json.dumps(told)
        self.assertEqual((told["with"], told["by"], told["over"], told["detail"]), ({"buffer": "TE"}, "the dashboard", False,
                                                                                    None))
        job.go_on()
        job.stop()
        with self.assertRaises(panel.Stopped):
            job.go_on()

    def test_over_is_never_told_without_what_came_of_it(self):
        """The page was told so once in a while, and drew an end with nothing in it, for good."""
        class Ends(Job):
            """It ends just as it is being told of."""
            @property
            def reading(self):
                was = self.__dict__.get("_reading")
                if self._ends and not self.over:
                    self._ends = False
                    panel.end(self, Reading(["Done."]))
                return was

            @reading.setter
            def reading(self, r):
                self._reading = r
        job = panel.begin(Ends("a", "blank"))
        job._ends = True
        told = job.told()
        self.assertEqual((told["over"], told["lines"]), (False, []))
        self.assertEqual((job.told()["over"], job.told()["lines"]), (True, ["Done."]))


class Slow(panel.Panel):
    """A machine that takes its time, stops when told, and can go wrong."""
    controls = (Control("wait", "Wait", "Waits.", (Field("s", "Seconds", "number", value=5, low=0, high=9),), main=True),
                Control("wipe", "Wipe", "Forgets everything.", sure="Yes, wipe it"), Control("fall", "Fall", "Goes wrong."))
    longest_s = 10.0

    def __init__(self):
        self.did = []

    def live(self, m):
        return panel.Live(chips=[("here", "")], facts=[{"title": "It", "rows": [["a", "b"]], "lines": []}])

    def do(self, m, key, control, values, job):
        self.did.append((control, values, key))
        if control == "fall":
            raise RuntimeError("a wire came off, in Room 101")
        until = time.monotonic() + values.get("s", 0)
        while time.monotonic() < until:
            job.go_on()
            job.at("Waiting", 0.5)
            time.sleep(0.01)
        return Reading(["Waited."])


class Started(Folder, quick.Case):
    def setUp(self):
        super().setUp()
        panel._now.clear()
        self.p = Slow()

    async def test_done_and_what_came_of_it(self):
        job = panel.start(self.m, self.p, "wait", {"s": 0}, by="an agent")
        self.assertTrue(await panel.over(job, 5))
        self.assertEqual((job.ok, job.stopped, job.told()["lines"]), (True, False, ["Waited."]))
        self.assertEqual(self.p.did[0][:2], ("wait", {"s": 0.0}))

    async def test_busy_is_said_with_who_asked(self):
        job = panel.start(self.m, self.p, "wait", {}, by="an agent")
        with self.assertRaises(panel.Refused) as e:
            panel.start(self.m, self.p, "wait", {})
        self.assertEqual(e.exception.words, "The NanoDrop is busy: wait, asked for by an agent.")
        self.assertTrue(e.exception.busy)
        job.stop()
        await panel.over(job, 5)
        self.assertEqual((job.ok, job.stopped, job.told()["lines"]), (False, True, ["Stopped."]))
        panel.start(self.m, self.p, "wait", {"s": 0})          # (and free again)

    async def test_one_that_asks_twice_isn_t_begun_the_first_time(self):
        with self.assertRaises(panel.Refused) as e:
            panel.start(self.m, self.p, "wipe", {})
        self.assertTrue(e.exception.again)
        self.assertEqual(self.p.did, [])
        await panel.over(panel.start(self.m, self.p, "wipe", {}, sure=True), 5)
        self.assertEqual(self.p.did[0][0], "wipe")

    async def test_a_driver_that_goes_wrong_never_keeps_its_machine(self):
        with self.assertLogs(panel.log, "ERROR"):
            job = panel.start(self.m, self.p, "fall", {})
            await panel.over(job, 5)
        told = job.told()
        self.assertFalse(told["ok"])
        self.assertIn("Something went wrong", told["lines"][0])
        self.assertNotIn("Room 101", json.dumps(told))
        self.assertIsNone(panel.current(self.m.id))

    async def test_nothing_where_puck_may_only_look_or_stands_down(self):
        with self.assertRaises(panel.Refused) as e:
            panel.start(replace(self.m, scopes=("read",)), self.p, "wait", {})
        self.assertIn("may only look at the NanoDrop", e.exception.words)
        machines.stand_down(True)
        self.addCleanup(machines.stand_down, False)
        with self.assertRaises(panel.Refused) as e:
            panel.start(self.m, self.p, "wait", {})
        self.assertIn("standing down", e.exception.words)
        self.assertEqual(self.p.did, [])

    async def test_stand_down_in_the_middle(self):
        job = panel.start(self.m, self.p, "wait", {})
        self.addCleanup(machines.stand_down, False)
        await asyncio.sleep(0.05)
        machines.stand_down(True)
        self.assertTrue(await panel.over(job, 2))
        self.assertEqual((job.stopped, job.told()["lines"]), (True, ["Stopped."]))

    async def test_a_long_wait_hears_that_it_is_called_off(self):
        """(rest(60) for the next step: nothing sets a flag for it when Puck stands down.)"""
        off, waited = threading.Event(), {}
        panel.CALLED_OFF.set(off.is_set)
        self.addCleanup(panel.CALLED_OFF.set, lambda: False)
        for how, call_off in (("called off", off.set), ("standing down", lambda: machines.stand_down(True))):
            off.clear()
            self.addCleanup(machines.stand_down, False)
            job, at = Job("a", "heat"), time.monotonic()

            def rests():
                with self.assertRaises(panel.Stopped):
                    job.rest(20)
                waited[how] = time.monotonic() - at
            going = asyncio.create_task(asyncio.to_thread(rests))
            await asyncio.sleep(0.05)
            call_off()
            await going
            self.assertLess(waited[how], 2 * panel.LOOKS_UP_S + 0.5, how)
            machines.stand_down(False)

    async def test_stopped_while_it_waits_for_the_machine_it_isn_t_begun(self):
        """Somebody's look had it just then: the lamp was flashed after "Stopping it"."""
        with panel._hold(self.m.id):
            job = panel.start(self.m, self.p, "wait", {"s": 0})
            await asyncio.sleep(0.05)
            job.stop()
        self.assertTrue(await panel.over(job, 2))
        self.assertEqual((job.stopped, self.p.did), (True, []))

    async def test_puck_ending_stops_all_of_it(self):
        other = replace(self.m, id="other", called="the other")
        machines.save(other)
        jobs = [panel.start(self.m, self.p, "wait", {}), panel.start(other, self.p, "wait", {}, by="voice")]
        await asyncio.sleep(0.05)
        await panel.let_go()
        self.assertEqual([(j.over, j.stopped) for j in jobs], [(True, True)] * 2)

        done = threading.Event()
        self.addCleanup(done.set)

        class Deaf(Slow):
            def do(self, m, key, control, values, job):
                done.wait(60)
                return Reading(["Done."])
        job = panel.start(self.m, Deaf(), "wait", {})
        await asyncio.sleep(0.1)
        with self.assertLogs(panel.log, "WARNING") as said:
            await panel.let_go(0.2)
        self.assertFalse(job.over)   # (it isn't waited for)
        self.assertIn("nanodrop: wait didn't stop in time", said.output[0])
        done.set()
        await panel.over(job, 10)

    async def test_a_look_is_never_told_of_a_machine_that_was_worked_since(self):
        asked = []

        def ask(m):
            asked.append(m.id)
            return f"look {len(asked)}"
        looks = panel.Looks(ask, every_s=60.0)
        of = lambda **kw: asyncio.to_thread(looks.of, self.m, **kw)   # noqa: E731
        self.assertEqual([await of(), await of()], ["look 1", "look 1"])
        job = panel.start(self.m, self.p, "wait", {"s": 5})
        await asyncio.sleep(0.05)
        self.assertIsNone(await of())                          # (not asked: it is doing something; and nothing old told)
        job.stop()
        await panel.over(job, 2)
        self.assertEqual([await of(), await of(), len(asked)], ["look 2", "look 2", 2])

    async def test_a_control_there_isn_t_is_refused(self):
        with self.assertRaises(Bad) as e:
            panel.start(self.m, self.p, "explode", {})
        self.assertIn("'explode'", str(e.exception))


def are_as_they_should(case: unittest.TestCase, controls, **chosen) -> None:
    """What holds for the controls of any panel. chosen: for a setting that has no value to begin with."""
    ids = [c.id for c in controls]
    case.assertEqual(len(set(ids)), len(ids))
    case.assertTrue(any(c.main for c in controls), "nothing it is there for")
    for c in controls:
        case.assertTrue(c.about.endswith("."), c.id)
        settle(c, {f.id: chosen[f.id] for f in c.fields if f.id in chosen})
        before = []
        for f in c.fields:
            case.assertIn(f.type, ("text", "number", "numbers", "choice", "switch"))
            if f.when is not None:
                field, values = f.when
                other = next(x for x in before if x.id == field)
                case.assertLessEqual(set(values), {x.id for x in other.choices}, (c.id, f.id))
            before.append(f)


class EveryPanel(unittest.TestCase):
    def test_each_can_be_drawn_and_takes_its_own_settings(self):
        found = [k for k in kinds.known_kinds().values() if k.has_panel]
        self.assertIn("nanodrop", [k.id for k in found])
        for k in found:
            p = kinds.panel_of(k.id)
            m = Machine(id="x", called="the thing", kind=k.id, address="local")
            with self.subTest(kind=k.id):
                json.dumps(panel.described(m, p))
                if type(p).asks is panel.Panel.asks:   # (one that asks its machine what it can do: test_puckos.py does, a real one)
                    are_as_they_should(self, p.controls)


class NanoDrop(Folder, quick.Case):
    """Everything its tab can ask of it."""

    def setUp(self):
        super().setUp()
        panel._now.clear()
        self.fake = FakeND(ng_ul=100.0)
        p = mock.patch.object(nanodrop.NANODROP, "_link", lambda m: self.fake)
        p.start()
        self.addCleanup(p.stop)

    async def do(self, control, **given):
        job = panel.start(self.m, nanodrop_panel.PANEL, control, given)
        self.assertTrue(await panel.over(job, 60))
        self.assertEqual((self.fake.lamp, self.fake.magnet, self.fake.reads_lit), (False, False, 0), "left as it should be")
        json.dumps(job.told(), allow_nan=False)
        return job

    async def blanked(self, **given):
        self.fake.on_sample = False
        job = await self.do("blank", **given)
        self.assertTrue(job.ok, job.told()["lines"])
        self.fake.on_sample = True

    def kept(self):
        folder = machines.machines_file().with_name("instruments") / "nanodrop"
        return sorted(folder.glob("[0-9]*/*/*.json"))

    async def test_a_named_sample_is_said_written_and_kept_with_its_name(self):
        await self.blanked(buffer="TE")
        job = await self.do("measure", sample="phiX prep 3")
        d = job.told()["detail"]
        self.assertEqual((d["title"], d["unit"]), ("dsDNA · phiX prep 3", "ng/µL"))
        self.assertAlmostEqual(float(d["value"]), 100.0, delta=3.0)
        self.assertEqual([r[0] for r in d["rows"]][:3], ["260/280", "260/230", "A260"])
        self.assertEqual((d["curve"]["x0"], len(d["curve"]["y"])), (220, 131))
        summary = json.loads(self.kept()[0].read_text())
        self.assertEqual((summary["sample"], summary["buffer"]), ("phiX prep 3", "TE"))
        machine, day, stem = d["reading"].split("/")
        self.assertEqual((machine, stem), ("nanodrop", self.kept()[0].stem))
        self.assertIn("The NanoDrop, phiX prep 3, dsDNA:", notebook.last_entry()[1])
        self.assertIn("(TE)", notebook.last_entry()[1])
        self.assertEqual(self.fake.flashed, 2 * 5 * 3)      # (a blank at both paths and one reading: 30 flashes)

    async def test_with_the_arm_up_nothing_is_flashed(self):
        """The lamp can't be replaced, and a flash with the arm up lights the room."""
        self.fake.room = 4000.0
        for control in ("blank",):
            job = await self.do(control)
            told = job.told()
            self.assertFalse(told["ok"])
            self.assertIn("The arm looks up", told["lines"][0])
            self.assertEqual(self.fake.flashed, 0)
            self.assertEqual(told["detail"]["again"]["with"], {"anyway": True})
        self.assertTrue((await self.do("blank", anyway=True)).ok)
        flashed = self.fake.flashed
        self.assertGreater(flashed, 0)
        for control in ("measure", "clean"):
            self.assertIn("The arm looks up", (await self.do(control)).told()["lines"][0])
        self.assertEqual(self.fake.flashed, flashed)

    async def test_with_the_arm_down_it_is_never_taken_for_up(self):
        for seed in range(12):
            self.fake.rng = np.random.default_rng(seed)
            nd = nanodrop.ND1000(self.fake)
            nd.setup()
            self.assertLess(nd.room_light(), nanodrop.ROOM_COUNTS / 3)

    async def out_loud(self, what="blank", doing=None):
        with mock.patch.object(machines, "ACT_GRACE_S", 0):
            return [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text=what),
                                                    **({"doing": doing} if doing else {}))]

    async def test_out_loud_a_bright_room_is_no_arm_that_is_up(self):
        """Nobody can say "flash it anyway" there, so a lamp beside the instrument mustn't stand in the way: its own light
        is seen, so the arm is down on something."""
        self.fake.room = 4000.0
        said = await self.out_loud()
        self.assertIn("say measure", said[1])
        self.assertEqual(self.fake.flashed, 20)
        self.assertEqual(panel.last("nanodrop").by, "voice")

    async def test_out_loud_with_the_arm_up_it_stops_at_the_first_scan(self):
        """The room's light, and none of the lamp's: it flashed 25 times into the room before it said so."""
        self.fake.room, self.fake.lamp_scale = 4000.0, 0.0
        said = await self.out_loud()
        self.assertRegex(said[1], r"^The arm looks up: \d+ counts of the room's light with the lamp out, and none of the lamp's "
                                  r"with it lit\. I stopped after 2 flashes\. Lower it onto the drop, and ask again\.$")
        self.assertEqual(self.fake.flashed, 2)
        self.assertIsNone((panel.last("nanodrop").reading.detail or {}).get("again"))      # (a button nobody has out loud)

    async def after_scans(self, n, do):
        """do(), as soon as so many of its scans are in."""
        inner, had = type(self.fake).run, [0]

        def run(steps):
            got = inner(self.fake, steps)
            had[0] += 1
            if had[0] == n:
                do()
            return got
        self.fake.run = run

    async def test_lifted_in_the_middle_nothing_more_is_flashed(self):
        for control, given in (("blank", {}), ("measure", {}), ("clean", {})):
            with self.subTest(control=control):
                self.fake.room = 0.0
                if control != "blank":
                    await self.blanked()
                was = self.fake.flashed
                await self.after_scans(2, lambda: setattr(self.fake, "room", 4000.0))
                job = await self.do(control, **given)
                del self.fake.run
                self.assertRegex(job.told()["lines"][0], r"^The arm looks up: .* I stopped after 6 flashes\.")
                self.assertEqual(self.fake.flashed - was, 6)      # (the scan it was lifted before, and none after it)
                self.assertEqual(job.told()["detail"]["again"]["with"], {"anyway": True})
        self.assertEqual(self.kept(), [])

    async def test_stand_down_in_the_middle_puts_it_out(self):
        self.addCleanup(machines.stand_down, False)
        for ask in (lambda: self.do("blank"), self.out_loud):
            machines.stand_down(False)
            was = self.fake.flashed
            await self.after_scans(1, lambda: machines.stand_down(True))
            await ask()
            del self.fake.run
            job = panel.last("nanodrop")
            self.assertEqual((job.stopped, job.told()["lines"]), (True, ["Stopped, and nothing was kept."]))
            self.assertEqual((self.fake.flashed - was, self.fake.lamp, self.fake.magnet), (2, False, False))
        self.assertIsNone(nanodrop.NANODROP._last_blank(self.m))

    async def test_a_tap_in_the_middle_of_what_was_asked_for_out_loud(self):
        """It was "Okay.", and the lamp flashed to the end of the blank that had been tapped away."""
        acts = []
        await self.after_scans(1, lambda: acts[0]._stopped.set())      # (as Act.stop does, on the loop)
        said = await self.out_loud(doing=acts.append)
        self.assertEqual((said[-1], self.fake.flashed), ("Stopped, and nothing was kept.", 2))
        self.assertEqual((self.fake.lamp, self.fake.magnet), (False, False))

    async def test_a_tap_on_something_else_leaves_the_page_s_own(self):
        job = panel.start(self.m, nanodrop_panel.PANEL, "blank", {})
        acts = []
        with mock.patch.object(panel, "begin", side_effect=panel.Busy(job)):
            said = await self.out_loud(doing=acts.append)
        self.assertEqual(said[-1], "The NanoDrop is busy: blank, asked for by the dashboard.")
        acts[0].stop()
        self.assertTrue(await panel.over(job, 60))
        self.assertTrue(job.ok, job.told()["lines"])

    async def test_a_spoken_stop_has_it_stopped_and_says_what_came_of_it(self):
        begun = threading.Event()
        await self.after_scans(1, lambda: (begun.set(), time.sleep(0.1)))
        going = asyncio.create_task(self.out_loud())
        await asyncio.to_thread(begun.wait, 10)
        self.assertEqual([x async for x in machines.stop_jobs("voice")], ["Stopped, and nothing was kept."])
        await going
        self.assertEqual(self.fake.flashed, 2)
        del self.fake.run
        begun.clear()
        job = panel.start(self.m, nanodrop_panel.PANEL, "blank", {})       # (and what the page asked for is its own)
        self.assertEqual([x async for x in machines.stop_jobs("voice")], [])
        await panel.over(job, 60)
        self.assertTrue(job.ok)

    async def test_stopped_in_the_middle_it_is_left_safe_and_nothing_is_kept(self):
        await self.blanked()
        flashed, was = self.fake.flashed, notebook.last_entry()
        job = panel.start(self.m, nanodrop_panel.PANEL, "measure", {})
        inner = self.fake.run

        def run(steps):
            got = inner(steps)
            job.stop()
            return got

        self.fake.run = run
        await panel.over(job, 30)
        told = job.told()
        self.assertEqual((told["ok"], told["stopped"], told["lines"]), (False, True, ["Stopped, and nothing was kept."]))
        self.assertEqual((self.fake.lamp, self.fake.magnet), (False, False))
        self.assertEqual(self.fake.flashed - flashed, 2)      # (the one scan it was in)
        self.assertEqual((self.kept(), notebook.last_entry()), ([], was))

    async def said(self, words):
        cmd = commands.parse(words)
        self.assertIsNotNone(cmd, words)
        return [line async for line in machines.speak(cmd)]

    async def test_stopped_out_loud_by_its_name(self):
        """"Stop the NanoDrop" went to the language model, which can stop nothing, and the lamp flashed on. Whoever asked
        for it: here the page did. What another machine is doing goes on."""
        begun, other = threading.Event(), panel.begin(Job("block", "heat", "Heat"))
        self.addCleanup(panel.end, other, Reading([]))
        for words in ("Stop the NanoDrop.", "Can you stop the NanoDrop please?", "Cancel what the NanoDrop is doing.",
                      "NanoDrop, stop!", "Stop measuring.", "Stop the blank on the NanoDrop.", "Abort the measurement."):
            with self.subTest(words=words):
                begun.clear()
                await self.after_scans(1, lambda: (begun.set(), time.sleep(0.05)))
                job = panel.start(self.m, nanodrop_panel.PANEL, "blank", {})
                await asyncio.to_thread(begun.wait, 10)
                self.assertEqual(await self.said(words), ["The NanoDrop has stopped."])
                self.assertEqual((job.stopped, self.fake.lamp, self.fake.magnet), (True, False, False))
        del self.fake.run
        flashed = self.fake.flashed
        self.assertEqual(await self.said("Stop the NanoDrop."),
                         ["I'm not doing anything on the NanoDrop just now, so there's nothing to stop."])
        self.assertEqual((self.fake.flashed, other.stopping), (flashed, False))

    async def test_stop_everything_is_stand_down_while_something_is_going_on(self):
        self.addCleanup(machines.stand_down, False)
        self.assertIsNone(machines.parse("Stop everything!"))        # (with nothing on, it isn't about the machines)
        begun = threading.Event()
        await self.after_scans(1, lambda: (begun.set(), time.sleep(0.05)))
        job = panel.start(self.m, nanodrop_panel.PANEL, "blank", {})
        await asyncio.to_thread(begun.wait, 10)
        said = await self.said("Stop everything!")
        self.assertIn("Standing down.", said[0])
        self.assertEqual((said[1:], job.stopped, machines.standing_down()), (["The NanoDrop has stopped."], True, True))
        machines.stand_down(False)
        for words in ("Stop the machines.", "Stop all of my machines!", "Stop all machines."):
            self.assertEqual(machines.parse(words), commands.Command("stand_down"), words)

    async def test_what_is_no_machine_s_stays_what_it_was(self):
        for words in ("Stop.", "Stop it.", "Never mind.", "Stop talking.", "Stop the timer.", "Cancel the timer."):
            self.assertNotIn((commands.parse(words) or commands.Command("")).kind, ("machine_act", "stand_down"), words)
        for words in ("Stop reading.", "What stops the NanoDrop from working?", "How do I stop the NanoDrop from drifting?",
                      "Stop the reaction with the NanoDrop sample in it after five minutes."):
            self.assertIsNone(machines.parse(words), words)
        # To a ringing timer they called so, it is the timer; with the NanoDrop at work, it is that
        stop = commands.parse("Stop the NanoDrop.")
        self.assertTrue(commands.stops_no_print(stop))
        other = panel.begin(Job("block", "heat"))
        self.assertTrue(commands.stops_no_print(stop))
        panel.end(other, Reading([]))
        job = panel.begin(Job("nanodrop", "blank"))
        self.assertFalse(commands.stops_no_print(stop))
        panel.end(job, Reading([]))

    async def test_stopped_while_it_tries_again_it_isn_t_flashed_for_that(self):
        """A scan that went wrong is done once more, and Stop was only heeded between two that went right."""
        inner = type(self.fake).run
        job = panel.start(self.m, nanodrop_panel.PANEL, "blank", {})

        def run(steps):
            inner(self.fake, steps)
            job.stop()
            raise usb.Timeout("no answer in time")
        self.fake.run = run
        self.assertTrue(await panel.over(job, 60))
        self.assertEqual((job.stopped, self.fake.flashed), (True, 2))
        self.assertEqual((self.fake.lamp, self.fake.magnet), (False, False))

    async def test_busy_for_the_page_is_busy_out_loud_and_the_other_way_round(self):
        job = panel.begin(Job("nanodrop", "blank", "Blanking"))
        with mock.patch.object(machines, "ACT_GRACE_S", 0):
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="measure"))]
        self.assertIn("The NanoDrop is busy: ", said[-1])
        with self.assertRaises(panel.Refused) as e:
            panel.start(self.m, nanodrop_panel.PANEL, "blank", {})
        self.assertEqual(e.exception.words, "The NanoDrop is busy: blanking, asked for by voice.")
        panel.end(job, Reading([]))

    async def test_it_is_shown_as_it_comes(self):
        await self.blanked()
        seen = []
        inner = panel.Job.at

        def at(job, step, share):
            inner(job, step, share)
            seen.append((step, round(job.share, 2), job.so_far and len(job.so_far["curve"]["y"])))

        with mock.patch.object(panel.Job, "at", at):
            await self.do("measure")
        steps = [s for s, *_ in seen]
        self.assertEqual(steps[:3], ["Waking it", "Looking whether the arm is down", "Pressing the arm down"])
        self.assertIn("Reading at 1 mm: scan 5 of 5", steps)
        shares = [x for _, x, _ in seen]
        self.assertEqual(shares, sorted(shares))
        self.assertEqual(seen[-1][2], 131)

    async def test_a_picture_that_can_t_be_drawn_costs_no_reading(self):
        await self.blanked()
        with mock.patch.object(nanodrop._NanoDrop, "_curve_so_far",
                               lambda *a: mock.Mock(side_effect=ZeroDivisionError)), \
                self.assertLogs(nanodrop.log, "ERROR"):
            self.assertTrue((await self.do("measure")).ok)

    # -- the other ways of reading it --

    async def test_a_protein_by_its_absorbance_at_280(self):
        """BSA, 2 mg/mL: A280 1.34 over 10 mm, and a little less than 0.6 of that at 260."""
        await self.blanked()
        self.fake.shape = lambda nm: 1.34 * np.exp(-((nm - 280) / 16) ** 2) + 3.0 * np.exp(-((nm - 215) / 12) ** 2)
        d = (await self.do("measure", what="protein", protein="bsa", sample="BSA")).told()
        self.assertEqual((d["detail"]["title"], d["detail"]["unit"]), ("protein (BSA) · BSA", "mg/mL"))
        self.assertAlmostEqual(float(d["detail"]["value"]), 2.0, delta=0.12)
        self.assertAlmostEqual(float((await self.do("measure", what="protein", protein="own", e1=13.4)).told()
                                     ["detail"]["value"]), 1.0, delta=0.07)
        self.assertAlmostEqual(float((await self.do("measure", what="protein")).told()["detail"]["value"]), 1.34, delta=0.09)
        s = json.loads(self.kept()[0].read_text())
        self.assertEqual((s["kind"], s["label"], s["unit"], s["base_nm"]), ("protein", "protein (BSA)", "mg/mL", 340.0))
        self.assertIn("mg/mL", notebook.last_entry()[1])

    async def test_a_strong_protein_is_read_at_the_short_path(self):
        await self.blanked()
        self.fake.shape = lambda nm: 40.0 * np.exp(-((nm - 280) / 16) ** 2)
        told = (await self.do("measure", what="protein")).told()
        self.assertEqual(dict(told["detail"]["rows"])["read at"], "0.20 mm")
        self.assertAlmostEqual(float(told["detail"]["value"]), 40.0, delta=3.0)

    async def test_water_as_a_protein_or_a_culture_is_nothing_measurable(self):
        await self.blanked()
        self.fake.shape = lambda nm: np.zeros_like(nm)
        for what in ("protein", "cells"):
            line = (await self.do("measure", what=what)).told()["lines"][0]
            self.assertRegex(line, r"^Nothing measurable: under \d\.\d\d ")

    async def test_a_culture_by_the_light_it_scatters(self):
        await self.blanked(buffer="LB")
        self.fake.shape = lambda nm: 2.5 * (600.0 / nm) ** 2
        was = self.fake.flashed
        told = (await self.do("measure", what="cells", sample="E. coli, 3 h")).told()
        self.assertEqual(told["detail"]["unit"], "OD600")
        self.assertAlmostEqual(float(told["detail"]["value"]), 2.5, delta=0.25)
        self.assertIn("give or take", told["lines"][0])
        self.assertEqual(self.fake.flashed - was, 10)          # (1 mm alone, however much it takes at 260)
        # (as it was read, with nothing taken off it for 340 nm: a culture scatters more there, and it came out as -0.5)
        self.assertAlmostEqual(json.loads(self.kept()[0].read_text())["a600_1mm"], 0.25, delta=0.025)
        self.assertIn("(LB)", notebook.last_entry()[1])

    async def test_any_wavelengths_and_none_where_the_detector_is_full(self):
        await self.blanked()
        self.fake.shape = lambda nm: 5.0 * np.exp(-((nm - 550) / 18) ** 2) + 1.0
        told = (await self.do("measure", what="uvvis", at="550, 484, 400", base="lowest")).told()
        rows = dict(told["detail"]["rows"])
        self.assertEqual(rows["A484"], "too bright")
        self.assertAlmostEqual(float(rows["A550"]), 5.0, delta=0.3)
        self.assertAlmostEqual(float(rows["A400"]), 0.0, delta=0.15)
        self.assertTrue(540 <= int(rows["peaks"].split()[0]) <= 560, rows["peaks"])
        self.assertEqual((told["detail"]["curve"]["x0"], len(told["detail"]["curve"]["y"])), (220, 531))
        with_none = dict((await self.do("measure", what="uvvis", at="550")).told()["detail"]["rows"])
        self.assertAlmostEqual(float(with_none["A550"]), 6.0, delta=0.3)
        s = json.loads(self.kept()[0].read_text())
        self.assertIsNone(s["at_10mm"]["484"])
        self.assertTrue(any(lo <= 850 <= hi for lo, hi in s["too_bright"]) or s["too_bright"], s["too_bright"])

    async def test_a_factor_of_their_own(self):
        await self.blanked()
        d = (await self.do("measure", what="other", factor=37)).told()["detail"]
        self.assertAlmostEqual(float(d["value"]), 74.0, delta=3.0)
        self.assertEqual(dict(d["rows"])["ng/µL for an A260 of 1"], "37")
        with self.assertRaises(Bad):
            panel.start(self.m, nanodrop_panel.PANEL, "measure", {"what": "other", "factor": 500})
        with self.assertRaises(Bad):
            panel.start(self.m, nanodrop_panel.PANEL, "measure", {"what": "rna", "factor": 37})

    async def test_one_path_alone_costs_half_the_flashes(self):
        await self.blanked()
        self.fake.ng_ul = 400.0
        costs = {}
        for path, said in (("auto", "1 mm"), ("1mm", "1 mm"), ("short", "0.20 mm")):
            was = self.fake.flashed
            d = (await self.do("measure", path=path)).told()["detail"]
            costs[path] = self.fake.flashed - was
            self.assertEqual(dict(d["rows"])["read at"], said)
            self.assertAlmostEqual(float(d["value"]), 400.0, delta=25.0)
        self.assertEqual(costs, {"auto": 20, "1mm": 10, "short": 10})

    async def test_ten_ratios_are_enough(self):
        """The second path was read only to measure it once more, for as long as the instrument lasts: twice the flashes of
        every sample the first one reads well. (A strong one is still read at both.)"""
        await self.blanked()
        for had, ng_ul, flashes, read_at in ((0, 400.0, 20, "1 mm"), (9, 400.0, 20, "1 mm"), (10, 400.0, 10, "1 mm"),
                                             (10, 900.0, 20, "0.20 mm"), (25, 40.0, 10, "1 mm")):
            with self.subTest(had=had, ng_ul=ng_ul):
                path = nanodrop.NANODROP.ratios_file(self.m)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"ratios": [5.0] * had}))
                self.assertEqual(len(nanodrop.NANODROP.ratios(self.m)), had)
                self.fake.ng_ul, was = ng_ul, self.fake.flashed
                d = (await self.do("measure")).told()["detail"]
                self.assertEqual((self.fake.flashed - was, dict(d["rows"])["read at"]), (flashes, read_at))
                self.assertAlmostEqual(float(d["value"]) / ng_ul, 1.0, delta=0.06)

    async def test_no_more_flashes_than_its_words_say(self):
        """Told beside every button, and a lamp that can't be replaced is what they are counted for. (15 of them were 50.)"""
        about = {c.id: c.about for c in nanodrop_panel.CONTROLS}
        blank, dim = map(int, re.search(r"with (\d+) flashes of the lamp \(up to (\d+) ", about["blank"]).groups())
        one, one_dim = map(int, re.search(r": (\d+) flashes of the lamp \((\d+) once it is dim\)", about["measure"]).groups())
        clean, clean_dim = map(int, re.search(r"(\d+) flashes \((\d+) once the lamp is dim\)", about["clean"]).groups())
        self.assertRegex(about["measure"], "as many again where the short path is read as well")
        for scale, costs in ((1.0, (blank, one, clean)), (0.6, (dim, one_dim, clean_dim)), (0.4, (dim, one_dim, clean_dim))):
            with self.subTest(scale=scale):
                self.fake.lamp_scale, spent = scale, []
                for control, given in (("blank", {}), ("measure", {"path": "1mm"}), ("clean", {})):
                    self.fake.on_sample, was = control == "measure", self.fake.flashed
                    self.assertTrue((await self.do(control, **given)).ok)
                    spent.append(self.fake.flashed - was)
                self.assertLessEqual(spent[0], costs[0])
                self.assertEqual(spent[1:], list(costs[1:]))
        self.assertEqual((blank, spent[0]), (20, dim), "what the brightest and the dimmest cost is what is said")

    async def test_a_drop_that_breaks_gives_no_number(self):
        """No light any more, in a room that is dark: a culture of OD 2.5 was one of 9.5, out of the mean of all five."""
        for what, given, true, shape in (
                ("cells", {}, 2.5, lambda nm: 2.5 * (600.0 / nm) ** 1.5),
                ("uvvis", {"at": "555"}, 1.0, lambda nm: np.exp(-((nm - 555) / 20) ** 2)),
                ("protein", {}, 1.0, lambda nm: np.exp(-((nm - 280) / 16) ** 2)), ("dsdna", {"path": "1mm"}, 100.0, None)):
            for after in (1, 2, 3):
                with self.subTest(what=what, after=after):
                    self.fake.lamp_scale = 1.0
                    await self.blanked()
                    self.fake.shape = shape
                    had, inner = len(self.kept()), type(self.fake).run
                    left = [after]

                    def run(steps):
                        self.fake.lamp_scale = 1.0 if left[0] > 0 else 0.0
                        left[0] -= 1
                        return inner(self.fake, steps)
                    self.fake.run = run
                    job = await self.do("measure", what=what, **given)
                    del self.fake.run
                    if after == 3:   # (three alike are a reading, as they always were)
                        d = job.told()["detail"]
                        got = float(d["value"]) if d["value"] else float(dict(d["rows"])["A555"])
                        self.assertAlmostEqual(got / true, 1.0, delta=0.12)
                        continue
                    self.assertFalse(job.ok, job.told()["lines"])
                    self.assertIn("Did the drop break, or was the arm lifted?", job.told()["lines"][0])
                    self.assertEqual(len(self.kept()), had)

    async def test_a_lamp_that_won_t_go_out_is_said_first(self):
        """Four lines are said out loud, and of a reading with a note it was the fifth: nobody heard it."""
        await self.blanked()
        self.fake.ng_ul = 100.0
        real = nanodrop.ND1000.close

        def close(nd):
            real(nd)
            nd.out = False
        with mock.patch.object(nanodrop.ND1000, "close", close):
            told = (await self.do("measure", what="protein")).told()       # (DNA as a protein: with a note)
        self.assertTrue(told["ok"])
        for lines in (told["lines"], told["detail"].get("lines") or told["lines"]):
            self.assertEqual(lines[0], "Its lamp is still lit, and it won't go out: unplug its power for a moment.")
        self.assertGreater(len(told["lines"]), 1)

    # -- plugged into Puck's own machine --

    async def test_there_its_usb_isn_t_looked_at_while_it_flashes(self):
        """The tab asked it for its name every three seconds, in the middle of a scan."""
        here, looks = replace(self.m, address="local"), []
        machines.save(here)

        def plugged_in(ids):
            looks.append(panel.current(self.m.id))
            return [{"serial": "", "usb": ids[0]}]
        with mock.patch.object(nanodrop, "plugged_in", plugged_in):
            self.assertEqual(nanodrop.NANODROP.reached(here), (None, ""))
            await self.after_scans(3, lambda: self.assertEqual(nanodrop.NANODROP.reached(here), (None, "")))
            job = panel.start(here, nanodrop_panel.PANEL, "blank", {})
            self.assertTrue(await panel.over(job, 60))
        self.assertTrue(job.ok, job.told()["lines"])
        self.assertEqual(looks, [None])

    async def test_there_each_time_it_is_lit_is_counted_once(self):
        """(A stick counts for itself.) The lamp's hours were right, and the number of flashes worked out from them."""
        here = replace(self.m, address="local")
        machines.save(here)
        job = panel.start(here, nanodrop_panel.PANEL, "blank", {})
        self.assertTrue(await panel.over(job, 60))
        record = nanodrop.lamp_record(here)
        self.assertEqual((record["times"], len(self.fake.burns), self.fake.flashed), (10, 10, 20))
        self.assertAlmostEqual(record["total_s"], 0.24, places=3)
        self.assertEqual(nanodrop.flashes_for(record["total_s"], record["times"]), 20)
        words = nanodrop_panel.PANEL._lamp(here, None)["lines"][0]
        self.assertNotIn("the stick", words)
        self.assertIn("the stick puts it out", nanodrop_panel.PANEL._lamp(self.m, None)["lines"][0])

    # -- the rest of its tab --

    async def test_a_look_lights_nothing_and_says_what_it_is(self):
        job = await self.do("look")
        self.assertEqual(self.fake.burns, [])
        self.assertIn("dark in there", job.told()["lines"][0])
        self.assertIn("Its lamp is out.", job.told()["lines"])
        self.assertEqual(self.fake.integration_ms, nanodrop.EXPOSE_MS)     # (left as every act leaves it)
        about = nanodrop.NANODROP.about(self.m)
        self.assertNotIn(SERIAL, json.dumps(about) + json.dumps(job.told()))
        self.assertEqual(about["grating_filter_slit"], "01 000 025")
        self.fake.room = 4000.0
        self.assertIn("the arm is up", (await self.do("look")).told()["lines"][0])

    async def test_pressing_the_arm_lights_nothing(self):
        self.assertTrue((await self.do("press")).ok)
        self.assertEqual(self.fake.burns, [])
        self.assertIn(b"\x0f\xff", self.fake.told)

    async def test_how_its_lamp_wears_is_kept_with_every_blank(self):
        for scale in (1.0, 0.9, 0.6):
            self.fake.lamp_scale = scale
            await self.blanked()
        history = nanodrop.NANODROP.blank_history(self.m)
        first = [b["first"][0] for b in history]
        self.assertEqual(len(first), 3)
        # (the dimmest was flashed more often in the end: what is kept is what the same flashes gave)
        self.assertAlmostEqual(first[1] / first[0], 0.9, delta=0.04)
        self.assertAlmostEqual(first[2] / first[0], 0.6, delta=0.04)
        with open(nanodrop.NANODROP.blanks_file(self.m), "a") as f:
            f.write('{"at": 17')            # (the box lost its power in the middle of one)
        self.assertEqual(len(nanodrop.NANODROP.blank_history(self.m)), 3)
        with mock.patch.object(nanodrop.NANODROP, "reached", lambda m: ({"lit": 0}, "")):
            live = await asyncio.to_thread(nanodrop_panel.PANEL.live, self.m)
        lamp = live.facts[0]
        self.assertEqual(len(lamp["dots"]["y"]), 3)
        self.assertIn(["beside the first blank kept", "60%"], [[a, b] for a, b in lamp["rows"]])

    async def test_how_it_is(self):
        def live():
            with mock.patch.object(nanodrop.NANODROP, "reached", lambda m: self.is_):
                got = nanodrop_panel.PANEL.live(self.m)
            json.dumps(panel.shown(got), allow_nan=False)
            return got

        self.is_ = ({"lit": 0, "stuck": False}, "")
        got = live()
        self.assertEqual(got.why_not, {"measure": "Blank it first.", "clean": "Blank it first."})
        self.assertIn(("not blanked yet", "warn"), got.chips)
        self.assertIn(("lamp out", ""), got.chips)
        await self.blanked(buffer="SM")
        got = live()
        self.assertEqual((got.why_not, got.here, got.trouble), ({}, True, ""))
        self.assertTrue(any(w.startswith("blanked on SM, good for") for w, _ in got.chips), got.chips)
        b = nanodrop.Blanks.load(nanodrop.NANODROP.blank_file(self.m))
        b.released.at = b.magnet.at = time.time() - nanodrop.BLANK_FOR_S - 5
        b.save(nanodrop.NANODROP.blank_file(self.m))
        self.assertIn(("the last blank is too old", "warn"), live().chips)
        self.is_ = ({"lit": 1, "stuck": True}, "")
        self.assertEqual(live().trouble, nanodrop.LAMP_ALERT)
        self.is_ = (None, "I can't see the NanoDrop: the bench stick isn't connected.")
        got = live()
        self.assertEqual((got.here, got.chips[0]), (False, ("not reached", "bad")))

    async def test_a_blank_from_the_release_before_still_measures(self):
        """1.30.0 kept no list of the pixels that were full, nor how bright the lamp was, nor the buffer."""
        await self.blanked()
        path = nanodrop.NANODROP.blank_file(self.m)
        with np.load(path) as f:
            old = {k: f[k] for k in f if k not in ("first", "buffer", "full_r", "full_m")}
        np.savez(path, **old)
        d = (await self.do("measure", what="uvvis", at="484 260")).told()["detail"]
        self.assertEqual(dict(d["rows"])["A484"], "too bright")
        self.assertAlmostEqual(float(dict(d["rows"])["A260"]), 2.0, delta=0.1)


class InAConversation(conversations.OnAWatch):
    """A blank asked for out loud, on the watch, and what stops it once its lamp has begun to flash."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        panel._now.clear()
        self.fake, self.begun = FakeND(ng_ul=100.0), threading.Event()
        self.m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="stick:bench",
                         scopes=("read", "act"), extra={"usb": "2457:1002"})
        machines.save(self.m)

        def run(steps):
            got = type(self.fake).run(self.fake, steps)
            self.begun.set()
            time.sleep(0.3)               # (as long as the real one takes. With 0.04 it had flashed to its end on a busy computer)
            return got
        self.fake.run = run
        for where, what, value in ((nanodrop.NANODROP, "_link", lambda m: self.fake), (nanodrop, "SETTLE_S", 0.0),
                                   (nanodrop, "PRESS_S", 0.0), (nanodrop, "DRAW_S", 0.0), (machines, "ACT_GRACE_S", 0.0)):
            p = mock.patch.object(where, what, value)
            p.start()
            self.addCleanup(p.stop)

    async def flashing(self, watch) -> "panel.Job":
        self.begun.clear()
        watch.hears("Blank the NanoDrop.")
        await watch.until("Blanking the NanoDrop")
        await watch.until(self.begun.is_set)
        return panel.current("nanodrop")

    async def test_a_tap_puts_it_out(self):
        """(Puck doesn't listen while it answers, and this answer is ten seconds long: the tap is their only "stop".)"""
        job = await self.flashing(self.watch)
        await self.watch.tap()
        self.assertTrue(await panel.over(job, 10))
        self.assertEqual((job.stopped, self.fake.lamp, self.fake.magnet), (True, False, False))
        self.assertLess(self.fake.flashed, 20)
        self.assertIsNone(nanodrop.NANODROP._last_blank(self.m))
        await asyncio.sleep(0.2)
        self.assertEqual(self.watch.said, "Blanking the NanoDrop.")

    async def test_a_spoken_stop_once_they_look_again(self):
        """It goes on when the wrist goes down; and then "stop" was "Okay.", and it flashed to its end."""
        for how in ("Stop.", "Stop it.", "Stop the NanoDrop."):
            with self.subTest(how=how):
                was = self.fake.flashed
                job = await self.flashing(conversations.Watch(self.ctx))
                await self.ctx.live_sessions[self.watch.device_id].tap("out of sight")
                watch = conversations.Watch(self.ctx)
                self.assertEqual(await watch.ask(how), "Stopped, and nothing was kept.")
                self.assertTrue(job.stopped)
                self.assertLess(self.fake.flashed - was, 20)
                self.assertEqual((self.fake.lamp, self.fake.magnet), (False, False))

    async def test_looking_away_stops_nothing(self):
        """The wrist goes down as they lower the arm: the blank they asked for is wanted all the same."""
        for reason in session_mod.LOOKED_AWAY:
            with self.subTest(reason=reason):
                watch = conversations.Watch(self.ctx)
                job = await self.flashing(watch)
                await watch.tap(reason)
                self.assertTrue(await panel.over(job, 10))
                self.assertTrue(job.ok, job.told()["lines"])

    async def test_a_stop_in_a_conversation_is_not_for_what_the_page_does(self):
        job = panel.start(self.m, nanodrop_panel.PANEL, "blank", {})
        await self.watch.until(self.begun.is_set)
        self.assertEqual(await self.watch.ask("Stop."), "Okay.")
        self.assertTrue(await panel.over(job, 10))
        self.assertTrue(job.ok, job.told()["lines"])


class Sums(unittest.TestCase):
    """What the assays say of a spectrum that is known."""

    def test_peaks_are_found_and_noise_isn_t_one(self):
        x = np.arange(220, 751, dtype=float)
        y = 2 * np.exp(-((x - 280) / 12) ** 2) + 1.2 * np.exp(-((x - 555) / 20) ** 2)
        self.assertEqual(assays.peaks_of(x, y), [280.0, 555.0])
        for seed in range(20):
            with self.subTest(seed=seed):
                rng = np.random.default_rng(seed)
                found = assays.peaks_of(x, y + rng.normal(0, 0.008, len(x)))
                self.assertEqual(len(found), 2, found)
                self.assertTrue(abs(found[0] - 280) <= 5 and abs(found[1] - 555) <= 7, found)
                self.assertEqual(assays.peaks_of(x, rng.normal(0, 0.008, len(x))), [])
                # Where the lamp is dim, single points of plain water are that far apart: it had four "peaks"
                dim = 0.04 * np.exp(-((x - 230) / 12) ** 2) + 0.05 * np.exp(-((x - 745) / 30) ** 2) + 0.004
                self.assertEqual(assays.peaks_of(x, rng.normal(0, 1, len(x)) * dim), [])
        self.assertEqual(assays.peaks_of(x[:40], y[40:80]), [])       # (too short to say what stands out in it)
        self.assertEqual(assays.peaks_of(x[:1], y[:1]), [])

    def test_a_number_isn_t_given_where_most_of_it_can_t_be_read(self):
        nm = np.arange(400, 500, 0.33)
        a, good = np.ones_like(nm), np.abs(nm - 484) > 3
        self.assertIsNone(assays.value_at(nm, a, good, 484.0, 1.0))
        self.assertEqual(assays.value_at(nm, a, good, 470.0, 1.0), 1.0)
        self.assertIsNone(assays.value_at(nm, a, good, 900.0, 1.0))

    def test_amounts_never_say_minus_nothing(self):
        r = assays.Spectral("protein", "protein", -0.001, "mg/mL", {}, [], (220, 1), [])
        self.assertEqual(assays.amount(r), "0.00")

    def test_a_protein_that_takes_much_more_light_than_most_isn_t_nothing(self):
        """E1% 200: 0.01 mg/mL is an A280 of 0.2, which reads well, and it was "0.01", as 0.014 was."""
        nm = np.arange(200, 760, 0.33)

        def of(mg_ml, e1=200.0):
            a = mg_ml * e1 / 10 / 10 * np.exp(-((nm - 280) / 16) ** 2)       # (over 1 mm)
            return assays.protein(nm, a, np.ones_like(nm, bool), "own", e1, 1.0, window=1.0, too_strong=1.5)
        self.assertEqual([assays.amount(of(v)) for v in (0.014, 0.008, 0.25)], ["0.014", "0.008", "0.25"])
        self.assertEqual(assays.said(of(0.014))[0], "0.014 milligrams per milliliter of protein (E1% 200).")
        self.assertEqual(assays.said(of(0.001))[0], "Nothing measurable: under 0.003 milligrams per milliliter.")
        self.assertEqual(assays.said(of(0.03, 6.7))[0], "Nothing measurable: under 0.10 milligrams per milliliter.")

    def test_a_baseline_where_nothing_gets_through_is_no_baseline(self):
        nm = np.arange(200, 760, 0.33)
        for a, words in ((np.full_like(nm, 3.0), assays.TOO_STRONG), (np.full_like(nm, 0.4), None)):
            for base in ("340", "lowest"):
                r = assays.uvvis(nm, a, np.ones_like(nm, bool), (280.0,), base, 1.0, window=1.0, too_strong=1.5,
                                 lit=np.ones_like(nm, bool))
                self.assertEqual((r.notes[:1], round(r.at[280.0], 6)), ([words] if words else [], 0.0), base)

    def test_little_light_is_said(self):
        nm = np.arange(200, 760, 0.33)
        r = assays.uvvis(nm, np.full_like(nm, 0.1), np.ones_like(nm, bool), (221.0, 300.0), "none", 1.0, window=1.0,
                         too_strong=1.5, lit=nm > 225)
        self.assertIn("little of its lamp's light at 221 nanometers", r.notes[0])


class OnTheDashboard(Dash):
    """The same, asked for through the API."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        panel._now.clear()
        self.m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="stick:bench",
                         scopes=("read", "act"), extra={"usb": "2457:1002"})
        machines.save(self.m)
        machines.save(Machine(id="printer", called="the Prusa", kind="prusalink", address="192.0.2.9"))
        self.slow = Slow()
        p = mock.patch.object(kinds, "panel_of", lambda kind: self.slow if kind == "nanodrop" else None)
        p.start()
        self.addCleanup(p.stop)

    async def test_which_machines_have_one(self):
        status, got = await self.get("/api/v1/panels")
        self.assertEqual((status, got["panels"]), (200, [{"id": "nanodrop", "title": "NanoDrop", "kind": "nanodrop"}]))
        self.assertEqual((await self.get("/api/v1/machines/printer/panel"))[0], 404)
        self.assertEqual((await self.get("/api/v1/machines/nobody/panel"))[0], 404)

    async def test_asked_done_and_told(self):
        status, got = await self.get("/api/v1/machines/nanodrop/panel")
        self.assertEqual((status, got["title"], got["why_not"], got["job"]), (200, "NanoDrop", "", None))
        self.assertEqual([c["id"] for c in got["controls"]], ["wait", "wipe", "fall"])
        self.assertEqual(got["now"]["chips"], [{"words": "here", "how": ""}])
        status, got = await self.post("/api/v1/machines/nanodrop/do", {"do": "wait", "with": {"s": 0}, "wait": True})
        self.assertEqual((status, got["job"]["over"], got["job"]["lines"], got["job"]["by"]), (200, True, ["Waited."],
                                                                                              "an agent"))
        status, got = await self.get("/api/v1/machines/nanodrop/job")
        self.assertEqual((status, got["job"]["ok"]), (200, True))

    async def test_answered_at_once_followed_and_stopped(self):
        status, got = await self.post("/api/v1/machines/nanodrop/do", {"do": "wait"})
        self.assertEqual((status, got["job"]["over"]), (200, False))
        job = got["job"]["id"]
        status, got = await self.post("/api/v1/machines/nanodrop/do", {"do": "wait"})
        self.assertEqual((status, got["busy"]), (409, True))
        self.assertIn("busy", got["error"])
        self.assertEqual((await self.post("/api/v1/machines/nanodrop/stop", {"job": "another"}))[0], 409)
        self.assertEqual((await self.post("/api/v1/machines/nanodrop/stop", {"job": job}))[0], 200)
        for _ in range(100):
            _, got = await self.get("/api/v1/machines/nanodrop/job")
            if got["job"]["over"]:
                break
            await asyncio.sleep(0.02)
        self.assertTrue(got["job"]["stopped"])
        self.assertEqual((await self.post("/api/v1/machines/nanodrop/stop"))[0], 409)

    async def test_what_makes_no_sense_is_refused(self):
        for body, status in (({"do": "wait", "with": {"s": 99}}, 400), ({"do": "wait", "with": []}, 400), ({}, 400),
                             ({"do": 5}, 400), ({"do": "wait", "wait": "yes"}, 400), ({"do": "wait", "sure": 1}, 400),
                             ({"do": "explode"}, 400), ({"do": "wipe"}, 409)):
            with self.subTest(body=body):
                got = await self.post("/api/v1/machines/nanodrop/do", body)
                self.assertEqual(got[0], status, got)
        self.assertTrue(got[1]["sure"])
        self.assertEqual(self.slow.did, [])

    async def test_only_where_puck_may_and_only_asked_for_on_purpose(self):
        machines.save(replace(self.m, scopes=("read",)))
        status, got = await self.get("/api/v1/machines/nanodrop/panel")
        self.assertIn("may only look", got["why_not"])
        self.assertEqual((await self.post("/api/v1/machines/nanodrop/do", {"do": "wait"}))[0], 409)
        machines.save(self.m)
        machines.stand_down(True)
        self.assertEqual((await self.post("/api/v1/machines/nanodrop/do", {"do": "wait"}))[0], 409)
        machines.stand_down(False)
        r = await self.client.post("/api/v1/machines/nanodrop/do", json={"do": "wait"},
                                   headers={"Authorization": f"Bearer {self.token}"})     # (no X-Puck)
        self.assertEqual(r.status, 403)
        r = await self.client.post("/api/v1/machines/nanodrop/do", json={"do": "wait"}, headers={"X-Puck": "1"})
        self.assertEqual(r.status, 401)
        self.assertEqual(self.slow.did, [])


if __name__ == "__main__":
    unittest.main()
