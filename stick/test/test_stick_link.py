"""The stick's end of its link (main/link.c, the firmware's own code, built for this computer: host/) against Puck's:
the real hub, and the real NanoDrop driver on the server's stand-in for the instrument. What is plugged into it is
played here packet by packet, below main/usb_dev.c: test_stick_usb.py is about that side.

    server/.venv/bin/python server/tests/run.py --in stick/test

Skipped when host/ hasn't been built (stick/README.md says how): STICK_HOST names the program."""

import asyncio
import base64
import contextlib
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "server" / "src"), str(HERE.parents[1] / "server" / "tests")]

from aiohttp import web                                                    # noqa: E402

from fake_nanodrop import FakeND                                           # noqa: E402
from puck_server.machines import sticks                                    # noqa: E402
from puck_server.machines.usb import Gone, Timeout, UsbError               # noqa: E402

PROGRAM = Path(os.environ.get("STICK_HOST")
               or Path(os.environ.get("REAL_HOME") or Path.home()) / ".cache" / "puck-stick" / "host" / "build" / "stick_link_host.elf")
ND = {"dev": "2457:1002", "serial": "", "product": "NanoDrop Device"}
ANY = {**ND, "dev": "067b:2303"}                           # some other machine, which is sent whatever Puck sends it


class Usb:
    """What is plugged into the program's USB port, a packet at a time, in a thread (host/main/host_usb.c asks)."""

    def __init__(self, device):
        self.device, self.did = device, []
        self.it = ND if isinstance(device, FakeND) else ANY
        self.there, self.plugged = (0, ""), 0       # which plugging-in, and who; how many there have been
        self.meets = []                             # how it takes the next resets: "shy", "mute" or "hang", or well
        self.busy = set()                           # endpoints, or "clear", that only ever say "not yet"
        self.refuses = {}                           # endpoint -> "stall" or "error", once
        self.unsaid = set()                         # endpoints that take the next packet, and the answer is lost
        self.fails = {}                             # {a packet to it: how many times that doesn't get there}
        self.held = set()                           # packets to it that are neither taken nor refused
        self.shut = False                           # it dropped off: nothing gets there until the port is started anew
        self.late = False                           # when it leaves, the library knows a while before the program
        self.plugs, self.began = [], time.monotonic()      # when each plug and unplug was (for a test that fails)
        self.leaves = 0                             # how many times it is gone again before it is claimed
        self.stuck = False                          # calling a transfer back never ends
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.conn = None
        threading.Thread(target=self._serve, daemon=True).start()

    def plug(self, dev=None):                       # (one that is in already: it drops off, and is back at once)
        self.plugged += 1
        self.there = (self.plugged, dev or self.it["dev"])
        self.plugs.append((round(time.monotonic() - self.began, 2), "plug"))

    def unplug(self):
        self.there = (0, "")
        self.plugs.append((round(time.monotonic() - self.began, 2), "unplug"))

    def _serve(self):
        while True:
            try:
                self.conn, _ = self.server.accept()
            except OSError:
                return
            with contextlib.suppress(OSError, ValueError), self.conn, self.conn.makefile("r") as asked:
                for line in asked:
                    self.conn.sendall((self._answer(*line.split()) + "\n").encode())

    def _answer(self, op, ep="0", data=""):
        ep = int(ep)
        if op == "port":
            return "={} {}".format(*self.there) + (" late" if self.late else "")
        if op == "reset":
            self.did.append("reset")
            self.shut = False
            if isinstance(self.device, FakeND):
                self.device.away = 0
            self.device.reset()
            return "=" + (self.meets.pop(0) if self.meets else "")
        if op == "halt":
            if hasattr(self.device, "called_back"):
                self.device.called_back()
            return "!" if self.stuck else "="
        if op == "claim":
            self.leaves -= 1
            return "!" if self.leaves >= 0 else "="
        if self.busy & {op, ep} or self.shut:
            return "!nak"
        if ep in self.refuses:
            return "!" + self.refuses.pop(ep)
        if op == "clear":
            self.did.append(("clear", ep))
            return "="
        try:
            if op == "out" and self.fails.get(bytes.fromhex(data)):
                self.fails[bytes.fromhex(data)] -= 1
                return "!error"
            if op == "out" and bytes.fromhex(data) in self.held:
                return "!nak"
            if op == "out":
                self.device.write(ep, bytes.fromhex(data))
                self.did.append((ep, bytes.fromhex(data)))
                if ep in self.unsaid:
                    self.unsaid.discard(ep)
                    return "!error"
                return "="
            return "=" + self.device.read(ep, 64).hex()
        except Timeout:
            return "!nak"
        except Gone:                                # (an error on the wire shuts the port, and the library starts it anew)
            self.shut = True
            self.plug()
            return "!nak"

    def close(self):
        for s in (self.conn, self.server):
            if s:
                with contextlib.suppress(OSError):
                    s.shutdown(socket.SHUT_RDWR)
                s.close()


