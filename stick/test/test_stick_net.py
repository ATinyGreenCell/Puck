"""TCP connections through the stick's Ethernet socket (main/net.c, the firmware's own code) against Puck's side of them, as
test_stick_link.py is for its USB. The cable leads to this computer (host/main/host_wire.c): what is reached there is a
machine played by the test. What is made of a cable is test_stick_cable.py's.

What these hold, beside all that test_wire.py does however a machine is reached:
- a machine that is slow, silent, or takes nothing holds up nobody else, and is given up on in time;
- what Puck wanted sent if it went away is sent then, whole and last, and nothing that wasn't meant to be is;
- nothing Puck asks, in any order, brings the stick down or wears it out.

Run with test_stick_link.py, and skipped when that is."""

import asyncio
import base64
import contextlib
import os
import random
import socket
import threading
import time
from pathlib import Path
from unittest import mock

from test_stick_link import ANY, Linked

from fake_block import FakeBlock
from puck_server.machines import sticks
from puck_server.machines.wire import Gone, Lines, Timeout, WireError, connect
from test_wire import Reaching


class OnItsCable(Reaching, Linked):
    REACH = "127.0.0.1"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.block = FakeBlock()
        self.addCleanup(self.block.close)
        self.at = f"stick:bench/127.0.0.1:{self.block.port}"
        self.env = {**Linked.env, "STICK_ETHERNET": "on", "STICK_REACH": self.REACH}
        p = mock.patch.object(sticks, "HUB", self.hub)
        p.start()
        self.addCleanup(p.stop)
        await self.linked()
        await self.until(lambda: self.conn and self.conn.about)

    async def asyncTearDown(self):
        lives = self.stick.returncode is None              # (it is built to stop at anything undefined)
        await super().asyncTearDown()
        self.assertTrue(lives, "\n".join(self.said[-25:]))

    @property
    def conn(self):
        return self.hub.conns.get("bench")

    async def cut(self):
        """The connection to Puck ends, and is made again."""
        before = self.conn
        await before.ws.close()
        return before

    async def back(self, before):
        await self.until(lambda: self.conn not in (None, before) and self.conn.about, 12)

    async def ask(self, op, timeout_ms=1000, **kw):
        return await self.conn.request(op, timeout_ms / 1000 + 3, kind="net", timeout_ms=timeout_ms, **kw)

    async def test_what_is_there_is_told_first_thing_on_each_connection(self):
        want = {"link": True, "mbps": 100, "role": "fixed", "ip": "127.0.0.250/8", "peers": [{"ip": "127.0.0.1", "name": ""}],
                "heard": "", "why": ""}
        await self.until(lambda: self.conn.wire == want)
        self.assertEqual(sticks.status()[0]["wire"], want)
        await self.back(await self.cut())
        await self.until(lambda: self.conn.wire == want)

    async def test_the_only_machine_there_needs_no_name(self):
        w = await self.do(connect, f"stick:bench:{self.block.port}")
        self.assertEqual((w.peer, await self.do(lambda: Lines(w).ask("SET?"))), ("127.0.0.1", "OFF"))
        await self.do(w.close)

    async def test_what_isn_t_on_its_cable(self):
        with self.assertRaisesRegex(WireError, "192.0.2.9 isn't on its Ethernet cable, where it is 127.0.0.250/8 itself"):
            await self.do(connect, "stick:bench/192.0.2.9:80")
        with self.assertRaisesRegex(Gone, "nothing on its Ethernet cable calls itself cycler"):
            await self.do(connect, "stick:bench/cycler:80")

    async def test_four_at_a_time_and_one_that_is_closed_makes_room(self):
        open_ = [await self.do(connect, self.at) for _ in range(4)]
        with self.assertRaisesRegex(WireError, "4 connections at a time"):
            await self.do(connect, self.at)
        await self.do(open_[0].close)
        open_.append(await self.do(connect, self.at))
        self.assertEqual(len({w.sock for w in open_}), 5)          # (a number is never another connection's later)
        for w in open_[1:]:
            self.assertEqual(await self.do(lambda w=w: Lines(w).ask("SET?")), "OFF")
        for use in (open_[0].recv, lambda: open_[0].send(b"x")):
            with self.assertRaisesRegex(Gone, "has ended"):
                await self.do(use)
        for w in open_:
            await self.do(w.close)

    async def test_what_was_open_ends_with_the_connection_and_the_last_word_is_sent(self):
        self.block.answer("SET 60")
        with_word = await self.do(lambda: connect(self.at, last=b"OFF\r\n"))
        without = await self.do(connect, self.at)
        done = await self.do(lambda: connect(self.at, last=b"SET 99\r\n"))
        await self.do(done.close)                                  # (closed in time: its last word was never needed)
        await self.until(lambda: self.block.now == 2)
        self.assertEqual(self.block.asked, ["SET 60"])
        await self.do(with_word.send, b"TEMP?\r\n")                # (and an answer nobody has read is in the way of nothing)
        self.block.asked.clear()
        before = await self.cut()
        await self.until(lambda: self.block.set is None)
        await self.until(lambda: self.block.now == 0)              # (both are let go)
        await self.back(before)
        self.assertEqual([a for a in self.block.asked if a != "TEMP?"], ["OFF"])
        for w in (with_word, without):
            with self.assertRaisesRegex(Gone, "was away"):
                await self.do(w.send, b"SET 60\r\n")
            await self.do(w.close)
        self.assertIsNone(self.block.set)

    def stuffed(self):
        """A machine that takes nothing until it is let: what it has got in the end is in .got."""
        class Stuffed:
            let, over, got = threading.Event(), threading.Event(), b""
        it = Stuffed()

        def talk(conn):
            it.let.wait(30)
            with contextlib.suppress(OSError):
                while data := conn.recv(65_536):
                    it.got += data
            it.over.set()
            conn.close()
        self.block.server.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        self.block._talk = talk
        self.addCleanup(it.let.set)
        return it

    @staticmethod
    def fill(w, timeout_s):
        """Sends until it takes no more. What was sent, and what it wasn't rid of in time."""
        sent = b""
        for n in range(100_000):
            part = bytes([n % 251]) * 12_000
            try:
                w.send(part, timeout_s)
            except Timeout:
                return sent, part
            sent += part
        raise AssertionError("it takes everything")

    async def test_one_that_takes_nothing_is_given_up_on_and_the_rest_isn_t_sent_later(self):
        it = self.stuffed()
        w = await self.do(connect, self.at)
        began = time.monotonic()
        sent, late = await self.do(self.fill, w, 0.3)
        self.assertLess(time.monotonic() - began, 15)
        it.let.set()
        await self.do(w.send, b"END", 5.0)
        await self.do(w.close)
        self.assertTrue(await self.do(it.over.wait, 5))
        self.assertTrue(it.got.startswith(sent) and it.got.endswith(b"END"))
        self.assertTrue(late.startswith(it.got[len(sent):-3]))     # (what had gone out of it in time, and no more)

    async def test_what_is_half_sent_as_puck_goes_is_finished_and_then_comes_the_last_word(self):
        it = self.stuffed()
        w = await self.do(lambda: connect(self.at, last=b"OFF\r\n"))
        filling = asyncio.create_task(self.do(self.fill, w, 60.0))
        size = 0
        while size != (size := self.conn.seq_out):                 # (until it sticks)
            await asyncio.sleep(0.5)
        await self.cut()
        with contextlib.suppress(Gone):
            await filling
        await asyncio.sleep(0.3)
        it.let.set()
        self.assertTrue(await self.do(it.over.wait, 6))
        whole = it.got.removesuffix(b"OFF\r\n")
        self.assertNotEqual(whole, it.got)
        self.assertEqual((len(whole) % 12_000, whole), (0, b"".join(bytes([n % 251]) * 12_000 for n in range(len(whole) // 12_000))))

    async def test_and_what_it_was_given_up_on_with_is_finished_only_for_a_last_word(self):
        """It has the beginning of something, and would take the last word for more of it."""
        for last in (b"OFF\r\n", b""):
            with self.subTest(last=last):
                it = self.stuffed()
                w = await self.do(lambda last=last: connect(self.at, last=last))
                sent, late = await self.do(self.fill, w, 0.3)
                before = await self.cut()
                await asyncio.sleep(0.3)
                it.let.set()
                self.assertTrue(await self.do(it.over.wait, 6))
                if last:
                    self.assertEqual(it.got, sent + late + last)
                else:
                    self.assertTrue((sent + late).startswith(it.got) and len(sent) < len(it.got) < len(sent + late))
                await self.back(before)

    async def test_it_hangs_up_in_good_order_with_something_left_unread(self):
        """Cut off with something of its own unread, a machine can lose the last of what it was sent (a reset, to it)."""
        ends = []

        def talk(conn):
            got = b""
            try:
                conn.sendall(b"welcome " * 3000)
                while data := conn.recv(4096):
                    got += data
                time.sleep(0.05)
                ends.append(conn.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) or got)
            except OSError as e:
                ends.append(e)
            conn.close()
        self.block._talk = talk
        for n in range(6):
            w = await self.do(lambda: connect(self.at, last=b"OFF"))
            self.assertEqual(await self.do(w.recv, 8), b"welcome ")
            if n > 3:
                before = await self.cut()
                await self.back(before)
            await self.do(w.close)
            await self.until(lambda n=n: len(ends) > n)
        self.assertEqual(ends, [b""] * 4 + [b"OFF"] * 2)

    async def test_a_connection_that_isn_t_made_yet_as_puck_goes_never_is(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen(0)
            first = socket.create_connection(busy.getsockname())   # (what waits to be let in is as many as it takes)
            asking = asyncio.create_task(self.do(lambda: connect(f"stick:bench/127.0.0.1:{busy.getsockname()[1]}", 0, 9.0, b"OFF")))
            await asyncio.sleep(0.4)
            await self.cut()
            with self.assertRaises(Gone):
                await asking
            busy.settimeout(4.0)                                   # (it would be tried again after 1 s, and 3 s)

            def let_in():
                got = []
                with contextlib.suppress(TimeoutError):
                    while True:
                        conn, _ = busy.accept()
                        conn.settimeout(1.0)
                        got.append(b"" if conn.getpeername() == first.getsockname() else conn.recv(100))
                return got
            self.assertEqual(await self.do(let_in), [b""])
            first.close()

    async def test_an_answer_is_passed_on_as_it_comes(self):
        """A machine that takes a hundredth of a second over it isn't waited for longer than that."""
        def talk(conn):
            while conn.recv(100):
                time.sleep(0.01)
                conn.sendall(b"well\r\n")
            conn.close()
        self.block._talk = talk
        lines = Lines(await self.do(connect, self.at))
        began = time.monotonic()
        for _ in range(30):
            self.assertEqual(await self.do(lines.ask, "SET?"), "well")
        self.assertLess(time.monotonic() - began, 2.0)

    async def test_no_more_at_once_than_there_is_room_for(self):
        def talk(conn):
            conn.sendall(bytes(range(256)) * 400)
            conn.close()
        self.block._talk = talk
        w, back, most = await self.do(connect, self.at), b"", 0
        await asyncio.sleep(0.2)
        while got := base64.b64decode((await self.ask("recv", sock=w.sock, size=1 << 40))["data"]):
            back, most = back + got, max(most, len(got))
        self.assertEqual((back, most), (bytes(range(256)) * 400, 16_384))
        # (and that nothing more comes is told as what it is: the machine has hung up)
        self.assertEqual({**await self.ask("recv", sock=w.sock), "id": 0, "seq": 0}, {"type": "net", "id": 0, "seq": 0, "ok": True, "data": ""})
        await self.do(w.close)

    async def test_a_machine_that_never_answers_is_a_timeout_and_leaves_room_for_others(self):
        with socket.socket() as deaf:
            deaf.bind(("127.0.0.1", 0))
            deaf.listen(0)
            fill = [socket.socket() for _ in range(4)]
            for s in fill:                                         # (what waits to be let in is as many as it takes)
                s.setblocking(False)
                s.connect_ex(deaf.getsockname())
            await asyncio.sleep(0.1)
            began = time.monotonic()
            for _ in range(5):
                with self.assertRaisesRegex(Timeout, "127.0.0.1 doesn't answer"):
                    await self.do(connect, f"stick:bench/127.0.0.1:{deaf.getsockname()[1]}", 0, 0.3)
            self.assertLess(time.monotonic() - began, 3.0)
            for s in fill:
                s.close()
        self.assertEqual(await self.do(lambda: Lines(connect(self.at)).ask("SET?")), "OFF")

    async def test_one_that_waits_holds_up_nobody_else(self):
        quiet, other = [await self.do(connect, self.at) for _ in range(2)]
        waiting = asyncio.create_task(self.do(quiet.recv, 100, 10.0))
        await asyncio.sleep(0.05)
        began = time.monotonic()
        link = await self.open()                                   # its USB...
        await self.do(link.write, 2, b"abc")
        self.assertEqual(await self.do(link.read, 0x82, 64), b"abc")
        slow = asyncio.create_task(self.do(link.read, 0x82, 64, 3000))
        for _ in range(20):                                        # ...and another machine, while both are waited for
            self.assertEqual(await self.do(lambda: Lines(other).ask("SET?")), "OFF")
        self.assertLess(time.monotonic() - began, 2.0)
        with self.assertRaisesRegex(WireError, "one at a time"):
            await self.do(quiet.recv, 100, 1.0)
        await self.do(quiet.send, b"ID?\r\n")
        self.assertEqual(await waiting, b"PRETEND BLOCK 2.1\r\n")
        with self.assertRaises(Timeout):
            await slow

    async def test_all_of_it_at_once(self):
        """Four machines that give back what they are sent, and one on its USB, each as fast as it goes."""
        self.echo()
        link = await self.open()

        def ethernet(seed):
            rng, w = random.Random(seed), connect(self.at)
            data = rng.randbytes(150_000)

            def send():
                at = 0
                while at < len(data):
                    n = rng.choice((1, 7, 500, 1460, 16_384))
                    w.send(data[at:at + n], 10.0)
                    at += n
            sending = threading.Thread(target=send)
            sending.start()
            back = b""
            while len(back) < len(data):
                back += w.recv(random.choice((1, 100, 4096, 65_536)), 10.0)
            sending.join()
            w.close()
            return back == data

        def usb():
            for n in range(1, 60):
                data = os.urandom(n * 37)
                link.write(2, data, 5000)
                if link.read(0x82, 16_384, 5000) != data:
                    return False
            return True
        self.assertEqual(await asyncio.gather(*[self.do(ethernet, n) for n in range(4)], self.do(usb)), [True] * 5)

    async def test_it_doesn_t_wear_out(self):
        """Opened and closed over and over, cut off, refused, by machines that don't end their side: nothing is left of any."""
        files, first = Path(f"/proc/{self.stick.pid}/fd"), None
        self.block._talk = lambda conn: time.sleep(3) if len(self.block.connections) % 2 else conn.close()
        for n in range(3):
            for _ in range(25):
                w = await self.do(connect, self.at)
                with contextlib.suppress(WireError):
                    await self.do(w.send, b"x" * 100)
                await self.do(w.close)
            before = await self.cut()
            await self.back(before)
            self.assertLessEqual(len(list(files.iterdir())), 20)   # (as many as can be ending, and its own few)
            await asyncio.sleep(1.5)
            first = first or len(list(files.iterdir()))
            self.assertEqual(len(list(files.iterdir())), first)

    async def test_nonsense_from_puck_is_refused_and_the_stick_lives(self):
        port = self.block.port
        for op, kw in (("explode", {}), ("", {}), ("open", {}), ("open", {"to": "127.0.0.1"}), ("open", {"to": "127.0.0.1", "port": "x"}),
                       ("open", {"to": "127.0.0.1", "port": 0}), ("open", {"to": "127.0.0.1", "port": 65536}),
                       ("open", {"to": "127.0.0.1", "port": port + 0.5e10}), ("open", {"to": "x" * 300, "port": port}),
                       ("open", {"to": 'a","ok":true,"b":"', "port": port}), ("open", {"to": "127.0.0.250", "port": port}),
                       ("open", {"to": "127.0.0.1", "port": port, "last": "not base64!"}),
                       ("open", {"to": "127.0.0.1", "port": port, "last": 7}),
                       ("open", {"to": "127.0.0.1", "port": port, "last": "AAAA" * 86}),
                       ("recv", {}), ("recv", {"sock": 1}), ("recv", {"sock": None}), ("recv", {"sock": 0}), ("recv", {"sock": -1}),
                       ("send", {"sock": 1}), ("send", {"sock": 1, "data": "!"}), ("send", {"sock": 1, "data": ""}),
                       ("close", {"sock": 9})):
            with self.subTest(op=op, kw=kw):
                got = await self.ask(op, **kw)
                self.assertEqual((got["ok"], got["error"] in ("refused", "gone")), (False, True), got)
        w = await self.do(connect, self.at)
        for kw in ({"size": -5}, {"size": "x"}, {"size": 1 << 40}):
            await self.do(w.send, b"SET?\r\n")
            got = await self.ask("recv", sock=w.sock, **kw)
            self.assertTrue(got["ok"], got)
        await self.do(w.close)
        self.assertEqual(await self.do(lambda: Lines(connect(self.at)).ask("SET?")), "OFF")

    async def test_cut_off_in_the_middle_of_everything(self):
        for n in range(4):
            socks = [await self.do(connect, self.at) for _ in range(3)]
            pending = [asyncio.create_task(self.do(w.recv, 100, 20.0)) for w in socks]
            pending.append(asyncio.create_task(self.do(connect, f"stick:bench/127.0.0.1:{self.block.port}")))
            await asyncio.sleep(random.random() / 20)
            before = await self.cut()
            for got in await asyncio.gather(*pending, return_exceptions=True):
                self.assertIsInstance(got, (Gone, Timeout, sticks.StickWire))
            await self.until(lambda: self.block.now == 0)
            await self.back(before)

    async def test_the_interface_goes_away_under_it(self):
        self.stick.kill()
        await self.stick.wait()
        await self.listening
        self.env["STICK_REACH_FAILS"] = "1"
        before = self.conn
        await self.launch()
        await self.back(before)
        with self.assertRaisesRegex(WireError, "couldn't make a connection on its Ethernet"):
            await self.do(connect, self.at)


class ThereAreTwo(OnItsCable):
    """Only what is different then."""
    REACH = "127.0.0.1,127.0.0.2"

    async def test_which_one(self):
        with self.assertRaisesRegex(WireError, "which one"):
            await self.do(connect, f"stick:bench:{self.block.port}")
        self.assertEqual(await self.do(lambda: Lines(connect(self.at)).ask("SET?")), "OFF")


class NothingThere(OnItsCable):
    REACH = ""

    async def test_no_cable(self):
        with self.assertRaisesRegex(Gone, "nothing is plugged into its Ethernet socket"):
            await self.do(connect, self.at)


# (each of these two is the one test of its own, and not all of the first's again)
for case in (ThereAreTwo, NothingThere):
    for name in [n for n in dir(case) if n.startswith("test_") and n not in vars(case)]:
        setattr(case, name, None)


class SwitchedOff(Linked):
    async def test_it_says_so_and_puck_knows_before_it_asks(self):
        await self.linked()
        await self.until(lambda: self.hub.conns["bench"].about)
        conn = self.hub.conns["bench"]
        self.assertEqual((conn.about["ethernet"], conn.wire), ("off", None))
        got = await conn.request("open", 4, kind="net", to="", port=80, timeout_ms=500)
        self.assertEqual((got["ok"], got["error"]), (False, "refused"))
        self.assertIn("its Ethernet is off", got["why"])
        with mock.patch.object(sticks, "HUB", self.hub), self.assertRaisesRegex(WireError, "Ethernet socket is off"):
            await asyncio.to_thread(connect, "stick:bench:80")
        self.assertEqual(self.devices(), [ANY])


if __name__ == "__main__":
    import unittest
    unittest.main()
