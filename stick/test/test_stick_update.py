"""A new program for the stick, over its connection: Puck's side of it (server: machines/stickware.py) and the stick's
(main/update.c and main/link.c, the firmware's own code), on host/main/host_ota.c's stand-in for the boot loader, the
flash and the chip's watchdog. Whatever is sent, and whenever the power or the connection goes, a stick is there
afterwards that runs a program that works, and can be sent another.

Run with test_stick_link.py, and skipped when that is."""

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import random
import signal
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_stick_link import ANY, ND, FakeND, Linked

from fake_block import FakeBlock
from puck_server.machines import sticknet, sticks, stickware
from puck_server.machines.usb import Timeout, UsbError
from puck_server.machines.wire import Lines, connect


def program(version, faults="", size=60_000, project=b"puck_stick", chip=0x12, revisions=(300, 399), board="p4-nano"):
    """As ESP-IDF builds one, around nothing that could run; its faults are for host_ota.c. board "": it doesn't say."""
    rng = random.Random(version + faults + board)
    to = struct.pack("<I28s", 0x64426B50, board.encode()) if board else bytes(32)
    head = struct.pack("<BBBBIB3sHBHH4sB", 0xE9, 1, 2, 0x4F, 0, 0xEE, b"", chip, 0, *revisions, b"", 1) + bytes(8)
    about = struct.pack("<II8s32s32s16s16s32s32s", 0xABCD5432, 0, b"", version.encode(), project, b"", b"", b"",
                        rng.randbytes(32)).ljust(256, b"\0")
    data = head + about + to + faults.encode() + b"\0" + stickware.UPDATES + rng.randbytes(size)
    return data + hashlib.sha256(data).digest()


