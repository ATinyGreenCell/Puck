"""What the stick does about a NanoDrop's lamp, which is next to impossible to replace (main/usb_dev.c and main/nanodrop.c,
the firmware's own code): it is lit in a run that puts it out again, or not at all, and one that is lit and shouldn't be is
seen, put out, counted and told of, whoever is connected and whatever has gone wrong.

The instrument is the server's stand-in (server/tests/fake_nanodrop.py), in real time. Some of the stick's times are
shorter here than on the board (host/main/CMakeLists.txt): lit for two seconds in a while at the most (LIT_HOUR_US), the
magnet held for six (MAGNET_MS), and a look every three (LOOK_MS).

Run with test_stick_link.py, and skipped when that is."""

import asyncio
import contextlib
import os
import random
import time
import unittest

import numpy as np
from test_stick_link import ND, FakeND, Linked

from puck_server.machines import sticks
from puck_server.machines.usb import Gone, Timeout, UsbError

ON, OUT, ASK, SCAN = b"\x03\xff", b"\x03\x00", b"\xfe", b"\x09"
PRESS, LET_GO = b"\x0f\xff", b"\x0f\x00"
ARRIVED = [ASK, ASK, OUT, LET_GO]            # what it is asked and told as it comes


def write(data):
    return ("write", 2, data)


HOLD = {2: 24, 3: 31}        # holds that give that many flashes every time (machines/nanodrop.py: FLASH_MS)


def flash(ms=HOLD[2]):
    return [write(ON), ("wait", ms / 1000), write(OUT)]


SPECTRUM = ("read", 0x82, 4160, 1000)
READOUT_MS, INTEGRATION_MS = 22, 100      # (as machines/nanodrop.py has them)


def pair(hold_ms=None):
    """A scan of a sample, as the driver asks for it (nanodrop.ND1000._pair): the dark, then the one the flash falls
    in, then a dark after it that would show the lamp still alight."""
    hold_ms = HOLD[2] if hold_ms is None else hold_ms
    before = (INTEGRATION_MS - READOUT_MS - hold_ms) / 2
    return [write(SCAN), SPECTRUM, write(SCAN), ("wait", before / 1000),
            write(ON), ("wait", hold_ms / 1000), write(OUT), SPECTRUM, write(SCAN), SPECTRUM]


def counts(raw: bytes) -> np.ndarray:
    group = np.frombuffer(raw[:4096], np.uint8).reshape(32, 128).astype(int)
    return (group[:, :64] | group[:, 64:] << 8).reshape(-1)


class Lamp(Linked):
    async def with_nanodrop(self, **kw):
        """One that is plugged in, and has been looked at; Puck's link to it."""
        self.fake = fake = FakeND(clock=time.monotonic)
        for k, v in kw.items():
            setattr(fake, k, v)
        if fake.lamp:
            fake.lamp_on_now()
        await self.linked(fake)
        await self.until(lambda: LET_GO in fake.told)
        return await self.open()

    def light_by_itself(self):
        """Nobody has seen that happen: but if it did..."""
        self.fake.lamp_on_now()

    async def run_steps(self, link, steps):
        return await asyncio.to_thread(link.run, steps)

    def lamp(self):
        """As Puck last heard of it."""
        conn = self.hub.conns.get("bench")
        return conn and conn.lamp

    async def lamp_says(self, seconds=8.0, **what):
        await self.until(lambda: self.lamp() and all(self.lamp()[k] == v for k, v in what.items()), seconds)
        return self.lamp()

    def assertOut(self):
        self.assertFalse(self.fake.lamp, self.said[-12:])


