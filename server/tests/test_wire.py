"""A machine that speaks TCP (machines/wire.py), reached by Puck itself or through a stick's Ethernet socket (sticks.py,
softstick.py). The hardware stick's own part has tests with ESP-IDF (stick/test/test_stick_net.py).

What these hold:
- an address is one of a few plain forms, and anything else is refused in words;
- what went wrong is always one of three: not there, no answer in time, or something else, the same three either way;
- bytes come out as they went in, however many and however they are split;
- a connection through a stick ends with the stick's own, and is never taken up again behind the driver's back; what was to
  be sent to the machine then is;
- a stick only reaches what it was told to, and a stick that can't says why and what to do;
- all of it holds for a machine that speaks only encrypted, however old that is, and nothing goes to it in the clear."""

import asyncio
import contextlib
import itertools
import os
import socket
import threading
import time
import unittest
from unittest import mock

from aiohttp import web

from fake_block import FakeBlock, speaks
from puck_server.machines import softstick, sticks, stickware, wire
from puck_server.machines.wire import Address, Gone, Lines, Timeout, Tls, WireError, address
import quick
from test_nanodrop import Folder


class Addresses(unittest.TestCase):
    def test_what_one_may_look_like(self):
        for text, port, want in (
                ("192.0.2.5", 7000, Address("", "192.0.2.5", 7000)), ("192.0.2.5:80", 7000, Address("", "192.0.2.5", 80)),
                (" cycler.local ", 7000, Address("", "cycler.local", 7000)),
                ("stick:bench", 7000, Address("bench", "", 7000)), ("stick:bench:80", 7000, Address("bench", "", 80)),
                ("stick:bench/192.0.2.5", 7000, Address("bench", "192.0.2.5", 7000)),
                ("stick:bench/cycler:80", 0, Address("bench", "cycler", 80))):
            with self.subTest(text=text):
                got = address(text, port)
                self.assertEqual(got, want)
                self.assertEqual(address(str(got)), got)

    def test_what_isn_t_one(self):
        for text in ("", " ", "a b", "http://192.0.2.5", "192.0.2.5/x", "-x", "x:0", "x:65536", "x:", "x:80:90", "x:８０",
                     "stick:", "stick:Bench", "stick:bench/", "stick:bench//x", "stick:../x", "x\ny", "é"):
            with self.subTest(text=text), self.assertRaises(ValueError) as e:
                address(text, 7000)
            self.assertNotIsInstance(e.exception, UnicodeError)
        with self.assertRaisesRegex(ValueError, "at which port"):
            address("192.0.2.5")


def connect(at, *args, **kw):
    """With tls for a machine that speaks it (Encrypted)."""
    return wire.connect(at, *args, **{**HOW, **kw})


def knock(at, *args, **kw):
    return wire.knock(at, *args, **{**HOW, **kw})


HOW: dict = {}


