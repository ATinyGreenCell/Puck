"""What a second look, at all of that day's fixes together, found in who gets in and in what the dashboard says
(2026-12-22): one class a finding, said as what must hold."""

import asyncio
import contextlib
import io
import json
import socket
import subprocess
import time
import types
import unittest
from unittest import mock

from puck_server import announce, homenet
from puck_server import app as app_mod
from puck_server import away as away_mod
from puck_server.machines import Reading, alerts

from aiohttp import ClientSession
from pages import Pages
from test_audit_blind_network import CAFE_ROUTER, HOME_ROUTER, Connections, Network, by
from test_machines import Folder


class Clock:
    """The time a loop of Puck's goes by: what it sleeps for passes when the test says so (`passes`)."""

    def __init__(self) -> None:
        self.now, self.until, self.slept, self._up = 0.0, 0.0, 0, asyncio.Event()

    def of(self, module):
        """That module's own `asyncio` and `time` go by this: everybody else's as ever."""
        ours, began = {"asyncio": types.SimpleNamespace(**{**vars(asyncio), "sleep": self._sleep})}, time.time()
        if hasattr(module, "time"):
            ours["time"] = types.SimpleNamespace(**{**vars(time), "monotonic": lambda: self.now,
                                                    "time": lambda: began + self.now})
        return mock.patch.multiple(module, **ours)

    async def _sleep(self, seconds: float) -> None:
        self.until, self._up = self.now + seconds, asyncio.Event()
        self.slept += 1
        await self._up.wait()

    async def asleep(self, times: int = 1) -> None:
        async with asyncio.timeout(10):
            while self.slept < times:
                await asyncio.sleep(0.001)

    async def passes(self, seconds: float) -> None:
        """...and what the loop does then is done."""
        end = self.now + seconds
        while self.until <= end:
            self.now = max(self.now, self.until)
            self._up.set()
            await self.asleep(self.slept + 1)
        self.now = end


class AfterTheRouterRestarted(Connections, unittest.IsolatedAsyncioTestCase):
    """A network that can't be told isn't home, and Puck looked at it after 5 s, 10 s, 20 s and so on up to a minute:
    the network was back, and whoever isn't paired (no watch app built from GitHub is) was refused for a minute more."""

    async def test_who_is_at_home_is_let_in_seconds_after_the_network_is_back(self):
        homenet.remember(homenet.Network("192.168.0.1", HOME_ROUTER), "a test")
        self.wifi(HOME_ROUTER)
        clock, keeper = Clock(), announce.Keeper(types.SimpleNamespace(), 8000, "t")
        keeper.announcer = mock.AsyncMock()
        with clock.of(announce), mock.patch.object(homenet, "current", homenet._linux), \
                self.assertLogs(level="WARNING"):
            await keeper.start()
            self.addAsyncCleanup(keeper.stop)
            await clock.asleep()
            for outage in (61, 140, 1800):
                self.joins(None)
                self.routes = []
                await clock.passes(outage)
                self.assertFalse(keeper.ctx.at_home)
                self.joins(HOME_ROUTER)
                waited = 0
                while not keeper.ctx.at_home:
                    await clock.passes(1)
                    waited += 1
                self.assertLessEqual(waited, 10, f"s of being refused at home, after {outage} s without a network")