class Runs(Lamp):
    async def test_a_scan_is_lit_for_as_long_as_it_was_asked_and_no_longer(self):
        link = await self.with_nanodrop()
        await asyncio.to_thread(link.write, 2, bytes([0x02, INTEGRATION_MS & 0xFF, INTEGRATION_MS >> 8]))
        await self.run_steps(link, [write(SCAN), SPECTRUM])           # (that one has the time from before)
        for go in range(5):
            late, over = await self.ten_scans(link)
            # To the millisecond on the board, where nothing goes before it. Here it is one program of many, and a computer that
            # has other things to do is late now and then, by a flash. One that has a lot to do is late more often than not: then
            # it is measured again. (Whatever is wrong with the stick is wrong each time.)
            if over <= 3 and sorted(late)[len(late) // 2] < 3 and min(late) > -2.5:
                break
        else:
            self.fail(f"it isn't lit for as long as it was asked, five times over: {late}")
        self.assertEqual((self.fake.reads_lit, self.usb.plugged, self.fake.lamp), (0, 1, False))

    async def ten_scans(self, link):
        late, over = [], 0
        for ms, flashes in ((HOLD[2], 2), (HOLD[3], 3)) * 5:
            before, had = self.fake.lit_s, self.fake.flashed
            ran = await self.run_steps(link, pair(ms))
            self.assertEqual([len(r) for r in ran.reads], [4097] * 3)
            # Which scan the light lands in is the driver's arithmetic, not the stick's: it puts the flash inside the
            # integration it asked for, and throws the scan away if any of the light falls outside it. That is held
            # against a clock that can be stepped (server/tests/test_nanodrop.py) and was measured on the instrument.
            # What the stick answers for is here: the steps in order, the lamp lit for exactly as long as it was asked
            # for and no longer, and nothing read while it was.
            self.assertGreaterEqual(self.fake.flashed - had, flashes)
            over += self.fake.flashed - had > flashes
            self.assertEqual((len(ran.at), ran.at), (10, sorted(ran.at)))
            late += [(self.fake.lit_s - before) * 1000 - ms, (ran.at[6] - ran.at[4]) * 1000 - ms]
        return late, over

    async def test_whatever_else_would_light_it_is_refused(self):
        link = await self.with_nanodrop()
        with self.assertRaisesRegex(UsbError, "lamp is lit in a run, which puts it out again, or not at all"):
            await asyncio.to_thread(link.write, 2, ON)
        for steps, why in (
                ([write(ON)], "has to put it out"), ([write(ON), ("wait", 0.01)], "has to put it out"),
                ([*flash(), write(ON)], "has to put it out"), ([write(OUT), write(ON)], "has to put it out"),
                (flash(501), "half a second"), ([write(ON), ("wait", 0.3), write(ON), ("wait", 0.3), write(OUT)], "half a second"),
                ([write(ON), ("wait", 0.01), write(SCAN), SPECTRUM, write(OUT)], "nothing is read .* while its lamp is lit"),
                ([write(ON), ("read", 0x87, 64, 5), write(OUT)], "nothing is read .* while its lamp is lit"),
                (flash() + [write(b"\x06\x05x")], "known to be safe"), ([write(ON[:1]), write(OUT)], "known to be safe"),
                ([("write", 7, ON), write(OUT)], "commands on 0x02"),
                ([SPECTRUM] * 4 + flash(), "more than fits"), ([("wait", 59.99), *flash()], "a minute at the most")):
            with self.subTest(why, steps=steps), self.assertRaisesRegex(UsbError, why):
                await self.run_steps(link, steps)
        self.assertEqual((self.fake.told, self.fake.burns), (ARRIVED, []))
        for wrong in ({}, {"steps": []}, {"steps": "lamp"}, {"steps": [["wait"]]}, {"steps": [["wait", -1]]},
                      {"steps": [["wait", 60_000_001]]}, {"steps": [["write", 2, "%%"]]}, {"steps": [["write", 2, ""]]},
                      {"steps": [["write", 300, "Cf8="]]}, {"steps": [["read", 130, 0, 5]]}, {"steps": [["read", 130, 64]]},
                      {"steps": [["read", 130, 16385, 5]]}, {"steps": [["read", 130, 64, 60_001]]}, {"steps": [7]},
                      {"steps": [["light", 2]]}, {"steps": [["wait", 1]] * 17}, {"steps": {"0": ["wait", 1]}},
                      {"steps": [["write", 2, "A" * 92]]}, {"steps": [["wait", 1], None]}):
            with self.subTest(wrong):
                got = await self.hub.conns["bench"].request("run", 3, dev=ND["dev"], serial="", timeout_ms=200, **wrong)
                self.assertEqual((got["ok"], got["error"]), (False, "refused"))
        await self.run_steps(link, [("wait", 0.001)] * 16)

    async def test_what_could_harm_a_nanodrop_is_not_passed_on(self):
        """Its kind has commands that write to its own memory, where its calibration is."""
        link = await self.with_nanodrop()
        safe = {b"\x01", b"\x02\x64\x00", b"\x03\x00", b"\x05\x01", b"\x08", b"\x09", b"\x0f\xff", b"\x0f\x00", b"\xfe"}
        for data in [bytes([op]) + rest for op in range(256) for rest in (b"", b"\x01")] + [
                b"\x0f\xff\x00", b"\x02\x02\x00", b"\x02\x00\x00", b"\x02\x64", b"\x09" * 64, b"\x05\x01" + b"\x00" * 15]:
            if data in safe or data in (b"\x05\x00", b"\x0f\x01"):
                continue
            with self.assertRaises(UsbError, msg=data):
                await asyncio.to_thread(link.write, 2, data)
        with self.assertRaisesRegex(UsbError, "commands on 0x02"):
            await asyncio.to_thread(link.write, 7, b"\x09")
        self.assertEqual(self.fake.told, ARRIVED)
        for data in sorted(safe):
            await asyncio.to_thread(link.write, 2, data)
        self.assertEqual(self.fake.told, ARRIVED + sorted(safe))

    async def test_a_run_ends_with_the_first_step_that_fails(self):
        link = await self.with_nanodrop()
        with self.assertRaises(Timeout) as failed:
            await self.run_steps(link, [write(b"\x08"), ("read", 0x87, 64, 50), ("read", 0x87, 64, 50), write(PRESS)])
        self.assertEqual((len(failed.exception.ran.at), self.fake.magnet), (2, False))
        with self.assertRaises(Timeout) as failed:                    # the lamp is out by then
            await self.run_steps(link, [*flash(), ("read", 0x87, 64, 50), write(PRESS)])
        self.assertEqual((len(failed.exception.ran.at), self.fake.magnet, self.fake.lamp), (3, False, False))
        ran = await self.run_steps(link, [write(b"\x08"), ("read", 0x87, 64, 50)])      # ...and it goes on
        self.assertIn(self.fake.serial.encode(), ran.reads[0])

    async def test_a_command_that_fails_while_it_is_lit_leaves_it_out(self):
        link = await self.with_nanodrop()
        self.usb.fails = {OUT: 2}
        with self.assertRaisesRegex(UsbError, "transfer error"):
            await self.run_steps(link, [*flash(), write(SCAN), SPECTRUM])
        self.assertOut()
        self.assertLess(self.fake.lit_s, 0.3)
        await self.run_steps(link, flash())

    async def test_one_that_got_there_though_it_was_said_not_to_counts(self):
        """The command gets there and its answer is lost: its lamp was taken to be off (a review, 2026-12-23)."""
        link = await self.with_nanodrop()
        self.usb.unsaid = {2}
        with self.assertRaisesRegex(UsbError, "transfer error"):
            await self.run_steps(link, flash(300))
        self.assertEqual(len(self.fake.burns), 1)
        self.assertOut()
        self.assertLess(self.fake.lit_s, 0.2)
        self.assertEqual((await self.lamp_says(lit=0))["times"], 1)

    async def test_it_is_lit_for_a_minute_in_an_hour_at_the_most(self):
        link = await self.with_nanodrop()
        for _ in range(4):
            await self.run_steps(link, flash(450))
        with self.assertRaisesRegex(UsbError, "lit for a minute within the hour: it is to rest"):
            await self.run_steps(link, flash(450))
        self.assertOut()
        self.assertEqual(len(self.fake.burns), 4)
        await self.run_steps(link, flash(50))                         # (a short one still fits)

    async def test_a_run_goes_on_to_its_end_when_puck_goes_away_in_the_middle(self):
        link = await self.with_nanodrop()
        going = asyncio.create_task(self.run_steps(link, flash(400)))
        await self.until(lambda: self.fake.lamp)
        await self.runner.cleanup()
        await self.until(lambda: not self.fake.lamp, 2)
        self.assertLess(self.fake.lit_s, 0.5)
        with self.assertRaises(UsbError):
            await going
        await self.until(lambda: self.fake.told[-2:] == [OUT, LET_GO])

    async def test_a_run_in_which_the_usb_hangs_does_not_leave_it_lit(self):
        """Nothing of the library's comes back: the stick starts again, soon, as it does for anything stuck, but sooner."""
        link = await self.with_nanodrop()
        self.usb.held = {OUT}                                         # (it takes that one, and says nothing)
        self.usb.stuck = True
        going = asyncio.create_task(self.run_steps(link, flash(20)))
        await asyncio.wait_for(self.stick.wait(), 8)
        await self.listening
        with self.assertRaises(UsbError):
            await going
        self.assertTrue(self.heard("restarting"))
        self.usb.held, self.usb.stuck = set(), False
        self.assertTrue(self.fake.lamp)
        await self.launch()
        await self.until(lambda: not self.fake.lamp)


class LeftLit(Lamp):
    async def test_one_that_comes_with_it_lit_is_put_out_before_puck_can_ask_anything(self):
        """The first blank on a wall charger, 2026-12-23: off the bus with the lamp on, back a second later, and lit until
        somebody pulled the cable."""
        with self.assertLogs(sticks.log, "INFO") as logged:
            link = await self.with_nanodrop(lamp=True)
            self.assertEqual(self.fake.told[:4], [ASK, ASK, OUT, LET_GO])
            self.assertOut()
            lamp = await self.lamp_says(lit=0, stuck=False)
            self.assertEqual((lamp["times"], lamp["found"]), (1, 1))
            await self.until(lambda: any("at the least: it is out now" in line for line in logged.output))
        self.assertEqual(self.usb.did.count("reset"), 1)
        await self.run_steps(link, flash())

    async def test_one_that_drops_off_in_the_middle_of_a_flash_is_put_out_as_it_comes_back(self):
        link = await self.with_nanodrop()
        self.fake.drops_on = {ON: 1}
        with self.assertLogs(sticks.log, "INFO") as logged:
            with self.assertRaisesRegex(Gone, "it left the USB in the middle of it"):
                await self.run_steps(link, [*flash(), write(SCAN), SPECTRUM])
            self.assertTrue(self.fake.lamp)
            await self.until(lambda: not self.fake.lamp, 4)
            await self.lamp_says(lit=0)
            await self.until(lambda: any("it is out now" in line for line in logged.output))
        self.assertRegex("\n".join(logged.output), r"stick bench: 2457:1002 left \d+ ms after its lamp was told on: the port "
                                                   r"was shut on an error, with it still there \(port 00001001\)")
        self.assertAlmostEqual(self.lamp()["on_s"], self.fake.lit_s, delta=0.1)       # (all of it, also while it was away)
        with self.assertRaisesRegex(Gone, "it dropped off the USB, and has to be opened again"):
            await self.run_steps(link, flash())
        await asyncio.to_thread(link.open)
        await self.run_steps(link, flash())

    async def test_one_that_does_not_go_out_when_it_is_told_to_fails_its_run_and_is_told_again(self):
        link = await self.with_nanodrop()
        self.fake.off_ignored = 1
        with self.assertRaisesRegex(UsbError, "lamp didn't go out when it was told to"):
            await self.run_steps(link, [*flash(), write(SCAN), SPECTRUM])
        self.assertOut()
        self.assertEqual(self.usb.did.count("reset"), 1)
        self.assertLess(self.fake.lit_s, 0.2)
        await self.run_steps(link, flash())

    async def test_an_old_answer_is_not_believed(self):
        """It gives the answer nobody fetched first, however old: "out", from before it was lit."""
        link = await self.with_nanodrop()
        await asyncio.to_thread(link.write, 2, ASK)
        self.fake.off_ignored = 1
        with self.assertRaisesRegex(UsbError, "lamp didn't go out when it was told to"):
            await self.run_steps(link, flash())
        self.assertOut()

    async def test_one_that_needs_a_reset_to_go_out_gets_it(self):
        with self.assertLogs(sticks.log, "INFO") as logged:
            link = await self.with_nanodrop(off_needs_reset=True)
            self.light_by_itself()
            await self.until(lambda: not self.fake.lamp, 12)
            await self.lamp_says(lit=0, stuck=False)
            await self.until(lambda: any("stays lit: resetting it" in line for line in logged.output))
        await asyncio.to_thread(link.open)
        await self.run_steps(link, [write(SCAN), SPECTRUM])

    async def test_one_that_cannot_be_put_out_is_said_to_be_stuck_until_it_is_out(self):
        with self.assertLogs(sticks.log, "INFO") as logged:
            await self.with_nanodrop(lamp=True, off_ignored=10**6)
            await self.lamp_says(20, lit=1, stuck=True)
            await self.until(lambda: any("is lit, and can't be put out from here" in line for line in logged.output))
        resets = self.usb.did.count("reset")
        self.assertEqual(resets, 1 + 3)                               # (plugged in, and three tries)
        told = len(self.fake.told)
        await asyncio.sleep(4)
        self.assertGreater(len(self.fake.told), told)                 # it goes on being told off...
        self.assertEqual((self.usb.did.count("reset"), self.lamp()["stuck"]), (resets, True))      # ...and no more than that
        self.fake.off_ignored = 0
        await self.lamp_says(12, lit=0, stuck=False)
        self.assertOut()
        self.assertAlmostEqual(self.lamp()["on_s"], self.fake.lit_s, delta=0.5)

    async def test_one_that_does_not_say_is_taken_to_be_lit(self):
        """...which it is told off for, and after that Puck hears that nobody can know."""
        await self.with_nanodrop(mum=True)
        await self.lamp_says(25, stuck=True)
        self.assertIn(OUT, self.fake.told)
        self.fake.mum = False
        await self.lamp_says(12, lit=0, stuck=False)

    async def test_one_that_leaves_lit_and_does_not_come_back_is_said_to_be_stuck(self):
        link = await self.with_nanodrop()
        going = asyncio.create_task(self.run_steps(link, flash(450)))
        await self.until(lambda: self.fake.lamp)
        self.usb.unplug()
        with self.assertRaises(Gone):
            await going
        await self.lamp_says(9, stuck=True)
        self.usb.plug()
        await self.lamp_says(9, lit=0, stuck=False)
        self.assertOut()

    async def test_a_stick_that_lost_its_power_with_it_lit_puts_it_out_when_it_has_it_back(self):
        link = await self.with_nanodrop()
        going = asyncio.create_task(self.run_steps(link, flash(450)))
        await self.until(lambda: self.fake.lamp)
        self.stick.kill()
        await self.stick.wait()
        await self.listening
        with self.assertRaises(UsbError):
            await going
        self.assertTrue(self.fake.lamp)
        await self.launch()
        await self.until(lambda: not self.fake.lamp)

    async def test_it_is_put_out_with_nobody_there(self):
        """No Puck, and no connection: the lamp doesn't wait for either."""
        self.usb = None
        await self.serve()
        await self.runner.cleanup()
        self.fake = FakeND(clock=time.monotonic)
        self.fake.lamp_on_now()
        await self.start(self.fake)
        await self.until(lambda: not self.fake.lamp)


class Looks(Lamp):
    async def test_it_is_asked_every_so_often_while_nobody_uses_it_and_not_while_somebody_does(self):
        link = await self.with_nanodrop()
        await asyncio.sleep(7.5)
        self.assertIn(self.fake.told[4:], ([ASK] * 4, [ASK] * 6))     # (twice each time: the first answer may be old)
        had = len(self.fake.told)
        for _ in range(18):
            await asyncio.to_thread(link.write, 2, b"\x05\x01")
            await asyncio.sleep(0.25)
        self.assertEqual(self.fake.told[had:], [b"\x05\x01"] * 18)
        self.light_by_itself()
        await self.until(lambda: not self.fake.lamp, 5)

    async def test_the_arm_is_not_held_down_for_long(self):
        link = await self.with_nanodrop()
        await asyncio.to_thread(link.write, 2, PRESS)
        at = time.monotonic()
        while self.fake.magnet and time.monotonic() - at < 12:        # (though it is in use)
            with contextlib.suppress(UsbError):
                await asyncio.to_thread(link.write, 2, b"\x05\x01")
            await asyncio.sleep(0.2)
        self.assertGreater(time.monotonic() - at, 5)
        self.assertLess(time.monotonic() - at, 9)
        with self.assertRaisesRegex(Gone, "has to be opened again"):  # (and Puck finds out: it thought it was pressed)
            await asyncio.to_thread(link.write, 2, b"\x05\x01")

    async def test_puck_gone_the_arm_and_the_lamp_are_seen_to_at_once(self):
        link = await self.with_nanodrop()
        await asyncio.to_thread(link.write, 2, PRESS)
        await self.runner.cleanup()
        at = time.monotonic()
        await self.until(lambda: not self.fake.magnet, 3)
        self.assertLess(time.monotonic() - at, 2.5)

    async def test_puck_is_told_how_long_it_has_been_lit_and_again_when_it_comes_back(self):
        link = await self.with_nanodrop()
        await self.lamp_says(lit=0, times=0, on_s=0.0)
        off, told, lit = [], 0.0, 0.0
        # It counts from before it says "on" until "out" is through: 2.3 ms more than two flashes are, and never less. Three times
        # so: a busy computer is late now and then, and a wrong sum is wrong each time.
        while sum(0 <= ms < 4 for ms in off) < 3:
            self.assertLess(len(off), 15, off)
            await self.run_steps(link, [*flash(20), ("wait", 0.05), *flash(20)])
            await self.lamp_says(lit=0, times=2 * len(off) + 2, found=0)
            off.append((self.lamp()["on_s"] - told - (self.fake.lit_s - lit)) * 1000)
            told, lit = self.lamp()["on_s"], self.fake.lit_s
            self.assertLess(abs(time.time() - self.lamp()["at"]), 1.0)
        had, boot = self.lamp(), self.hub.conns["bench"].about["boot"]
        await self.runner.cleanup()
        self.hub = sticks.Hub()
        await self.serve()
        await self.until(lambda: self.lamp() and self.hub.conns["bench"].about)
        self.assertEqual((self.lamp()["times"], self.lamp()["on_s"], self.hub.conns["bench"].about["boot"]),
                         (2 * len(off), had["on_s"], boot))
        self.stick.kill()
        await self.stick.wait()
        await self.listening
        before = self.hub.conns.get("bench")
        await self.launch()
        await self.until(lambda: self.hub.conns.get("bench") not in (None, before) and self.lamp()
                         and self.hub.conns["bench"].about)
        self.assertNotEqual(self.hub.conns["bench"].about["boot"], boot)
        self.assertEqual((self.lamp()["times"], self.lamp()["on_s"]), (0, 0.0))

    async def test_another_machine_is_neither_looked_at_nor_kept_from_anything(self):
        await self.linked()
        link = await self.open()
        await asyncio.to_thread(link.write, 2, ON)
        await asyncio.sleep(4)
        self.assertEqual(self.usb.did, ["reset", (2, ON)])
        ran = await self.run_steps(link, [write(b"\x06ab"), ("read", 0x82, 64, 100)])
        self.assertEqual((ran.reads, self.lamp()), ([ON + b"\x06ab"], None))


class Storm(Lamp):
    async def test_through_anything_it_is_out_soon_and_puck_is_told_the_truth(self):
        """Runs, drops, orders it ignores, unplugging, Puck coming and going, in any order. A lamp that is lit is out within
        a few seconds of being able to be, each time; and in the end what Puck was told adds up."""
        seed = int(os.environ.get("STORM_SEED") or random.randrange(1 << 30))
        link = await self.with_nanodrop()
        rng = random.Random(seed)
        with self.subTest(seed=seed):
            until, soon = time.monotonic() + 25, []
            while time.monotonic() < until:
                what = rng.choice(("run", "run", "run", "drop", "ignored", "unplug", "puck", "mum", "fails"))
                if what == "drop":
                    self.fake.drops_on = {rng.choice((ON, OUT, SCAN, ASK)): 1}
                elif what == "ignored":
                    self.fake.off_ignored = rng.choice((1, 3, 5))
                elif what == "fails":
                    self.usb.fails = {rng.choice((ON, OUT, ASK)): rng.choice((1, 2))}
                elif what == "mum":
                    self.fake.mum = True
                elif what == "unplug":
                    soon.append(asyncio.get_running_loop().call_later(rng.uniform(0, 0.4), self.usb.unplug))
                elif what == "puck":
                    soon.append(asyncio.get_running_loop().call_later(
                        rng.uniform(0, 0.4), lambda: asyncio.ensure_future(self.hub.conns["bench"].ws.close())
                        if "bench" in self.hub.conns else None))
                with contextlib.suppress(UsbError):
                    await asyncio.to_thread(link.open)
                    await self.run_steps(link, [write(SCAN), SPECTRUM, *flash(rng.choice((HOLD[2], HOLD[3], 200))),
                                                write(SCAN), SPECTRUM])
                self.fake.mum = False
                # Lit, it is out within seconds -- of being there to be put out: one that is unplugged, or won't take
                # the order yet, can't be, and the stick says so instead (test_one_that_cannot_be_put_out...).
                able, at = 0.0, time.monotonic()
                while self.fake.lamp:
                    if not self.usb.there[0]:
                        await asyncio.sleep(rng.uniform(0, 0.5))
                        self.usb.plug()                  # (as whoever is at the bench would)
                    elif not (self.fake.off_ignored or self.fake.drops_on or self.usb.fails or self.fake.mum):
                        able += time.monotonic() - at
                    at = time.monotonic()
                    self.assertLess(able, 10, (self.usb.plugs[-8:], self.said[-20:]))
                    await asyncio.sleep(0.02)
                    at = time.monotonic()
                if not self.usb.there[0]:
                    await asyncio.sleep(rng.uniform(0, 1.0))
                    self.usb.plug()
            for handle in soon:                      # (one that fires after all this would take it away again)
                handle.cancel()
            self.fake.off_ignored, self.fake.drops_on, self.usb.fails = 0, {}, {}
            await asyncio.sleep(0.5)
            if not self.usb.there[0]:
                self.usb.plug()
            await self.until(lambda: "bench" in self.hub.conns and self.devices() == [ND], 25)
            await self.lamp_says(20, lit=0, stuck=False)
            self.assertOut()
            for _ in range(3):
                with contextlib.suppress(UsbError):
                    await asyncio.to_thread(link.open)
                    await self.run_steps(link, [write(SCAN), SPECTRUM])
                    break
            else:
                self.fail("it doesn't work any more")
            least = self.fake.lit_s - 0.05 * len(self.fake.burns)
            with contextlib.suppress(AssertionError):    # (its last word on it may still be on its way)
                await self.until(lambda: self.lamp() and self.lamp()["on_s"] >= least, 5)
            self.assertGreaterEqual(self.lamp()["on_s"], least)


class LongSession(Lamp):
    async def test_a_connection_holds_while_nobody_asks_anything(self):
        """On the real instrument, 1.3.0 dropped its connection every 41 seconds and was sent back by its own trial
        (2026-12-23). Nothing shorter than the stick's own 40 s "not a word from Puck" ever showed it."""
        await self.with_nanodrop()
        conn = self.hub.conns["bench"]
        ended = []
        for _ in range(55):
            await asyncio.sleep(1.0)
            now = self.hub.conns.get("bench")
            if now is not conn:
                ended.append(round(time.monotonic(), 1))
                conn = now
        self.assertEqual(ended, [], "\n".join(self.said[-30:]))
        self.assertIsNotNone(self.hub.conns.get("bench"))
        self.assertFalse(self.heard("not a word from Puck"))


if __name__ == "__main__":
    unittest.main()