class Reaching:
    """What holds however the machine is reached: `at` is its address, and `connect()` runs in a thread."""
    tls = None

    async def do(self, what, *args):
        return await asyncio.to_thread(what, *args)

    async def test_bytes_come_out_as_they_went_in(self):
        def use():
            w = connect(self.at)
            data, back = bytes(range(256)) * 200, b""            # 51,200 of them: more than a stick takes at a time
            sent = threading.Thread(target=w.send, args=(data, 10.0))
            sent.start()
            while len(back) < len(data):
                back += w.recv(65_536, 5.0)
            sent.join()
            w.close()
            return back == data
        self.echo()
        self.assertTrue(await self.do(use))

    async def test_what_there_is_comes_at_once_and_nothing_is_a_timeout(self):
        def use():
            w = connect(self.at)
            with self.assertRaises(Timeout):
                w.recv(100, 0.05)
            w.send(b"ID?\r\n")
            first = w.recv(9, 5.0)
            rest = w.recv(4096, 5.0)
            w.close()
            return first + rest
        self.assertEqual(await self.do(use), b"PRETEND BLOCK 2.1\r\n")

    async def test_one_that_hangs_up(self):
        def use():
            w = connect(self.at)
            w.send(b"ID?\r\n")
            w.recv(100, 5.0)
            self.block.hang_up()
            try:
                self.assertEqual(w.recv(100, 5.0), b"")
            except Gone:            # (cut off, rather than closed)
                pass
            with self.assertRaises(WireError):
                for _ in range(50):
                    w.send(b"TEMP?\r\n", 1.0)
                    w.recv(100, 0.05) or w.send(b"x", 1.0)
            w.close()
        await self.do(use)

    async def test_nothing_there(self):
        self.block.close()
        with self.assertRaisesRegex(Gone, "nothing in it answers at port"):
            await self.do(connect, self.at)

    async def test_a_line_at_a_time(self):
        def use():
            w = connect(self.at)
            lines = Lines(w)
            w.send(b"ID?\r\nSET?\r\n")                             # (both answers may come at once)
            got = [lines.hear(), lines.hear(), lines.ask("TEMP?")]
            for bad in ("ID?\r\nOFF", "ID?\n", "\r"):
                with self.assertRaises(ValueError):
                    lines.say(bad)
            self.block.mute = True
            with self.assertRaises(Timeout):
                lines.ask("TEMP?", 0.05)
            w.close()
            return got
        self.assertEqual(await self.do(use), ["PRETEND BLOCK 2.1", "OFF", "21.0"])

    async def test_a_line_that_never_ends(self):
        self.echo(answer=b"x" * 5000)

        def use():
            w = connect(self.at)
            w.send(b"go")
            try:
                Lines(w, most=4000).hear(5.0)
            finally:
                w.close()
        with self.assertRaisesRegex(WireError, "never ended it"):
            await self.do(use)

    async def test_who_is_there_without_a_word_sent(self):
        self.block.greets = b"220 hello \xff\r\n"
        with socket.create_server(("127.0.0.1", 0)) as quiet, socket.create_server(("127.0.0.1", 0)) as was:
            shut = was.getsockname()[1]
            was.close()
            found = await self.do(knock, self.at, [self.block.port, quiet.getsockname()[1], shut], 0.2)
        self.assertEqual([(k.answers, k.words) for k in found[:2]],
                         [(True, "220 hello \xff\\r\\n"), (True, "no answer in time" if self.tls else "it waits to be spoken to")])
        self.assertEqual(found[0].how.partition(",")[0], self.tls and "TLSv1" or "")
        self.assertEqual((found[2].answers, "nothing in it answers" in found[2].words), (False, True))
        self.assertEqual(self.block.asked, [])

    async def test_asked_what_it_is_before_anybody_has_a_driver_for_it(self):
        """Also on a stick: nothing but the running Puck can speak to a machine there, and there was no way to."""
        self.block.greets = b"HELLO\r\n"
        (k,) = await self.do(knock, self.at, [self.block.port], 0.2, 3.0, ("ID?", "SET 500", "TEMP?"))
        self.assertEqual((k.answers, k.words, k.said),
                         (True, "HELLO\\r\\n", ("PRETEND BLOCK 2.1\\r\\n", "ERR out of range\\r\\n", "21.0\\r\\n")))
        self.assertEqual(self.block.asked, ["ID?", "SET 500", "TEMP?"])
        # a list of all that it understands, whole, and no more of one that never ends
        for n, whole in ((20_000, 20_000), (100_000, 65_536)):
            self.block.says = "x" * (n - 2)
            (k,) = await self.do(knock, self.at, [self.block.port], 0.2, 3.0, ("ID?",))
            self.assertEqual((len(k.said[0].replace("\\r\\n", "..")), k.words), (whole, "HELLO\\r\\n"))
        self.block.mute = True
        (k,) = await self.do(knock, self.at, [self.block.port], 0.2, 3.0, ("ID?",))
        self.assertEqual(k.said, ("no answer",))
        self.echo(answer=b"")
        self.block._talk = lambda conn: conn.close()
        (k,) = await self.do(knock, self.at, [self.block.port], 0.5, 3.0, ("ID?",))
        self.assertEqual((k.answers, len(k.said), "no answer" in k.said), (True, 1, False), k)
        with self.assertRaises(ValueError):
            await self.do(knock, self.at, [self.block.port], 0.2, 3.0, ("ID?\r\nCAL",))

    async def test_one_that_talks_and_never_stops(self):
        """A machine that tells its temperature ten times a second was listened to for five minutes, a question."""
        def talk(conn):
            with conn, contextlib.suppress(OSError):
                for n in itertools.count():
                    conn.sendall(b"T %d\r\n" % n)
                    time.sleep(0.02)
        self.block._talk = talk
        began = time.monotonic()
        with mock.patch.object(wire, "TALK_S", 0.4):
            (k,) = await self.do(knock, self.at, [self.block.port], 0.2, 3.0, ("ID?", "TEMP?"))
        self.assertLess(time.monotonic() - began, 5.0)
        self.assertEqual((k.answers, len(k.said), {w.startswith("T ") or "\\nT " in w for w in (k.words, *k.said)}), (True, 2, {True}), k)

    def echo(self, answer=b""):
        """The machine gives back whatever it is sent, or this whatever it is sent."""
        def talk(conn):
            try:
                while data := conn.recv(65_536):
                    conn.sendall(answer or data)
            except OSError:
                pass
            finally:
                conn.close()
        self.block._talk = talk