class APrinterWhileTheNetworkIsGone(Connections, Folder, unittest.IsolatedAsyncioTestCase):
    """A network nobody can tell counts as away from home, and there what was seen of the printers and not yet heard is
    forgotten, on purpose. So it was at every restart of the router, too: the Prusa went on waiting at its screen, and
    the watch was never told of it again."""
    WATCH = "02:00:00:00:00:0a"

    def setUp(self):
        Connections.setUp(self)
        Folder.setUp(self)
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", address="192.168.0.40", aliases=())
        homenet.remember(homenet.Network("192.168.0.1", HOME_ROUTER), "a test")
        self.wifi(HOME_ROUTER)
        self.state, self.clock, self.asked_by, self.watching = "printing", Clock(), set(), None

        async def status(m, quiet=False):
            self.asked_by.add(self.routers["192.168.0.1", "wlan0"] if self.routes else None)
            return Reading([self.state], state=self.state, job="P4 case", percent=40, busy=self.state != "finished",
                           printing=self.state == "printing")
        for patch in (mock.patch.object(alerts, "status", status), self.clock.of(alerts),
                      mock.patch.object(alerts, "WATCHER", alerts.Watcher()),
                      mock.patch.object(homenet, "current", homenet._linux),
                      mock.patch.dict("os.environ", {"PUCK_PRINTER_ALERTS": "1"})):
            patch.start()
            self.addCleanup(patch.stop)

    async def puck_starts(self):
        if self.watching is not None:
            self.watching.cancel()
        self.watching = asyncio.create_task(alerts.watch_forever(None))
        self.addCleanup(self.watching.cancel)
        await self.clock.asleep(self.clock.slept + 1)

    async def without_a_network(self, seconds: float):
        self.joins(None)
        self.routes = []
        await self.clock.passes(seconds)

    async def back_at_home(self):
        self.joins(HOME_ROUTER)
        await self.clock.passes(60)

    def told(self) -> list[str]:
        """What the watch is given, if it asks now."""
        return [a.kind for a in alerts.WATCHER.pending(self.WATCH)]

    async def test_one_that_waits_at_its_screen_is_still_told_of_afterwards(self):
        await self.puck_starts()
        self.state = "attention"
        await self.clock.passes(60)
        self.assertEqual(self.told(), ["attention"])
        await self.without_a_network(120)
        await self.back_at_home()
        self.assertEqual(self.told(), ["attention"])

    async def test_what_a_printer_did_meanwhile_is_told_when_the_network_is_back(self):
        for did, kind in (("finished", "done"), ("attention", "attention"), ("error", "error")):
            with self.subTest(did), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                self.state = "printing"
                await self.puck_starts()
                await self.without_a_network(300)
                self.state = did
                self.assertEqual(self.told(), [])
                await self.back_at_home()
                self.assertEqual(self.told(), [kind])

    async def test_so_is_what_was_kept_when_the_computer_is_up_before_its_network(self):
        await self.puck_starts()
        self.state = "attention"
        await self.clock.passes(60)
        alerts.WATCHER = alerts.Watcher()   # (put back by setUp's patch)
        await alerts.take_up()
        await self.without_a_network(0)
        await self.puck_starts()
        await self.clock.passes(100)
        await self.back_at_home()
        self.assertEqual(self.told(), ["attention"])

    async def test_but_no_printer_is_asked_on_a_network_nobody_can_tell(self):
        await self.puck_starts()
        await self.without_a_network(120)
        self.joins(None)   # (a Wi-Fi whose router doesn't say who it is)
        await self.clock.passes(120)
        self.assertEqual(self.asked_by, {HOME_ROUTER})

    async def test_and_away_from_home_all_of_it_is_forgotten_as_before(self):
        async def in_a_cafe():
            self.joins(CAFE_ROUTER)
            await self.clock.passes(120)

        async def where_nobody_can_tell_for_hours():
            await self.without_a_network(alerts.LOST_PACE_S + 60)
        for away in (in_a_cafe, where_nobody_can_tell_for_hours):
            with self.subTest(away.__name__), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                self.state = "printing"
                await self.puck_starts()
                await away()
                self.assertEqual(alerts.WATCHER.every(self.WATCH), 300, "the watch asks as seldom as with nothing on")
                self.state = "finished"
                await self.back_at_home()
                self.assertEqual(self.told(), [], "about a print long taken off the bed")


class AWatchOnTheComputersOtherNetwork(Connections):
    """A desktop on the cable of its own router, and on the Wi-Fi of the provider's box, where the watch is. That it is
    refused there is meant. Its owner was told that `tools/puck homenet --here` makes it home, and that only said that
    home was recorded already: the cable."""

    def setUp(self):
        super().setUp()
        homenet.remember(homenet.Network("192.168.0.1", HOME_ROUTER), "a test")
        self.routers = {("192.168.0.1", "eth0"): HOME_ROUTER, ("10.20.0.1", "wlan0"): CAFE_ROUTER}
        self.cable, self.wifi_ = by("eth0", "192.168.0.1", "192.168.0.20", 100), by("wlan0", "10.20.0.1", "10.20.0.23")
        self.routes = [self.cable, self.wifi_]

    def here(self) -> str:
        """What `tools/puck homenet --here` prints."""
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out), \
                mock.patch.object(homenet, "current", homenet._linux):
            homenet.main(["--here"])
        return out.getvalue()

    def refused_there(self) -> bool:
        self.assertTrue(self.at_home())
        strange = self.home.strange(self.now)
        return strange is not None and strange.brought("10.20.0.23", "10.20.7.7")

    def test_is_named_by_the_command_with_what_to_do(self):
        said = self.here()
        self.assertIn(f"{HOME_ROUTER}) was recorded as home already", said)
        self.assertIn(f"router {CAFE_ROUTER} on wlan0, NOT home", said)
        self.assertIn("while on that one alone", said)

    def test_and_what_it_says_to_do_lets_the_watch_in(self):
        self.assertTrue(self.refused_there())
        self.routes = [self.wifi_]   # (the cable out for a moment)
        self.assertIn("is home", self.here())
        self.routes = [self.cable, self.wifi_]
        self.assertFalse(self.refused_there())
        self.assertNotIn("NOT home", self.here())

    def test_but_on_one_network_it_says_no_more_than_that(self):
        self.routes = [self.cable]
        self.assertEqual(len(self.here().splitlines()), 1)