class Echo:
    """A device that gives back what it was sent, on 0x82."""

    def __init__(self):
        self.held = b""

    def write(self, ep, data):
        self.held += data

    def read(self, ep, size):
        if ep != 0x82 or not self.held:
            raise Timeout("nothing")
        out, self.held = self.held[:size], self.held[size:]
        return out

    def reset(self):
        self.held = b""


@unittest.skipUnless(PROGRAM.exists(), f"{PROGRAM} isn't built")
class Linked(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        p = mock.patch.object(sticks, "keys_file", lambda: Path(folder.name) / "stick-keys.json")
        p.start()
        self.addCleanup(p.stop)
        self.key, self.said, self.runner, self.port, self.stick, self.usb = os.urandom(32), [], None, 0, None, None
        self.hub = sticks.Hub()
        sticks.set_stick_key("bench", self.key.hex())

    async def asyncTearDown(self):
        if self.stick and self.stick.returncode is None:
            self.stick.kill()
            await self.stick.wait()
        if self.stick:
            await self.listening
        if self.usb:
            self.usb.close()
        if self.runner:
            await self.runner.cleanup()

    async def serve(self, handler=None):
        app = web.Application()
        app.router.add_get(sticks.PATH, handler or self.hub.handle)
        self.runner = web.AppRunner(app, shutdown_timeout=0.2)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", self.port, reuse_address=True)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    env = {"STICK_ALLOW": f"{ND['dev']},{ANY['dev']}"}         # more of it, for the program

    async def start(self, device=None, key=None, plugged=True):
        self.usb = Usb(device or Echo())
        if plugged:
            self.usb.plug()
        await self.launch(key)

    async def launch(self, key=None):
        self.stick = await asyncio.create_subprocess_exec(
            str(PROGRAM), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, "STICK_NAME": "bench", "STICK_KEY": (key or self.key).hex(),
                 "STICK_PORT": str(self.port), "STICK_USB": str(self.usb.port), **self.env})

        async def listen():
            async for line in self.stick.stdout:
                self.said.append(line.decode("utf-8", "replace").rstrip())
        self.listening = asyncio.create_task(listen())

    async def until(self, true, seconds=8.0):
        end = time.monotonic() + seconds
        while not true():
            if time.monotonic() > end or (self.stick and self.stick.returncode is not None):
                self.fail("it never happened; the stick said:\n" + "\n".join(self.said[-25:]))
            await asyncio.sleep(0.02)

    def devices(self):
        return self.hub.conns["bench"].devices if "bench" in self.hub.conns else None

    async def linked(self, device=None, plugged=True):
        await self.serve()
        await self.start(device, plugged=plugged)
        await self.until(lambda: self.devices() == ([self.usb.it] if plugged else []))

    async def open(self):
        return await asyncio.to_thread(sticks.StickUsb, "bench", self.usb.it["dev"], "", self.hub)

    def heard(self, text):
        return any(text in line for line in self.said)


