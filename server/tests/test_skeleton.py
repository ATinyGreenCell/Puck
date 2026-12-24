"""The driver to copy (machines/skeleton.py), beside a machine that behaves like its own (fake_block.py).

What this holds is what PUCKIFY.md promises whoever copies it: one module, and its name in kinds.DRIVERS, is all it takes to
have a machine enrolled, asked and worked, out loud and from a tab of its own, over the network or on a stick. And what a
driver owes its machine: it isn't left hot, whoever stops it, goes away or pulls a cable; it is asked by one at a time; and
what nobody can know is said as that."""

import asyncio
import io
import os
import time
import unittest
from unittest import mock

from aiohttp import web

from fake_block import FakeBlock
from puck_server import commands, machines
from puck_server.machines import Machine, kinds, panel, skeleton, softstick, sticks
from puck_server.machines.__main__ import main
from test_dash import Dash
from test_nanodrop import Folder


class Beside(Folder, unittest.IsolatedAsyncioTestCase):
    """The pretend block, among the machines Puck knows, for this test only."""

    def setUp(self):
        super().setUp()
        among(self)

    def enrol(self, address="", scopes=("read", "act")):
        machines.save(Machine(id="block", called="the block", kind="pretend-block", address=address or self.block.address,
                              scopes=scopes))
        return machines.find("block")

    async def said(self, words):
        cmd = commands.parse(words)
        self.assertIsNotNone(cmd, words)
        return [line async for line in machines.speak(cmd)]

    async def asked(self, m, control, **given):
        job = panel.start(m, skeleton.PANEL, control, given)
        self.assertTrue(await panel.over(job, 10))
        return job


def among(test):
    test.block = FakeBlock()
    test.addCleanup(test.block.close)
    test.addCleanup(lambda: test.assertEqual([line for line in test.block.asked if line.startswith("CAL")], [],
                                             "what is never sent was"))
    for where, what, value in ((kinds, "DRIVERS", (*kinds.DRIVERS, "skeleton")), (skeleton, "EVERY_S", 0.02),
                               (skeleton, "MINUTE_S", 0.6), (machines, "ACT_GRACE_S", 0.0)):
        p = mock.patch.object(where, what, value)
        p.start()
        test.addCleanup(p.stop)
    kinds.known_kinds.cache_clear()
    test.addCleanup(kinds.known_kinds.cache_clear)
    panel._now.clear()
    skeleton.LOOKS._last.clear()


