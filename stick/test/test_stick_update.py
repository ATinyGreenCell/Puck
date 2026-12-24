"""A new program for the stick, over its connection: Puck's side of it (server: machines/stickware.py) and the stick's
(main/update.c and main/link.c, the firmware's own code), on host/main/host_ota.c's stand-in for the boot loader, the
flash and the chip's watchdog. Whatever is sent, and whenever the power or the connection goes, a stick is there
afterwards that runs a program that works, and can be sent another.

Run with test_stick_link.py, and skipped when that is."""

import asyncio
import base64
import hashlib
import os
import random
import signal
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_stick_link import ANY, Linked

from fake_block import FakeBlock
from puck_server.machines import sticks, stickware
from puck_server.machines.usb import Timeout
from puck_server.machines.wire import Lines, connect


def program(version, faults="", size=60_000, project=b"puck_stick", chip=0x12, revisions=(300, 399)):
    """As ESP-IDF builds one, around nothing that could run; its faults are for host_ota.c."""
    rng = random.Random(version + faults)
    head = struct.pack("<BBBBIB3sHBHH4sB", 0xE9, 1, 2, 0x4F, 0, 0xEE, b"", chip, 0, *revisions, b"", 1) + bytes(8)
    about = struct.pack("<II8s32s32s16s16s32s32s", 0xABCD5432, 0, b"", version.encode(), project, b"", b"", b"",
                        rng.randbytes(32)).ljust(256, b"\0")
    data = head + about + faults.encode() + b"\0" + stickware.UPDATES + rng.randbytes(size)
    return data + hashlib.sha256(data).digest()