class WithPuck(Linked):
    async def test_it_says_who_it_is_and_what_is_plugged_in(self):
        await self.linked()
        conn = self.hub.conns["bench"]
        self.assertEqual((conn.devices, conn.fw), ([ANY], "puck-stick 0.0.0-host esp32p4"))
        self.usb.unplug()
        await self.until(lambda: conn.devices == [])
        self.usb.plug()
        await self.until(lambda: conn.devices == [ANY])

    async def test_what_it_is_asked_is_what_is_done(self):
        await self.linked()
        link = await self.open()

        def use():
            for n in (1, 63, 64, 65, 4097, 16384):
                data = os.urandom(n)
                self.assertEqual(link.write(2, data), n)
                self.assertEqual(link.read(0x82, 16384, 300 if n < 100 else 3000), data)
            link.write(2, bytes(16384 + 64))
            self.assertEqual(len(link.read(0x82, 65536)), 16384)      # as much as it has room for
            self.assertEqual(len(link.read(0x82, 65536, 100)), 64)
            link.clear_halt(0x82)
            with self.assertRaises(Timeout):
                link.read(0x87, 64, 50)
            for error in ("stall", "error"):
                self.usb.refuses[2] = error
                with self.assertRaisesRegex(UsbError, error):
                    link.write(2, b"x")
            link.write(2, bytes(64))
            with self.assertRaisesRegex(UsbError, "overflow"):
                link.read(0x82, 10)
            link.write(2, b"x")                                       # ...and it goes on
            self.assertEqual(link.read(0x82, 64), b"x")
            link.reset()
            link.close()
        await asyncio.to_thread(use)
        await self.until(lambda: self.usb.did[-1] == "reset")
        self.assertEqual([d for d in self.usb.did if d[0] != 2], ["reset", ("clear", 0x82), "reset"])

    async def test_what_it_cannot_do_it_refuses_and_goes_on(self):
        await self.linked()
        conn = self.hub.conns["bench"]
        good = self.DEV
        for op, kw in (("format", good), ("open", {**good, "dev": "1234:5678"}),
                       ("open", {**good, "dev": "067b:2303x"}), ("open", {**good, "dev": 7}),
                       ("write", {**good, "ep": 2, "data": "not base64!"}), ("write", {**good, "ep": 2}),
                       ("write", {**good, "data": "AA=="}), ("write", {**good, "ep": 5, "data": "AA=="}),
                       ("write", {**good, "ep": 0x82, "data": "AA=="}), ("read", good), ("read", {**good, "ep": -1}),
                       ("read", {**good, "ep": 4000}), ("read", {**good, "ep": 2, "size": 64}),
                       ("clear_halt", {**good, "ep": 9})):
            with self.subTest(op=op, kw=kw):
                got = await conn.request(op, 3, **kw)
                self.assertEqual((got["ok"], got["error"]), (False, "refused"))
        got = await conn.request("write", 3, **good, ep=2, data=base64.b64encode(b"ok").decode())
        self.assertEqual((got["ok"], got["n"]), (True, 2))

    async def test_what_there_is_no_room_for_is_turned_down_at_once(self):
        """The review of 2026-12-28: it was dropped, and Puck waited for an answer until its own time was up; and each held up
        whoever reads what Puck says for a second, and with that the answers to its pings."""
        await self.linked()
        conn = self.hub.conns["bench"]
        self.assertTrue((await conn.request("open", 3, **self.DEV))["ok"])
        for op, kw, why in (("write", {**self.DEV, "ep": 2, "data": "CQ=="}, None), ("format", {"kind": "update"}, "no such op")):
            with self.subTest(op):
                long = asyncio.create_task(conn.request("read", 14, **{**self.DEV, "timeout_ms": 5000}, ep=0x87, size=64))
                await asyncio.sleep(0.2)
                began, took = time.monotonic(), {}

                async def ask():
                    got = await conn.request(op, 14, **kw)
                    self.assertEqual(got["type"], kw.get("kind", "usb"))
                    took.setdefault((got.get("error"), got.get("why")), []).append(time.monotonic() - began)
                await asyncio.gather(*(ask() for _ in range(48)))
                self.assertEqual((await long)["error"], "timeout")
                full = took[("refused", "too much is being asked of it at once")]
                self.assertEqual(sorted((len(v), k[1]) for k, v in took.items()), [(8, why), (40, "too much is being asked of it at once")])
                self.assertLess(max(full), 1.0)
        self.assertIs(self.hub.conns.get("bench"), conn)               # (and it goes on, over the same connection)
        self.assertEqual((await conn.request("write", 3, **self.DEV, ep=2, data="CQ=="))["ok"], True)

    async def test_puck_gone_and_back_is_found_again(self):
        await self.linked()
        await self.runner.cleanup()
        self.hub = sticks.Hub()
        await asyncio.sleep(0.3)
        await self.serve()
        await self.until(lambda: "bench" in self.hub.conns)
        self.assertEqual(await asyncio.to_thread((await self.open()).write, 2, b"abc"), 3)

    LOST, LEFT = {"write": [[2, "AwA="], [2, "DwA="]], "reset": True}, [(2, b"\x03\x00"), (2, b"\x0f\x00"), "reset"]
    DEV = {"dev": ANY["dev"], "serial": "", "timeout_ms": 200}

    async def test_a_connection_that_ends_leaves_the_device_as_puck_asked(self):
        await self.linked()
        conn = self.hub.conns["bench"]
        self.assertTrue((await conn.request("open", 3, **self.DEV, lost=self.LOST))["ok"])
        await conn.request("write", 3, **self.DEV, ep=2, data="CQ==")
        await self.runner.cleanup()
        await self.until(lambda: self.usb.did.count("reset") == 2, 4)
        self.assertEqual(self.usb.did, ["reset", (2, b"\x09"), *self.LEFT])

    async def test_and_one_that_was_closed_or_reset_is_left_alone(self):
        for op in ("close", "reset"):
            with self.subTest(op=op):
                await self.linked()
                conn = self.hub.conns["bench"]
                await conn.request("open", 3, **self.DEV, lost=self.LOST)
                self.assertTrue((await conn.request(op, 3, **self.DEV))["ok"])
                await self.runner.cleanup()
                await self.until(lambda: self.heard("disconnected from Puck"), 4)
                await asyncio.sleep(0.5)
                self.assertEqual(self.usb.did, ["reset"] * (2 if op == "reset" else 1))
                await self.asyncTearDown()
                self.runner, self.port, self.said, self.hub = None, 0, [], sticks.Hub()

    async def test_what_to_do_then_is_read_whole_or_refused(self):
        await self.linked()
        conn = self.hub.conns["bench"]
        for lost in ({}, {"write": 7}, {"write": [[2]]}, {"write": [["2", "AwA="]]}, {"write": [[2, "%%"]]},
                     {"write": [[300, "AwA="]]}, {"write": [2, 3]}, {"write": [[2, "AwA="]] * 9},
                     {"write": [[2, base64.b64encode(bytes(65)).decode()]]}):
            with self.subTest(lost=lost):
                got = await conn.request("open", 3, **self.DEV, lost=lost)
                self.assertEqual((got["ok"], got["error"]), (False, "refused"))
        self.assertTrue((await conn.request("open", 3, **self.DEV, lost={"write": []}))["ok"])

    async def test_what_to_do_when_puck_goes_is_not_forgotten_over_another_device(self):
        """The same review: "gone", said of a device that isn't there, dropped it for the one that is."""
        await self.linked()
        conn = self.hub.conns["bench"]
        await conn.request("open", 3, **self.DEV, lost=self.LOST)
        got = await conn.request("open", 3, **{**self.DEV, "serial": "another"})
        self.assertEqual((got["ok"], got["error"]), (False, "gone"))
        await self.runner.cleanup()
        await self.until(lambda: self.usb.did == ["reset", *self.LEFT], 4)

    async def test_a_round_trip_is_not_held_back(self):
        await self.linked()
        link = await self.open()

        def times():
            took = []
            for _ in range(60):
                at = time.monotonic()
                link.write(2, b"\x09")
                took.append(time.monotonic() - at)
            return sorted(took)
        took = await asyncio.to_thread(times)
        self.assertLess(took[30], 0.030, took)       # (40 ms and more: one side waiting for the other to acknowledge)