class OnTheNetwork(Beside):
    def test_it_isn_t_one_of_puck_s_until_it_is_put_there(self):
        self.assertIn("pretend-block", kinds.known_kinds())
        with mock.patch.object(kinds, "DRIVERS", kinds.DRIVERS[:-1]):
            kinds.known_kinds.cache_clear()
            self.assertNotIn("pretend-block", kinds.known_kinds())
        kinds.known_kinds.cache_clear()

    async def command(self, *args):
        out = io.StringIO()

        def run():
            with mock.patch("sys.stdout", out), mock.patch("sys.stderr", out):
                return main(list(args))
        return await asyncio.to_thread(run), out.getvalue()

    async def test_enrolled_from_the_command_line(self):
        code, out = await self.command("add", "block", "--kind", "pretend-block", "--called", "the block", "--address",
                                       self.block.address, "--act")
        self.assertEqual((code, out.splitlines()[-1]), (0, "  The block is at 21 degrees, and off."), out)
        self.assertEqual(machines.find("block").address, self.block.address)
        for address, words in (("", "needs --address: HOST on the home network"), ("http://x", "isn't an address"),
                               ("local", None)):
            code, out = await self.command("add", "other", "--kind", "pretend-block", "--called", "x", "--address", address)
            if words:   # ("local" is a host's name as good as any other: nothing answers there, and that is said)
                self.assertEqual((code, words in out), (2, True), out)

    async def test_asked_out_loud(self):
        self.enrol()
        self.assertEqual(await self.said("How's the block?"), ["The block is at 21 degrees, and off."])
        self.assertEqual(await self.said("How's my heating block doing?"), ["The block is at 21 degrees, and off."])
        self.assertEqual(await self.said("What can you do with the block?"),
                         ["The block is your pretend heating block: I can check how warm it is, and switch it off. I don't "
                          "heat it unless you ask on its tab."])
        self.block.answer("SET 60")
        said = await self.said("Turn off the block.")
        self.assertEqual((said[0], self.block.set), ("Switching the block off.", None), said)
        self.assertRegex(said[-1], r"The block is off, at \d\d degrees\.")
        self.assertEqual(panel.last("block").by, "voice")

    async def test_only_looked_at_where_puck_may_only_look(self):
        m = self.enrol(scopes=("read",))
        self.block.answer("SET 60")
        self.assertIn("I may only look at the block", (await self.said("Turn the block off."))[-1])
        with self.assertRaises(panel.Refused):
            panel.start(m, skeleton.PANEL, "off", {})
        self.assertEqual(self.block.set, 60)

    async def test_held_for_a_while_then_off(self):
        m = self.enrol()
        job = await self.asked(m, "heat", to=42, minutes=1)
        self.assertEqual((job.ok, job.reading.lines, self.block.set), (True, ["The block held 42 degrees for 1 min, and it is off now."], None))
        self.assertEqual(self.block.asked[:2], ["ID?", "SET 42.0"])
        self.assertEqual(job.reading.detail["value"], "42")
        self.assertGreater(max(job.reading.detail["curve"]["y"]), 35)
        self.assertIsNotNone(job.so_far)

    async def test_out_of_its_range_it_never_hears_of_it(self):
        m = self.enrol()
        for given in ({"to": 100}, {"to": "hot"}, {"minutes": 0.5}, {"minutes": 500}):
            with self.subTest(given=given), self.assertRaises(panel.Bad):
                panel.start(m, skeleton.PANEL, "heat", given)
        self.assertEqual(self.block.asked, [])

    async def test_stopped_in_the_middle_it_is_off(self):
        m = self.enrol()
        job = panel.start(m, skeleton.PANEL, "heat", {"to": 60, "minutes": 5})
        await self.until(lambda: self.block.set == 60 and job.so_far)
        status = await self.said("How's the block?")            # (it says how that goes, and asks nothing of it meanwhile)
        self.assertRegex(status[0], r"^The block is busy\. Heat: \d\d\.\d °C, \d+ s to go\.$")
        job.stop()
        self.assertTrue(await panel.over(job, 5))
        self.assertEqual((job.ok, job.stopped, job.reading.lines, self.block.set), (False, True, ["Stopped."], None))

    async def until(self, true, seconds=5.0):
        async with asyncio.timeout(seconds):
            while not true():
                await asyncio.sleep(0.005)

    async def test_a_cable_pulled_in_the_middle_is_never_taken_for_off(self):
        m = self.enrol()
        job = panel.start(m, skeleton.PANEL, "heat", {"to": 60, "minutes": 5})
        await self.until(lambda: self.block.set == 60 and job.so_far)
        self.block.hang_up()
        self.assertTrue(await panel.over(job, 5))
        self.assertEqual((job.ok, job.reading.unsure), (False, True))
        self.assertRegex(job.reading.lines[0],
                         r"^I lost the block before it said that it was off, so I can't say whether it is\. Look at it\. \(")

    async def test_somebody_else_at_its_address_is_told_nothing(self):
        m = self.enrol()
        self.block.says = "OVEN 9000"
        self.assertEqual(await self.said("How's the block?"),
                         ["I can't reach the block: what answers there isn't a heating block: it says 'OVEN 9000'."])
        job = await self.asked(m, "heat", to=42, minutes=1)
        self.assertEqual((job.ok, job.reading.unsure, set(self.block.asked)), (False, False, {"ID?"}))
        self.assertRegex(job.reading.lines[0], r"^I can't reach the block: what answers there isn't a heating block")

    async def test_what_it_refuses_is_never_taken_for_done(self):
        """And it was reached, and is off: that isn't "I lost it, so I can't say"."""
        m, answer = self.enrol(), self.block.answer
        self.block.answer = lambda line: "ERR its lid is open" if line.startswith("SET ") else answer(line)
        job = await self.asked(m, "heat", to=42, minutes=1)
        self.assertEqual((job.ok, job.reading.unsure, self.block.set), (False, False, None))
        self.assertEqual(job.reading.lines, ["The block didn't hold 42 degrees: it says 'its lid is open'. It is off."])
        self.block.answer = lambda line: "ERR busy" if line == "OFF" else answer(line)
        for what in ("off", "heat"):
            job = await self.asked(m, what)
            self.assertEqual((job.reading.lines, job.ok, job.reading.unsure),
                             (["The block won't switch off: it says 'busy'. Look at it."], False, False))
        self.assertEqual(self.block.set, 37)
        self.block.answer = lambda line: "ERR" if line == "OFF" else answer(line)
        self.assertEqual((await self.said("Turn the block off."))[-1],
                         "The block won't switch off: it says no, and not why. Look at it.")

    async def test_told_to_switch_off_and_not_heard_of_again(self):
        """Never reached is a no; lost on the way is neither a yes nor a no; and off is off, whatever comes after it."""
        m, answer = self.enrol(), self.block.answer
        for at, ok, unsure, words in (("OFF", False, True, r"^I lost the block before it said that it was off"),
                                      ("TEMP?", True, False, r"^The block is off\. How warm it is I can't say: "),
                                      ("ID?", False, False, r"^I can't reach the block to switch it off: .*\. Look at it\.$")):
            def gone(line, at=at):
                if line == at:
                    raise OSError("its cable is out")
                return answer(line)
            with self.subTest(at=at):
                self.block.answer, self.block.set = gone, 60.0
                job = await self.asked(m, "off")
                self.assertRegex(job.reading.lines[0], words)
                self.assertEqual((job.ok, job.reading.unsure, self.block.set), (ok, unsure, None if ok else 60.0))

    async def test_its_language_checks_every_value_itself(self):
        """Whoever calls it: the tab's own limits are the tab's."""
        m = self.enrol()

        def beyond():
            with skeleton._open(m) as block:
                for c in (3.9, 99.1, float("nan"), -20):
                    with self.subTest(c=c), self.assertRaises(ValueError):
                        block.heat(c)
        await asyncio.to_thread(beyond)
        self.assertEqual(self.block.asked, ["ID?"])

    async def test_turned_off_out_loud_while_it_heats(self):
        """It was told to wait until the hour of heating was over: "The block is busy"."""
        m = self.enrol()
        job = panel.start(m, skeleton.PANEL, "heat", {"to": 60, "minutes": 100})
        await self.until(lambda: self.block.set == 60 and job.so_far)
        said = await self.said("Turn off the block.")
        self.assertRegex(said[-1], r"^The block is off, at \d\d degrees\.$")
        self.assertEqual((job.stopped, self.block.set, panel.last("block").do), (True, None, "off"))

    async def test_stand_down_and_stop_in_the_middle(self):
        """"I won't act on any machine until you say stand up", and it was held at 60 degrees for an hour more."""
        m = self.enrol()
        for words, by, stopped in (("Stand down.", "the dashboard", True), ("Stand down.", "voice", True)):
            with self.subTest(words=words, by=by):
                job = panel.start(m, skeleton.PANEL, "heat", {"to": 60, "minutes": 100}, by=by)
                await self.until(lambda: self.block.set == 60 and job.so_far)
                said = await self.said(words)
                self.assertEqual((job.stopped, self.block.set), (stopped, None), said)
                self.assertEqual(said[-1], "The block has stopped." if by != "voice" else "Stopped.")
                self.assertIn("won't act on any machine", said[0])
                await self.said("Stand up.")

    async def test_puck_ending_in_the_middle_leaves_it_off(self):
        """Its thread kept Puck from ending; ten seconds later it was killed, and the heater was on for good."""
        m = self.enrol()
        job = panel.start(m, skeleton.PANEL, "heat", {"to": 60, "minutes": 100})
        await self.until(lambda: self.block.set == 60 and job.so_far)
        at = time.monotonic()
        await panel.let_go()
        self.assertEqual((job.over, job.stopped, self.block.set), (True, True, None))
        self.assertLess(time.monotonic() - at, 2.0)

    async def test_switched_off_at_the_wall(self):
        m = self.enrol()
        self.block.close()
        said = await self.said("How's the block?")
        self.assertIn("I can't reach the block: 127.0.0.1 is there, but nothing in it answers", said[0])
        live = await asyncio.to_thread(skeleton.PANEL.live, m)
        self.assertEqual((live.here, live.chips), (False, [("not reached", "bad")]))

    async def test_asked_by_one_at_a_time_however_many_look(self):
        m = self.enrol()
        looks = [asyncio.ensure_future(asyncio.to_thread(skeleton.PANEL.live, m)) for _ in range(12)]
        job = panel.start(m, skeleton.PANEL, "heat", {"to": 42, "minutes": 1})
        await asyncio.gather(*looks, *(asyncio.to_thread(skeleton.PANEL.live, m) for _ in range(12)))
        self.assertTrue(await panel.over(job, 10))
        self.assertTrue(job.ok, job.reading.lines)
        self.assertEqual(self.block.most_at_once, 1)
        live = await asyncio.to_thread(skeleton.PANEL.live, m)
        self.assertEqual((live.here, live.facts[0]["rows"][0]), (True, ["it is", "PRETEND BLOCK 2.1"]))

    async def test_how_it_was_before_is_never_told_of_it_afterwards(self):
        """Its tab said "off" for five seconds of every heating, and "holding 60" for five seconds after it."""
        m = self.enrol()
        look = lambda: asyncio.to_thread(skeleton.PANEL.live, m)   # noqa: E731
        self.assertIn(("off", "off"), (await look()).chips)
        job = panel.start(m, skeleton.PANEL, "heat", {"to": 60, "minutes": 100})
        await self.until(lambda: self.block.set == 60 and job.so_far)
        ((words, how),) = (await look()).chips
        self.assertRegex(words, r"^\d\d\.\d °C, \d+ min to go$|^\d\d\.\d °C, \d+ s to go$")
        self.assertEqual(how, "warn")
        job.stop()
        await panel.over(job, 5)
        asked = self.block.asked.count("ID?")
        self.assertIn(("off", "off"), (await look()).chips)
        self.assertEqual(self.block.asked.count("ID?"), asked + 1, "it was told how that was before it was heated")


