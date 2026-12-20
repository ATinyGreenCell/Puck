"""Puck on the home network (announce.py): what it says there, and that it says nothing it shouldn't."""

import asyncio
import os
import unittest
from unittest import mock

from puck_server import announce


class WhatItSays(unittest.TestCase):
    def test_where_it_is_and_an_id_that_isnt_its_token(self):
        i = announce.info("192.168.1.42", 8000, "f00dfeed" * 4)
        self.assertEqual(i.type, "_puck._tcp.local.")
        self.assertEqual(i.port, 8000)
        self.assertEqual(i.parsed_addresses(), ["192.168.1.42"])
        props = {k.decode(): v.decode() for k, v in i.properties.items()}
        self.assertEqual(props["id"], announce.server_id("f00dfeed" * 4))
        self.assertNotIn("f00dfeed", repr(i.properties) + i.name + i.server)
        self.assertEqual(props["path"], "/xiaozhi/ota/")

    def test_the_same_server_the_same_id(self):
        self.assertEqual(announce.server_id("a"), announce.server_id("a"))
        self.assertNotEqual(announce.server_id("a"), announce.server_id("b"))


class Starting(unittest.IsolatedAsyncioTestCase):
    async def test_off_says_nothing(self):
        with mock.patch.dict(os.environ, {"PUCK_ANNOUNCE": "off"}):
            self.assertFalse(await announce.Announcer().start("192.168.1.42", 8000, "t"))

    async def test_without_a_network_it_says_so_and_goes_on(self):
        self.assertFalse(await announce.Announcer().start("127.0.0.1", 8000, "t"))
        self.assertFalse(await announce.Announcer().start("not an address", 8000, "t"))

    async def test_a_responder_that_fails_is_never_a_reason_not_to_start(self):
        with mock.patch("zeroconf.asyncio.AsyncZeroconf", side_effect=OSError("address in use")):
            a = announce.Announcer()
            self.assertFalse(await a.start("192.168.1.42", 8000, "t"))
            await a.stop()


if __name__ == "__main__":
    unittest.main()