class Updates(Linked):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.flash = Path(folder.name)
        self.env = {"STICK_FLASH": folder.name, "STICK_ALLOW": ANY["dev"]}
        for where, what, value in ((sticks, "KEEP_AFTER_S", 2.5), (sticks, "LOOK_FOR_S", 1.5), (stickware, "LOOK_S", 0.05),
                                   (stickware, "BACK_S", 20.0), (stickware, "TRIAL_S", 30.0), (sticks, "MY_NAME", "")):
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
        with contextlib.suppress(ProcessLookupError):                   # (it was just starting again by itself)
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
        bad = stickware.read_image(program("1.2.0", faults))
        with self.assertRaisesRegex(stickware.NoUpdate, f"wasn't kept: {why}.*It runs 1.1.0 again"):
            await self.update(bad)
        await self.runs(self.old)
        self.assertEqual((self.about()["not_kept"], self.about()["ran"]), (bad.build, bad.build))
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

    async def test_one_that_does_not_say_which_board_it_is_for_is_for_the_first(self):
        """There was one type of board when it was built."""
        await self.on()
        self.assertEqual(self.about()["board"], "p4-nano")
        old = stickware.read_image(program("1.4.0", board=""))
        self.assertIn("it works, and stays", await self.update(old))
        await self.runs(old)

    async def test_puck_has_another_address(self):
        """The router gave its machine another one after a power cut, and each stick would have needed its cable."""
        await self.on()
        with mock.patch.object(sticks, "MY_NAME", "tiinyhost"):
            self.pull()
            await self.until(lambda: (self.flash / "nvs-called").exists())
        self.assertEqual((self.flash / "nvs-called").read_text(), "tiinyhost")
        self.env |= {"STICK_PUCK": "127.0.0.77", "STICK_FOUND": "tiinyhost=127.0.0.1"}
        for n in range(2):                                          # (the second: Puck starts again, and is where it was found)
            self.said.clear()
            if n:
                await self.runner.cleanup()
                self.hub = sticks.Hub()
                await self.serve()
            else:
                self.pull()
            await self.until(lambda: self.said and self.about())
            await self.runs(self.old)
            self.assertEqual([line for line in self.said if "can't reach Puck at 127.0.0.77" in line or "is at" in line][2 * (not n):], [])
        self.env["STICK_FOUND"] = "tiinyhost=127.0.0.78"            # (whoever says that this is them has to be Puck, too)
        self.said.clear()
        self.pull()
        await self.until(lambda: sum("can't reach Puck at 127.0.0.78" in line for line in self.said) == 2)
        self.env["STICK_PUCK"] = "127.0.0.1"
        self.pull()
        await self.until(lambda: self.said and self.about())

    async def test_another_goes_by_pucks_name_while_puck_is_away(self):
        """A computer that took that name, say. Puck is looked for where it always was as well, in turn."""
        await self.on()
        (self.flash / "nvs-called").write_text("tiinyhost")
        self.env["STICK_FOUND"] = "tiinyhost=127.0.0.78"
        await self.runner.cleanup()
        self.pull()
        self.said.clear()
        await self.until(lambda: any("can't reach Puck at 127.0.0.78" in line for line in self.said))
        starts, self.hub = len(self.ends), sticks.Hub()
        await self.serve()
        await self.until(lambda: self.about())
        self.assertEqual(len(self.ends), starts)

    async def test_a_name_that_is_none_is_not_kept(self):
        await self.on()
        for name in ("", "Tiiny", "tiiny.local", "-tiiny", "x" * 64, 'ti"iny'):
            got = await self.hub.conns["bench"].request("called", 5, kind="update", to=name)
            self.assertEqual((got["ok"], got.get("why")), (False, "that isn't a name it can keep"), name)
        self.assertFalse((self.flash / "nvs-called").exists())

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

    async def test_one_that_dies_before_its_first_line_makes_way(self):
        """The first real board, 2026-12-28: a program died at its first instruction, before it could note that it was there.
        Puck took it for a power cut and sent it again and again. And the one before it counted that among its own crashes:
        after two of them it left the Ethernet off for an hour."""
        await self.makes_way("dies", "it hung")
        with self.assertRaises(stickware.NotKept):
            await self.update(stickware.read_image(program("1.2.2", "dies")))
        with self.assertRaises(stickware.NotKept):
            await self.update(stickware.read_image(program("1.2.3", "crashes")))
        self.assertEqual((self.flash / "rtc").read_bytes()[0], 0)               # (none of them its own)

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
        rng = random.Random(5)
        for n in range(8):
            new = stickware.read_image(program(f"2.0.{n}", size=300_000))
            sending = asyncio.create_task(self.update(new))
            await asyncio.sleep(rng.choice((0.05, 0.1, 0.2, 0.3, 0.5, 1.5)))
            self.pull()
            await sending                                           # (what doesn't get there, or not to its end, goes once more)
            await self.runs(new)
        self.assertNotIn(9, self.ends)
        self.assertIn("its power was off while the new program was on trial", self.told)

    async def test_it_comes_to_its_program_by_itself_whatever_goes_off_meanwhile(self):
        """One for the whole net (machines/sticknet.py), and then the power of the stick or of Puck's machine goes, at any
        moment of it and more than once. Nobody sees to that stick (2026-12-28)."""
        for what, value in (("SETTLE_S", 0.0), ("QUIET_S", 0.0), ("LOOK_S", 0.05), ("AGAIN_S", 0.3)):
            self.enterContext(mock.patch.object(sticknet, what, value))
        self.addAsyncCleanup(lambda: self.hub.let_go())
        await self.on()
        rng, went = random.Random(11), []
        for n in range(6):
            new = stickware.read_image(program(f"2.0.{n}", size=300_000))
            await sticknet.take(new.data, self.told.append, self.hub)
            put = asyncio.create_task(sticknet.take(json.dumps({"builds": [new.build]}).encode(), self.told.append, self.hub))
            for _ in range(rng.choice((1, 2, 3))):
                await asyncio.sleep(rng.choice((0.05, 0.1, 0.2, 0.4, 0.8, 1.5, 2.5)))
                went.append(rng.choice(("the stick", "Puck")))
                if went[-1] == "the stick":
                    self.pull()
                    continue
                put.cancel()
                await asyncio.gather(put, return_exceptions=True)
                await self.hub.let_go()
                await self.runner.cleanup()
                self.hub = sticks.Hub()
                await self.serve()
            await self.until(lambda new=new: self.about() and self.about()["build"] == new.build and not self.about()["trial"], 60)
            await self.runs(new)
            await asyncio.gather(put, return_exceptions=True)
        self.assertEqual({*went}, {"the stick", "Puck"})
        self.assertNotIn(9, self.ends)
        self.assertEqual([p.name for p in (sticknet._folder()).iterdir()], [f"{new.build}.bin"])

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
                ("another board's", "for another type of board", send(program("9", board="p4-nan"))),
                ("another one's", "for another type of board", send(program("9", board="p4-nano-but-of-27-letters"))),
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

    async def test_what_its_cable_led_to_is_there_after_the_next_start(self):
        """(main/config.c. What it does with that is in test_stick_cable.py and test_stick_wire.py.)"""
        machine = "machine 001122aabb09"
        for n, (leads, kept) in enumerate((("1", machine), ("2", "network"), (None, "network"))):
            self.env = {k: v for k, v in self.env.items() if k != "STICK_LEADS"} | ({"STICK_LEADS": leads} if leads else {})
            if not n:
                await self.on()
            else:
                self.pull()
            await self.until(lambda n=n: sum("its cable led to" in line for line in self.said) == n + 1)
            await self.until(lambda kept=kept: (self.flash / "nvs-led").exists() and (self.flash / "nvs-led").read_text() == kept)
        def led():
            return [line.split('"')[1] for line in self.said if "its cable led to" in line]
        self.assertEqual(led(), ["", machine, "network"])
        for n, odd in enumerate(("something else", "machine", "something else that is longer than there is room for")):
            (self.flash / "nvs-led").write_text(odd)                # (one from a program that knows more than this one, or less)
            self.pull()
            await self.until(lambda n=n: len(led()) == 4 + n)
            self.assertEqual(led()[-1], "")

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

    async def test_it_says_which_program_ran_before_it(self):
        """After a power cut the old one crashed, or gave up on a Puck that was away, and that was held against the new one,
        which it had made way for hours before: no stick was given that any more (the review of 2026-12-28)."""
        def says():
            return self.about()["not_kept"], self.about()["started"], self.about()["ran"]

        async def ends(how, left=None):
            before = self.hub.conns["bench"]
            (self.flash / "ended").write_text(how)
            if left is not None:
                with open(self.flash / "rtc", "r+b") as f:
                    f.seek(104)
                    f.write(left)
            self.stick.kill()
            await self.until(lambda: self.hub.conns.get("bench") not in (None, before) and self.about())
        await self.on()
        self.assertEqual(says(), ("", "power", ""))
        bad = stickware.read_image(program("1.2.0", "crashes"))
        with self.assertRaises(stickware.NotKept):
            await self.update(bad)
        self.assertEqual(says(), (bad.build, "crash", bad.build))
        for how in ("restart", "crash", "hang"):
            await ends(how)
            self.assertEqual(says(), (bad.build, how, self.old.build))
        for how in ("power", "low power"):
            await ends(how)
            self.assertEqual((says()[0], says()[2]), (bad.build, ""))
        for left in (bytes(17), 17 * b"\xff", b"0123456789abcde\0\0", b"0123456789ABCDEF\0", b'0123"56789abcdef\0'):
            await ends("crash", left)                               # (one from before it could tell, or whatever is there)
            self.assertEqual(says(), (bad.build, "crash", ""))
        good = stickware.read_image(program("1.2.1"))
        await self.update(good)
        self.assertEqual(says(), ("", "restart", good.build))       # (the one before it says so, in case that one can't)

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


