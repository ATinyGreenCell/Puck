"""A stick's own program, and which machine it serves, changed over its connection: Puck's side of it (machines/
stickware.py, machines/sticks.py, the local routes and tools/puck machines), against a stick that is a few lines of
Python. The real one's code has tests of its own, with ESP-IDF (stick/test)."""

import asyncio
import base64
import contextlib
import hashlib
import io
import json
import os
import random
import socket
import struct
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import aiohttp
from aiohttp import web

import quick
import test_skeleton
from fake_block import FakeBlock, speaks
from puck_server import app as puck_app
from puck_server import config, machines
from puck_server.machines import nanodrop, panel, skeleton, softstick, sticknet, sticks, stickware, wire
from puck_server.machines.__main__ import main
from puck_server.machines.stickware import NoUpdate
from puck_server.machines.usb import UsbError

ND = {"dev": "2457:1002", "serial": "", "product": "NanoDrop Device"}
OTHER = {"dev": "067b:2303", "serial": "", "product": "USB-Serial"}


def program(version, size=30_000, project=b"puck_stick", chip=0x12, revisions=(300, 399), says=stickware.UPDATES,
            board="p4-nano"):
    """As ESP-IDF builds one, around nothing that could run. board "": from before a program said which it is for."""
    rng = random.Random(f"{version} {revisions} {board}")
    to = struct.pack("<I28s", 0x64426B50, board.encode()) if board else bytes(32)
    head = struct.pack("<BBBBIB3sHBHH4sB", 0xE9, 1, 2, 0x4F, 0, 0xEE, b"", chip, 0, *revisions, b"", 1) + bytes(8)
    about = struct.pack("<II8s32s32s16s16s32s32s", 0xABCD5432, 0, b"", version.encode(), project, b"", b"", b"",
                        rng.randbytes(32)).ljust(256, b"\0")
    data = head + about + to + says + rng.randbytes(size)
    return data + hashlib.sha256(data).digest()


class Stick:
    """What Puck sees of one: it connects, says what it runs, and does as it is asked. A new program does what
    `becomes` says of its version."""

    def __init__(self, url, key, name="bench"):
        self.url, self.key, self.name = url, key, name
        self.runs = self.before = stickware.read_image(program("1.1.0"))
        self.devices, self.allow, self.rev, self.ethernet, self.wire = [ND], "2457:1002", 302, "off", None
        self.more = {}                                      # said of itself, besides the rest
        self.trial, self.not_kept, self.says_ran = False, "", True     # (one from before 1.5.0 doesn't say what ran before)
        self.starts_for("power")
        self.lasts = None                                   # once a new program has been kept: seconds, each time
        self.installed = False
        self.becomes, self.asked, self.busy, self.cut_at = {}, [], 0, []
        self.says_about, self.fw, self.starts = True, "puck-stick 1.1.0 esp32p4", 0
        self.notes = []
        self.not_yet = ()                                   # the starts after which it hasn't seen what is plugged in

    def starts_for(self, started, why="", crash=False, ran=None):
        """Why it starts again, as it says then. ran: which program that was, if not the one it runs."""
        ran = ran or self.runs
        self.started, self.why, self.boot = started, why, os.urandom(4).hex()
        self.ran = "" if started in ("power", "low power") else ran.build          # (its memory doesn't last without power)
        self.crash = f"main at 0x4000abcd from 0x40001234, cause 7, build {ran.build}" if crash or started == "crash" else ""

    async def live(self):
        while True:
            self.starts += 1
            ended = "cut"
            with contextlib.suppress(aiohttp.ClientError, asyncio.TimeoutError, ConnectionError):
                ended = await self.connection()
            if ended == "never":
                return
            if self.installed:                              # the first start of a new program
                self.installed, self.trial = False, True
            elif self.trial and ended != "cut":             # it stopped on trial: the one before is back
                self.trial, self.not_kept, self.runs = False, self.runs.build, self.before
            await asyncio.sleep(0.02)

    async def connection(self):
        """Until it ends: "cut" when it is only that, and not the stick starting again."""
        fate = self.becomes.get(self.runs.version, "") if self.trial else ""
        if isinstance(fate, list):                          # (another one each time)
            fate = fate.pop(0) if fate else ""
        if fate == "never":
            return fate
        if fate in ("crash", "hang", "power", "low power", "restart"):
            self.starts_for(fate, {"hang": "the USB is stuck", "restart": "it didn't get through to Puck for long enough"}.get(fate, ""))
            return None
        async with aiohttp.ClientSession() as http, http.ws_connect(self.url) as ws:
            nonce, cnonce = json.loads((await ws.receive(5)).data)["nonce"], os.urandom(32).hex()
            await ws.send_json({"type": "hello", "v": 1, "stick": self.name, "cnonce": cnonce, "fw": self.fw,
                                "devices": [] if fate == "blind" or self.starts in self.not_yet else self.devices,
                                "mac": sticks.mac(self.key, f"puck-stick v1 hello|{nonce}|{cnonce}|{self.name}")})
            json.loads((await ws.receive(5)).data)
            self.skey, self.out, last = sticks.session_key(self.key, nonce, cnonce), 0, 0
            if self.says_about:
                await self.say(ws, {"type": "about", "fw": self.runs.version, "build": self.runs.build, "chip": "esp32p4",
                                    "rev": self.rev, "room": 3 << 20, "trial": self.trial, "started": self.started,
                                    "why": self.why, "not_kept": self.not_kept, "crash": self.crash, "boot": self.boot,
                                    "allow": self.allow, "ethernet": self.ethernet,
                                    **({"ran": self.ran} if self.says_ran else {}), **self.more})
            if self.wire and fate != "no wire":
                await self.say(ws, {"type": "wire", **self.wire})
            for text in self.notes:
                await self.say(ws, {"type": "note", "text": text})
            if self.lasts:
                asyncio.get_running_loop().call_later(self.lasts, lambda: asyncio.ensure_future(ws.close()))
            if fate == "soon":
                await asyncio.sleep(0.05)
                self.starts_for("crash")
                return None
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                o = sticks.unseal(self.skey, b"B", msg.data, last)
                last = o["seq"]
                if self.cut_at and o["op"] == "part" and o["at"] >= self.cut_at[0]:
                    self.cut_at.pop(0)
                    return None
                why = await self.do(o)
                await self.say(ws, {"type": "update", "id": o["id"], **(
                    {"ok": True} if why is None else
                    {"ok": False, "error": "busy" if why == "busy" else "refused", "why": why})})
                if why is None and o["op"] in ("install", "back", "allow", "ethernet"):
                    return None
        return "cut"

    async def say(self, ws, obj):
        self.out += 1
        await ws.send_str(sticks.seal(self.skey, b"S", {**obj, "seq": self.out}))

    async def do(self, o):
        op, data = o["op"], base64.b64decode(o.get("data", ""))
        self.asked.append(op)
        if op in ("install", "back", "allow", "ethernet"):
            if self.busy:
                self.busy -= 1
                return "busy"
            ran = self.runs
        if op == "begin":
            self.coming, self.sum, self.size = b"", data, o["size"]
        elif op == "part":
            if o["at"] != len(self.coming):
                return "a part that doesn't follow the one before"
            self.coming += data
        elif op == "install":
            if len(self.coming) != self.size or hashlib.sha256(self.coming).digest() != self.sum:
                return "what came isn't what was sent"
            self.before, self.runs = self.runs, stickware.read_image(self.coming)
            self.installed, self.not_kept = True, ""
        elif op == "keep":
            self.trial = False
        elif op == "back":
            if self.before is self.runs:
                return "there is no program before this one to go back to"
            self.trial, self.runs, self.not_kept, self.before = False, self.before, self.runs.build, self.before
        elif op == "allow":
            self.allow = o["devices"]
        elif op == "ethernet":
            self.ethernet = o["to"]
        if op in ("install", "back", "allow", "ethernet"):
            self.starts_for("restart", ran=ran)
        return None


