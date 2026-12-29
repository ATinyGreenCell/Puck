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

A, B = "machine 001122aaaaaa", "machine 001122bbbbbb"      # as what the cable led to is kept (main/config.c)
PROGRAM = Path(os.environ.get("STICK_WIRE")
               or Path(os.environ.get("REAL_HOME") or Path.home()) / ".cache" / "puck-stick" / "wire" / "build" / "stick_wire_host.elf")


@unittest.skipUnless(PROGRAM.exists(), f"{PROGRAM} isn't built")
class OnTheCable(unittest.IsolatedAsyncioTestCase):
    async def start(self, ethernet="on", **env):
        """env, what it finds as it starts. ALONE: Puck isn't there. LED: what the cable led to when it last knew. WIFI: its
        address there. CHIP_FAILS: so many times. ROW: the crashes before this, in a row"""
        self.told, self.log, self.asked, self.began = [], [], 0, time.monotonic()
        self.stick = await asyncio.create_subprocess_exec(
            str(PROGRAM), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            limit=1 << 20, env={**os.environ, "STICK_ETHERNET": ethernet, **{f"STICK_{k}": str(v) for k, v in env.items()}})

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

    def began_its_ethernet(self):
        return any('{"chip":"begun"}' in line for line in self.log)

    def kept(self):
        return [json.loads(line[8:]) for line in self.log if line[8:].startswith('{"kept"')]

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

    # ---- the power has gone, for one of them or for all ----

    async def test_the_power_comes_back_to_all_of_them_at_once(self):
        """The machine asks for its address long before Puck is there, or the router: it may ask only then."""
        await self.start(ALONE=1, LED=A, WIFI="0.0.0.0")
        self.now("on A", "plug")
        await self.has_address(seconds=30)
        self.assertNotIn("puck", str(self.told))           # (nobody was there to be told)
        self.now("wifi 192.168.1.50", "back")
        await self.until(lambda: self.wire().get("peers") == [{"ip": "192.168.77.2", "name": "machine"}], 3)
        self.assertTrue((await self.ask("open", port=7000))["ok"])

    async def test_but_only_the_machine_it_knows_is_given_one_before_puck_is_there(self):
        """The review of 2026-12-28: with the power off, the stick had been carried from its machine to a socket of a network,
        whose router needed longer to start than the stick. A PC there was given an address by the stick."""
        await self.start(ALONE=1, LED=A, WIFI="0.0.0.0")
        self.now("on B", "plug")
        await asyncio.sleep(27)
        self.assertEqual((self.began_its_ethernet(), [t for t in self.told if "B" in t], self.kept()), (True, [], []))
        self.now("gives R 192.168.9.1", "back")
        await self.until(lambda: self.wire().get("role") == "guest", 20)
        await self.until(lambda: self.kept() == [{"kept": "network"}], 3)
        self.assertEqual([t for t in self.told if "B" in t], [])

    async def test_and_another_in_its_place_gets_one_once_puck_is(self):
        await self.start(ALONE=1, LED=A, WIFI="0.0.0.0")
        self.now("on B", "plug")
        await asyncio.sleep(24)
        self.assertEqual([t for t in self.told if "B" in t], [])
        self.now("back")
        await self.has_address("B", seconds=25)
        await self.until(lambda: self.kept() == [{"kept": B}], 3)

    async def test_the_cable_is_put_in_elsewhere(self):
        """The same review: out for less than ten seconds, it was still taken for the machine's."""
        await self.start()
        self.now("on A", "plug")
        await self.has_address()
        self.now("pull", "off A")
        await asyncio.sleep(3)
        self.told.clear()
        self.now("gives R 192.168.9.1", "on B", "plug")
        await self.until(lambda: self.wire().get("role") == "guest", 25)
        self.assertEqual([t for t in self.told if "B" in t], [])

    async def test_but_where_there_was_a_network_it_waits_for_puck(self):
        """Its router comes back too, and may take minutes. Until then anybody there would take an address from the stick."""
        await self.start(ALONE=1, LED="network", WIFI="0.0.0.0")
        self.now("on A", "plug")
        await asyncio.sleep(25)
        self.assertFalse(self.began_its_ethernet())
        self.now("back")
        await self.until(lambda: self.wire().get("link"), 6)
        await asyncio.sleep(16)                            # (nor does it take that for a machine alone as soon as it would)
        self.assertEqual((self.wire()["role"], [t for t in self.told if "A" in t]), ("", []))
        self.now("gives R 192.168.9.1")
        await self.until(lambda: self.wire()["role"] == "guest", 20)

    async def test_and_so_it_does_where_it_doesn_t_know(self):
        await self.start(ALONE=1)
        self.now("on A", "plug")
        await asyncio.sleep(20)
        self.assertEqual(([t for t in self.told if "A" in t], self.began_its_ethernet()), ([], False))
        self.now("back")
        await self.has_address(seconds=25)

    async def test_what_it_led_to_is_kept_once(self):
        await self.start()
        self.now("on A", "plug")
        await self.has_address()
        await asyncio.sleep(1)
        self.assertEqual(self.kept(), [{"kept": A}])
        self.now("on B 192.168.0.5", "says B")
        await self.until(lambda: self.kept()[-1:] == [{"kept": "network"}], 3)
        await asyncio.sleep(3)
        self.assertEqual(self.kept(), [{"kept": A}, {"kept": "network"}])

    async def test_a_machine_that_goes_on_by_its_address_without_a_word(self):
        """The stick alone was without power. The machine has the address it was given before, and says nothing of itself."""
        await self.start(LED=A)
        self.now("on A 192.168.77.2", "plug")
        await self.until(lambda: self.wire().get("peers") == [{"ip": "192.168.77.2", "name": ""}], 25)
        self.assertTrue((await self.ask("open", port=7000))["ok"])

    async def test_the_wi_fi_turns_out_to_have_those_addresses(self):
        """It is there after the machine has been given one, and then neither could be reached."""
        await self.start(LED=A, WIFI="0.0.0.0")
        self.now("on A", "plug")
        await self.has_address()
        self.now("wifi 192.168.77.50")
        got = await self.heard("A", 20, is_="has")
        self.assertEqual((got["ip"], got["from"]), ("10.77.77.2", "10.77.77.1"))
        await self.until(lambda: self.wire().get("peers") == [{"ip": "10.77.77.2", "name": "machine"}], 3)
        self.now("wifi 0.0.0.0")                           # (nor is it moved each time that the Wi-Fi goes)
        await asyncio.sleep(3)
        self.assertTrue((await self.ask("open", port=7000))["ok"])
        self.assertEqual([t for t in self.told if t.get("A") == "has"], [])

    # ---- and it gets over what goes wrong with it, with nobody there to help ----

    async def test_a_chip_that_does_not_start_at_first(self):
        """It was tried once, and then not again until somebody switched the stick off and on."""
        await self.start(CHIP_FAILS=3)
        self.now("on A", "plug")
        await self.until(lambda: self.wire().get("why") == "its Ethernet chip doesn't start (ESP_ERR_TIMEOUT)", 5)
        await self.until(lambda: self.wire().get("why") == "its Ethernet chip doesn't start (ESP_ERR_NOT_FOUND)", 5)
        got = await self.ask("open", port=7000)
        self.assertEqual((got["error"], got["why"][:32]), ("gone", "its Ethernet chip doesn't start "))
        await self.has_address(seconds=35)
        self.assertEqual(self.wire()["why"], "")

    async def test_two_crashes_in_a_row_and_it_rests_for_a_while(self):
        await self.start(ROW=2)
        self.now("on A", "plug")
        await self.until(lambda: "twice in a row" in self.wire().get("why", ""), 5)
        await self.has_address(seconds=35)
        self.assertEqual(self.wire()["why"], "")

    async def test_when_its_chip_goes_wrong_the_stick_starts_again(self):
        """...as soon as nobody is in the middle of something on its USB."""
        await self.start()
        self.now("on A", "plug")
        await self.has_address()
        self.now("usb 1", "sick", "on B 192.168.0.5", "says B")
        await self.until(lambda: self.wire()["why"] == "its Ethernet doesn't work (ESP_ERR_TIMEOUT)", 5)
        await asyncio.sleep(3)
        self.assertIsNone(self.stick.returncode)
        self.now("usb 0")
        await self.until(lambda: self.told[-2:] == [{"usb": "held"}, {"starts again": "its Ethernet doesn't work (ESP_ERR_TIMEOUT)"}], 5)

    async def test_and_when_nothing_is_heard_of_it_any_more(self):
        await self.start()
        self.now("on A", "plug")
        await self.has_address()
        self.now("stuck", "on B 192.168.0.5", "says B")
        await self.heard("starts again", 15)

    async def test_as_much_as_puck_likes_is_asked_while_the_wi_fi_is_slow(self):
        """What there was no room for was dropped, and never answered."""
        await self.start()
        for ms in (3000, 9000):
            self.now(f"slow {ms}", *("puck " + json.dumps({"id": ms + n, "op": "recv", "sock": 9}) for n in range(20)))
            await self.until(lambda: sum(t["puck"].get("id", 0) >= ms for t in self.told if "puck" in t) == 20, 25)
            errors = [t["puck"]["error"] for t in self.told if t.get("puck", {}).get("id", 0) >= ms]
            self.assertEqual(set(errors) - {"refused"}, {"gone"})
            self.assertEqual("refused" in errors, ms == 9000)


if __name__ == "__main__":
    unittest.main()