class OnAStick(Beside):
    """The same driver, the machine's Ethernet cable in a stick."""

    async def asyncSetUp(self):
        self.hub = sticks.Hub()
        app = web.Application()
        app.router.add_get(sticks.PATH, self.hub.handle)
        self.runner = web.AppRunner(app, shutdown_timeout=0.2)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        key = os.urandom(32)
        sticks.set_stick_key("bench", key.hex())
        p = mock.patch.object(sticks, "HUB", self.hub)
        p.start()
        self.addCleanup(p.stop)
        url = f"ws://127.0.0.1:{site._server.sockets[0].getsockname()[1]}{sticks.PATH}"
        self.stick = asyncio.create_task(softstick.serve_once("bench", key, url, softstick.Served([]),
                                                              softstick.Reached(["127.0.0.1"])))
        async with asyncio.timeout(5):
            while "bench" not in self.hub.conns:
                await asyncio.sleep(0.01)

    async def asyncTearDown(self):
        self.stick.cancel()
        await asyncio.gather(self.stick, return_exceptions=True)
        await self.runner.cleanup()

    async def test_asked_and_worked_through_it(self):
        m = self.enrol(f"stick:bench:{self.block.port}")
        self.assertEqual(await self.said("How's the block?"), ["The block is at 21 degrees, and off."])
        job = await self.asked(m, "heat", to=42, minutes=1)
        self.assertEqual((job.ok, self.block.set), (True, None), job.reading.lines)
        self.assertEqual(self.block.most_at_once, 1)

    async def test_puck_gone_in_the_middle_the_stick_switches_it_off(self):
        m = self.enrol(f"stick:bench/127.0.0.1:{self.block.port}")
        job = panel.start(m, skeleton.PANEL, "heat", {"to": 60, "minutes": 5})
        async with asyncio.timeout(5):
            while self.block.set != 60 or not job.so_far:
                await asyncio.sleep(0.01)
        await self.hub.conns["bench"].ws.close()                 # Puck restarting, or the Wi-Fi gone
        self.assertTrue(await panel.over(job, 10))
        self.assertEqual((job.ok, job.reading.unsure), (False, True))
        async with asyncio.timeout(5):
            while self.block.set is not None:                    # its LAST word, from the stick
                await asyncio.sleep(0.01)


class OnItsTab(Dash):
    async def test_the_page_has_all_of_it_with_nothing_said_of_it_anywhere_else(self):
        among(self)
        machines.save(Machine(id="block", called="the block", kind="pretend-block", address=self.block.address,
                              scopes=("read", "act")))
        self.assertEqual((await self.get("/api/v1/panels"))[1]["panels"],
                         [{"id": "block", "title": "Block", "kind": "pretend-block"}])
        said = (await self.get("/api/v1/machines/block/panel"))[1]
        self.assertEqual([c["id"] for c in said["controls"]], ["heat", "off"])
        self.assertEqual((said["now"]["here"], said["now"]["chips"][0]["words"]), (True, "21.0 °C"))
        _, done = await self.post("/api/v1/machines/block/do", {"do": "heat", "with": {"to": 42, "minutes": 1}, "wait": True})
        self.assertEqual((done["job"]["ok"], done["job"]["detail"]["value"], self.block.set), (True, "42", None), done)


if __name__ == "__main__":
    unittest.main()