class Sticks(quick.Case):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for where, what, value in (
                (sticks, "keys_file", lambda: self.folder / "stick-keys.json"), (sticks, "KEEP_AFTER_S", 0.1),
                (sticks, "LOOK_FOR_S", 0.1), (stickware, "LOOK_S", 0.01), (stickware, "BACK_S", 3.0),
                (stickware, "TRIAL_S", 3.0), (stickware, "ANSWER_S", 1.0), (stickware, "ABOUT_S", 0.3),
                (stickware, "IN_USE_S", 0.4)):
            p = mock.patch.object(where, what, value)
            p.start()
            self.addCleanup(p.stop)
        self.hub, self.told, self.lives = sticks.Hub(), [], []
        self.url = f"ws://127.0.0.1:{await self.serve()}{sticks.PATH}"
        self.stick = await self.another("bench")
        self.old, self.new = self.stick.runs, stickware.read_image(program("1.2.0"))

    async def serve(self, port=0):
        app = web.Application()
        app.router.add_get(sticks.PATH, self.hub.handle)
        self.runner = web.AppRunner(app, shutdown_timeout=0.2)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", port)
        await site.start()
        return site._server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        for t in self.lives:
            t.cancel()
        await asyncio.gather(*self.lives, return_exceptions=True)
        await self.runner.cleanup()

    async def another(self, name, **kw):
        key = os.urandom(32)
        sticks.set_stick_key(name, key.hex())
        stick = Stick(self.url, key, name)
        for k, v in kw.items():
            setattr(stick, k, v)
        self.lives.append(asyncio.create_task(stick.live()))
        await self.until(lambda: name in self.hub.conns and (self.hub.conns[name].about or not stick.says_about))
        return stick

    async def until(self, true, seconds=5.0):
        async with asyncio.timeout(seconds):
            while not true():
                await asyncio.sleep(0.005)

    async def update(self, image=None, stick="bench"):
        return await stickware.update(stick, image or self.new, self.told.append, self.hub)


class Notes(Sticks):
    async def test_each_is_a_line_in_the_log_and_no_more_than_that(self):
        """How a device left, and what the stick did with its lamp (2026-12-23): or whatever else it may send."""
        notes = ["2457:1002 left: it let go of the bus", "two\nlines\x1b[31m", "x" * 1000, 7, None]
        with self.assertLogs(sticks.log, "INFO") as logged:
            await self.another("other", notes=notes)
            await self.until(lambda: sum(" stick other: " in f" {line.split(':', 2)[-1]}" for line in logged.output) == 5)
        self.assertEqual([line.split("stick other: ", 1)[1] for line in logged.output if "stick other: " in line],
                         ["2457:1002 left: it let go of the bus", "two?lines?[31m", "x" * 300, "7", ""])
        self.assertIn("other", self.hub.conns)