class NotPuck(Linked):
    """Whoever answers has to prove it holds the key, and so does every message after."""

    async def answered_by(self, after_hello):
        self.tries = 0

        async def handler(request):
            self.tries += 1
            ws = web.WebSocketResponse(heartbeat=self.heartbeat)
            await ws.prepare(request)
            nonce = os.urandom(32).hex()
            await ws.send_str(json.dumps({"type": "challenge", "v": 1, "nonce": nonce}))
            hello = json.loads((await ws.receive()).data)
            await self.until(lambda: self.heard("full speed"))
            await after_hello(ws, nonce, hello)
            return ws
        await self.serve(handler)
        await self.start()

    heartbeat = None

    async def welcomed(self, ws, nonce, hello, key=None):
        key = key or self.key
        await ws.send_str(json.dumps({"type": "welcome",
                                      "mac": sticks.mac(key, f"puck-stick v1 welcome|{hello['cnonce']}|{nonce}")}))
        return sticks.session_key(key, nonce, hello["cnonce"])

    WRITE = {"type": "usb", "id": 1, "op": "write", "dev": ANY["dev"], "serial": "", "timeout_ms": 500, "ep": 2,
             "data": "CQ=="}

    async def test_a_welcome_from_someone_without_the_key_is_not_believed(self):
        async def after(ws, nonce, hello):
            skey = await self.welcomed(ws, nonce, hello, key=os.urandom(32))
            await ws.send_str(sticks.seal(skey, b"B", {**self.WRITE, "seq": 1}))
            await ws.receive()
        await self.answered_by(after)
        await self.until(lambda: self.heard("doesn't know this stick's key"))
        await asyncio.sleep(0.3)
        self.assertEqual((self.usb.did, self.heard("connected to Puck")), (["reset"], False))

    async def test_a_message_that_is_altered_repeated_or_out_of_turn_ends_it_and_does_nothing(self):
        def altered(skey):
            return [sticks.seal(skey, b"B", {**self.WRITE, "seq": 1}).replace("CQ==", "Aw==")]

        def wrong_way(skey):
            return [sticks.seal(skey, b"S", {**self.WRITE, "seq": 1})]

        def skipped(skey):
            return [sticks.seal(skey, b"B", {**self.WRITE, "seq": 2})]

        def unsigned(skey):
            return [json.dumps({**self.WRITE, "seq": 1})]

        for frames, done in ((altered, 0), (wrong_way, 0), (skipped, 0), (unsigned, 0),
                             (lambda s: [sticks.seal(s, b"B", {**self.WRITE, "seq": 1})] * 2, 1)):
            with self.subTest(frames=getattr(frames, "__name__", "")):
                over = asyncio.Event()

                async def after(ws, nonce, hello):
                    skey = await self.welcomed(ws, nonce, hello)
                    for f in frames(skey):
                        await ws.send_str(f)
                    async for _ in ws:
                        pass
                    over.set()
                await self.answered_by(after)
                await asyncio.wait_for(over.wait(), 8)
                await self.until(lambda: self.heard("doesn't check out"))
                await asyncio.sleep(0.2)
                self.assertEqual(self.usb.did, ["reset"] + [(2, b"\x09")] * done)
                await self.asyncTearDown()
                self.runner, self.port, self.said = None, 0, []

    async def test_a_message_in_pieces_is_one_message_and_pings_are_answered(self):
        self.heartbeat = 1.0
        got = asyncio.get_running_loop().create_future()

        async def after(ws, nonce, hello):
            skey = await self.welcomed(ws, nonce, hello)
            text = sticks.seal(skey, b"B", {**self.WRITE, "seq": 1}).encode()
            out = bytes([0x01, 70]) + text[:70] + bytes([0x89, 2]) + b"hi" + bytes([0x00, 9]) + text[70:79]
            tail = text[79:]
            out += bytes([0x80, 126]) + len(tail).to_bytes(2, "big") + tail      # (the text, a ping amid it, the rest)
            for at in range(0, len(out), 7):                     # (and a few bytes at a time)
                ws._req.transport.write(out[at:at + 7])
                await asyncio.sleep(0.002)
            said = [sticks.unseal(skey, b"S", (await ws.receive()).data, n) for n in range(2)]
            self.assertEqual(said[0]["type"], "about")           # (first of all)
            got.set_result(said[1])
            async for _ in ws:
                pass
        await self.answered_by(after)
        answer = await asyncio.wait_for(got, 8)
        self.assertEqual((answer["id"], answer["ok"], answer["n"]), (1, True, 1))
        await asyncio.sleep(4)                                   # four heartbeats: one left unanswered ends it
        self.assertEqual((self.tries, self.heard("disconnected")), (1, False))

    async def raw(self, data):
        """Whoever answers first sends these bytes, and waits. The next to answer is Puck."""
        tries = []

        async def handler(request):
            tries.append(request)
            if len(tries) > 1:
                return await self.hub.handle(request)
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            request.transport.write(data)
            await ws.receive()
            return ws
        await self.serve(handler)
        await self.start()

    async def test_the_end_of_a_message_too_long_is_not_written_past_the_room_for_it(self):
        """A review, 2026-12-23: a mask's four bytes, of the next frame, went after a message that left room for one."""
        most = 16384 * 4 // 3 + 1024
        await self.raw(b"\x01\x7e" + (most - 2).to_bytes(2, "big") + bytes(most - 2))
        await self.until(lambda: self.heard("too long to be one of Puck's"))

    async def test_what_the_last_connection_ended_in_is_not_waited_for_in_the_next(self):
        """The same review: once it had given up in the middle of a frame, it looked for the rest of it in all that
        Puck ever said, until somebody pulled its plug."""
        await self.raw(b"\x81\x7f" + (2**31 - 8).to_bytes(8, "big") + b"the start of something big")
        await self.until(lambda: "bench" in self.hub.conns, 16)

    async def test_pings_alone_do_not_hold_it(self):
        async def ping(_):
            for _ in range(40):
                await asyncio.sleep(0.5)
                self.pinged[-1].write(b"\x89\x02hi")
        self.pinged = []

        async def handler(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            self.pinged.append(ws._req.transport)
            with contextlib.suppress(Exception):
                await ping(0)
            return ws
        await self.serve(handler)
        await self.start()
        await self.until(lambda: len(self.pinged) == 2, 16)

    async def test_two_by_one_name_do_not_go_on_putting_each_other_out(self):
        async def after(ws, nonce, hello):
            await self.welcomed(ws, nonce, hello)
            await asyncio.sleep(0.2)
            await ws.close(code=4409)
        await self.answered_by(after)
        await asyncio.sleep(8)
        self.assertIn(self.tries, (3, 4))                        # (every second, once)
        self.assertTrue(self.heard("another stick has this one's name"))

    async def test_a_first_message_that_goes_on_and_on_is_not_read(self):
        said = []

        async def handler(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_str(" " * 9000 + json.dumps({"type": "challenge", "v": 1, "nonce": "0" * 64}))
            said.append(await ws.receive())
            return ws
        await self.serve(handler)
        await self.start()
        await self.until(lambda: said and self.heard("no challenge"))
        self.assertNotEqual(said[0].type, web.WSMsgType.TEXT)

    async def test_a_first_message_that_is_nothing_but_nesting_is_not_followed_down(self):
        async def handler(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_str("[" * 9 + '{"type":"challenge","v":1,"nonce":"' + "0" * 64 + '"}' + "]" * 9)
            await ws.receive()
            await ws.close()
            return ws
        await self.serve(handler)
        await self.start()
        await self.until(lambda: self.heard("no challenge"))

    async def test_turned_away_it_waits_longer_each_time(self):
        async def after(ws, nonce, hello):
            await ws.close(code=4401)
        await self.answered_by(after)
        await asyncio.sleep(8)
        self.assertIn(self.tries, (3, 4))                        # at 0, 1, 3 and 7 s
        self.assertTrue(self.heard("it doesn't know this stick's key"))


if __name__ == "__main__":
    unittest.main()
