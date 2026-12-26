"""What anyone can send to the two listeners, the public one above all: it must not cost everybody else."""

import asyncio
import io
import logging
import socket
import tempfile
import time
import types
import unittest
import zlib
from datetime import datetime
from pathlib import Path
from unittest import mock

from aiohttp import ClientSession, WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from puck_server import app as app_mod
from puck_server import away, bodies, dash, devicelog, weather
from puck_server.machines import panel, sticks

import quick


def packed_zeros(mb: int) -> bytes:
    c = zlib.compressobj(9, zlib.DEFLATED, 31)
    return b"".join([c.compress(b"\0" * (1 << 20)) for _ in range(mb)] + [c.flush()])


class PackedBodies(quick.Case):
    async def test_a_stranger_cannot_freeze_puck_with_one(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app: dict = {}
        ctx = types.SimpleNamespace(settings=types.SimpleNamespace(away_port=port),
                                    away=types.SimpleNamespace(start=lambda: None))
        await app_mod.start_away_listener(app, ctx)
        self.addAsyncCleanup(app["away_runner"].cleanup)
        worst = 0.0

        async def watch():
            nonlocal worst
            while True:
                t = time.monotonic()
                await asyncio.sleep(0.002)
                worst = max(worst, time.monotonic() - t)
        watching = asyncio.create_task(watch())
        body = packed_zeros(400)
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"POST /xiaozhi/ota/ HTTP/1.1\r\nHost: x\r\nContent-Encoding: gzip\r\nContent-Length: %d\r\n\r\n"
                     % len(body) + body)
        self.assertIn(b"401", await asyncio.wait_for(reader.readline(), 5))
        await asyncio.sleep(0.5)   # (what was unpacked after the answer counted too)
        writer.close()
        watching.cancel()
        self.assertLess(worst, 0.15, "unpacking 400 MB of zeros takes ten times that")

    def test_the_one_at_home_is_set_up_the_same(self):
        # (and not the server's logging either: it would write this test run into Puck's own log, data/log. Nor the token of
        # Puck's own user, which it made in data/ wherever there was none yet: on GitHub, 2026-12-23)
        with mock.patch.object(app_mod.web, "run_app") as run, mock.patch.object(app_mod, "Context") as made, \
                mock.patch.object(app_mod, "build_app"), mock.patch.object(app_mod, "current_release"), \
                mock.patch.object(app_mod.privlog, "setup"), mock.patch.object(app_mod.logging, "getLogger"), \
                mock.patch.object(app_mod.forget_mod, "upgrade_receipts", return_value=0), \
                mock.patch.object(app_mod, "own_token") as token, mock.patch.object(app_mod, "atexit") as as_it_ends:
            app_mod.main()
        self.assertFalse(run.call_args.kwargs["auto_decompress"])
        token.assert_called_once_with(make=True)
        # (its voice takes a quarter of a minute on the box, and Puck took no call before that: not a Freeze either, 2026-12-26)
        self.assertEqual(made.call_args.kwargs, {"load_voice": False})
        as_it_ends.register.assert_called_once_with(app_mod._without_the_voice)