class Encrypted:
    """The same, with a machine that speaks no other way."""
    tls = speaks()

    async def asyncSetUp(self):
        self.enterContext(mock.patch.dict(HOW, {"tls": True}))
        await super().asyncSetUp()


class FromHere(Reaching, quick.Case):
    async def asyncSetUp(self):
        self.block = FakeBlock(tls=self.tls)
        self.addCleanup(self.block.close)
        self.at = self.block.address

    async def test_a_name_nobody_has(self):
        for text in ("no-such-machine.invalid:80", ("x" * 60) + ".invalid:80"):
            with self.subTest(text=text), self.assertRaises(Gone):
                await self.do(connect, text)

    async def test_one_that_never_answers_is_a_timeout(self):
        with mock.patch.object(socket, "create_connection", side_effect=TimeoutError()), self.assertRaises(Timeout):
            await self.do(connect, "192.0.2.5:80")


class FromHereEncrypted(Encrypted, FromHere):
    async def test_as_old_as_it_may_be(self):
        """And one that is as new as Puck itself."""
        for how in (speaks(), speaks("TLSv1", "AES256-SHA:@SECLEVEL=0"), speaks("TLSv1_2"), speaks("TLSv1_3")):
            with self.subTest(how=how.maximum_version.name):
                self.block.tls = how

                def use():
                    w = connect(self.at)
                    said = Lines(w).ask("ID?", 5.0), w.how.partition(",")[0].replace(".", "_")
                    w.close()
                    return said
                self.assertEqual(await self.do(use), ("PRETEND BLOCK 2.1", how.maximum_version.name))

    async def test_one_that_does_not_speak_it(self):
        """Nor one that hangs up at that, or says nothing: each says what it is, and none keeps its connection."""
        def talk(conn):
            with conn, contextlib.suppress(OSError):
                conn.recv(4096)
                if answer is None:
                    conn.recv(4096)
                else:
                    conn.sendall(answer)
            closed.append(answer)
        closed, self.block.tls, self.block._talk = [], None, talk
        for answer, kind, why in ((b"ERR what?\r\n" * 3, WireError, "doesn't speak encrypted there"), (b"", Gone, "hung up instead"),
                                  (None, Timeout, "no answer in time")):
            with self.subTest(why), self.assertRaisesRegex(kind, why):
                await self.do(connect, self.at, 0, 0.5)
        async with asyncio.timeout(3):
            while len(closed) < 3:
                await asyncio.sleep(0.01)
        (k,) = await self.do(knock, self.at, [self.block.port], 0.2, 0.5, ("ID?",))
        self.assertEqual((k.answers, k.said), (True, ()))

    async def test_nothing_is_sent_after_a_message_that_went_only_half(self):
        """The machine would take the next one for the rest of it."""
        def use():
            w = connect(self.at)
            sent, send = [], w.inner.send
            w.inner.send = lambda data, timeout_s: sent.append(data) or (_ for _ in ()).throw(Timeout("no answer in time"))
            with self.assertRaises(Timeout):
                w.send(b"SET 50\r\n", 0.1)
            w.inner.send = lambda data, timeout_s: sent.append(data) or send(data, timeout_s)
            with self.assertRaises(Gone):
                w.send(b"SET 60\r\n", 0.1)
            w.close()
            return len(sent)
        self.assertEqual(await self.do(use), 1)

    async def test_what_makes_no_sense_ends_it(self):
        def use():
            w = connect(self.at)
            w.inner.sock.sendall(b"no such record" * 9)    # (what a machine makes of that is its goodbye, at most)
            with self.assertRaises((Gone, AssertionError)):
                self.assertNotEqual(w.recv(100, 3.0), b"")
            w.close()
        await self.do(use)
        self.assertEqual(self.block.asked, [])

    async def test_nothing_goes_out_in_the_clear(self):
        def use():
            w = connect(self.at)
            sent, send = [], w.inner.send
            w.inner.send = lambda data, timeout_s: sent.append(data) or send(data, timeout_s)
            Lines(w).ask("SET 50", 5.0)
            w.close()
            return b"".join(sent)
        sent = await self.do(use)
        self.assertGreater(len(sent), 20)
        self.assertNotIn(b"SET", sent)
        with self.assertRaisesRegex(ValueError, "can't encrypt"):              # (what a stick would send for Puck)
            await self.do(lambda: connect("stick:bench/127.0.0.1:80", last=b"OFF"))

    async def test_one_sends_while_another_receives(self):
        self.echo()

        def use():
            w, back = connect(self.at), []

            def hear():
                while sum(map(len, back)) < 200_000:
                    back.append(w.recv(65_536, 5.0))
            ear = threading.Thread(target=hear)
            ear.start()
            for n in range(200):
                w.send(bytes([n]) * 1000, 5.0)
            ear.join()
            w.close()
            return b"".join(back)
        self.assertEqual(await self.do(use), b"".join(bytes([n]) * 1000 for n in range(200)))