class Updates(Sticks):
    async def test_one_that_works_stays(self):
        self.assertEqual(await self.update(), f"it works, and stays: 1.2.0 ({self.new.build})")
        self.assertEqual((self.stick.runs, self.stick.trial), (self.new, False))
        self.assertEqual(self.stick.asked, ["begin", *["part"] * 3, "install", "keep"])
        self.assertEqual(self.told, [f"1.1.0 ({self.old.build}) now, 1.2.0 ({self.new.build}) coming: 29 KB",
                                     "25% of it is there", "75% of it is there", "100% of it is there",
                                     "restarting into it", "it is back, running 1.2.0, on trial for a minute or so"])
        self.assertIn("already", await self.update())
        self.assertEqual(len(self.stick.asked), 6)

    async def test_what_is_out_of_sight_as_it_is_installed_has_to_be_seen_all_the_same(self):
        """A NanoDrop is gone for a moment after each measurement, and that is when the stick is free to restart; and a
        stick that has just started hasn't found it yet. "Nothing is plugged in" was what a new program had to see."""
        self.stick.becomes = {"1.2.0": "blind"}

        def say(text):
            if text.startswith("100%"):
                self.hub.conns["bench"].plugged([])
        with self.assertRaisesRegex(NoUpdate, r"didn't see what was plugged into the stick \(2457:1002\)"):
            await stickware.update("bench", self.new, say, self.hub)
        for cut_at in (0, 15_000):
            with self.subTest(cut_at):
                await self.until(lambda: self.hub.conns.get("bench") and self.hub.conns["bench"].devices)
                self.stick.cut_at, self.stick.not_yet = [cut_at], (self.stick.starts + 1,)
                self.told.clear()
                with self.assertRaisesRegex(NoUpdate, "didn't see what was plugged into the stick"):
                    await self.update()
                self.assertIn("starting again", self.told)
                self.assertEqual(self.stick.runs, self.old)

    async def test_and_so_has_the_machine_on_its_ethernet(self):
        """A program that lost that alone was kept, and the machine there was out of reach until somebody saw it."""
        self.stick.wire = {"link": True, "mbps": 100, "role": "serves", "ip": "192.168.77.1/24",
                           "peers": [{"ip": "192.168.77.2", "name": "cycler"}]}
        await self.hub.conns["bench"].ws.close()
        await self.until(lambda: "bench" in self.hub.conns and self.hub.conns["bench"].wire)
        self.stick.becomes = {"1.2.0": "no wire"}
        with self.assertRaisesRegex(NoUpdate, r"didn't see what was plugged into the stick \(its Ethernet\)"):
            await self.update()
        self.assertEqual(self.stick.runs, self.old)
        self.assertIn("it works", await self.update(stickware.read_image(program("1.3.0"))))
        self.stick.wire["peers"] = []                               # (a cable with nobody at its end is nothing to look for)
        await self.hub.conns["bench"].ws.close()
        await self.until(lambda: "bench" in self.hub.conns and self.hub.conns["bench"].wire)
        self.stick.becomes = {"1.4.0": "no wire"}
        self.assertIn("it works", await self.update(stickware.read_image(program("1.4.0"))))

    async def test_a_run_on_the_machine_there_is_not_cut_off(self):
        """The stick knows whether somebody is talking to it, and not that it has been cycling for an hour by itself."""
        cycler = machines.Machine(id="cycler", called="the cycler", kind="nanodrop", address="stick:bench/192.168.77.2:7000")
        other = machines.Machine(id="other", called="another", kind="nanodrop", address="stick:bench2")
        busy = {"cycler": 3, "other": 10**6}

        async def how(m, quiet=False):
            self.assertTrue(quiet)
            busy[m.id] -= 1
            return machines.Reading([], busy=busy[m.id] >= 0)
        with mock.patch.object(machines, "read", lambda: [other, cycler]), mock.patch.object(machines, "status", how):
            self.assertIn("it works", await self.update())
            self.assertEqual(self.told.count("the cycler is in use: it restarts when that is over"), 1)
            self.assertEqual((self.stick.asked.count("install"), busy["other"]), (1, 10**6))
            busy["cycler"] = 10**6
            for job in (self.update(stickware.read_image(program("1.3.0"))), stickware.back("bench", self.told.append, self.hub),
                        stickware.ethernet("bench", "on", self.told.append, self.hub)):
                with self.assertRaisesRegex(NoUpdate, "the cycler is in use, and was all this time"):
                    await job
        self.assertEqual((self.stick.runs, self.stick.ethernet), (self.new, "off"))

    async def test_nothing_is_started_again_while_anything_is_frozen(self):
        """Whoever asks for it: Puck does nothing then beside a machine that somebody may have a hand in."""
        await self.update()
        for job in (lambda: self.update(stickware.read_image(program("1.3.0"))), lambda: stickware.back("bench", self.told.append, self.hub),
                    lambda: stickware.allow("bench", ["1234:5678"], self.told.append, self.hub),
                    lambda: stickware.ethernet("bench", "on", self.told.append, self.hub)):
            self.told.clear()
            self.stick.asked.clear()
            frozen = [True]
            with mock.patch.object(machines, "frozen", lambda *a, frozen=frozen: frozen[0]):
                asked = asyncio.create_task(job())
                await self.until(lambda: "something is frozen: it restarts when that is over" in self.told)
                await asyncio.sleep(0.1)
                self.assertFalse({"install", "back", "allow", "ethernet"} & {*self.stick.asked})
                frozen[0] = False
                await asked

    async def test_the_time_of_day_may_jump(self):
        """The box has no clock of its own, and gets the time from the network after a power cut."""
        self.stick.says_about = False
        await self.hub.conns["bench"].ws.close()
        await self.until(lambda: "bench" in self.hub.conns and self.hub.conns["bench"].about is None)
        conn = self.hub.conns["bench"]
        conn.since -= 86400
        with self.assertRaisesRegex(NoUpdate, "from before updates"):
            await self.update()
        self.assertGreater(time.monotonic() - conn.came, stickware.ABOUT_S)    # (it had as long to say what it runs)

    async def test_so_has_what_is_plugged_in_while_it_waits_for_the_other_to_be_free(self):
        self.stick.busy = 1

        def say(text):
            if "in use" in text:
                self.hub.conns["bench"].plugged([ND, OTHER])
        with self.assertRaisesRegex(NoUpdate, r"didn't see what was plugged into the stick \(067b:2303\)"):
            await stickware.update("bench", self.new, say, self.hub)

    async def test_it_is_kept_only_once_it_has_stayed_a_while(self):
        with mock.patch.object(sticks, "KEEP_AFTER_S", 0.5):
            job = asyncio.create_task(self.update())
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns)
            await asyncio.sleep(0.3)
            self.assertNotIn("keep", self.stick.asked)
            await job
        self.assertIn("keep", self.stick.asked)

    async def test_one_that_does_not_make_way_for_the_old_one_and_why(self):
        for fate, why in (("crash", r"it crashed \(main at 0x4000abcd from"), ("soon", r"it crashed \(main at 0x4000abcd from"),
                          ("hang", r"it hung \(the USB is stuck\)"), ("low power", "power dipped"),
                          ("restart", "didn't get through to Puck for long enough"),
                          ("blind", r"didn't see what was plugged into the stick \(2457:1002\)")):
            with self.subTest(fate):
                self.stick.becomes = {"1.2.0": fate}
                with self.assertRaisesRegex(NoUpdate, f"wasn't kept: .*{why}.*It runs 1.1.0 again"):
                    await self.update()
                self.assertEqual((self.stick.runs, self.stick.trial), (self.old, False))
        self.stick.becomes = {}
        self.assertIn("it works", await self.update())              # (and none of that is held against the next)

    async def test_one_whose_power_went_on_trial_is_sent_again(self):
        """It said nothing of the program, and the update had failed all the same."""
        self.stick.becomes = {"1.2.0": ["power", "power"]}
        self.assertIn("it works, and stays", await self.update())
        self.assertEqual((self.told.count("its power was off while the new program was on trial"), self.told.count("starting again"),
                          self.stick.asked.count("install"), self.stick.runs), (2, 2, 3, self.new))
        self.stick.becomes = {"1.3.0": ["power"] * 9}               # (but not for ever: it may be what the program does to it)
        with self.assertRaisesRegex(NoUpdate, "3 times, or its power went each time"):
            await self.update(stickware.read_image(program("1.3.0")))
        self.stick.becomes = {"1.4.0": ["power", "crash"]}
        with self.assertRaisesRegex(NoUpdate, "wasn't kept: it crashed"):
            await self.update(stickware.read_image(program("1.4.0")))
        self.assertEqual((self.stick.runs, self.stick.trial), (self.new, False))

    async def test_what_was_not_plugged_in_before_is_not_missed(self):
        self.stick.devices = []
        await self.hub.conns["bench"].ws.close()
        await self.until(lambda: "bench" in self.hub.conns and self.hub.conns["bench"].devices == []
                         and self.hub.conns["bench"].about)
        self.assertIn("it works", await self.update())

    async def test_one_that_never_comes_back_is_said(self):
        self.stick.becomes = {"1.2.0": "never"}
        with mock.patch.object(stickware, "TRIAL_S", 0.3), self.assertRaisesRegex(NoUpdate, "hasn't come back"):
            await self.update()

    async def test_it_waits_for_the_machine_to_be_free(self):
        self.stick.busy = 3
        await self.update()
        self.assertEqual(self.told.count("the machine on it is in use: it restarts when that is over"), 1)
        self.stick.busy = 1000
        with self.assertRaisesRegex(NoUpdate, "in use, and was all this time"):
            await self.update(stickware.read_image(program("1.3.0")))
        self.assertEqual(self.stick.runs, self.new)

    async def test_a_connection_that_drops_starts_it_again_a_few_times(self):
        self.stick.cut_at = [12_288, 24_576]
        self.assertIn("it works", await self.update())
        self.assertEqual(self.told.count("starting again"), 2)
        self.stick.cut_at = [0] * 9
        with self.assertRaisesRegex(NoUpdate, "didn't get through, 3 times"):
            await self.update(stickware.read_image(program("1.3.0")))
        self.assertEqual(self.stick.runs, self.new)

    async def test_a_connection_that_has_ended_is_not_tried_again(self):
        """It is still there for a moment, and each try on it fails at once: all three were gone before the stick was
        back (2026-12-23)."""
        went, ws = [], self.hub.conns["bench"].ws
        end = self.hub.live

        def live(stick):                                    # (as long as it takes on a busy computer)
            now = end(stick)
            return self.first if went and time.monotonic() < went[0] + 0.5 else now
        self.first = self.hub.conns["bench"]

        def say(text):
            self.told.append(text)
            if "25%" in text and not went:
                went.append(time.monotonic())
                asyncio.ensure_future(ws.close())
        with mock.patch.object(self.hub, "live", live):
            self.assertIn("it works", await stickware.update("bench", self.new, say, self.hub))
        self.assertEqual(self.told.count("starting again"), 1)

    async def test_a_restart_that_is_not_heard_of_is_one_all_the_same(self):
        """The answer to "install" is lost with the connection: what the stick runs when it is back says."""
        do = self.stick.do

        async def lost(o):
            why = await do(o)
            if o["op"] == "install":
                raise ConnectionError
            return why
        self.stick.do = lost
        self.assertIn("it works", await self.update())

    async def test_a_stick_that_went_back_by_itself_is_in_the_log_with_where_it_crashed(self):
        """One that was kept, and couldn't start any more (stick: main/update.c)."""
        self.stick.not_kept, self.stick.started, self.stick.crash = "0123456789abcdef", "restart", "main at 0x4000abcd"
        with self.assertLogs(sticks.log, "INFO") as logged:
            await self.hub.conns["bench"].ws.close()
            await self.until(lambda: any("after a" in line for line in logged.output))
        self.assertTrue(any("went back to this from 0123456789abcdef" in line for line in logged.output))
        self.assertTrue(any("started again after a crash: main at 0x4000abcd" in line for line in logged.output))
        self.stick.crash = ""
        for started, why, said in (("restart", "the radio stopped answering", "a restart of its own: the radio stopped"),
                                   ("hang", "the USB is stuck", "a hang: the USB is stuck"), ("hang", "", "a hang"),
                                   ("low power", "", "a dip in its power")):
            self.stick.started, self.stick.why = started, why
            with self.subTest(said), self.assertLogs(sticks.log, "INFO") as logged:
                await self.hub.conns["bench"].ws.close()
                await self.until(lambda: any(f"started again after {said}" in line for line in logged.output))
        self.stick.started, self.stick.why = "restart", ""          # (one that was asked for)
        with self.assertLogs(sticks.log, "INFO") as logged:
            await self.hub.conns["bench"].ws.close()
            await self.until(lambda: any("bench runs" in line for line in logged.output))
            await asyncio.sleep(0.05)
        self.assertFalse(any("started again" in line for line in logged.output))

    async def test_what_cannot_be_updated_is_said_before_anything_is_sent(self):
        async def says(why, stick="bench", image=None):
            with self.assertRaisesRegex(NoUpdate, why):
                await self.update(image, stick)
        await says("knows no stick by that name", "nobody")
        sticks.set_stick_key("attic", "5a" * 32)
        await says("isn't connected", "attic")
        await self.another("elder", says_about=False)
        await says("needs the cable once", "elder")
        await self.another("laptop", says_about=False, fw="softstick 1")
        await says("a program on a computer", "laptop")
        await says("for a p4-nano, esp32p4 v1.0 to v1.99, and this is a p4-nano, esp32p4 v3.2", image=stickware.read_image(
            program("1.2.0", revisions=(100, 199))))
        await says("for a p4-nano, chip 0x9", image=stickware.read_image(program("1.2.0", chip=9)))
        await says("for a p4-other, .* and this is a p4-nano", image=stickware.read_image(program("1.2.0", board="p4-other")))
        await self.another("cellar", more={"board": "p4-other"})
        await says("for a p4-nano, .* and this is a p4-other", "cellar")
        await says("for a p4-nano, .* and this is a p4-other", "cellar", stickware.read_image(program("1.2.0", board="")))
        self.assertEqual(self.stick.asked, [])

    async def test_one_that_could_not_be_sent_back_has_no_mark_of_it(self):
        """It crashed a month later, and "it was sent back by hand" was what was said of that."""
        with self.assertRaisesRegex(NoUpdate, "no program before this one"):
            await stickware.back("bench", self.told.append, self.hub)
        self.assertEqual(self.hub.sent_back, {})

    async def test_one_at_a_time_for_each_stick_and_any_number_of_sticks(self):
        shelf = await self.another("shelf", devices=[], rev=301)
        job = asyncio.create_task(self.update())
        await asyncio.sleep(0)
        for other in (self.update(), stickware.back("bench", self.told.append, self.hub),
                      stickware.allow("bench", ["067b:2303"], self.told.append, self.hub)):
            with self.assertRaisesRegex(NoUpdate, "being updated already"):
                await other
        self.assertIn("it works", await self.update(stick="shelf"))
        self.assertIn("it works", await job)
        self.assertEqual((self.stick.runs, shelf.runs), (self.new, self.new))
        self.assertEqual(len(stickware._UPDATING), 0)

    async def test_it_waits_for_the_end_of_another_trial(self):
        """Puck restarted in the middle of one: the new Puck decides, and then the next can come."""
        with mock.patch.object(sticks, "KEEP_AFTER_S", 0.4):
            job = asyncio.create_task(self.update())
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            self.told.clear()
            self.assertIn("it works", await self.update(stickware.read_image(program("1.3.0"))))
        self.assertIn("on trial itself", self.told[0])
        self.assertEqual(self.stick.asked.count("keep"), 2)

    async def test_what_a_new_program_has_to_see_is_known_to_a_puck_that_was_started_in_the_middle(self):
        """A review, 2026-12-23: it was only in the memory of the Puck that sent it, and the next one kept a program that
        didn't see the NanoDrop any more."""
        self.stick.becomes = {"1.2.0": "blind"}
        with mock.patch.object(sticks, "KEEP_AFTER_S", 1.0):
            job = asyncio.create_task(self.update())
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            self.assertEqual(sticks.expected("bench"), {"2457:1002"})
            await self.runner.cleanup()
            self.hub = sticks.Hub()
            await self.serve(int(self.url.split(":")[2].split("/")[0]))
            await self.until(lambda: not self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
        self.assertEqual((self.stick.runs, self.stick.asked[-1]), (self.old, "back"))
        await self.until(lambda: not sticks.expected("bench"))      # (and that is over)
        self.stick.becomes = {}
        await self.update()
        self.assertEqual(sticks.expected("bench"), set())

    async def test_one_that_is_slow_to_answer_is_asked_again(self):
        """It is in the middle of a long transfer for the machine on it: it was kept, and Puck never knew."""
        do, slow = self.stick.do, [True, True]

        async def slowly(o):
            why = await do(o)
            if o["op"] == "keep" and slow:
                slow.pop()
                await asyncio.sleep(0.3)
            return why
        self.stick.do = slowly
        with mock.patch.object(sticks, "KEEP_ANSWER_S", 0.2):
            self.assertIn("it works, and stays", await self.update())
        self.assertGreater(self.stick.asked.count("keep"), 1)
        self.assertFalse(self.hub.conns["bench"].about["trial"])

    async def test_back_to_the_one_before(self):
        with self.assertRaisesRegex(NoUpdate, "no program before this one"):
            await stickware.back("bench", self.told.append, self.hub)
        await self.update()
        self.assertEqual(await stickware.back("bench", self.told.append, self.hub),
                         f"it runs 1.1.0 ({self.old.build}) again")
        self.assertEqual(self.stick.runs, self.old)

    async def test_what_can_be_done_in_the_moment_one_that_keeps_crashing_is_there_is_done(self):
        """It is connected for a tenth of a second at a time, and gone when it is asked."""
        await self.update()
        for what, job in (("back", lambda: stickware.back("bench", self.told.append, self.hub)),
                          ("allow", lambda: stickware.allow("bench", ["067b:2303"], self.told.append, self.hub))):
            with self.subTest(what):
                self.stick.lasts = 0.1
                await self.hub.conns["bench"].ws.close()
                await self.until(lambda: "bench" not in self.hub.conns)
                self.told.clear()
                asked = asyncio.create_task(job())
                await self.until(lambda: self.told)
                self.assertEqual(self.told[0], "it isn't connected: waiting for it")
                await asked
        self.assertEqual((self.stick.runs, self.stick.allow), (self.old, "067b:2303"))
        self.stick.lasts = None

    async def test_the_stick_is_given_another_machine(self):
        self.stick.devices = [{**OTHER, "served": False}]
        await self.hub.conns["bench"].ws.close()
        await self.until(lambda: "bench" in self.hub.conns and self.hub.conns["bench"].others)
        self.assertEqual((self.hub.conns["bench"].devices, self.hub.conns["bench"].others), ([], [OTHER]))
        self.assertEqual(await stickware.allow("bench", ["2457:1002", "067B:2303", "067b:2303"], self.told.append, self.hub),
                         "it serves 2457:1002,067b:2303 now")
        self.assertEqual(self.stick.allow, "2457:1002,067b:2303")
        self.assertIn("already", await stickware.allow("bench", ["2457:1002", "067b:2303"], self.told.append, self.hub))
        for wrong in ([], [""], ["2457"], ["2457:1002,"], ["2457:1002", "nd"], [f"0000:{n:04x}" for n in range(9)]):
            with self.subTest(wrong), self.assertRaisesRegex(NoUpdate, "VID:PID"):
                await stickware.allow("bench", wrong, self.told.append, self.hub)
        self.assertEqual(self.stick.asked, ["allow"])

    async def test_its_ethernet_is_used_from_now_on_or_isn_t(self):
        self.assertEqual(await stickware.ethernet("bench", "ON", self.told.append, self.hub), "its Ethernet is on now")
        self.assertEqual((self.stick.ethernet, self.told, self.stick.asked), ("on", ["restarting"], ["ethernet"]))
        self.assertIn("already", await stickware.ethernet("bench", "on", self.told.append, self.hub))
        self.assertEqual(await stickware.ethernet("bench", "192.168.0.1/24", self.told.append, self.hub),
                         "its Ethernet is 192.168.0.1/24 now")
        for wrong in ("", "maybe", "192.168.0.1", "8.8.8.8/24"):
            with self.subTest(wrong), self.assertRaises(NoUpdate):
                await stickware.ethernet("bench", wrong, self.told.append, self.hub)
        self.assertEqual(self.stick.asked, ["ethernet"] * 2)
        self.stick.busy = 1                                 # (a machine in use is waited for, as before any restart)
        self.assertEqual(await stickware.ethernet("bench", "off", self.told.append, self.hub), "its Ethernet is off now")
        self.assertIn("the machine on it is in use: it restarts when that is over", self.told)
        self.assertEqual(self.stick.allow, "2457:1002")

    async def test_a_program_from_before_its_ethernet_could_be_used_is_updated_first(self):
        await self.another("elder", ethernet="")
        with self.assertRaisesRegex(NoUpdate, "update it first"):
            await stickware.ethernet("elder", "on", self.told.append, self.hub)
        with mock.patch.object(sticks, "HUB", self.hub):
            with self.assertRaisesRegex(UsbError, "from before its Ethernet could be used: tools/puck-stick update elder"):
                await asyncio.to_thread(wire.connect, "stick:elder:7000")
            with self.assertRaisesRegex(UsbError, "its|Ethernet socket is off: tools/puck-stick ethernet bench on"):
                await asyncio.to_thread(wire.connect, "stick:bench:7000")

    async def test_what_is_on_its_ethernet_is_known_and_in_the_log(self):
        with self.assertLogs("puck_server.machines.sticks", "INFO") as logged:
            await self.another("shelf", ethernet="on", wire={
                "link": True, "mbps": 100, "role": "serves", "ip": "192.168.77.1/24",
                "peers": [{"ip": "192.168.77.2", "name": "cycler"}], "heard": "", "why": ""})
            await self.until(lambda: self.hub.conns["shelf"].wire)
        self.assertIn("stick shelf: on its Ethernet 192.168.77.2 cycler (a cable of its own)", "\n".join(logged.output))
        self.assertEqual(self.hub.conns["shelf"].wire["peers"], [{"ip": "192.168.77.2", "name": "cycler"}])

    async def test_a_program_from_before_it_could_be_given_another_is_updated_first(self):
        await self.another("elder", allow="")
        with self.assertRaisesRegex(NoUpdate, "update it first"):
            await stickware.allow("elder", ["2457:1002"], self.told.append, self.hub)

    async def test_a_stick_that_starts_again_and_again_is_not_turned_away(self):
        """Found on the tests of the stick itself, 2026-12-23: whoever connected more than 12 times in a minute was, a
        stick that had proved who it is as well."""
        for n in range(20):
            await self.hub.conns["bench"].ws.close()
            await self.until(lambda: self.stick.starts > n + 1 and "bench" in self.hub.conns)
        self.stick.key = os.urandom(32)                             # and one that can't, is
        await self.hub.conns["bench"].ws.close()
        async with aiohttp.ClientSession() as http:
            async def said():
                async with http.get(self.url.replace("ws:", "http:")) as r:
                    return r.status
            async with asyncio.timeout(5):
                while await said() != 429:
                    await asyncio.sleep(0.01)

    def test_only_a_whole_program_for_a_stick_is_read(self):
        good = program("1.2.0")
        image = stickware.read_image(good)
        self.assertEqual((image.version, image.chip, image.revisions, len(image.build)), ("1.2.0", "esp32p4", (300, 399), 16))
        torn = bytearray(good)
        torn[9000] ^= 1
        for what, data, why in (("nothing", b"", "isn't a program for an ESP32"), ("text", b"hello " * 100, "isn't a"),
                                ("another's", program("1", project=b"blink"), "is blink, not a stick's"),
                                ("cut short", good[:-1000], "isn't whole"), ("altered", bytes(torn), "isn't whole"),
                                ("more after it", good + b"x", "isn't whole"),
                                ("one that can't be replaced again", program("1.0.0", says=b""),
                                 r"\(1.0.0\) is from before updates over Wi-Fi"),
                                ("too big", program("1", size=3 << 20), "too big")):
            with self.subTest(what), self.assertRaisesRegex(ValueError, why):
                stickware.read_image(data)

    async def test_what_a_stick_says_of_itself_is_only_taken_as_it_should_be(self):
        good = {"build": "0123456789abcdef", "fw": "1.0", "chip": "esp32p4", "rev": 302}
        self.assertEqual(sticks._about(good), {"fw": "1.0", "build": "0123456789abcdef", "chip": "esp32p4", "rev": 302,
                                               "room": 0, "trial": False, "started": "", "why": "", "not_kept": "",
                                               "crash": "", "allow": "", "ethernet": "", "boot": "", "board": "p4-nano",
                                               "called": None, "ran": None})
        self.assertEqual([sticks._about({**good, "ran": r})["ran"] for r in ("", "0123456789abcdef" * 2, 7)],
                         ["", "0123456789abcdef", None])
        self.assertEqual([sticks._about({**good, "called": c})["called"] for c in ("", "tiiny", 7)], ["", "tiiny", None])
        said = sticks._about({**good, "fw": "x\n" * 90, "rev": "302", "room": -1, "trial": "yes", "crash": ["\x1b"]})
        self.assertEqual((said["fw"], said["rev"], said["room"], said["trial"]), ("x?" * 16, 0, 0, False))
        self.assertNotIn("\x1b", said["crash"])
        for build in (None, "", "0123456789abcde", "0123456789ABCDEF", 5):
            self.assertIsNone(sticks._about({**good, "build": build}))


class WhoseStartItWas(unittest.TestCase):
    """The stick runs the program it had before again: did the new one's trial end by the new one's own doing?"""
    NEW, OLD = "a" * 16, "b" * 16

    def test_each(self):
        alone, slow = "half an hour without Puck", "it didn't get through to Puck for long enough"
        for started, why, ran, crash, blamed in (
                ("power", "", "", "", False), ("power", "", None, "", False),
                ("crash", "", self.NEW, "", True), ("crash", "", self.OLD, "", False),
                ("hang", "the USB is stuck", self.NEW, "", True), ("hang", "the USB is stuck", self.OLD, "", False),
                ("restart", slow, self.NEW, "", True), ("restart", alone, self.OLD, "", False),
                ("restart", alone, self.NEW, "", True),    # (it found no Puck, and that may well be its fault)
                ("restart", "ten minutes off the network", self.OLD, "", False),
                ("low power", "", "", "", None),           # (and that may be the new one's doing: it draws more)
                # one from before 1.5.0, which doesn't say what ran: a crash names its program
                ("crash", "", None, f"main at 0x4000abcd from 0x40001234, cause 7, build {self.NEW}", True),
                ("crash", "", None, f"main at 0x4000abcd from 0x40001234, cause 7, build {self.OLD}", False),
                ("crash", "", None, "main at 0x4000abcd from 0x40001234, cause 7", None),
                ("restart", alone, None, "", False), ("restart", slow, None, "", None), ("hang", "", None, "", None)):
            with self.subTest(started=started, why=why, ran=ran, crash=crash):
                self.assertIs(stickware.blamed({"started": started, "why": why, "ran": ran, "crash": crash,
                                                "not_kept": self.NEW}), blamed)


class FromTheOutside(Sticks):
    """The routes on Puck's own machine, and the commands that use them."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        for where, what, value in ((sticks, "HUB", self.hub), (stickware, "HUB", self.hub),
                                   (config, "DATA_DIR", self.folder)):
            p = mock.patch.object(where, what, value)
            p.start()
            self.addCleanup(p.stop)
        self.right = {"X-Puck-Debug": "1", "Authorization": f"Bearer {config.own_token(make=True)}"}
        app = web.Application()
        app["ctx"] = types.SimpleNamespace(
            settings=types.SimpleNamespace(token=config._device_token(), public_host="127.0.0.1", port=8000), devices={},
            watch_apps={}, reboot_to_update=False, away=types.SimpleNamespace(key_for=lambda device: None))
        app.router.add_post("/xiaozhi/ota/", puck_app.ota)
        app.router.add_post("/puck/local/sticks", puck_app.sticks_local)
        app.router.add_post("/puck/local/sticks/program", puck_app.stick_program)
        app.router.add_post("/puck/local/sticks/back", puck_app.stick_back)
        app.router.add_post("/puck/local/sticks/allow", puck_app.stick_allow)
        app.router.add_post("/puck/local/sticks/ethernet", puck_app.stick_ethernet)
        app.router.add_post("/puck/local/try", puck_app.machine_try)
        app.router.add_post("/puck/local/knock", puck_app.machine_knock)
        app.router.add_get("/puck/local/wire", puck_app.machine_wire)
        self.local = web.AppRunner(app, shutdown_timeout=0.2)
        await self.local.setup()
        site = web.TCPSite(self.local, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        await self.local.cleanup()
        await super().asyncTearDown()

    async def command(self, *args, stdin=b"", raw=False):
        """raw: what it writes, as bytes."""
        out, err = io.TextIOWrapper(io.BytesIO()) if raw else io.StringIO(), io.StringIO()

        def run():
            with mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin))), mock.patch("sys.stdout", out), \
                    mock.patch("sys.stderr", err), mock.patch.dict(os.environ, {"PUCK_PORT": str(self.port)}):
                return main(list(args))
        return await asyncio.to_thread(run), out.buffer.getvalue() if raw else out.getvalue(), err.getvalue()

    async def test_an_update_from_the_command_line(self):
        code, out, err = await self.command("stick-update", "bench", stdin=self.new.data)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], f"bench: it works, and stays: 1.2.0 ({self.new.build})")
        code, out, _ = await self.command("stick-back", "bench")
        self.assertEqual((code, out.splitlines()[-1]), (0, f"bench: it runs 1.1.0 ({self.old.build}) again"))
        self.stick.becomes = {"1.2.0": "hang"}
        code, out, _ = await self.command("stick-update", "bench", stdin=self.new.data)
        self.assertEqual((code, "wasn't kept: it hung" in out), (3, True))
        code, out, err = await self.command("stick-update", "bench", stdin=b"not a program")
        self.assertEqual((code, out, err), (2, "", "that isn't a program for an ESP32\n"))
        code, out, _ = await self.command("stick-allow", "bench", "067b:2303", "2457:1002")
        self.assertEqual((code, self.stick.allow), (0, "067b:2303,2457:1002"))
        self.assertEqual((await self.command("stick-allow", "bench", "keyboard"))[0], 3)
        code, out, _ = await self.command("stick-ethernet", "bench", "192.168.0.1/24")
        self.assertEqual((code, self.stick.ethernet), (0, "192.168.0.1/24"))
        self.assertEqual((await self.command("stick-ethernet", "bench", "please"))[0], 3)

    async def test_a_program_for_all_of_them_from_the_command_line(self):
        for what in ("SETTLE_S", "QUIET_S"):
            self.enterContext(mock.patch.object(sticknet, what, 0.0))
        self.enterContext(mock.patch.object(sticknet, "LOOK_S", 0.02))
        self.addAsyncCleanup(self.hub.let_go)
        shelf = await self.another("shelf", rev=103)
        early = stickware.read_image(program("1.2.0", revisions=(100, 199)))

        def sent(*images, sizes=None):
            return json.dumps({"programs": sizes or [len(i.data) for i in images]}).encode() + b"\n" \
                + b"".join(i.data for i in images)
        for stdin, why in ((b"", ""), (b"[]\n", ""), (b'{"programs": 5}\n', ""), (sent(self.new, sizes=["9"]), "'9' bytes long"),
                           (sent(self.new, sizes=[4 << 20]), "can't be 4194304 bytes long"),
                           (sent(self.new, early)[:-1000], "that program isn't whole"), (sent(self.old)[:-1000], "isn't whole")):
            code, out, err = await self.command("sticks-update", stdin=stdin)
            self.assertEqual((code, out, "aren't programs for the net" in err, why in err), (2, "", True, True), err)
        code, out, err = await self.command("sticks-update", stdin=json.dumps({"programs": []}).encode() + b"\n")
        self.assertEqual((code, out), (2, "no program at all\n"), err)              # (no stick was asked for anything)
        self.assertEqual((self.stick.asked, shelf.asked, sticknet.programs(sticknet.read())), ([], [], []))
        code, out, err = await self.command("sticks-update", stdin=sent(self.new, early))
        self.assertEqual((code, err), (0, ""), out)
        said = out.splitlines()
        self.assertEqual(said[:2], [f"1.2.0 ({self.new.build}) is here, for a p4-nano, esp32p4 v3.0 to v3.99",
                                    f"1.2.0 ({early.build}) is here, for a p4-nano, esp32p4 v1.0 to v1.99"])
        self.assertIn(f"shelf: it works, and stays: 1.2.0 ({early.build})", said)
        self.assertEqual(said[-1], "bench: it runs 1.2.0; shelf: it runs 1.2.0")
        self.assertEqual((self.stick.runs, shelf.runs), (self.new, early))
        # one that is off, in the list, and for whoever builds the next (tools/puck-stick)
        task = self.lives.pop()
        task.cancel()
        await self.until(lambda: "shelf" not in self.hub.conns)
        self.stick.becomes = {"1.3.0": "crash"}
        code, out, err = await self.command("sticks-update", stdin=sent(
            *(stickware.read_image(program("1.3.0", revisions=r)) for r in ((300, 399), (100, 199)))))
        self.assertEqual((code, "bench: it didn't keep 1.3.0: it crashed" in out), (3, True), out + err)
        bench, there = (await self.command("sticks"))[1].splitlines()
        self.assertIn("connected for 0 min: 2457:1002 NanoDrop Device; it didn't keep 1.3.0: it crashed", bench)
        self.assertIn(f"not connected; it was last there 0 min ago, running 1.2.0 ({early.build}) on a p4-nano, esp32p4 v1.3; "
                      "it gets 1.3.0 by itself, as soon as it is there again", there)
        said = json.loads((await self.command("sticks", "--json"))[1])
        self.assertEqual((said["sticks"]["shelf"], said["seen"]["shelf"]["rev"], said["seen"]["shelf"]["board"]),
                         (None, 103, "p4-nano"))

    async def test_which_ports_of_a_machine_answer(self):
        """The first thing to do with one nobody has a driver for."""
        block = FakeBlock()
        self.addCleanup(block.close)
        with socket.create_server(("127.0.0.1", 0)) as was:
            shut = was.getsockname()[1]
        code, out, err = await self.command("knock", "127.0.0.1", str(shut), str(block.port))
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, rf"(?s) {shut}  127\.0\.0\.1 is there, but nothing.*{block.port}  answers: it waits to be spoken to")
        self.assertEqual((await self.command("knock", "127.0.0.1", str(shut)))[0], 1)
        self.assertEqual(block.asked, [])
        for args, words in ((("no/where", "80"), "isn't a machine's address"), (("127.0.0.1", "99999"), "isn't a port"),
                            (("stick:bench", "80"), "Ethernet socket is off"),
                            (("127.0.0.1", *map(str, range(1, 40))), "which ports?")):
            with self.subTest(args=args[:2]):
                code, out, err = await self.command("knock", *args)
                self.assertEqual((code, words in err), (2, True), out + err)

    async def test_asked_a_line_before_anybody_has_a_driver_for_it(self):
        block = FakeBlock()
        self.addCleanup(block.close)
        with mock.patch.dict(os.environ, {"PUCK_MACHINES": str(self.folder / "machines.json")}), \
                mock.patch.object(wire, "HELLO_MOST", 200):
            code, out, err = await self.command("knock", block.address, str(block.port), "--ask", "ID?", "--ask", "TEMP?")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(out.splitlines()[1:], [r"         'ID?': PRETEND BLOCK 2.1\r\n", r"         'TEMP?': 21.0\r\n"])
            for args, words in (((str(block.port), "81", "--ask", "ID?"), "one port, and up to 8 lines"),
                                ((str(block.port), "--ask", "x" * 201), "one port, and up to 8 lines"),
                                ((str(block.port), "--ask", ""), "one port, and up to 8 lines"),
                                ((str(block.port), "--ask", "ID?\nCAL"), "more than one line")):
                with self.subTest(args=args[1:]):
                    code, out, err = await self.command("knock", "127.0.0.1", *args)
                    self.assertEqual((code, words in err), (2, True), out + err)
            machines.stand_down(True)
            self.addCleanup(machines.stand_down, False)
            code, out, err = await self.command("knock", block.address, str(block.port), "--ask", "ID?")
            self.assertEqual((code, "standing down" in err), (2, True), out + err)
            self.assertEqual((await self.command("knock", "127.0.0.1", str(block.port)))[0], 0)    # (it is told nothing)
            machines.stand_down(False)
        self.assertEqual(block.asked, ["ID?", "TEMP?"])

    async def test_one_that_speaks_only_encrypted(self):
        block = FakeBlock(tls=speaks())
        self.addCleanup(block.close)
        code, out, err = await self.command("knock", block.address, str(block.port), "--tls", "--ask", "ID?")
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"(?s)answers \(TLSv1, [A-Z0-9-]+\): it waits to be spoken to.*'ID\?': PRETEND BLOCK 2\.1")

    async def test_a_line_to_a_machine_for_a_program_of_ones_own(self):
        block = FakeBlock()
        self.addCleanup(block.close)
        with mock.patch.dict(os.environ, {"PUCK_MACHINES": str(self.folder / "machines.json")}), \
                mock.patch("puck_server.machines.__main__.ANSWERS_S", 0.3):
            code, out, err = await self.command("tunnel", "127.0.0.1", str(block.port), stdin=b"ID?\r\nTE" + b"MP?\r\n", raw=True)
            self.assertEqual((code, out), (0, b"PRETEND BLOCK 2.1\r\n21.0\r\n"), err)
            self.assertIn(f"through to 127.0.0.1, port {block.port}", err)
            block._talk = lambda conn: (conn.sendall(bytes(range(256)) * 400), conn.close())   # (it hangs up, and all is there)
            code, out, err = await self.command("tunnel", "127.0.0.1", str(block.port), raw=True)
            self.assertEqual((code, out, err.splitlines()[-1]), (0, bytes(range(256)) * 400, "the machine hung up"))
            with socket.create_server(("127.0.0.1", 0)) as was:
                shut = was.getsockname()[1]
            for args, why in ((("no/where", "80"), "isn't a machine's address"), (("127.0.0.1", "0"), "at which port"),
                              (("127.0.0.1", str(shut)), "nothing in it answers"), (("stick:bench", "80"), "Ethernet socket is off")):
                with self.subTest(args=args):
                    code, out, err = await self.command("tunnel", *args, stdin=b"ID?\r\n", raw=True)
                    self.assertEqual((code, out, why in err), (1, b"", True), err)
        with mock.patch.dict(os.environ, {"PUCK_PORT": str(shut)}):
            port, self.port = self.port, shut
            code, _, err = await self.command("tunnel", "127.0.0.1", "80", raw=True)
            self.port = port
        self.assertEqual((code, "didn't open it" in err), (2, True), err)

    async def test_nothing_goes_through_it_once_they_are_frozen(self):
        block, url = FakeBlock(), f"ws://127.0.0.1:{self.port}/puck/local/wire?address=127.0.0.1"
        self.addCleanup(block.close)
        self.addCleanup(machines.stand_down, False)
        with mock.patch.dict(os.environ, {"PUCK_MACHINES": str(self.folder / "machines.json")}), \
                mock.patch.object(puck_app, "WIRE_LOOK_S", 0.2):
            async with aiohttp.ClientSession() as http:
                for headers in ({}, {"X-Puck-Debug": "1"}, {**self.right, "Authorization": "Bearer guess"},
                                {**self.right, "Authorization": f"Bearer {config._device_token()}"}):
                    with self.assertRaises(aiohttp.WSServerHandshakeError) as no:
                        await http.ws_connect(f"{url}&port={block.port}", headers=headers)
                    self.assertEqual(no.exception.status, 403)
                for sends in (True, False):                # (and when nobody says anything, it ends all the same)
                    async with http.ws_connect(f"{url}&port={block.port}", headers=self.right) as ws:
                        self.assertIn("through to", await ws.receive_str(timeout=3))
                        await ws.send_bytes(b"ID?\r\n")
                        self.assertEqual(await ws.receive_bytes(timeout=3), b"PRETEND BLOCK 2.1\r\n")
                        machines.stand_down(True)
                        if sends:
                            await ws.send_bytes(b"SET 60\r\n")
                        self.assertIn("standing down", await ws.receive_str(timeout=3))
                        self.assertTrue((await ws.receive(timeout=3)).type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED))
                    async with http.ws_connect(f"{url}&port={block.port}", headers=self.right) as ws:
                        self.assertIn("standing down", await ws.receive_str(timeout=3))
                    machines.stand_down(False)
        self.assertEqual((block.asked, len(block.connections)), (["ID?", "ID?"], 2))

    async def test_how_one_is_is_asked_of_the_puck_that_is_busy_with_it(self):
        """`machines try`, `list --check`: a process of its own, which knew nothing of what the running one was doing there.
        The block was asked how it was by both at once, in the middle of a heating."""
        with mock.patch.dict(os.environ, {"PUCK_MACHINES": str(self.folder / "machines.json")}):
            test_skeleton.among(self)
            machines.save(machines.Machine(id="block", called="the block", kind="pretend-block", address=self.block.address,
                                           scopes=("read", "act")))
            job = panel.start(machines.find("block"), skeleton.PANEL, "heat", {"to": 60, "minutes": 100})
            await self.until(lambda: self.block.set == 60 and job.so_far)
            for command in (("try", "block"), ("list", "--check")):
                with mock.patch("puck_server.machines.__main__.status", side_effect=AssertionError("asked by the command")):
                    code, out, _ = await self.command(*command)
                self.assertEqual((code, "The block is busy. Heat: " in out), (0, True), out)
            job.stop()
            await panel.over(job, 5)
            self.assertEqual((self.block.set, self.block.most_at_once), (None, 1))
            await self.local.cleanup()                                # (and with no Puck running, it is asked from here)
            code, out, _ = await self.command("try", "block")
            self.assertEqual((code, "The block is at" in out), (0, True), out)

    async def test_a_machine_on_a_stick_is_asked_by_the_puck_that_is_running(self):
        """The command is a process of its own, with no stick connected to it: it said "ask Puck how it is"."""
        with mock.patch.dict(os.environ, {"PUCK_MACHINES": str(self.folder / "machines.json")}):
            code, out, err = await self.command("add", "nanodrop", "--kind", "nanodrop", "--called", "the NanoDrop",
                                                "--address", "stick:bench")
            self.assertEqual((code, err), (0, ""))
            self.assertIn("The NanoDrop is plugged in through the bench stick.", out)
            self.assertEqual(machines.find("nanodrop").extra, {"usb": "2457:1002"})
            self.assertIn("plugged in through the bench stick", (await self.command("list", "--check"))[1])
            for args, words in ((("--address", "stick:Bench"), "needs --address"), ((), "needs --address: stick:NAME"),
                                (("--address", "stick:bench", "--usb", "nano"), "not a USB vendor:product pair"),
                                (("--address", "192.0.2.5"), "needs --address: stick:NAME")):
                with self.subTest(args=args):
                    code, _, err = await self.command("add", "nd2", "--kind", "nanodrop", "--called", "x", *args)
                    self.assertEqual((code, words in err), (2, True), err)
            await self.local.cleanup()
            with mock.patch.object(sticks, "HUB", sticks.Hub()):
                code, out, _ = await self.command("try", "nanodrop")
            self.assertEqual((code, "Only the running Puck sees its sticks, and it isn't running here." in out), (1, True), out)

    async def test_puck_going_away_in_the_middle_is_not_taken_for_a_no(self):
        with mock.patch.object(sticks, "KEEP_AFTER_S", 1.0):
            asked = asyncio.create_task(self.command("stick-update", "bench", stdin=self.new.data))
            await self.until(lambda: self.stick.trial)
            await self.local.cleanup()
            code, out, err = await asked
        self.assertEqual((code, "restarting into it" in out, "in the middle of it" in err), (1, True, True), out + err)

        async def breaks_off(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            line = b'{"say": "25% of it is there"}\n{"say": "50'
            writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n" % (len(line), line))
            await writer.drain()
            writer.close()
        async with await asyncio.start_server(breaks_off, "127.0.0.1", 0) as server:
            self.port = server.sockets[0].getsockname()[1]
            code, out, err = await self.command("stick-back", "bench")
        self.assertEqual((code, out, "in the middle of it" in err), (1, "bench: 25% of it is there\n", True), out + err)

    async def test_a_key_is_not_replaced_unasked(self):
        """A review, 2026-12-23: a name used again on another computer, and the stick that had it could only be reached by
        its cable."""
        was, other = self.stick.key.hex(), "6b" * 32
        code, _, err = await self.command("stick-key", "bench", stdin=f"{other}\n".encode())
        self.assertEqual((code, "already, with another key" in err), (3, True), err)
        self.assertEqual((await self.command("stick-key", "bench", stdin=f"{was}\n".encode()))[0], 0)
        self.assertEqual(sticks.stick_keys()["bench"], was)
        self.assertIsNotNone(self.hub.live("bench"))
        self.assertEqual((await self.command("stick-key", "shelf", stdin=f"{other}\n".encode()))[0], 0)
        self.assertEqual((await self.command("stick-key", "bench", "--replace", stdin=f"{other}\n".encode()))[0], 0)
        self.assertEqual(sticks.stick_keys(), {"bench": other, "shelf": other})
        self.assertIsNone(self.hub.live("bench"))

    async def test_the_sticks_there_are(self):
        await self.another("shelf", devices=[{**OTHER, "served": False}])
        sticks.set_stick_key("attic", "5a" * 32)
        code, out, _ = await self.command("sticks")
        attic, bench, shelf = out.splitlines()
        self.assertEqual((code, attic.split()), (0, ["attic", "not", "connected"]))
        self.assertIn(f"1.1.0 ({self.old.build}) on a p4-nano, esp32p4 v3.2, connected for 0 min: 2457:1002 NanoDrop Device",
                      bench)
        self.assertIn("067b:2303 USB-Serial, which it doesn't serve (tools/puck-stick allow shelf 067b:2303)", shelf)
        self.assertNotIn("Ethernet", bench + shelf)                 # (nothing is said of one that is off)
        self.hub.conns["shelf"].wire = sticks._wire({"link": False})
        self.assertIn("allow shelf 067b:2303); nothing on its Ethernet", (await self.command("sticks"))[1])
        self.stick.becomes = {"1.2.0": "crash"}
        with self.assertRaises(NoUpdate):
            await self.update()
        self.assertIn(f"v3.2 (it went back to this from {self.new.build}), connected",
                      (await self.command("sticks"))[1].splitlines()[1])
        said = json.loads((await self.command("sticks", "--json"))[1])
        self.assertEqual((said["running"], said["sticks"]["attic"], said["sticks"]["bench"]["about"]["rev"]), (True, None, 302))
        self.assertEqual((await self.command("stick-remove", "attic"))[0], 0)
        self.assertIn("shelf", sticknet.of(self.hub).net["seen"])
        self.assertEqual((await self.command("stick-remove", "shelf"))[0], 0)      # (the Puck that runs forgets it at once)
        self.assertNotIn("shelf", sticknet.of(self.hub).net["seen"])
        await self.local.cleanup()
        self.assertEqual((await self.command("stick-remove", "bench"))[0], 0)      # (and it is no matter if none does)
        sticks.set_stick_key("bench", "0" * 64)
        code, out, _ = await self.command("sticks")
        self.assertIn("Puck isn't running here", out)
        self.assertFalse(json.loads((await self.command("sticks", "--json"))[1])["running"])
        code, _, err = await self.command("stick-update", "bench", stdin=self.new.data)
        self.assertEqual((code, "didn't do it" in err), (2, True))

    async def test_nobody_but_pucks_own_user_changes_a_stick(self):
        """Nor with the token that any body gets when it asks for its settings, from this machine too (a review,
        2026-12-23: that was the one these took)."""
        url, right = f"http://127.0.0.1:{self.port}/puck/local/sticks", self.right
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{self.port}/xiaozhi/ota/", json={}, headers={"Device-Id": "x"}) as r:
                told = (await r.json())["websocket"]["token"]
            self.assertEqual(told, config._device_token())
            for path in ("/program?stick=bench", "/back?stick=bench", "/allow?stick=bench&devices=067b:2303",
                         "/ethernet?stick=bench&to=on", "/../knock?address=127.0.0.1&port=22", "/../try?id=nanodrop"):
                for headers in ({}, {"X-Puck-Debug": "1"}, {"Authorization": right["Authorization"]},
                                *({**right, "Authorization": f"Bearer {wrong}"} for wrong in ("guess", told, ""))):
                    async with http.post(url + path, data=self.new.data, headers=headers) as r:
                        self.assertEqual(r.status, 403, (path, headers))
            async with http.post(url, headers={}) as r:
                self.assertEqual(r.status, 403)
            async with http.post(url + "/program?stick=bench", data=bytes((3 << 20) + 1), headers=right) as r:
                self.assertEqual(r.status, 413)
            (self.folder / "own_token").unlink()                    # (a Puck that couldn't write it lets nobody in)
            for wrong in ("", "Bearer", "Bearer ", right["Authorization"]):
                async with http.post(url + "/back?stick=bench", headers={**right, "Authorization": wrong}) as r:
                    self.assertEqual(r.status, 403, wrong)
        self.assertEqual(self.stick.asked, [])

    async def test_it_goes_on_when_whoever_asked_is_gone(self):
        url = f"http://127.0.0.1:{self.port}/puck/local/sticks/program?stick=bench"
        with self.assertNoLogs("aiohttp.server", "ERROR"):          # (and it is no fault of Puck's)
            async with aiohttp.ClientSession() as http:
                r = await http.post(url, data=self.new.data, headers=self.right)
                await r.content.readline()
                r.close()
            await self.until(lambda: self.stick.runs == self.new and self.stick.asked[-1] == "keep")

    async def test_the_real_app_has_these_routes(self):
        ways = {(r.method, r.resource.canonical) for r in puck_app.build_app(mock.MagicMock(), warm_up=False).router.routes()}
        for path in ("sticks", "sticks/program", "sticks/back", "sticks/allow", "sticks/ethernet", "try", "knock"):
            self.assertIn(("POST", "/puck/local/" + path), ways)


class BeforeAnyStickHasConnected(quick.Case):
    async def test_the_puck_that_runs_knows_that_it_does(self):
        """It found out from the first stick to connect. With that one's power off, "it isn't running here" was what it said
        of itself on the NanoDrop's tab (2026-12-23, just after a restart)."""
        m = machines.Machine("nanodrop", "the NanoDrop", "nanodrop", "stick:bench")
        with mock.patch.object(sticks, "HUB", sticks.Hub()):
            how = lambda: nanodrop.NANODROP.reached(m)[1]   # noqa: E731
            self.assertIn("it isn't running here", how())   # (a command's own process, with no Puck to ask)
            ctx = types.SimpleNamespace(voice_channels=set())
            runs = web.AppRunner(puck_app.build_app(ctx, warm_up=False))
            await runs.setup()
            self.addAsyncCleanup(runs.cleanup)
            self.assertEqual(how(), "I can't see the NanoDrop: the bench stick isn't connected.")


class TheKeyOfOne(unittest.TestCase):
    """softstick.py add: the same key here and with Puck, and never one without the other."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.at, self.box, self.sent, self.says = Path(folder.name) / "sticks", {}, [], None
        for what, value in (("KEYS", self.at), ("subprocess", mock.Mock(run=self.puck))):
            p = mock.patch.object(softstick, what, value)
            p.start()
            self.addCleanup(p.stop)

    def puck(self, args, input, text):
        """tools/puck machines stick-key. says: "before" or "after" it took the key, the line goes."""
        name, key = args[3], input.strip()
        self.sent.append(key)
        self.assertNotIn(key, " ".join(args))
        here = [p for p in self.at.iterdir() if p.read_text().strip() == key]
        self.assertEqual([p.stat().st_mode & 0o777 for p in here], [0o600])        # (it is here already, for nobody else)
        if self.says == "before":
            return mock.Mock(returncode=255)
        if self.box.get(name, key) != key and "--replace" not in args:
            return mock.Mock(returncode=3)
        self.box[name] = key
        return mock.Mock(returncode=255 if self.says == "after" else 0)

    def add(self, *how, says=None):
        self.says = says
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as wrong:
            done = softstick.main(["add", "pcr", *how])
        self.assertNotRegex(wrong.getvalue(), "[0-9a-f]{64}")
        return done

    def here(self):
        return {p.name: p.read_text().strip() for p in self.at.iterdir()}

    def test_one_that_has_none_gets_one(self):
        self.assertEqual(self.add(), 0)
        self.assertRegex(self.box["pcr"], "^[0-9a-f]{64}$")
        self.assertEqual(self.here(), {"pcr.key": self.box["pcr"]})
        self.assertEqual(self.add(), 0)                                            # (and has it from then on)
        self.assertEqual(self.sent, [self.box["pcr"]] * 2)

    def test_a_line_that_goes_in_the_middle_leaves_no_key_that_nobody_has(self):
        for says in ("before", "after"):
            for how in ((), ("--anew",)):
                with self.subTest(says, how=how):
                    self.box.clear()
                    self.sent.clear()
                    if how:
                        self.add("--replace")
                        self.box.clear()                                           # (Puck forgot it; here it still is)
                    old = self.here().get("pcr.key") if how else None
                    if not how:
                        for p in self.at.glob("*"):
                            p.unlink()
                    self.assertEqual(self.add(*how, says=says), 255)
                    self.assertEqual(self.here(), {"pcr.key.new": self.sent[-1], **({"pcr.key": old} if old else {})})
                    self.assertNotEqual(self.sent[-1], old)
                    self.assertEqual(self.add(), 0)                                # (the same again: the tool knows this board now)
                    self.assertEqual(self.sent[-1], self.sent[-2])
                    self.assertEqual(self.here(), {"pcr.key": self.box["pcr"]})

    def test_a_name_that_is_another_s_changes_nothing(self):
        self.box["pcr"] = "77" * 32
        self.assertEqual(self.add(), 3)
        self.assertEqual((self.here(), self.box), ({}, {"pcr": "77" * 32}))
        self.assertEqual(self.add("--replace"), 0)
        self.assertEqual(self.here(), {"pcr.key": self.box["pcr"]})
        mine, self.box["pcr"] = self.box["pcr"], "77" * 32
        for how in ((), ("--anew",)):
            self.assertEqual(self.add(*how), 3)
            self.assertEqual((self.here(), self.box), ({"pcr.key": mine}, {"pcr": "77" * 32}))

    def test_one_that_takes_the_place_of_another_has_another_key(self):
        self.add()
        first = self.box["pcr"]
        self.assertEqual(self.add("--anew", "--replace"), 0)
        self.assertNotEqual(self.box["pcr"], first)
        self.assertEqual(self.here(), {"pcr.key": self.box["pcr"]})


if __name__ == "__main__":
    unittest.main()