class HomeNetworks(unittest.TestCase):
    """Which network this is (homenet.py): known by its router's hardware address."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from puck_server import homenet
        self.homenet = homenet
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        p = mock.patch.object(homenet, "FILE", Path(self._tmp.name) / "home_net.json")
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {"PUCK_HOME_NET": ""})
        e.start()
        self.addCleanup(e.stop)

    def outputs(self, table):
        return mock.patch.object(self.homenet, "_run", lambda cmd: next((v for k, v in table.items() if k in " ".join(cmd)), ""))

    def test_linux(self):
        with self.outputs({"route show default": '[{"dst":"default","gateway":"192.168.1.1","dev":"wlan0",'
                                                 '"prefsrc":"192.168.1.21","metric":600}]',
                           "neigh show 192.168.1.1": '[{"dst":"192.168.1.1","dev":"wlan0",'
                                                     '"lladdr":"02:1A:2B:3C:4D:01","state":["REACHABLE"]}]'}):
            got = self.homenet._linux()
        self.assertEqual(got, self.homenet.Network("192.168.1.1", "02:1a:2b:3c:4d:01", "wlan0", "192.168.1.21"))

    def test_linux_with_no_router_to_name(self):
        with self.outputs({"route show default": '[{"dst":"default","dev":"wg0"}]'}), \
                mock.patch.object(self.homenet, "lan_ip", lambda: "10.8.0.2"):
            self.assertEqual(self.homenet._linux().mac, "")
        with self.outputs({"route show default": '[{"dst":"default","gateway":"192.168.1.1","dev":"eth0"}]',
                           "neigh show": '[{"dst":"192.168.1.1","dev":"eth0","state":["FAILED"]}]'}), \
                mock.patch("pathlib.Path.read_text", side_effect=OSError), \
                mock.patch.object(self.homenet, "lan_ip", lambda: "192.168.1.5"):
            self.assertEqual(self.homenet._linux().mac, "")

    def test_macos_and_its_short_octets(self):
        with self.outputs({"route -n get default": "   route to: default\n    gateway: 192.168.1.1\n  interface: en0\n",
                           "arp -n 192.168.1.1": "? (192.168.1.1) at 2:1a:2b:3c:4d:9 on en0 ifscope [ethernet]\n"}), \
                mock.patch.object(self.homenet, "lan_ip", lambda: "192.168.1.20"):
            got = self.homenet._macos()
        self.assertEqual((got.mac, got.interface, got.address), ("02:1a:2b:3c:4d:09", "en0", "192.168.1.20"))

    def test_the_first_network_is_home_and_another_is_not(self):
        home = self.homenet.Home()
        lab = self.homenet.Network("10.0.0.1", "02:00:00:00:00:01", "wlan0", "10.0.0.7")
        cafe = self.homenet.Network("172.16.0.1", "02:00:00:00:00:02", "wlan0", "172.16.0.9")
        with self.assertLogs("puck_server.homenet", "INFO") as said:
            self.assertTrue(home.at_home(lab))
        self.assertIn("home network recorded", said.output[0])
        self.assertFalse(home.at_home(cafe))
        self.assertTrue(self.homenet.remember(cafe, "added by hand"))
        self.assertTrue(home.at_home(cafe))
        self.assertEqual(oct(self.homenet.FILE.stat().st_mode & 0o777), "0o600")

    def test_a_network_that_can_t_be_told_is_home_as_before_and_said_once(self):
        home = self.homenet.Home()
        with self.assertLogs("puck_server.homenet", "WARNING") as said:
            self.assertTrue(home.at_home(self.homenet.Network(address="10.8.0.2")))
            self.assertTrue(home.at_home(self.homenet.Network(address="10.8.0.2")))
        self.assertEqual(len(said.output), 1)
        self.assertFalse(self.homenet.FILE.exists(), "nothing to record")

    def test_always_home(self):
        self.homenet.remember(self.homenet.Network("10.0.0.1", "02:00:00:00:00:01"), "x")
        cafe = self.homenet.Network("172.16.0.1", "02:00:00:00:00:02")
        self.assertFalse(self.homenet.Home().at_home(cafe))
        with mock.patch.dict(os.environ, {"PUCK_HOME_NET": "always"}):
            self.assertTrue(self.homenet.Home().at_home(cafe))
        with mock.patch.object(self.homenet, "SERVER_ROOT", __import__("pathlib").Path("/data/puck/server")):
            self.assertTrue(self.homenet.Home().at_home(cafe), "the Tiiny box is always at home")

    def test_the_command(self):
        import io
        cafe = self.homenet.Network("172.16.0.1", "02:00:00:00:00:02", "wlan0", "172.16.0.9")
        with mock.patch.object(self.homenet, "current", lambda: cafe), mock.patch("sys.stdout", io.StringIO()) as out:
            self.homenet.remember(self.homenet.Network("10.0.0.1", "02:00:00:00:00:01"), "x")
            self.assertEqual(self.homenet.main([]), 0)
            self.assertIn("NOT home", out.getvalue())
            self.assertEqual(self.homenet.main(["--here"]), 0)
            self.assertTrue(self.homenet.Home().at_home(cafe))
            self.assertEqual(self.homenet.main(["--clear"]), 0)
            self.assertFalse(self.homenet.FILE.exists())


class KeptUp(unittest.IsolatedAsyncioTestCase):
    """The announcement follows the network: made again at a new address, gone off home, and only on the interface of
    the default route (announce.Keeper)."""

    async def asyncSetUp(self):
        import types
        self.net = None
        self.ctx = types.SimpleNamespace()
        self.calls = []
        test = self

        class FakeAnnouncer:
            async def start(self, ip, port, token):
                test.calls.append(("start", ip))
                return True

            async def stop(self):
                test.calls.append(("stop",))
        self.keeper = announce.Keeper(self.ctx, 8000, "t")
        self.keeper.announcer = FakeAnnouncer()
        self.home = {"02:00:00:00:00:01"}
        self.keeper.home = types.SimpleNamespace(at_home=lambda net: net.mac in self.home)
        p = mock.patch.object(announce.homenet, "current", lambda: self.net)
        p.start()
        self.addCleanup(p.stop)

    async def at(self, mac, address):
        self.net = announce.homenet.Network("192.168.1.1", mac, "wlan0", address)
        self.calls.clear()
        await self.keeper.check()
        return [c for c in self.calls if c[0] == "start"], self.ctx.at_home

    async def test_follows_the_network(self):
        with mock.patch.dict(os.environ, {"PUCK_ANNOUNCE": "on"}):
            self.assertEqual(await self.at("02:00:00:00:00:01", "192.168.1.20"), ([("start", "192.168.1.20")], True))
            self.assertEqual(await self.at("02:00:00:00:00:01", "192.168.1.20"), ([], True), "nothing changed")
            self.assertEqual(await self.at("02:00:00:00:00:01", "192.168.1.31"), ([("start", "192.168.1.31")], True))
            started, home = await self.at("02:00:00:00:00:02", "172.16.0.9")
            self.assertEqual((started, home), ([], False))
            self.assertIn(("stop",), self.calls)
            self.assertEqual(await self.at("02:00:00:00:00:01", "192.168.1.31"), ([("start", "192.168.1.31")], True))

    async def test_off_says_nothing_but_still_knows_home(self):
        with mock.patch.dict(os.environ, {"PUCK_ANNOUNCE": "off"}):
            self.assertEqual(await self.at("02:00:00:00:00:02", "172.16.0.9"), ([], False))

    async def test_only_on_the_interface_of_the_default_route(self):
        made = []

        class FakeZeroconf:
            def __init__(self, **kw):
                made.append(kw)

            async def async_register_service(self, *a, **k):
                return None

            async def async_unregister_service(self, *a):
                return None

            async def async_close(self):
                return None
        with mock.patch.dict(os.environ, {"PUCK_ANNOUNCE": "on"}), \
                mock.patch("zeroconf.asyncio.AsyncZeroconf", FakeZeroconf):
            a = announce.Announcer()
            self.assertTrue(await a.start("192.168.1.20", 8000, "t"))
            await a.stop()
        self.assertEqual(made[0]["interfaces"], ["192.168.1.20"])

    async def test_a_responder_s_own_errors_are_never_a_reason_not_to_start(self):
        import zeroconf
        with mock.patch("zeroconf.asyncio.AsyncZeroconf", side_effect=zeroconf.NonUniqueNameException("taken")):
            a = announce.Announcer()
            self.assertFalse(await a.start("192.168.1.42", 8000, "t"))
            self.assertIsNone(a._zc)


class SecondAudit(unittest.IsolatedAsyncioTestCase):
    """What a second audit of the home networks found (2026-12-20)."""

    async def test_an_announcement_that_failed_is_tried_again_the_next_minute(self):
        import types
        tries = []

        class Flaky:
            quiet = False

            async def start(self, ip, port, token):
                tries.append((ip, self.quiet))
                return len(tries) > 1   # the first try fails (the interface not ready yet), a later one works

            async def stop(self):
                pass
        k = announce.Keeper(types.SimpleNamespace(), 8000, "t")
        k.announcer = Flaky()
        k.home = types.SimpleNamespace(at_home=lambda net: True)
        net = announce.homenet.Network("192.168.1.1", "02:00:00:00:00:01", "wlan0", "192.168.1.20")
        with mock.patch.object(announce.homenet, "current", lambda: net), mock.patch.dict(os.environ, {"PUCK_ANNOUNCE": "on"}):
            for _ in range(3):
                await k.check()
        self.assertEqual(tries, [("192.168.1.20", False), ("192.168.1.20", True)], "not tried again, or said twice")
        self.assertEqual(k.said, (True, "192.168.1.20"))

    def test_a_router_written_in_capitals_is_the_same_router(self):
        import json
        import tempfile
        from pathlib import Path
        from puck_server import homenet
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(homenet, "FILE", Path(tmp) / "home_net.json"), \
                mock.patch.dict(os.environ, {"PUCK_HOME_NET": ""}):
            homenet.FILE.write_text(json.dumps({"networks": [{"mac": "02:1A:2B:3C:4D:01", "since": "2026-12-20"}]}))
            net = homenet.Network("192.168.1.1", "02:1a:2b:3c:4d:01", "wlan0", "192.168.1.20")
            self.assertTrue(homenet.Home().at_home(net), "a MAC edited in by hand, in capitals, was a stranger's")
            self.assertTrue(homenet.remember(net, "added by hand"))
            self.assertEqual(len(homenet.known()), 1, "the same router recorded twice")

    def test_the_command_says_exactly_what_is_recorded(self):
        import io
        import json
        import tempfile
        from pathlib import Path
        from puck_server import homenet
        cafe = homenet.Network("172.16.0.1", "02:00:00:00:00:02", "wlan0", "172.16.0.9")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(homenet, "FILE", Path(tmp) / "home_net.json"), \
                mock.patch.object(homenet, "current", lambda: cafe), mock.patch.dict(os.environ, {"PUCK_HOME_NET": ""}):
            def said(*argv):
                with mock.patch("sys.stdout", io.StringIO()) as out:
                    homenet.main(list(argv))
                return out.getvalue()
            self.assertIn("isn't there", said())
            self.assertIn("Recorded in", said("--here"))
            self.assertIn("was recorded as home already", said("--here"))
            self.assertEqual(len(homenet.known()), 1)
            homenet.FILE.write_text(json.dumps({"networks": []}))
            self.assertIn("records no home network", said(), "it said the server would record one: it won't")
            self.assertIn("Deleted", said("--clear"))
            self.assertFalse(homenet.FILE.exists())