class ThroughAStick(Folder, Reaching, quick.Case):
    async def asyncSetUp(self):
        self.block = FakeBlock(tls=self.tls)
        self.addCleanup(self.block.close)
        self.at = f"stick:bench/127.0.0.1:{self.block.port}"
        self.hub = sticks.Hub()
        app = web.Application()
        app.router.add_get(sticks.PATH, self.hub.handle)
        self.runner = web.AppRunner(app, shutdown_timeout=0.2)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"ws://127.0.0.1:{site._server.sockets[0].getsockname()[1]}{sticks.PATH}"
        self.key = os.urandom(32)
        sticks.set_stick_key("bench", self.key.hex())
        p = mock.patch.object(sticks, "HUB", self.hub)
        p.start()
        self.addCleanup(p.stop)
        self.reached = softstick.Reached(["127.0.0.1"])
        self.task = await self.plugged_in()

    async def plugged_in(self):
        task = asyncio.create_task(softstick.serve_once("bench", self.key, self.url, softstick.Served([]), self.reached))
        async with asyncio.timeout(5):
            while "bench" not in self.hub.conns:
                await asyncio.sleep(0.01)
        return task

    async def asyncTearDown(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        await self.runner.cleanup()

    async def test_the_only_machine_there_needs_no_name(self):
        w = await self.do(connect, f"stick:bench:{self.block.port}")
        self.assertEqual(w.peer, "127.0.0.1")
        await self.do(w.close)
        self.reached.allowed.append("192.0.2.9")
        with self.assertRaisesRegex(WireError, "which one"):
            await self.do(connect, f"stick:bench:{self.block.port}")

    async def test_nothing_it_wasn_t_told_of(self):
        for text in ("stick:bench/192.0.2.9:80", "stick:bench/localhost:80"):
            with self.subTest(text=text), self.assertRaisesRegex(WireError, "not a machine this stick was told to reach"):
                await self.do(connect, text)

    async def test_four_at_a_time_and_one_that_is_closed_makes_room(self):
        open_ = [await self.do(connect, self.at) for _ in range(4)]
        with self.assertRaisesRegex(WireError, "4 connections at a time"):
            await self.do(connect, self.at)
        await self.do(open_[0].close)
        self.assertEqual(await self.do(lambda: Lines(open_[1]).ask("SET?")), "OFF")
        open_.append(await self.do(connect, self.at))
        self.assertEqual(await self.do(lambda: Lines(open_[-1]).ask("SET?")), "OFF")
        with self.assertRaises(Gone):
            await self.do(open_[0].recv)
        for w in open_:
            await self.do(w.close)                                  # (twice for one of them: no matter)

    async def test_what_was_open_ends_with_the_connection_and_the_last_word_is_sent(self):
        self.block.answer("SET 60")
        with_word = await self.do(lambda: connect(self.at, last=b"OFF\r\n"))
        without = await self.do(connect, self.at)
        done = await self.do(lambda: connect(self.at, last=b"SET 99\r\n"))
        await self.do(done.close)                                    # (closed in time: its last word was never needed)
        self.block.asked.clear()
        await self.hub.conns["bench"].ws.close()
        await asyncio.gather(self.task, return_exceptions=True)
        async with asyncio.timeout(5):
            while self.block.set is not None:
                await asyncio.sleep(0.01)
        self.assertEqual(self.block.asked, ["OFF"])
        with self.assertRaisesRegex(Gone, "isn't connected"):
            await self.do(with_word.send, b"SET 60\r\n")
        # Back again, and nothing goes on where it was: its numbers may be another machine's by now
        self.task = await self.plugged_in()
        for w in (with_word, without):
            with self.assertRaisesRegex(Gone, "was away"):
                await self.do(w.send, b"SET 60\r\n")
            await self.do(w.close)
        self.assertEqual(self.block.asked, ["OFF"])

    async def test_one_that_waits_holds_up_nobody_else(self):
        """Found by the test of the bytes above, 2026-12-23: the software stick did one thing at a time, so what waited for
        an answer kept back the very question."""
        quiet, other = [await self.do(connect, self.at) for _ in range(2)]
        waiting = asyncio.create_task(self.do(quiet.recv, 100, 3.0))
        await asyncio.sleep(0.05)
        began = asyncio.get_running_loop().time()
        self.assertEqual(await self.do(lambda: Lines(other).ask("SET?")), "OFF")
        with self.assertRaisesRegex(WireError, "not a device this stick serves"):    # (its USB is as free)
            await self.do(sticks.StickUsb, "bench", "2457:1002", "", self.hub)
        await self.do(quiet.send, b"ID?\r\n")
        self.assertEqual(await waiting, b"PRETEND BLOCK 2.1\r\n")
        self.assertLess(asyncio.get_running_loop().time() - began, 2.0)
        for w in (quiet, other):
            await self.do(w.close)

    def slow_to_answer(self, op, seconds):
        """The next answer to such a request is on its way for so long. (A Wi-Fi that stalls, and then goes on.)"""
        do = self.reached.do

        def late(req):
            got = do(req)
            if req["op"] == op and self.reached.__dict__.pop("do", None):
                time.sleep(seconds)
            return got
        self.reached.do = late

    async def test_one_that_was_opened_too_late_is_closed_again(self):
        """Puck had given up on it, and the machine went on having a visitor: some take one at a time, and that was it."""
        self.slow_to_answer("open", 5.0)
        with self.assertRaisesRegex(Timeout, "didn't answer in time"):
            await self.do(connect, self.at, 0, 0.5)
        self.assertEqual(self.block.now, 1)
        async with asyncio.timeout(10):
            while self.reached.open or self.block.now:
                await asyncio.sleep(0.05)
        w = await self.do(connect, self.at)
        self.assertEqual(await self.do(lambda: Lines(w).ask("SET?")), "OFF")
        await self.do(w.close)

    async def test_what_comes_too_late_is_not_the_answer_to_the_next_question(self):
        """What a machine had said by then was lost, and Puck went on with that connection, a line out of step."""
        for op, did in (("recv", ["ID?"]), ("send", ["ID?"])):
            with self.subTest(op):
                self.block.asked.clear()
                w = await self.do(connect, self.at)
                self.slow_to_answer(op, 6.0)
                with self.assertRaisesRegex(Gone, "didn't answer in time: its connection to the machine was given up"):
                    await self.do(lambda w=w: Lines(w).ask("ID?", 1.0) if op == "recv" else w.send(b"ID?\r\n", 1.0))
                for use in (w.recv, lambda w=w: w.send(b"SET 60\r\n")):
                    with self.assertRaisesRegex(Gone, "that connection has ended"):
                        await self.do(use)
                await self.do(w.close)
                async with asyncio.timeout(10):
                    while self.reached.open or self.block.now:
                        await asyncio.sleep(0.05)
                self.assertEqual(self.block.asked, did)
                w = await self.do(connect, self.at)                 # (and what it is asked anew, it answers)
                self.assertEqual(await self.do(lambda w=w: Lines(w).ask("SET?")), "OFF")
                await self.do(w.close)

    async def test_a_last_word_that_is_too_long_is_refused_and_not_cut(self):
        with self.assertRaises(WireError):
            await self.do(lambda: connect(self.at, last=b"x" * 257))
        self.assertEqual(self.reached.open, {})

    async def test_nonsense_from_puck_is_refused_and_the_stick_lives(self):
        for req in ({}, {"op": "open"}, {"op": "open", "to": "127.0.0.1", "port": "x"}, {"op": "open", "to": 5, "port": 1},
                    {"op": "open", "to": "127.0.0.1", "port": 99999}, {"op": "recv", "sock": 1}, {"op": "recv", "sock": None},
                    {"op": "send", "sock": "x", "data": "!"}, {"op": "explode", "sock": 1},
                    {"op": "open", "to": "127.0.0.1", "port": 1, "last": "!"}, {"op": "recv", "timeout_ms": "soon"}):
            with self.subTest(req=req):
                got = await self.do(self.reached.do, req)
                self.assertEqual((got["ok"], got["error"] in ("refused", "gone")), (False, True), got)
        w = await self.do(connect, self.at)
        self.assertEqual(await self.do(lambda: Lines(w).ask("SET?")), "OFF")
        await self.do(w.close)

    async def test_a_stick_that_serves_usb_only(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.reached = None
        self.task = await self.plugged_in()
        with self.assertRaisesRegex(WireError, "reaches no machine over Ethernet"):
            await self.do(connect, self.at)

    async def test_no_stick(self):
        with self.assertRaisesRegex(Gone, "the shelf stick isn't connected"):
            await self.do(connect, "stick:shelf:80")
        with mock.patch.object(sticks, "HUB", sticks.Hub()), self.assertRaisesRegex(Gone, "only the running Puck"):
            await self.do(connect, "stick:shelf:80")

    async def test_never_on_the_event_loop_s_own_thread(self):
        with self.assertRaises(RuntimeError):
            connect(self.at)


class ThroughAStickEncrypted(Encrypted, ThroughAStick):
    """What of it has to do with the machine: the stick's own part knows nothing of it."""


for _name in [n for n in dir(ThroughAStick) if n.startswith("test_") and n not in dir(Reaching)]:
    setattr(ThroughAStickEncrypted, _name, None)


class WhatAStickSays(unittest.TestCase):
    """Of its Ethernet: only taken as it should be, and told in words."""
    GOOD = {"link": True, "mbps": 100, "role": "serves", "ip": "192.168.77.1/24",
            "peers": [{"ip": "192.168.77.2", "name": "cycler"}], "heard": "192.168.77.2", "why": ""}

    def test_only_what_it_should_be(self):
        self.assertEqual(sticks._wire(self.GOOD), self.GOOD)
        nothing = {"link": False, "mbps": 0, "role": "", "ip": "", "peers": [], "heard": "", "why": ""}
        for said in ({}, {"link": 1, "mbps": "100", "role": "king", "ip": "here", "peers": "x", "heard": 5, "why": None},
                     {"peers": [5, None, {}, {"ip": "x"}], "mbps": True, "ip": ["192.168.77.1"], "role": ["serves"]}):
            with self.subTest(said=said):
                self.assertEqual(sticks._wire(said), nothing)
        said = sticks._wire({"peers": [{"ip": "192.0.2.1", "name": "\x1b[31mred\n"}] * 50, "why": "x" * 999})
        self.assertEqual((len(said["peers"]), said["peers"][0]["name"], len(said["why"])), (8, "?[31mred?", 200))

    def test_in_words(self):
        for but, words in (({}, "on its Ethernet 192.168.77.2 cycler (a cable of its own)"),
                           ({"link": False}, "nothing on its Ethernet"),
                           ({"peers": [], "heard": "", "role": ""},
                            "on its Ethernet something that says nothing yet (it is finding out what the cable leads to)"),
                           ({"peers": [], "heard": "192.0.2.7", "role": "guest", "ip": "192.0.2.4/24"},
                            "on its Ethernet 192.0.2.7, by an address of its own (a network, where it is 192.0.2.4/24)"),
                           ({"why": "its chip doesn't answer"}, "its Ethernet: its chip doesn't answer")):
            with self.subTest(words=words):
                self.assertEqual(sticks.wire_said({**self.GOOD, **but}), words)

    def test_what_is_on_each_is_told_by_its_machine_s_name(self):
        from puck_server.machines import Machine
        s = {"stick": "bench", "devices": [{"dev": "2457:1002", "product": "NanoDrop Device"},
                                           {"dev": "067b:2303", "product": "USB-Serial"}], "wire": self.GOOD}
        nd = Machine(id="nd", called="the NanoDrop", kind="nanodrop", address="stick:bench", extra={"usb": "2457:1002"})
        pcr = Machine(id="pcr", called="the cycler", kind="x", address="stick:bench/192.168.77.2:7000")
        elsewhere = Machine(id="z", called="the other", kind="x", address="stick:benchtop")
        self.assertEqual(sticks.on_it(s, [nd, pcr, elsewhere]), ["the NanoDrop", "USB-Serial", "the cycler"])
        # (one enrolled before which USB device it is was noted: its kind says)
        old = Machine(id="nd", called="the NanoDrop", kind="nanodrop", address="stick:bench")
        self.assertEqual(sticks.on_it(s, [old]), ["the NanoDrop", "USB-Serial", "something on its Ethernet"])
        self.assertEqual(sticks.on_it(s, []), ["NanoDrop Device", "USB-Serial", "something on its Ethernet"])
        self.assertEqual(sticks.on_it({**s, "wire": None, "devices": []}, [nd]), [])


class ItsSetting(unittest.TestCase):
    def test_what_a_stick_s_ethernet_can_be_told(self):
        for to, want in (("on", "on"), (" OFF ", "off"), ("192.168.0.1/24", "192.168.0.1/24"), ("10.0.0.5/8", "10.0.0.5/8"),
                         ("169.254.7.1/16", "169.254.7.1/16")):
            self.assertEqual(stickware._ethernet(to), want)
        for to in ("", "yes", "192.168.0.1", "192.168.0.1/33", "192.168.0.1/31", "192.168.0.0/24", "192.168.0.255/24", "8.8.8.8/24",
                   "127.0.0.1/8", "224.0.0.1/8", "0.0.0.0/8", "0.254.255.9/11", "192.0.2.5/24", "198.18.0.5/24", "172.32.0.1/24",
                   "::1/64", "192.168.0.1/255.255.255.0/2"):
            with self.subTest(to=to), self.assertRaises(stickware.NoUpdate):
                stickware._ethernet(to)


if __name__ == "__main__":
    unittest.main()
