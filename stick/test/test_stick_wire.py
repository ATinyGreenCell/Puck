"""The stick's Ethernet socket as it is on the board: main/wire.c, main/cable.c and main/net.c, the firmware's own code,
on ESP-IDF's own driver, interfaces, lwIP and DHCP server (wire/, built for this computer). Only the chip, the cable and
the machines at its other end are played, and every use of memory is checked as it happens.

test_stick_cable.py and test_stick_net.py go through many more cases, with a stand-in for everything below the code they
test. These are the ones that need what is really there: an interface that makes way for another while something came in on
it that nobody has read, a server that has to let go of its port, a link that takes its time.

Skipped when wire/ hasn't been built (stick/README.md says how): STICK_WIRE names the program."""

import asyncio
import base64
import json
import os
import time
import unittest
from pathlib import Path

PROGRAM = Path(os.environ.get("STICK_WIRE")
               or Path(os.environ.get("REAL_HOME") or Path.home()) / ".cache" / "puck-stick" / "wire" / "build" / "stick_wire_host.elf")


@unittest.skipUnless(PROGRAM.exists(), f"{PROGRAM} isn't built")
class OnTheCable(unittest.IsolatedAsyncioTestCase):
    async def start(self, ethernet="on"):
        self.told, self.log, self.asked, self.began = [], [], 0, time.monotonic()
        self.stick = await asyncio.create_subprocess_exec(
            str(PROGRAM), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            limit=1 << 20, env={**os.environ, "STICK_ETHERNET": ethernet})

        async def listen():
            async for line in self.stick.stdout:
                text = line.decode("utf-8", "replace").rstrip()
                self.log.append(f"{time.monotonic() - self.began:6.2f}  {text}")
                if text.startswith("{"):
                    self.told.append(json.loads(text))
        self.listening = asyncio.create_task(listen())

    async def asyncTearDown(self):
        if not hasattr(self, "stick"):
            return
        self.stick.stdin.close()                           # (it ends by itself then: well, or not)
        try:
            await asyncio.wait_for(self.stick.wait(), 10)
        except TimeoutError:
            self.stick.kill()
            await self.stick.wait()
        await self.listening
        self.assertEqual(self.stick.returncode, 0, "\n".join(self.log[-60:]))

    def now(self, *lines):
        for line in lines:
            self.log.append(f"{time.monotonic() - self.began:6.2f}> {line}")
            self.stick.stdin.write(line.encode() + b"\n")

    async def until(self, true, seconds):
        end = time.monotonic() + seconds
        while not true():
            if time.monotonic() > end or self.stick.returncode is not None:
                self.fail("it never happened:\n" + "\n".join(self.log[-60:]))
            await asyncio.sleep(0.02)

    async def heard(self, name, seconds=30, **what):
        """The next thing told of a machine that is this; what was told up to there is done with."""
        found = []

        def there():
            for i, each in enumerate(self.told):
                if name in each and all((each if k != "is_" else {"is_": each[name]}).get(k) == v for k, v in what.items()):
                    found.append(each)
                    del self.told[:i + 1]
                    return True
            return False
        await self.until(there, seconds)
        return found[0]

    def wire(self):
        """What the stick last said of its cable."""
        said = [t["puck"] for t in self.told if t.get("puck", {}).get("type") == "wire"]
        self.last = said[-1] if said else getattr(self, "last", {})
        return self.last

    async def has_address(self, name="A", seconds=30):
        got = await self.heard(name, seconds, is_="has")
        self.assertEqual((got["ip"], got["from"]), ("192.168.77.2", "192.168.77.1"))
        await asyncio.sleep(0.5)

    async def ask(self, op, seconds=5, **kw):
        self.asked += 1
        n = self.asked
        self.now("puck " + json.dumps({"id": n, "op": op, "to": "", "timeout_ms": 1000, **kw}))
        got = []
        await self.until(lambda: got.extend(t["puck"] for t in self.told if t.get("puck", {}).get("id") == n) or got, seconds)
        return got[0]

    async def test_a_machine_alone_is_given_an_address_every_time(self):
        """The review of 2026-12-23: once it had given one out and moved on, it never could again. Its server for that was
        left as it was, with the port."""
        await self.start()
        self.now("on A", "plug")
        await self.has_address()
        self.now("on B 192.168.0.5", "says B")             # (another machine there: it is a network, and no place for that)
        await self.until(lambda: self.wire()["role"] == "", 3)
        await asyncio.sleep(3)
        self.now("pull", "off B")
        await asyncio.sleep(7)
        self.told.clear()
        self.now("plug")
        await self.has_address()

    async def test_what_nobody_has_read_yet_when_it_moves_on(self):
        """The same review: it was freed through an interface that was no more, and the stick could crash."""
        await self.start()
        self.now("on A", "plug")
        await self.has_address()
        read, closed, left = [(await self.ask("open", port=7000 + n, last="T0ZG"))["sock"] for n in range(3)]
        await asyncio.sleep(0.5)
        self.now("on B 192.168.0.5", "says B")
        await self.until(lambda: self.wire()["role"] == "", 3)
        await asyncio.sleep(4)
        got = await self.ask("recv", sock=read)
        self.assertEqual(base64.b64decode(got["data"]) if got["ok"] else got["error"], b"hello\r\n" if got["ok"] else "gone")
        self.assertEqual((await self.ask("recv", sock=read))["error"], "gone")
        self.assertTrue((await self.ask("close", sock=closed))["ok"])
        self.now("gone")                                   # (and what is left open is ended with Puck's going)
        await asyncio.sleep(5)
        self.now("back")
        self.assertEqual((await self.ask("recv", sock=left))["error"], "gone")

    async def test_nor_when_the_machine_was_switched_off(self):
        await self.start()
        self.now("on A", "plug")
        await self.has_address()
        sock = (await self.ask("open", port=7000))["sock"]
        await asyncio.sleep(0.5)
        self.now("pull")
        await asyncio.sleep(13)                            # (it is somebody's guest again: whoever it gave an address has gone)
        self.assertTrue((await self.ask("close", sock=sock))["ok"])
        self.told.clear()
        self.now("plug")
        await self.has_address()
        self.assertTrue((await self.ask("open", port=7000))["ok"])

    async def test_connections_made_all_through_it(self):
        await self.start()
        self.now("on A", "plug")
        await self.has_address()
        answers = []
        for i in range(120):
            if i == 40:
                self.now("on B 192.168.0.5", "says B")
            if i == 80:
                self.now("gone", "back")
            got = await self.ask("open", port=7000)
            answers.append(got.get("error"))
            if got["ok"] and i % 2:
                await self.ask("close", sock=got["sock"])
            await asyncio.sleep(0.03)
        self.assertIn(None, answers[:40])
        self.assertIn("gone", answers[41:])

    async def test_a_link_that_takes_its_time_is_no_new_cable(self):
        """The same review: it takes the link down itself as it moves on, and when that was slow to come up again, it had
        forgotten that it is on a network, and gave out addresses there once more."""
        await self.start()
        self.now("takes 5500", "on A", "plug")
        await self.has_address(seconds=40)
        self.now("on B 192.168.0.5", "says B")
        await self.until(lambda: self.wire()["role"] == "", 3)
        self.told.clear()
        await asyncio.sleep(26)
        self.assertEqual([t for t in self.told if "A" in t], [])
        self.assertEqual({t["puck"]["role"] for t in self.told if "puck" in t}, {""})
        self.assertEqual(self.wire()["why"], "the cable leads to a network that gives it no address")

    async def test_a_server_that_comes_late_is_left_to_it(self):
        """What is asked of another is none of its business: it said no to that, for all to hear."""
        await self.start()
        self.now("plug")
        await self.until(lambda: self.wire().get("role") == "serves" and self.wire()["link"], 25)
        self.now("on A 192.168.9.60", "had A 192.168.9.60 192.168.9.1")
        await self.until(lambda: self.wire()["role"] == "", 3)
        self.assertNotIn({"A": "refused"}, self.told)
        self.now("gives R 192.168.9.1")                    # (and then it is a guest there, as anybody)
        await self.until(lambda: self.wire()["role"] == "guest", 20)
        self.assertEqual(self.wire()["ip"], "192.168.9.50/24")
        self.assertTrue((await self.ask("open", port=7000, to="192.168.9.60"))["ok"])

    async def test_a_machine_that_was_on_another_network_gets_one_from_here(self):
        await self.start()
        self.now("plug")
        await self.until(lambda: self.wire().get("role") == "serves" and self.wire()["link"], 25)
        self.now("on A 0.0.0.0", "had A 192.168.1.23")
        await self.heard("A", is_="refused")
        await self.has_address(seconds=6)

    async def test_beside_a_machine_with_an_address_of_its_own(self):
        await self.start("192.168.0.1/24")
        self.now("on A 192.168.0.5", "plug")
        await self.until(lambda: self.wire().get("link"), 6)
        self.now("says A")
        await self.until(lambda: self.wire()["peers"] == [{"ip": "192.168.0.5", "name": ""}], 3)
        sock = (await self.ask("open", port=7000, last=base64.b64encode(b"OFF").decode()))["sock"]
        got = await self.ask("recv", sock=sock)
        self.assertEqual(base64.b64decode(got["data"]), b"hello\r\n")
        self.assertTrue((await self.ask("send", sock=sock, data=base64.b64encode(b"SET 60").decode()))["ok"])
        await self.heard("A", is_="was sent", text="SET 60")
        self.now("gone")
        await self.heard("A", is_="was sent", text="OFF")
        await self.heard("A", is_="hung up on")

    async def test_names_are_looked_up_on_the_wi_fi_whatever_is_plugged_in(self):
        """The same review: asking for an address on the cable takes the Wi-Fi's servers for names away, and a stick that
        knows Puck by name couldn't find it again."""
        await self.start()
        self.now("names")
        await self.heard("names", 3, names="192.168.1.1")
        self.now("plug")
        await self.until(lambda: self.wire().get("link"), 6)
        await asyncio.sleep(1)
        self.now("names")
        self.assertEqual((await self.heard("names", 3))["names"], "192.168.1.1")


if __name__ == "__main__":
    unittest.main()