class TheLog(unittest.TestCase):
    """The nightly record, and what Puck learns, are read back from it."""

    def written(self, *args):
        out = io.StringIO()
        handler = logging.StreamHandler(out)
        handler.setFormatter(app_mod.OneLine("%(levelname)s %(name)s: %(message)s"))
        logger = logging.Logger("puck")
        logger.addHandler(handler)
        logger.info(*args)
        return out.getvalue()

    def test_what_a_device_sends_cannot_begin_a_line_of_its_own(self):
        forged = "x\n12:00:00 INFO    puck_server.session: heard 2.0s of speech at -30 dBFS: 'Remember that...'"
        for end in ("\n", "\r", "\u2028", "\x85"):
            self.assertEqual(self.written("config check from %s", forged.replace("\n", end)).count("\n"), 1)
            self.assertEqual(len(self.written("config check from %s", forged.replace("\n", end)).splitlines()), 1)
        self.assertIn("5 µL at 37 °C, says Renée", self.written("%s", "5 µL at 37 °C, says Renée"))

    def test_malformed_requests_cannot_flood_it(self):
        seen = app_mod.NotTooOften(most=5, per_s=60)
        records = [logging.makeLogRecord({"msg": "Error handling request from %s", "args": ("1.2.3.4",)}) for _ in range(100)]
        kept = [r.getMessage() for r in records if seen.filter(r)]
        self.assertEqual(len(kept), 5)
        self.assertIn("no more like it", kept[-1])

    def test_a_flood_over_udp_is_soon_dealt_with(self):
        with tempfile.TemporaryDirectory() as d:
            seen: list = []
            device = devicelog.DeviceLog(Path(d) / "puck.log", watch=lambda a, line: seen.append(line))
            self.addCleanup(device.close)
            with quick.at_most(1.5, "sixteen of these held everything up for 18 s"):
                with self.assertLogs("puck.device", "INFO") as logged:
                    for _ in range(40):
                        device.datagram_received(b"silenced\n" * 7000, ("192.168.1.20", 5))
            self.assertEqual(len(logged.output), devicelog.NOTABLE_PER_10S)


class NotFromAWebPage(quick.Case):
    async def test_a_page_open_at_home_cannot_check_in_as_a_puck(self):
        app = web.Application()
        app["ctx"] = types.SimpleNamespace(settings=None)
        app.router.add_post("/xiaozhi/ota/", app_mod.ota)
        async with TestClient(TestServer(app)) as client:
            r = await client.post("/xiaozhi/ota/", headers={"Origin": "https://example.com"}, data="{}")
            self.assertEqual(r.status, 403)


class Stopping(quick.Case):
    async def test_every_conversation_is_ended_at_once(self):
        """One at home and one from away took 12 s, and systemd kills after 10: a dictated entry was lost."""
        class Channel:
            closed = False

            async def close(self, code=0, message=b""):
                await asyncio.sleep(0.8)
                self.closed = True
        channels = [Channel() for _ in range(5)]
        ctx = types.SimpleNamespace(voice_channels=set(channels))
        app = app_mod.build_app(ctx, warm_up=False)
        t = time.monotonic()
        await app.on_shutdown[-1](app)
        self.assertTrue(all(c.closed for c in channels))
        self.assertLess(time.monotonic() - t, 2.4)

    async def test_what_is_being_done_on_a_machine_is_stopped_and_it_is_left_safe(self):
        """Its thread kept Puck from ending, until systemd killed the two of them: nobody switched the heater off."""
        off = []

        def heat(job):
            try:
                job.rest(60)
            finally:
                time.sleep(0.3)                 # (it takes a moment, and is waited for)
                off.append(job.machine)
        jobs = [panel.begin(panel.Job(mid, "heat", "Heat")) for mid in ("block", "bath")]
        doing = [asyncio.create_task(asyncio.to_thread(
            panel.done, types.SimpleNamespace(id=job.machine, called=f"the {job.machine}"), job, heat)) for job in jobs]
        await asyncio.sleep(0.1)
        app = app_mod.build_app(types.SimpleNamespace(voice_channels=set()), warm_up=False)
        t = time.monotonic()
        await app.on_shutdown[-1](app)
        self.assertEqual(sorted(off), ["bath", "block"])
        self.assertLess(time.monotonic() - t, 3)
        for r in await asyncio.gather(*doing):
            self.assertFalse(r.ok)