class WhyADeviceIsRefused(Network):
    """...as the answer says it, to whoever looks: what it names has to be the thing to do."""

    async def message(self, **headers) -> str:
        status, said = await self.check(await self.machine("127.0.0.2"), "0a:00:00:00:00:99", **headers)
        self.assertEqual((status, said["error"]), (403, "not a home network"))
        return said["message"]

    async def test_off_home_it_names_the_command_that_tells_which_network(self):
        self.ctx.at_home = False
        self.assertIn("tools/puck homenet, on Puck's machine, says which", await self.message())

    async def test_through_a_proxy_no_network_is_to_blame(self):
        said = await self.message(**{"X-Forwarded-For": "192.168.0.31"})
        self.assertIn("proxy", said)
        self.assertNotIn("homenet", said)


class ReachableFromAway(Pages):
    """The listener for Funnel is up on every install, and the Overview took that for "reachable from away": so it told
    everybody whose Puck nothing outside can reach, as the README promises until they turn it on."""
    NAME = "lab.tail1234.ts.net"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.funnel = {**self.led(443, to=self.port), "AllowFunnel": {f"{self.NAME}:443": True}}
        self.dashboard = self.led(8444, to=8445)   # (as the README has it: for one's own devices)

    def led(self, https: int, to: int) -> dict:
        """What `tailscale serve status --json` says of a port of its name that leads to one of this machine."""
        return {"TCP": {str(https): {"HTTPS": True}},
                "Web": {f"{self.NAME}:{https}": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{to}"}}}}}

    def look(self, serves) -> None:
        """What Puck asks in the background, once, where Tailscale serves this ("": it can't say; None: there is no such
        command)."""
        def run(cmd, **_):
            if cmd[0] != "tailscale" or serves is None:
                raise FileNotFoundError(cmd[0])
            if cmd[1:] == ["status", "--json"]:
                said = {"Self": {"DNSName": f"{self.NAME}."}}
            elif serves == "":
                raise subprocess.CalledProcessError(1, cmd)
            else:
                self.assertEqual(cmd[1:], ["serve", "status", "--json"])
                said = serves
            return subprocess.CompletedProcess(cmd, 0, json.dumps(said).encode())
        asks = self.thread.call_args.kwargs["target"]
        with mock.patch.object(away_mod.subprocess, "run", run), contextlib.suppress(StopIteration), \
                mock.patch.object(away_mod.time, "sleep", side_effect=StopIteration):
            asks()

    @contextlib.asynccontextmanager
    async def puck(self, serves, host: str = ""):
        """...with its listener for away up, there."""
        self.ctx.settings.away_port = self.port
        self.ctx.away = away_mod.Away(self.data / "away", host)
        at_home: dict = {}   # (the home listener's app, which start_away_listener is given)
        with mock.patch.object(away_mod.threading, "Thread") as self.thread:
            await app_mod.start_away_listener(at_home, self.ctx)
        try:
            self.look(serves)
            yield
        finally:
            await at_home["away_runner"].cleanup()

    async def overview(self) -> str:
        """The last of its chips."""
        return await self.page("""
          const chips = await page.until(() => page.$$('.chips .chip').length > 3 && page.$$('.chips .chip'));
          return chips[chips.length - 1].textContent;
        """)

    async def somebody_asks(self, **headers) -> None:
        """...the listener for away for a page it hasn't got."""
        async with ClientSession() as web, web.get(f"http://127.0.0.1:{self.port}/", headers=headers) as r:
            self.assertEqual(r.status, 404)

    async def test_is_not_said_where_nothing_leads_to_puck(self):
        for where, serves in (("no Tailscale", None), ("a tailnet, and nothing served there", {}),
                              ("only the dashboard", self.dashboard),
                              ("something else, at a port of that number", self.led(self.port, to=3000))):
            with self.subTest(where):
                async with self.puck(serves):
                    await self.somebody_asks()   # (from this machine itself)
                    self.assertEqual(await self.overview(), "home only")

    async def test_is_said_where_something_does(self):
        both = {"TCP": {**self.dashboard["TCP"], **self.funnel["TCP"]},
                "Web": {**self.dashboard["Web"], **self.funnel["Web"]}}
        for where, serves, host in (("Funnel", self.funnel, ""), ("beside the dashboard", both, ""),
                                    ("Serve, for one's own devices", self.led(8443, to=self.port), ""),
                                    ("for as long as the command runs", {"Foreground": {"a1b2c3": self.funnel}}, ""),
                                    ("without HTTPS", {"TCP": {"443": {"TCPForward": f"127.0.0.1:{self.port}"}}}, ""),
                                    ("as a service of the tailnet", {"Services": {"svc:puck": self.funnel}}, ""),
                                    ("a Tailscale that can't say", "", ""),
                                    ("another way in, named by hand", None, "puck.example.org")):
            with self.subTest(where):
                async with self.puck(serves, host):
                    self.assertEqual(await self.overview(), "reachable from away")

    async def test_is_said_once_somebody_came_in_by_a_way_puck_was_not_told_of(self):
        """nginx or cloudflared; or the Tiiny box's own Tailscale, which isn't where Puck looks for the command."""
        for where, serves in (("no Tailscale to ask", None), ("one that leads elsewhere", self.dashboard)):
            with self.subTest(where):
                async with self.puck(serves):
                    self.assertEqual(await self.overview(), "home only")
                    await self.somebody_asks(**{"X-Forwarded-For": "203.0.113.9"})
                    self.look(serves)
                    self.assertEqual(await self.overview(), "reachable from away")

    async def test_but_no_longer_once_the_way_in_is_shut(self):
        async with self.puck(self.funnel):
            await self.somebody_asks(**{"X-Forwarded-For": "203.0.113.9"})
            self.look(self.dashboard)
            self.assertEqual(await self.overview(), "home only")


class PuckDownBehindTailscale(Pages):
    """People reach the dashboard through `tailscale serve`, which is there when Puck isn't, and answers for it: a 502
    with nothing in it. "Puck said 502", said the page, of a Puck that was off or restarting."""

    async def test_the_overview_says_that_puck_does_not_answer(self):
        out = await self.page("""
          const look = () => [page.$('.big').textContent, page.$('.said').textContent];
          const well = () => page.$('.big') && look()[0] === 'Puck is well';
          const asks = () => page.doc.fire(new page.Ev('visibilitychange'));   // (it asks at once)
          await page.until(well);
          page.net.gone = true; asks(); await page.until(() => !well());
          const gone = look();
          page.net.gone = false; asks(); await page.until(well);
          return gone;
        """, at="#/overview")
        self.assertEqual(out, ["Puck isn't answering", "is it restarting? · below is how it was"])

    async def test_and_so_does_a_button_which_keeps_what_was_typed(self):
        out = await self.page("""
          const box = await page.until(() => page.$('input'));
          page.type(box, 'pour plates');
          page.net.gone = true; page.button('Add').click();
          const said = [await page.until(() => page.toast()), box.value];
          page.net.gone = false; page.button('Add').click();
          await page.until(() => page.text().includes('Pour plates'));
          return [...said, box.value];
        """, at="#/todo")
        self.assertEqual(out, ["Puck isn't answering: is it restarting?", "pour plates", ""])

    async def test_but_what_puck_itself_says_with_such_a_number_is_said(self):
        out = await self.page("""
          const humor = await page.until(() => page.$$('input').find((x) => x.getAttribute('aria-label') === 'Humor'));
          await page.act('its personality is gone');
          page.set(humor, '70');
          return page.until(() => page.toast());
        """, at="#/settings", **{"its personality is gone": lambda: setattr(self.ctx, "personality", None)})
        self.assertEqual(out, "Puck's personality isn't loaded")


if __name__ == "__main__":
    unittest.main()
