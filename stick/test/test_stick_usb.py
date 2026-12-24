"""The stick's USB port (main/usb_dev.c, the firmware's own code, on host/main/host_usb.c's stand-in for Espressif's USB
library), with a machine and its plug at their worst: what Puck hears of it, and that it always comes good again. (What it
does for a NanoDrop besides is in test_stick_lamp.py.)

Run with test_stick_link.py, and skipped when that is."""

import asyncio
import os
import random
import time
import unittest

from test_stick_link import ANY, Linked

from puck_server.machines import sticks
from puck_server.machines.usb import Gone, Timeout, UsbError


class Port(Linked):
    async def works(self):
        """Whatever it has been through, what goes in comes out."""
        link, data = await self.open(), os.urandom(500)
        await asyncio.to_thread(link.write, 2, data)
        self.assertEqual(await asyncio.to_thread(link.read, 0x82, 512), data)

    async def test_one_that_cannot_say_yet_who_it_is_is_asked_again(self):
        """A NanoDrop takes two seconds to start (seen: 1.8). The library asks a new device once: one that fails is
        dropped without a word, and one that says "not yet" for ever is waited for as long."""
        await self.linked(plugged=False)
        self.usb.meets = ["shy", "mute"]
        self.usb.plug()
        await self.until(lambda: self.devices() == [ANY], 16)
        self.assertEqual(self.usb.did, ["reset"] * 3)
        await self.works()

    async def test_one_it_does_not_serve_is_left_alone(self):
        await self.linked(plugged=False)
        self.usb.plug("1234:5678")
        await self.until(lambda: self.heard("1234:5678 plugged in: not one this stick serves"))
        await self.until(lambda: self.hub.conns["bench"].others == [{**ANY, "dev": "1234:5678"}])    # (said, all the same)
        await asyncio.sleep(7)
        self.assertEqual((self.usb.did, self.devices()), (["reset"], []))
        with self.assertRaisesRegex(UsbError, "not a device this stick serves"):
            await asyncio.to_thread(sticks.StickUsb, "bench", "1234:5678", "", self.hub)
        self.usb.unplug()
        await self.until(lambda: self.hub.conns["bench"].others == [])
        self.usb.plug()
        await self.until(lambda: self.devices() == [ANY])
        await self.works()

    async def test_unplugged_in_the_middle_of_a_read(self):
        await self.linked()
        link = await self.open()
        for _ in range(3):
            reading = asyncio.create_task(asyncio.to_thread(link.read, 0x82, 64, 5000))
            await asyncio.sleep(0.1)
            self.assertFalse(reading.done())
            at = time.monotonic()
            self.usb.unplug()
            with self.assertRaises(Gone):
                await reading
            self.assertLess(time.monotonic() - at, 1)
            await self.until(lambda: self.devices() == [])
            with self.assertRaises(Gone):
                await asyncio.to_thread(link.write, 2, b"x")
            self.usb.plug()
            await self.until(lambda: self.devices() == [ANY])
            await self.works()

    async def test_a_plug_that_bounces_is_in_in_the_end(self):
        await self.linked(plugged=False)
        rng = random.Random(11)
        for _ in range(80):
            self.usb.plug()
            await asyncio.sleep(rng.uniform(0, 0.08))
            self.usb.unplug()
            await asyncio.sleep(rng.uniform(0, 0.03))
        self.usb.plug()
        end = time.monotonic() + 9
        while True:                                  # (what it says is there may be the one before)
            try:
                await self.works()
                break
            except Gone:
                self.assertLess(time.monotonic(), end)
                await asyncio.sleep(0.05)
        met = self.usb.did.count("reset")
        await asyncio.sleep(9)
        self.assertEqual((self.usb.did.count("reset"), self.devices()), (met, [ANY]))    # and it is let be
        self.assertIsNone(self.stick.returncode)
        await self.works()

    async def test_what_comes_late_or_in_pieces_is_all_there_once(self):
        """Reads that run out of time before a packet, between two, and as one comes in: that one is lost, as it is with
        the library (it was thought not to be: a review, 2026-12-23), and nothing else, and nothing comes twice."""
        rng, stream, lost = random.Random(3), [], []

        class Slow:
            at, last = 0.0, False

            def read(self, ep, size):
                last, self.last = self.last, False
                if not stream or (time.monotonic() < self.at and not (last and rng.random() < 0.2)):
                    raise Timeout("not yet")
                self.at = time.monotonic() + rng.choice((0, 0, 0.004, 0.012, 0.021))
                if last:
                    lost.append(len(stream))
                return stream.pop(0)

            def called_back(self):
                self.last = True                     # it is asked once more, and may have something at the last moment

            def reset(self):
                pass
        await self.linked(Slow())
        link = await self.open()
        stream += [os.urandom(rng.choice((64, 64, 64, 1, 63))) for _ in range(400)]
        sent, got, late = stream[::-1], b"", 0

        def read():
            nonlocal got, late
            while stream:
                try:
                    got += link.read(0x82, 512, rng.choice((4, 12, 20)))
                except Timeout:
                    late += 1
        await asyncio.wait_for(asyncio.to_thread(read), 30)
        self.assertEqual(got, b"".join(p for n, p in reversed(list(enumerate(sent, 1))) if n not in lost))
        self.assertGreater(late, 10)
        self.assertGreater(len(lost), 3)

    async def test_a_request_it_sits_on_ends_in_a_reset(self):
        await self.linked()
        link = await self.open()
        self.usb.busy = {"clear"}
        with self.assertRaises(Timeout):
            await asyncio.to_thread(link.clear_halt, 0x82)
        self.usb.busy = set()
        await self.works()
        self.assertEqual(self.usb.did[:2], ["reset"] * 2)

    async def test_one_that_has_just_left_is_not_reset_as_well(self):
        """The library hears of it first, and stops the stick if its port is shut in that moment: in a storm of tests on a
        busy computer, 2026-12-23. It was the lamp's guard that did, of a NanoDrop that had left with it lit."""
        await self.linked()
        for n in range(3):
            link = await self.open()
            self.usb.late = True
            self.usb.unplug()
            await asyncio.sleep(0.05 + n * 0.05)
            with self.assertRaises(Gone):
                await asyncio.to_thread(link.reset)
            await self.until(lambda: self.devices() == [])
            self.usb.plug()
            await self.until(lambda: self.devices() == [ANY])
        self.usb.late = False
        link = await self.open()
        await asyncio.to_thread(link.write, 2, b"abc")
        self.assertEqual(await asyncio.to_thread(link.read, 0x82, 64), b"abc")
        self.assertFalse(self.heard("would have stopped"))

    async def test_a_transfer_that_never_comes_back_restarts_the_stick(self):
        await self.linked()
        link = await self.open()
        self.usb.stuck = True
        with self.assertRaises((Timeout, Gone)):
            await asyncio.to_thread(link.read, 0x82, 64, 100)
        await asyncio.wait_for(self.stick.wait(), 14)
        self.assertTrue(self.heard("the USB is stuck: restarting"))

    async def test_nor_does_the_library_hanging_by_itself(self):
        """A review, 2026-12-23: a device that leaves as its port is being shut leaves the library's own task waiting for
        ever. Only a transfer of ours was watched: the stick was deaf on its USB until somebody pulled its plug."""
        await self.linked(plugged=False)
        self.usb.meets = ["hang"]
        self.usb.plug()
        await asyncio.wait_for(self.stick.wait(), 16)
        self.assertTrue(self.heard("the USB is stuck: restarting"))

    async def test_one_that_leaves_as_it_is_taken_does_not_spoil_it_for_the_next(self):
        """The same review: the stick went on thinking it had met what was there, and didn't ask a slow one again."""
        await self.linked(plugged=False)
        self.usb.leaves = 1
        self.usb.plug()
        await self.until(lambda: self.heard("its interface can't be used"))
        self.usb.unplug()
        await asyncio.sleep(0.2)
        self.usb.meets = ["shy"]
        self.usb.plug()
        await self.until(lambda: self.devices() == [ANY], 14)
        await self.works()

    async def test_one_that_was_away_for_a_moment_is_gone_until_it_is_opened_again(self):
        """Back before the next transfer, nobody would know that it left, and what it was told may be forgotten: with a
        NanoDrop's integration time, a wrong concentration."""
        await self.linked()
        link = await self.open()
        await asyncio.to_thread(link.write, 2, b"abc")
        self.usb.plug()
        await self.until(lambda: self.usb.did.count("reset") == 2)
        await self.until(lambda: sum("full speed" in line for line in self.said) == 2)
        for _ in range(2):
            with self.assertRaisesRegex(Gone, "it dropped off the USB, and has to be opened again"):
                await asyncio.to_thread(link.write, 2, b"abc")
        await asyncio.to_thread(link.open)
        await asyncio.to_thread(link.write, 2, b"def")
        self.assertEqual(await asyncio.to_thread(link.read, 0x82, 64), b"def")
        await asyncio.to_thread(link.reset)                      # (asked for: nothing Puck wouldn't know of)
        await asyncio.to_thread(link.write, 2, b"ghi")

    async def test_what_there_is_to_say_waits_for_puck(self):
        await self.linked()
        await self.runner.cleanup()
        self.hub = sticks.Hub()
        self.usb.unplug()
        await self.until(lambda: self.heard("left: it let go of the bus"))
        with self.assertLogs(sticks.log, "INFO") as logged:
            await self.serve()
            await self.until(lambda: any("067b:2303 left: it let go of the bus" in line for line in logged.output))


if __name__ == "__main__":
    unittest.main()