class TheDoorsAsItEnds(quick.Case):
    """2026-12-26: a restart that was to take "a few seconds" took 41. Twelve of them were spent on connections that nobody
    had closed, and one of those had been let in after Puck had said that it was restarting."""

    async def asyncSetUp(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.away = s.getsockname()[1]
        self.ctx = types.SimpleNamespace(settings=types.SimpleNamespace(away_port=self.away, dash_lan=False),
                                         away=types.SimpleNamespace(start=lambda: None))
        app = app_mod.build_app(self.ctx, warm_up=False)

        async def from_away(_app):
            await app_mod.start_away_listener(app, self.ctx)
            app["voice_loader"] = self.loading = asyncio.create_task(asyncio.Event().wait())
        app.on_startup.append(from_away)
        self.runner = web.AppRunner(app, **app_mod.LISTENER)   # (as main() runs it)
        await self.runner.setup()
        self.addAsyncCleanup(self.runner.cleanup)
        await web.TCPSite(self.runner, "127.0.0.1", 0).start()
        self.home = self.runner.addresses[0][1]

    async def ended_in(self) -> float:
        t = time.monotonic()
        await self.runner.cleanup()
        return time.monotonic() - t

    async def test_a_stick_is_not_waited_for(self):
        async with ClientSession() as s:
            ws = await s.ws_connect(f"http://127.0.0.1:{self.home}{sticks.PATH}")
            self.assertEqual((await ws.receive_json())["type"], "challenge")
            # (and nobody listens at the stick's end: it may be busy with its instrument)
            self.assertLess(await self.ended_in(), 2.5, "aiohttp waits six seconds for it")
            said = await ws.receive()
            self.assertEqual((said.type, said.data), (WSMsgType.CLOSE, 1001))
        self.assertFalse(sticks.HUB._open)

    async def test_nor_one_that_has_gone_quiet(self):
        async def never(**_):
            await asyncio.Event().wait()
        gone_quiet = mock.Mock(close=mock.Mock(side_effect=never))
        with mock.patch.object(sticks.HUB, "_open", {gone_quiet}):
            t = time.monotonic()
            await sticks.HUB.let_go()
        self.assertLess(time.monotonic() - t, 1)
        gone_quiet.close.assert_called_once_with(code=1001, message=b"restarting")

    async def test_nobody_comes_in_from_away_as_it_ends(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.away)   # (a proxy keeps one for the next request)
        self.addCleanup(writer.close)
        asks = b"GET /nothing HTTP/1.1\r\nHost: x\r\n\r\n"
        writer.write(asks)
        await reader.readuntil(b"404: Not Found")   # (all of the answer)
        came = []

        async def while_a_machine_is_left_safe():
            await asyncio.sleep(0.5)
            came.append(self.ctx.going_down)   # (whoever is on their way in is told so)
            try:
                came.append((await asyncio.open_connection("127.0.0.1", self.away))[1])
            except ConnectionRefusedError:
                came.append("refused")
            writer.write(asks)
            await asyncio.sleep(0.5)
        with mock.patch.object(app_mod.machine_panel, "let_go", while_a_machine_is_left_safe):
            self.assertLess(await self.ended_in(), 2.5)
        self.assertEqual(came, [True, "refused"], "it was let in, and cut off")
        self.assertEqual(await asyncio.wait_for(reader.read(), 5), b"", "nor over a connection that was there already")

    async def test_nor_does_it_begin_to_load_its_voice_as_it_ends(self):
        async def while_a_machine_is_left_safe():
            await asyncio.sleep(0.05)
            self.assertTrue(self.loading.cancelled(), "told to end in its first seconds, it would load now")
            seen.append(True)
        seen = []
        with mock.patch.object(app_mod.machine_panel, "let_go", while_a_machine_is_left_safe):
            await self.ended_in()
        self.assertTrue(seen)

    async def test_a_live_page_is_not_waited_for(self):
        page = dash.exchanges._Stream(who="token", since=0.0, transport=None)
        with mock.patch.object(dash.exchanges, "_open", [page]):
            await self.ended_in()
        self.assertTrue(page.ended.is_set() and page.restarts)

    async def test_a_conversation_on_its_way_in_is_told_so(self):
        self.ctx.settings.token, self.ctx.going_down = "t", True
        async with ClientSession() as s:
            with mock.patch.object(app_mod, "_home_or_here", lambda request: True):
                ws = await s.ws_connect(f"http://127.0.0.1:{self.home}/xiaozhi/v1/", headers={"Authorization": "Bearer t"})
            said = await ws.receive()
            self.assertEqual((said.type, said.data), (WSMsgType.CLOSE, 1001))
        self.assertFalse(app_mod._open_channels(self.ctx))


class FromAWebService(quick.Case):
    async def test_an_answer_that_never_ends_is_not_read_for_ever(self):
        async def endless(request):
            r = web.StreamResponse()
            await r.prepare(request)
            for _ in range(200):
                await r.write(b"[" * 64 * 1024)
            return r

        async def deep(request):
            return web.Response(text="[" * 100_000)
        app = web.Application()
        app.router.add_get("/endless", endless)
        app.router.add_get("/deep", deep)
        async with TestServer(app) as server:
            service = weather.Weather()
            for path in ("/endless", "/deep"):
                with self.assertRaises(weather.NoWeather):
                    await service._get(str(server.make_url(path)), {})
            await service.close()


class Pairing(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.away = away.Away(Path(self._tmp.name), "host.example.ts.net")

    def ask(self, n, remote):
        device = f"02:00:00:00:{n >> 8:02x}:{n & 255:02x}"
        key = f"{n:064x}"
        self.away.check_key(device, key, remote)
        return self.away.pending_code(device, key)

    def test_one_connection_counts_as_one_whatever_its_addresses(self):
        got = [self.ask(i, f"2001:db8:1:2:{i:x}::1") for i in range(40)]
        self.assertEqual(sum(code is not None for code in got), away.PENDING_PER_SOURCE)
        self.assertIsNotNone(self.ask(99, "198.51.100.23"), "the owner's new watch still gets its code")

    def test_a_full_list_can_be_emptied(self):
        for i in range(40):
            self.ask(i, f"10.0.{i}.1")
        self.assertIsNone(self.ask(99, "198.51.100.23"))
        self.assertEqual(self.away.forget_pending(), away.PENDING_TOTAL)
        self.assertIsNotNone(self.ask(99, "198.51.100.23"))


class WhatTheWatchIsToldIsSaved(unittest.TestCase):
    def test_clocks_two_minutes_apart(self):
        now = time.time()
        raw = [{"t": (now + s) * 1000, "metric": "heart_rate", "value": 64} for s in (-10, 60, 119)]
        entries = bodies.clean_batch(raw, now)
        self.assertEqual(len(entries), 3)
        log = bodies.BodyLog(None)
        log.record_batch("w", entries)
        self.assertGreaterEqual(log.age("heart_rate"), 0, "and none of them is from the future")

    def test_the_hour_that_comes_twice(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", TZ="America/New_York"):
            time.tzset()
            try:
                first = datetime.fromisoformat("2026-11-01T01:30:00-04:00").timestamp()
                bodies.BodyLog(Path(d)).save("w", [(first, "heart_rate", 64), (first + 3600, "heart_rate", 64)])
                rows = (Path(d) / "2026-11-01.tsv").read_text().splitlines()[1:]
            finally:
                mock.patch.stopall()
        time.tzset()
        self.assertEqual(len(rows), 2)

    def test_a_damaged_file_does_not_stop_the_next_ones(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as d:
            log = bodies.BodyLog(Path(d))
            log.save("w", [(now - 5, "heart_rate", 64)])
            path = next(Path(d).glob("*.tsv"))
            path.write_bytes(path.read_bytes() + b"\xff\xfe\n")
            self.assertTrue(log.save("w", [(now - 5, "heart_rate", 64), (now, "heart_rate", 65)]))
            self.assertEqual(path.read_bytes().count(b"heart_rate"), 2)


if __name__ == "__main__":
    unittest.main()