class ItsEthernetGoesWrong(Updates):
    """What is around its Ethernet chip can't be taken apart: the stick starts again (main/wire.c: again), and that must not
    be in the middle of something on its USB. How long that is left alone first is shorter here than on the board, five
    seconds instead of sixty (host/main/CMakeLists.txt). The review of 2026-12-28 found three ways round it."""

    QUIET_S = 5.0

    async def with_it(self, device=None):
        self.env |= {"STICK_ALLOW": f"{ND['dev']},{ANY['dev']}"}
        await self.serve()
        await self.start(device)
        self.power = asyncio.create_task(self.again())
        await self.until(lambda: self.about() and self.devices() == [self.usb.it])
        self.dev = {"dev": self.usb.it["dev"], "serial": ""}

    async def again(self):
        while True:
            self.ends.append((await self.stick.wait(), time.monotonic()))
            await self.listening
            await asyncio.sleep(0.5)
            await self.launch()

    def goes_wrong(self):
        (self.flash / "sick").write_text("")

    async def starts_again(self, after):
        """...and not before it had been left alone for that long."""
        await self.until(lambda: self.ends, self.QUIET_S + 6)
        self.assertGreater(self.ends[0][1] - after, self.QUIET_S - 1.1)
        await self.until(lambda: self.about() and self.about()["why"] == "its Ethernet doesn't work" and self.devices() == [self.usb.it])
        self.assertEqual((len(self.ends), self.about()["started"]), (1, "hang"))

    async def test_it_starts_again_once_nothing_is_asked_of_the_usb(self):
        await self.with_it()
        await self.runs(self.old)
        self.goes_wrong()
        await self.starts_again(time.monotonic())

    async def test_the_first_thing_in_a_while(self):
        """...that is still going on: it was only looked at when the last one ended, and this was cut off after a second."""
        await self.with_it()
        await asyncio.sleep(self.QUIET_S + 0.5)
        conn = self.hub.conns["bench"]
        long = asyncio.create_task(conn.request("read", 14, **self.dev, ep=0x87, size=64, timeout_ms=9000))
        await asyncio.sleep(0.5)
        self.goes_wrong()
        self.assertEqual((await long)["error"], "timeout")
        self.assertEqual(self.ends, [])
        await self.starts_again(time.monotonic())

    async def test_what_is_being_reset_is_in_use(self):
        """It is off the USB for a moment then, and nothing that isn't there counted as in use."""
        await self.with_it()
        link = await self.open()
        self.goes_wrong()
        until = time.monotonic() + self.QUIET_S + 3
        while time.monotonic() < until:
            await asyncio.to_thread(link.reset)
            await asyncio.sleep(0.3)
        self.assertEqual(self.ends, [])
        await asyncio.to_thread(link.close)
        await self.starts_again(time.monotonic() - 1)

    async def test_a_nanodrop_that_drops_off_with_its_lamp_lit(self):
        """As it did four times on 2026-12-23, to be back a second later, still lit. The stick starts again only once that is
        over: until it had, nobody was there to put the lamp out."""
        fake = FakeND(clock=time.monotonic)
        await self.with_it(fake)
        await self.until(lambda: b"\x0f\x00" in fake.told)
        link = await self.open()
        flash = [("write", 2, b"\x03\xff"), ("wait", 0.024), ("write", 2, b"\x03\x00")]
        await asyncio.to_thread(link.run, flash)
        self.goes_wrong()
        await asyncio.sleep(1.5)
        before = len(fake.burns)
        fake.drops_on = {b"\x03\xff": 1}
        run = asyncio.create_task(asyncio.to_thread(link.run, flash))
        await self.until(lambda: self.usb.shut, 3)
        self.usb.unplug()
        await asyncio.sleep(1.0)
        self.usb.plug()
        with self.assertRaises(UsbError):
            await run
        await self.until(lambda: not fake.lamp, 3)
        self.assertLess(sum(off - on for on, off, _ in fake.burns[before:]), 2.0)
        self.assertEqual(self.ends, [])
        await self.starts_again(time.monotonic() - 1)


if __name__ == "__main__":
    unittest.main()