class Updates(Linked):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.flash = Path(folder.name)
        self.env = {"STICK_FLASH": folder.name, "STICK_ALLOW": ANY["dev"]}
        for where, what, value in ((sticks, "KEEP_AFTER_S", 2.5), (sticks, "LOOK_FOR_S", 1.5), (stickware, "LOOK_S", 0.05),
                                   (stickware, "BACK_S", 20.0), (stickware, "TRIAL_S", 30.0)):
            p = mock.patch.object(where, what, value)
            p.start()
            self.addCleanup(p.stop)
        self.old = stickware.read_image(program("1.1.0"))
        (self.flash / "slot0").write_bytes(self.old.data)
        self.power, self.ends, self.told, self.cut = None, [], [], False

    async def asyncTearDown(self):
        if self.power:
            self.power.cancel()
            await asyncio.gather(self.power, return_exceptions=True)
        await super().asyncTearDown()

    async def on(self, device=None):
        """Plugged in: it starts again whenever it stops, as the chip does."""
        async def again():
            while True:
                self.ends.append(await self.stick.wait())
                await self.listening
                if self.ends[-1] == -signal.SIGKILL and self.cut:
                    (self.flash / "ended").unlink(missing_ok=True)      # (the watchdog kills it as well)
                self.cut = False
                await self.launch()
        await self.serve()
        await self.start(device)
        self.power = asyncio.create_task(again())
        await self.until(lambda: self.about() and self.devices() == [ANY])

    def pull(self):
        self.cut = True
        self.stick.kill()

    async def until(self, true, seconds=20.0):
        async with asyncio.timeout(seconds):
            while not true():
                await asyncio.sleep(0.02)

    def about(self):
        conn = self.hub.conns.get("bench")
        return conn.about if conn else None

    async def update(self, image):
        return await stickware.update("bench", image, self.told.append, self.hub)

    async def runs(self, image, trial=False):
        """That program, connected, and it does what a stick is for."""
        await self.until(lambda: self.about() and self.devices() == [ANY])
        self.assertEqual((self.about()["fw"], self.about()["build"], self.about()["trial"]),
                         (image.version, image.build, trial))
        link, data = await self.open(), os.urandom(500)
        await asyncio.to_thread(link.write, 2, data)
        self.assertEqual(await asyncio.to_thread(link.read, 0x82, 512), data)
        await asyncio.to_thread(link.close)

    async def makes_way(self, faults, why):
        """One with these faults is sent, isn't kept, and doesn't stand in the way of the next."""
        await self.on()
        with self.assertRaisesRegex(stickware.NoUpdate, f"wasn't kept: {why}.*It runs 1.1.0 again"):
            await self.update(stickware.read_image(program("1.2.0", faults)))
        await self.runs(self.old)
        good = stickware.read_image(program("1.2.1"))
        self.assertIn("it works, and stays: 1.2.1", await self.update(good))
        await self.runs(good)

    async def test_a_new_program_is_tried_and_kept_and_so_is_the_next(self):
        await self.on()
        for version in ("1.2.0", "1.3.0", "1.0.5"):
            new = stickware.read_image(program(version, size=random.randrange(1, 90_000)))
            self.told.clear()
            self.assertEqual(await self.update(new), f"it works, and stays: {version} ({new.build})")
            self.assertEqual([t.split(",")[0] for t in self.told[-3:]],
                             ["100% of it is there", "restarting into it", "it is back"])
            await self.runs(new)
            self.assertEqual((self.about()["started"], self.about()["not_kept"]), ("restart", ""))
        self.assertEqual(self.ends, [3, 3, 3])
        self.assertIn("runs 1.0.5", await self.update(new))         # (that one again: nothing is sent)
        self.pull()                                                 # and it stays through a power cut
        await self.until(lambda: len(self.ends) == 4)
        await self.runs(new)

    async def test_one_that_is_kept_is_let_be(self):
        """The watchdog that would have ended its trial (TRIAL_HARD_S) is off."""
        await self.on()
        new = stickware.read_image(program("1.2.0"))
        await self.update(new)
        await asyncio.sleep(12)
        self.assertEqual(self.ends, [3])
        await self.runs(new)

    async def test_one_that_crashes_makes_way(self):
        await self.makes_way("crashes", r"it crashed \(a\?b\?c\? at 0x4000abcd from 0x40001234")

    async def test_one_that_crashes_a_little_later_makes_way(self):
        await self.makes_way("falls", "it crashed")

    async def test_one_that_never_gets_through_to_puck_makes_way(self):
        await self.makes_way("deaf", "it didn't get through to Puck for long enough")

    async def test_one_that_hangs_makes_way(self):
        await self.makes_way("deaf hangs", "it hung")

    async def test_one_that_does_not_see_the_machine_makes_way(self):
        await self.makes_way("blind", "it didn't see what was plugged into the stick .067b:2303.")

    async def test_the_power_may_go_at_any_moment(self):
        await self.on()
        rng, now = random.Random(5), self.old
        for n in range(8):
            new = stickware.read_image(program(f"2.0.{n}", size=300_000))
            sending = asyncio.create_task(self.update(new))
            await asyncio.sleep(rng.choice((0.05, 0.1, 0.2, 0.3, 0.5, 1.5)))
            self.pull()
            try:
                await sending
                now = new
            except stickware.NoUpdate as e:
                self.assertRegex(str(e), "lost its power while it was on trial")
            await self.runs(now)
        self.assertNotIn(9, self.ends)

    async def test_a_connection_that_drops_is_no_more_than_a_delay(self):
        await self.on()
        new = stickware.read_image(program("1.2.0", size=300_000))
        sending = asyncio.create_task(self.update(new))
        await self.until(lambda: any("25%" in t for t in self.told))
        await self.hub.conns["bench"].ws.close()
        self.assertIn("it works, and stays", await sending)
        self.assertIn("starting again", self.told)
        await self.runs(new)

    async def test_nothing_but_a_whole_program_for_this_stick_is_taken(self):
        """What stickware.py wouldn't send, asked of the stick itself."""
        await self.on()
        conn, good = self.hub.conns["bench"], program("1.2.0", size=30_000)

        async def ask(op, **kw):
            got = await conn.request(op, 5, kind="update", **kw)
            return got.get("why") or got["ok"]

        async def send(data, sha=None, size=None, at=0):
            begun = await ask("begin", size=len(data) if size is None else size,
                              data=base64.b64encode(sha or hashlib.sha256(data).digest()).decode())
            if begun is not True:
                return begun
            for i in range(at, len(data), 16_384):
                sent = await ask("part", at=i, data=base64.b64encode(data[i:i + 16_384]).decode())
                if sent is not True:
                    return sent
            return await ask("install")
        torn = bytearray(good)
        torn[20_000] ^= 1
        for what, why, done in (
                ("another's program", "isn't a stick's program", send(program("9", project=b"someone_elses"))),
                ("no program", "isn't a stick's program", send(b"MZ" + bytes(5000))),
                ("another chip's", "for another chip", send(program("9", chip=9))),
                ("an older chip's", "for another chip", send(program("9", revisions=(100, 199)))),
                ("one with a byte wrong", "isn't what was sent", send(bytes(torn), sha=hashlib.sha256(good).digest())),
                ("one built wrong", "doesn't check out", send(bytes(torn))),
                ("half of one", "isn't all here", send(good[:16_384], size=len(good))),
                ("more than it was to be", "doesn't follow", send(good, size=20_000)),
                ("one that starts late", "doesn't follow", send(good, at=16_384)),
                ("one of no size", "couldn't read", send(good, size=0)),
                ("one that is too big", "doesn't fit", send(good, size=(3 << 20) + 1)),
                ("a part of none", "no program is on its way", ask("part", at=0, data="AAAA")),
                ("the end of none", "no program is on its way", ask("install")),
                ("a part without bytes", "couldn't read", ask("part", at=0)),
                ("a part nowhere", "couldn't read", ask("part", data="AAAA")),
                ("a sum too short", "couldn't read", ask("begin", size=30_000, data="AAAA")),
                ("something else", "no such op", ask("erase")),
                ("the one before, where there is none", "no program before this one", ask("back"))):
            with self.subTest(what):
                self.assertRegex(str(await done), why)
        self.assertIs(await ask("keep"), True)                      # (nothing to decide: it is kept already)
        self.assertEqual(self.ends, [])
        await self.runs(self.old)
        self.assertIs(self.hub.conns["bench"], conn)

    async def test_it_does_not_restart_while_the_machine_is_in_use(self):
        await self.on()
        link, new = await self.open(), stickware.read_image(program("1.2.0"))
        sending = asyncio.create_task(self.update(new))
        await self.until(lambda: any("in use" in t for t in self.told))
        for _ in range(20):
            await asyncio.to_thread(link.write, 2, b"abc")
            self.assertEqual(await asyncio.to_thread(link.read, 0x82, 64), b"abc")
        self.assertEqual(self.ends, [])
        await asyncio.to_thread(link.close)
        await sending
        await self.runs(new)

    async def test_puck_may_restart_while_one_is_on_trial(self):
        """It is kept by the Puck that is there when the time comes, which may never have heard of the update."""
        await self.on()
        new = stickware.read_image(program("1.2.0"))
        sending = asyncio.create_task(self.update(new))
        await self.until(lambda: self.about() and self.about()["trial"])
        sending.cancel()
        await self.runner.cleanup()
        self.hub = sticks.Hub()
        await self.serve()
        await self.until(lambda: self.about() and not self.about()["trial"])
        self.assertEqual(self.ends, [3])
        await self.runs(new)

    async def test_nor_is_one_that_is_blind_kept_by_a_puck_that_was_started_in_the_middle(self):
        """That one knew nothing of the machine it had to see (a review, 2026-12-23)."""
        await self.on()
        blind = stickware.read_image(program("1.2.0", "blind"))
        sending = asyncio.create_task(self.update(blind))
        await self.until(lambda: self.about() and self.about()["trial"])
        sending.cancel()
        await asyncio.gather(sending, return_exceptions=True)
        await self.runner.cleanup()
        self.hub = sticks.Hub()
        await self.serve()
        await self.runs(self.old)
        self.assertEqual(self.about()["not_kept"], blind.build)

    async def test_it_is_kept_though_it_is_slow_to_say_so(self):
        """Puck says that it stays while it is in the middle of one long read after another for the machine on it."""
        with mock.patch.object(sticks, "KEEP_ANSWER_S", 0.5):
            await self.on()
            new = stickware.read_image(program("1.2.0"))
            sending = asyncio.create_task(self.update(new))
            await self.until(lambda: self.about() and self.about()["trial"] and self.devices() == [ANY])
            link = await self.open()
            while not sending.done():
                with self.assertRaises(Timeout):
                    await asyncio.to_thread(link.read, 0x82, 64, 2000)
            await asyncio.to_thread(link.close)
        self.assertIn("it works, and stays", await sending)
        await self.runs(new)

    async def test_there_is_no_way_back_once_another_has_begun_to_come(self):
        """ESP-IDF forgets the one before with the first of the next. (host_ota.c didn't, and went on into one that was
        there and had never been installed.)"""
        await self.on()
        new, next_one = stickware.read_image(program("1.2.0")), program("1.3.0", size=30_000)
        await self.update(new)
        conn = self.hub.conns["bench"]

        async def ask(op, **kw):
            return await conn.request(op, 5, kind="update", **kw)
        await ask("begin", size=len(next_one), data=base64.b64encode(hashlib.sha256(next_one).digest()).decode())
        for at in range(0, len(next_one), 16_384):
            self.assertTrue((await ask("part", at=at, data=base64.b64encode(next_one[at:at + 16_384]).decode()))["ok"])
        self.assertRegex((await ask("back"))["why"], "no program before this one")
        self.pull()
        await self.until(lambda: len(self.ends) == 2)
        await self.runs(new)

    async def test_one_that_works_can_be_taken_back(self):
        await self.on()
        new = stickware.read_image(program("1.2.0"))
        await self.update(new)
        self.assertEqual(await stickware.back("bench", self.told.append, self.hub), f"it runs 1.1.0 ({self.old.build}) again")
        await self.runs(self.old)
        self.assertEqual(self.about()["not_kept"], new.build)
        with self.assertRaisesRegex(stickware.NoUpdate, "no program before this one"):
            await stickware.back("bench", self.told.append, self.hub)
        await self.update(new)
        await self.runs(new)

    async def allow(self, *devices):
        return await stickware.allow("bench", devices, self.told.append, self.hub)

    async def test_it_is_given_another_machine(self):
        """A stick set up for the NanoDrop, moved to something else: no need to carry it back to the computer."""
        await self.on()
        other = {**ANY, "dev": "0403:6001"}
        self.usb.unplug()
        await self.until(lambda: self.devices() == [])
        self.usb.plug(other["dev"])
        await self.until(lambda: self.hub.conns["bench"].others == [other])
        self.assertEqual(await self.allow(ANY["dev"], other["dev"]), "it serves 067b:2303,0403:6001 now")
        for _ in range(2):
            await self.until(lambda: self.devices() == [other])
            link, data = await asyncio.to_thread(sticks.StickUsb, "bench", other["dev"], "", self.hub), os.urandom(500)
            await asyncio.to_thread(link.write, 2, data)
            self.assertEqual(await asyncio.to_thread(link.read, 0x82, 512), data)
            before = self.hub.conns["bench"]
            self.pull()                                             # and it stays through a power cut
            await self.until(lambda: self.hub.conns.get("bench") not in (None, before))
        await self.until(lambda: self.devices() == [other])
        self.assertEqual(await self.allow(ANY["dev"]), "it serves 067b:2303 now")
        await self.until(lambda: self.hub.conns["bench"].others == [other])
        self.assertEqual((self.devices(), self.ends), ([], [3, -9, -9, 3]))

    async def test_what_it_serves_is_only_changed_to_a_list_of_devices(self):
        """What stickware.py wouldn't send, asked of the stick itself."""
        await self.on()
        conn = self.hub.conns["bench"]
        for wrong in ({}, {"devices": ""}, {"devices": 5}, {"devices": "NanoDrop"}, {"devices": "2457"},
                      {"devices": "2457:1002,"}, {"devices": ",2457:1002"}, {"devices": "2457:1002;067b:2303"},
                      {"devices": "2457:1002,067b"}, {"devices": "12457:1002"}, {"devices": "2457:10021"},
                      {"devices": ",".join(["2457:1002"] * 9)}, {"devices": "2457:1002," * 400}):
            with self.subTest(wrong):
                got = await conn.request("allow", 5, kind="update", **wrong)
                self.assertRegex(got["why"], "that isn't a list of devices it can keep")
        self.assertEqual((self.ends, self.about()["allow"]), ([], "067b:2303"))
        self.assertEqual(await self.allow(*[f"2457:{n:04x}" for n in range(8)]),
                         "it serves " + ",".join(f"2457:{n:04x}" for n in range(8)) + " now")
        self.assertEqual(self.ends, [3])

    async def test_that_waits_for_the_machine_to_be_free_too(self):
        await self.on()
        link = await self.open()
        asking = asyncio.create_task(self.allow(ANY["dev"], "0403:6001"))
        await self.until(lambda: any("in use" in t for t in self.told))
        self.assertEqual(self.ends, [])
        await asyncio.to_thread(link.close)
        self.assertIn("0403:6001 now", await asking)

    async def ethernet(self, to):
        return await stickware.ethernet("bench", to, self.told.append, self.hub)

    async def test_its_ethernet_is_switched_on_and_stays_what_it_was_told_to_be(self):
        await self.on()
        self.assertEqual((self.about()["ethernet"], self.hub.conns["bench"].wire), ("off", None))
        self.assertEqual(await self.ethernet("on"), "its Ethernet is on now")
        self.assertEqual(await self.ethernet("on"), "its Ethernet is on already")
        await self.until(lambda: self.hub.conns["bench"].wire)
        self.assertEqual(self.ends, [3])
        self.pull()                                                 # through a power cut...
        await self.until(lambda: len(self.ends) == 2 and self.about())
        self.assertEqual(self.about()["ethernet"], "on")
        new = stickware.read_image(program("1.2.0"))                # ...and with a new program
        await self.update(new)
        await self.runs(new)
        self.assertEqual(self.about()["ethernet"], "on")
        for to in ("192.168.100.101/24", "off"):
            self.assertEqual(await self.ethernet(to), f"its Ethernet is {to} now")
        await self.runs(new)

    async def test_and_is_told_nothing_it_can_t_be(self):
        """What stickware.py wouldn't send, asked of the stick itself."""
        await self.on()
        for wrong in ({}, {"to": ""}, {"to": 5}, {"to": "ON"}, {"to": "yes"}, {"to": "192.168.0.1"}, {"to": "192.168.0.0/24"},
                      {"to": "8.8.8.8/24"}, {"to": "192.168.0.1/24 "}, {"to": "on" * 300}):
            with self.subTest(wrong):
                got = await self.hub.conns["bench"].request("ethernet", 5, kind="update", **wrong)
                self.assertRegex(got["why"], "its Ethernet can't be that")
        self.assertEqual((self.ends, self.about()["ethernet"]), ([], "off"))

    async def test_it_does_not_restart_while_a_machine_on_its_cable_is_in_use_either(self):
        block = FakeBlock()
        self.addCleanup(block.close)
        self.env |= {"STICK_ETHERNET": "on", "STICK_REACH": "127.0.0.1"}
        await self.on()
        with mock.patch.object(sticks, "HUB", self.hub):
            w = await asyncio.to_thread(connect, f"stick:bench:{block.port}")
            asking = asyncio.create_task(self.ethernet("off"))
            await self.until(lambda: any("in use" in t for t in self.told))
            self.assertEqual(await asyncio.to_thread(Lines(w).ask, "SET?"), "OFF")
            self.assertEqual(self.ends, [])
            await asyncio.to_thread(w.close)
            self.assertEqual(await asking, "its Ethernet is off now")
        self.assertEqual(self.ends, [3])

    async def heating(self):
        """A machine on its cable that Puck has set to 60, and that is to be switched off should Puck go."""
        block = FakeBlock()
        self.addCleanup(block.close)
        self.env |= {"STICK_ETHERNET": "on", "STICK_REACH": "127.0.0.1"}
        await self.on()
        p = mock.patch.object(sticks, "HUB", self.hub)
        p.start()
        self.addCleanup(p.stop)
        w = await asyncio.to_thread(lambda: connect(f"stick:bench:{block.port}", last=b"OFF\r\n"))
        self.assertEqual(await asyncio.to_thread(Lines(w).ask, "SET 60"), "OK")
        self.assertEqual(block.set, 60)
        return block

    async def test_a_machine_hears_its_last_word_before_the_stick_restarts_too(self):
        """The review of 2026-12-23: only when Puck went. A stick that started again by itself left it as it was."""
        block = await self.heating()
        (self.flash / "radio").touch()                              # (gone from one moment to the next, in the middle of it)
        await self.until(lambda: self.ends)
        self.assertEqual((self.ends, block.asked, block.set), ([3], ["SET 60", "OFF"], None))
        await self.until(lambda: block.now == 0)

    async def test_and_before_one_it_was_told_to_make(self):
        """A connection Puck has left alone for a minute doesn't keep the stick from it."""
        block = await self.heating()
        await asyncio.sleep(61)
        self.assertEqual(await self.ethernet("off"), "its Ethernet is off now")
        self.assertEqual((self.ends, block.asked, block.set), ([3], ["SET 60", "OFF"], None))

    async def test_a_new_program_serves_what_the_one_before_did(self):
        await self.on()
        await self.allow("0403:6001", ANY["dev"])
        new = stickware.read_image(program("1.2.0"))
        await self.update(new)
        await self.runs(new)
        self.assertEqual(self.about()["allow"], "0403:6001,067b:2303")

    async def test_one_that_was_kept_and_then_cannot_start_makes_way_too(self):
        """It was kept with nothing plugged in, say, and crashes on the machine: it would never get as far as Puck."""
        await self.on()
        sour = stickware.read_image(program("1.2.0", "sours"))
        await self.update(sour)
        await self.runs(sour)
        self.pull()
        await self.until(lambda: len(self.ends) == 6)
        await self.runs(self.old)
        self.assertEqual(self.ends, [3, -9, 4, 4, 4, 3])
        self.assertEqual((self.about()["not_kept"], self.about()["started"], self.about()["why"]),
                         (sour.build, "restart", "the program before crashed or hung 3 times in a row"))
        self.assertIn("a?b?c?", self.about()["crash"])               # (and where: Puck hears of it)
        good = stickware.read_image(program("1.2.1"))
        self.assertIn("it works, and stays: 1.2.1", await self.update(good))
        await self.runs(good)

    async def test_one_whose_usb_hangs_at_every_start_makes_way_too(self):
        """It was kept, and then a machine is plugged in that the USB library hangs on. The stick restarts by itself then,
        and that counted for nothing: it went on for ever (a review, 2026-12-23)."""
        self.env["STICK_WELL"] = "60"
        await self.on()
        new = stickware.read_image(program("1.2.0"))
        await self.update(new)
        self.usb.unplug()
        await self.until(lambda: self.devices() == [])
        self.usb.meets = ["hang"] * 3
        self.usb.plug()
        await self.until(lambda: len(self.ends) == 5, 80)
        await self.runs(self.old)
        self.assertEqual(self.ends, [3] * 5)
        self.assertEqual((self.about()["not_kept"], self.about()["started"], self.about()["why"]),
                         (new.build, "restart", "the program before crashed or hung 3 times in a row: the USB is stuck"))

    async def test_a_radio_that_fails_is_not_held_against_it(self):
        """That is another chip: the program before this one would do no better, and this one is the good one."""
        await self.on()
        stray = stickware.read_image(program("1.2.0", "strays"))
        await self.update(stray)
        self.pull()
        await self.until(lambda: len(self.ends) >= 9, 60)
        self.assertEqual((self.ends[:2], set(self.ends[2:])), ([3, -9], {3}))
        await self.until(lambda: self.about())
        self.assertEqual((self.about()["build"], self.about()["not_kept"], self.about()["started"], self.about()["why"]),
                         (stray.build, "", "restart", "the radio stopped answering"))

    async def test_what_is_left_in_its_memory_is_believed_only_where_it_makes_sense(self):
        """After a power cut, or another program, it may hold anything; and what it says is said once."""
        self.env["STICK_WELL"] = "600"
        await self.on()
        ours, older, hung = 0x50756C00, 0x50756B00, 0x68756E67
        for ended, left, started, why in (
                ("restart", (ours + 1, 0, b'a"b\\c\n\xff' + 100 * b"x"), "restart", "a?b?c??" + 88 * "x"),
                ("restart", (ours, hung, b"the USB is stuck"), "hang", "the USB is stuck"),
                ("hang", None, "hang", ""), ("restart", (0x12345678, hung, b"anything"), "restart", ""),
                ("restart", (older, hung, b"?{"), "restart", ""),   # (what 1.1.0 left there: seen on the board)
                ("power", (ours, hung, b"anything"), "power", ""), ("crash", (ours, hung, b"anything"), "crash", "")):
            with self.subTest(ended=ended, left=left):
                before = self.hub.conns["bench"]
                (self.flash / "ended").write_text(ended)
                if left:
                    with open(self.flash / "rtc", "r+b") as f:       # (in place: it is that program's memory)
                        f.write(struct.pack("<II96s", *left))
                self.stick.kill()
                await self.until(lambda: self.hub.conns.get("bench") not in (None, before) and self.about())
                self.assertEqual((self.about()["started"], self.about()["why"]), (started, why))

    async def test_the_power_going_in_between_starts_the_count_again(self):
        await self.on()
        await self.update(stickware.read_image(program("1.2.0", "sours")))
        for n in range(4):
            self.pull()
            await self.until(lambda: len(self.ends) == 4 + 3 * n)
            await asyncio.sleep(0.3)                                # (it has started again, and has 0.7 s to live)
        self.assertEqual(self.ends, [3, *[-9, 4, 4] * 4])

    async def test_one_that_is_up_for_long_before_it_crashes_is_let_be(self):
        await self.on()
        tired = stickware.read_image(program("1.2.0", "tires"))
        await self.update(tired)
        self.pull()
        await self.until(lambda: len(self.ends) == 7, 60)
        await self.runs(tired)
        self.assertEqual(self.ends, [3, -9, 4, 4, 4, 4, 4])

    async def test_and_one_with_none_before_it_goes_on_trying(self):
        (self.flash / "slot0").write_bytes(program("1.1.0", "sours"))
        await self.serve()
        await self.start()
        for _ in range(6):
            self.assertEqual(await asyncio.wait_for(self.stick.wait(), 10), 4)
            await self.listening
            await self.launch()
        self.assertFalse(self.heard("back to the one before"))

    async def test_flash_that_cannot_be_written_is_said(self):
        await self.on()
        (self.flash / "worn").touch()
        with self.assertRaisesRegex(stickware.NoUpdate, "couldn't be written"):
            await self.update(stickware.read_image(program("1.2.0")))
        self.assertEqual(self.ends, [])
        await self.runs(self.old)


if __name__ == "__main__":
    unittest.main()
