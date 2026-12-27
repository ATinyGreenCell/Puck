"""The watch app puts its own updates in, first thing at a wake, unless Puck is needed right then (2026-12-26). Here: the server's
half (watchapp.py, updating.py, app.ota).

What these hold:
- which app is published is read out of the APK itself; one that is damaged, cut short, unsigned or somebody else's is offered
  to nobody, and neither is one that is ahead of its server;
- it is offered to a paired watch that has shown it is that watch, in an answer it can check, and only if it can put it in;
- a download goes on where it broke off, and never with another app's bytes;
- in a conversation it waits for a quiet moment: whoever talks is answered first, and "Not now" needs no more words;
- a bare "No" or "Okay" is about the update only right behind the watch's own words.
"""

import asyncio
import hashlib
import hmac
import io
import logging
import os
import socket
import sys
import time
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
import small_apk  # noqa: E402
from test_away import HOST, KEY, away_ctx  # noqa: E402
from test_session import FakeCtx, FakeWS  # noqa: E402
from test_updates import ReleaseDir  # noqa: E402

from puck_server import app as app_mod  # noqa: E402
from puck_server import bodies, changelog, commands, update_words, updating, watchapp  # noqa: E402
from puck_server.app import Context  # noqa: E402
from puck_server.machines import freeze  # noqa: E402
from puck_server.session import Quietly, Session  # noqa: E402

WATCH = "02:00:00:00:be:ef"
SIGNER = hashlib.sha256(small_apk.KEY).hexdigest()
logging.getLogger("puck.away").setLevel(logging.ERROR)


class Published(unittest.TestCase):
    """watchapp.published, with an app in a folder of its own, and a server that goes with it."""

    def setUp(self):
        self.release = ReleaseDir()
        self.addCleanup(self.release.close)
        self.apk = self.release.root / "watch" / "puck-watch.apk"
        self.apk.parent.mkdir()
        for thing, name, value in ((watchapp, "APK", self.apk), (watchapp, "_seen", None), (bodies, "WATCH_APP", "1.13.0")):
            p = mock.patch.object(thing, name, value)
            p.start()
            self.addCleanup(p.stop)

    def publish(self, data=None, **what):
        data = small_apk.make(**what) if data is None else data
        self.apk.write_bytes(data)
        return data


class WhatAnApkSays(Published):
    def test_which_app_it_is(self):
        for utf8 in (False, True):
            for names in (False, True):
                for scheme in (small_apk.V2, small_apk.V3):
                    data = small_apk.make(utf8=utf8, names=names, scheme=scheme)
                    with self.subTest(utf8=utf8, names=names, scheme=scheme):
                        app = watchapp.read(data)
                        self.assertEqual((app.package, app.version, app.code, app.target), ("net.puck.watch", "1.13.0", 40, 37))
                        self.assertEqual((app.signer, app.sha256, app.size), (SIGNER, hashlib.sha256(data).hexdigest(), len(data)))
                        self.assertEqual((app.home, app.away), ("", ""))
                        app = watchapp.read(small_apk.make(utf8=utf8, names=names, scheme=scheme, looks=("192.0.2.7:8000", f"https://{HOST}")))
                        self.assertEqual((app.version, app.home, app.away), ("1.13.0", "192.0.2.7:8000", f"https://{HOST}"))
                        self.assertEqual(app.path, f"/puck/watch/{app.sha256}.apk")

    def test_nothing_that_is_not_a_whole_signed_app(self):
        good = small_apk.make()
        bad = {"nothing": b"", "a web page": b"<html>Sign in to this Wi-Fi</html>", "unsigned": small_apk.unsigned(),
               "no code": small_apk.signed(small_apk.unsigned(code_in_it=b"")), "two signers": small_apk.make((small_apk.KEY, small_apk.OTHER)),
               "no version": small_apk.make(version=""), "a version with a path in it": small_apk.make(version="1/../2"),
               "a damaged one": good.replace(b"codecode", b"codeCODE", 1)}
        for name, data in bad.items():
            with self.subTest(name), self.assertRaises(watchapp.NotAnApp):
                watchapp.read(data)
        for n in range(0, len(good), 7):   # (cut short anywhere: only ever this one error)
            with self.assertRaises(watchapp.NotAnApp, msg=n):
                watchapp.read(good[:n])

    def test_odd_bytes_are_never_any_other_error(self):
        good = small_apk.make()
        import random
        dice = random.Random(17)
        for _ in range(400):
            data = bytearray(good)
            for _ in range(dice.randint(1, 6)):
                data[dice.randrange(len(data))] = dice.randrange(256)
            try:
                watchapp.read(bytes(data))
            except watchapp.NotAnApp:
                pass

    def test_the_file_is_read_once_until_it_is_another(self):
        self.assertEqual((watchapp.published(), watchapp.look()), (None, (None, "")))
        self.publish()
        first = watchapp.published()
        time.sleep(0.05)
        with mock.patch.object(watchapp, "read", side_effect=AssertionError("read again")), \
                mock.patch.object(watchapp.record, "looks", return_value=watchapp._seen[1]):
            self.assertIs(watchapp.published(), first)
        self.publish(version="1.12.1", code=39)
        self.assertEqual(watchapp.published().version, "1.12.1")
        self.apk.unlink()
        self.assertIsNone(watchapp.published())

    def test_one_that_is_not_ours_is_said_once_in_the_log(self):
        self.publish(package="com.example.other")
        with self.assertLogs(watchapp.log, "WARNING") as logs:
            self.assertIsNone(watchapp.published())
            self.assertIsNone(watchapp.published())
        self.assertEqual(len(logs.output), 1)
        self.assertIn("com.example.other", logs.output[0])
        self.assertIn("com.example.other", watchapp.look()[1])


class ForWhom(Published):
    def watch(self, **says):
        updates = {"can": True, "android": 37, "signer": SIGNER, **says.pop("updates", {})}
        return watchapp.Watches().heard(WATCH, {"version": "1.12.0", "code": 39, "updates": updates, **says})

    def test_a_newer_one_that_it_can_put_in(self):
        self.publish()
        self.assertEqual(watchapp.offer(self.watch()).version, "1.13.0")
        self.assertIsNone(watchapp.offer(self.watch(version="1.13.0", code=40)), "it has it")
        self.assertIsNone(watchapp.offer(self.watch(version="1.14.0", code=41)), "never back to an older one")
        for why, says in ((watchapp.NOT_ALLOWED, {"updates": {"can": False}}), (watchapp.NOT_ALLOWED, {"updates": {"can": "yes"}}),
                          (watchapp.ANOTHER_KEY, {"updates": {"signer": "ab" * 32}}), (watchapp.FROM_BEFORE, {"code": None}),
                          (watchapp.FROM_BEFORE, {"code": None, "version": "1.9.0"})):
            with self.subTest(why):
                app, no = watchapp.update_for(self.watch(**says))
                self.assertEqual((app.version, no), ("1.13.0", why))
                self.assertIsNone(watchapp.offer(self.watch(**says)))
        # (an app that has no number to say goes by its version)
        self.assertEqual(watchapp.update_for(self.watch(code=None, version="1.13.0")), (None, ""))
        self.assertEqual(watchapp.update_for(self.watch(code=None, version="1.14.0")), (None, ""))

    def test_one_put_there_while_the_last_is_read_is_seen_the_next_time(self):
        self.publish()
        once, yesterday = [True], time.time() - 86400

        def opened(path, mode):
            f = open(path, mode)
            if once and once.pop():
                new = self.apk.with_name("new.apk")
                new.write_bytes(small_apk.make(version="1.13.1", code=41))
                os.utime(new, (yesterday, yesterday))   # (one from just now looks like no other: record.looks)
                new.replace(self.apk)
            return f
        with mock.patch.object(watchapp, "open", opened, create=True), mock.patch.object(bodies, "WATCH_APP", "1.13.1"):
            self.assertEqual(watchapp.published().version, "1.13.0")
            self.assertEqual(watchapp.published().version, "1.13.1")

    def test_never_ahead_of_its_server(self):
        self.publish(version="1.14.0", code=41)
        self.assertEqual(watchapp.update_for(self.watch()), (None, ""))
        with mock.patch.object(bodies, "WATCH_APP", "1.14.0"):   # (the server was updated)
            self.assertEqual(watchapp.offer(self.watch()).version, "1.14.0")

    def test_whatever_a_watch_says_of_itself(self):
        for odd in ({}, {"updates": None}, {"updates": [1]}, {"version": 3, "code": "39"}, {"code": True}, {"code": -1}, {"code": 2 ** 40},
                    {"version": "1.12.0", "updates": {"signer": 5, "trouble": {"a": 1}, "android": "x", "has": None}}):
            with self.subTest(odd):
                kept = watchapp.Watches().heard(WATCH, odd)
                self.assertFalse(kept.can)
                self.assertEqual((kept.trouble, kept.signer), ("", ""))
        kept = watchapp.Watches().heard(WATCH, {"version": "1.12.0", "updates": {"trouble": "no\nroom" + "x" * 999}})
        self.assertEqual((kept.trouble[:6], len(kept.trouble)), ("noroom", 200))

    def test_what_came_of_it_is_in_the_log(self):
        all_ = watchapp.Watches()
        all_.heard(WATCH, {"version": "1.12.0", "code": 39, "updates": {"can": True}})
        with self.assertLogs(watchapp.log) as logs:
            all_.heard(WATCH, {"version": "1.12.0", "code": 39, "updates": {"has": 40}})
            all_.heard(WATCH, {"version": "1.12.0", "code": 39, "updates": {"has": 40, "trouble": "no room"}})
            all_.heard(WATCH, {"version": "1.12.0", "code": 39, "updates": {"has": 40, "trouble": "no room"}})
            all_.heard(WATCH, {"version": "1.13.0", "code": 40, "updates": {"from": "1.12.0", "took_ms": 2340}})
        self.assertEqual([line.split(":", 2)[2] for line in logs.output], [
            f"the watch {WATCH} has fetched the app 40, and waits for a moment to put it in", f"the watch {WATCH} didn't get its update in: no room",
            f"the app on the watch {WATCH} updated itself: 1.12.0 -> 1.13.0, back 2.3 s after it began"])


class ToTheWatch(quick.Case):
    """Asked over HTTP as the watch asks (Way.kt), at home and from away."""
    setUp, publish = Published.setUp, Published.publish
    SAYS = {"version": "1.12.0", "name": "puck-watch", "code": 39, "updates": {"can": True, "android": 37, "signer": SIGNER}}

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.ctx = away_ctx(self.release.root / "away")
        self.away = self.ctx.away
        self.away.check_key(WATCH, KEY)
        self.away.approve(self.away.code_for(WATCH, KEY))
        self.home = TestClient(TestServer(app_mod.build_app(self.ctx, warm_up=False)))
        self.far = TestClient(TestServer(app_mod.build_away_app(self.ctx)))
        for client in (self.home, self.far):
            await client.start_server()
            self.addAsyncCleanup(client.close)
        self.count = 0

    async def check(self, far=False, proof=True, says=None, **more):
        self.count += 1
        nonce = "%032x" % self.count
        headers = {"Device-Id": WATCH, "Host": HOST}
        if far:
            headers["X-Puck-Key"] = KEY
        else:
            headers["X-Puck-Nonce"] = nonce
            if proof:
                headers["X-Puck-Proof"] = hmac.new(bytes.fromhex(KEY), f"proof:{nonce}\n{WATCH}".encode(), hashlib.sha256).hexdigest()
        resp = await (self.far if far else self.home).post(
            "/xiaozhi/ota/", headers=headers,
            json={"application": says or self.SAYS, "board": {"type": "puck-watch", "name": "puck-watch"}, **more})
        self.assertEqual(resp.status, 200)
        if proof and not far:
            body = await resp.read()
            self.assertEqual(resp.headers["X-Puck-Sig"], self.away.sign_lan(WATCH, body, nonce), "the offer is in what is signed")
        return await resp.json()

    async def fetch(self, url, far=False, **headers):
        path = url[url.index("/puck/"):]
        return await (self.far if far else self.home).get(path, headers=headers)

    async def test_the_offer_and_the_download(self):
        data = self.publish()
        sha = hashlib.sha256(data).hexdigest()
        for far in (False, True):
            with self.subTest(far=far):
                app = (await self.check(far))["app"]
                self.assertEqual((app["version"], app["code"], app["size"], app["sha256"]), ("1.13.0", 40, len(data), sha))
                self.assertTrue(app["url"].startswith(f"https://{HOST}/puck/watch/{sha}.apk?" if far else "http://"), app["url"])
                self.assertNotIn("hold", app)
                got = await self.fetch(app["url"], far)
                self.assertEqual((got.status, await got.read()), (200, data))
                self.assertEqual(got.headers["Accept-Ranges"], "bytes")

    async def test_not_to_whoever_only_says_that_it_is_the_watch(self):
        self.publish()
        await self.check()
        self.assertNotIn("app", await self.check(proof=False))
        self.assertNotIn("app", await self.check(says={**self.SAYS, "updates": {"can": False}}))
        self.assertNotIn("app", await self.check(says={"version": "1.11.0", "name": "puck-watch"}), "an app from before")
        self.assertNotIn("app", await self.check(says={**self.SAYS, "version": "1.13.0", "code": 40}))
        self.assertIn("app", await self.check())
        self.apk.unlink()
        self.assertNotIn("app", await self.check())

    async def test_a_download_goes_on_where_it_broke_off(self):
        data = self.publish(code_in_it=bytes(range(256)) * 1200)
        url = (await self.check(True))["app"]["url"]
        for start in (0, 1, 70_000, len(data) - 1):
            got = await self.fetch(url, True, Range=f"bytes={start}-")
            self.assertEqual((got.status, await got.read()), (206, data[start:]))
            self.assertEqual(got.headers["Content-Range"], f"bytes {start}-{len(data) - 1}/{len(data)}")
        beyond = await self.fetch(url, True, Range=f"bytes={len(data)}-")
        self.assertEqual((beyond.status, beyond.headers["Content-Range"]), (416, f"bytes */{len(data)}"))
        for odd in ("bytes=5-9", "bytes=-5", "bytes=a-", "lines=1-", "bytes=1-,3-"):   # (all of it is always allowed)
            got = await self.fetch(url, True, Range=odd)
            self.assertEqual((got.status, len(await got.read())), (200, len(data)), odd)

    async def test_broken_off_in_the_middle_of_it(self):
        """Somebody talks, or left the house. That is no error of Puck's: it stood in the log as one, with 35 lines of traceback,
        and the night's report counts those."""
        from aiohttp import web
        runner = web.AppRunner(app_mod.build_app(self.ctx, warm_up=False))   # (aiohttp's test server calls a request off when its
        await runner.setup()                                                 # client goes. Puck's own doesn't)
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        data = self.publish(code_in_it=os.urandom(12_000_000))   # (more than what fits into the pipe between the two, made small below)
        link = (await self.check())["app"]["url"]
        with self.assertLogs("puck", "INFO") as said, self.assertNoLogs("aiohttp.server", "WARNING"):
            sock = socket.socket()
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
            sock.connect(runner.addresses[0])
            reader, writer = await asyncio.open_connection(sock=sock)
            writer.write(f"GET {link[link.index('/puck/'):]} HTTP/1.1\r\nHost: {HOST}\r\n\r\n".encode())
            await reader.readexactly(100_000)
            writer.transport.abort()
            for _ in range(500):
                if any("broke off fetching its app" in line for line in said.output):
                    break
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
        self.assertEqual(len([line for line in said.output if "broke off fetching" in line]), 1, said.output)
        rest = await self.fetch(link, Range="bytes=90000-")
        self.assertEqual((rest.status, await rest.read()), (206, data[90_000:]))

    async def test_an_address_is_for_one_app_only(self):
        self.publish()
        url = (await self.check(True))["app"]["url"]
        at_home = (await self.check())["app"]["url"]
        for far, link in ((True, url), (False, at_home)):
            with self.subTest(far=far):
                bare, signed = link.split("?")
                self.assertEqual((await self.fetch(bare, far)).status, 403, "only by the signed link: it has Puck's addresses in it")
                self.assertEqual((await self.fetch(f"{bare}?{signed[:-3]}abc", far)).status, 403)
                self.assertEqual((await self.fetch(link, far, Range="bytes=5-")).status, 206)
        bad = at_home.replace("t=", "x=")
        self.publish(b"<html>")
        self.assertEqual((await self.fetch(bad)).status, 403, "nor does anybody learn whether there is one")
        self.publish(version="1.12.9")
        self.assertEqual((await self.fetch(url, True, Range="bytes=100-")).status, 404, "never the rest of another one")
        self.assertEqual((await self.fetch("/puck/watch/../puck-watch.apk")).status, 404)

    async def test_the_background_check_is_told_to_hold_it_while_an_arm_moves(self):
        self.publish()
        asked = []

        async def running(within_s=0.6, kinds=None):
            asked.append(kinds)
            return ["Jacques"]
        with mock.patch.object(freeze, "running", running):
            self.assertEqual((await self.check(True, alerts=True))["app"]["hold"], "Jacques is running")
            self.assertNotIn("hold", (await self.check(True))["app"], "nobody waits for a robot before a conversation")
            self.assertNotIn("hold", (await self.check(True, ahead=True))["app"], "nor for one that may never come")
            self.assertEqual((await self.check(True, update=True))["app"]["hold"], "Jacques is running", "asked for the update alone")
        self.assertEqual(asked, 2 * [frozenset({"opentrons"})], "a print doesn't hold it")
        with mock.patch.object(freeze, "running", side_effect=OSError("no machines file")):
            self.assertNotIn("hold", (await self.check(True, alerts=True))["app"])


class InAConversation(quick.Case):
    setUp, publish = Published.setUp, Published.publish

    async def talk(self, text="What time is it?", **says) -> Session:
        ctx = FakeCtx(text=text)
        ctx.watches = watchapp.Watches()
        ctx.watch_apps = {WATCH: "1.12.0"}
        ctx.devices = {}
        ctx.describe_firmware = types.MethodType(Context.describe_firmware, ctx)
        ctx.describe_updates = types.MethodType(Context.describe_updates, ctx)
        ctx.watches.heard(WATCH, {"version": "1.12.0", "code": 39, "updates": {"can": True, "android": 37, "signer": SIGNER, **says}})
        s = Session(FakeWS(), ctx, WATCH, own_key=True)
        s.body = bodies.Body(kind="watch", model="Pixel Watch 4")
        s.listening = True
        self.addAsyncCleanup(s.cancel)
        return s

    @staticmethod
    def told(s) -> list[dict]:
        return [{k: v for k, v in o.items() if k not in ("type", "session_id")} for _, k, o in s.ws.sent if k == "json" and o["type"] == "update"]

    async def say(self, s, endpoint_s=0.55):
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=endpoint_s))
        await asyncio.wait_for(s.task, 60)

    async def test_it_goes_in_after_a_moment_in_which_nobody_speaks(self):
        s, began = await self.talk(), time.monotonic()
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        await asyncio.sleep(updating.QUIET_S - 0.3)
        self.assertEqual(self.told(s), [])
        await asyncio.sleep(0.5)
        self.assertEqual(self.told(s), [{"say": "go"}])
        self.assertLess(time.monotonic() - began, 4)
        await s.handle_text('{"type": "update", "state": "going", "version": "1.13.0"}')

    async def test_whoever_begins_to_talk_is_heard_first(self):
        s = await self.talk()
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        await asyncio.sleep(1.0)
        s.endpointer.in_speech = True
        await asyncio.sleep(0.2)
        self.assertEqual(self.told(s), [{"say": "wait", "why": "they are talking"}])
        await asyncio.sleep(5)
        self.assertEqual(len(self.told(s)), 1, "not again by itself: the watch asks when Puck is left alone")

    async def test_while_it_is_still_coming_it_waits_for_all_of_it(self):
        s, began = await self.talk(), time.monotonic()
        await s.handle_text('{"type": "update", "state": "coming", "version": "1.13.0"}')
        await asyncio.sleep(updating.QUIET_S + 2)
        self.assertEqual(self.told(s), [], "nobody has said anything, but it isn't there yet")
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        await asyncio.sleep(0.3)
        self.assertEqual(self.told(s), [{"say": "go"}], "at once: the quiet moment was long ago")
        # Somebody who talks while it comes is heard first, and at once.
        s = await self.talk()
        await s.handle_text('{"type": "update", "state": "coming", "version": "1.13.0"}')
        await asyncio.sleep(1)
        s.endpointer.in_speech = True
        await asyncio.sleep(0.2)
        self.assertEqual(self.told(s), [{"say": "wait", "why": "they are talking"}])
        # Slow to come: the watch takes it off the screen, and nothing more is said of it.
        s = await self.talk()
        await s.handle_text('{"type": "update", "state": "coming", "version": "1.13.0"}')
        await asyncio.sleep(1)
        await s.handle_text('{"type": "update", "state": "not yet", "version": "1.13.0"}')
        await asyncio.sleep(5)
        self.assertEqual(self.told(s), [])
        self.assertNotEqual(getattr(s.command_for("No."), "kind", ""), "update_later")
        # The conversation ends while it comes: so does the waiting.
        s = await self.talk()
        await s.handle_text('{"type": "update", "state": "coming", "version": "1.13.0"}')
        turn = s._update_turn
        s.ws.closed = True
        await asyncio.sleep(1)
        self.assertTrue(turn.done())
        self.assertLess(time.monotonic() - began, 60)

    async def test_nor_while_something_is_going_on(self):
        entry = types.SimpleNamespace(over=False)
        for why, going_on in (("they are being answered", lambda s: setattr(s, "busy", True)),
                              ("they are talking", lambda s: setattr(s, "_carry", np.zeros(1600, np.float32))),   # (the first half of a sentence)
                              ("something is being recorded", lambda s: setattr(s, "_dictation", entry)),
                              ("an alarm or an alert", lambda s: setattr(s, "_alarm_session", True)),
                              ("something is being done on a machine", lambda s: setattr(s, "_act", object())),
                              ("Puck has asked something", lambda s: setattr(s, "_timer_ask", ("gel", time.monotonic()))),
                              ("an alarm or an alert", lambda s: setattr(s, "_alerts_waiting", 1)),
                              ("something is being recorded", lambda s: setattr(s, "_training", "menu")),
                              ("a fix is being read", lambda s: setattr(s, "_fix_view_until", time.monotonic() + 60)),
                              ("they said something", lambda s: setattr(s, "_last_words", time.monotonic() + 0.01))):
            with self.subTest(why):
                s = await self.talk()
                await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
                await asyncio.sleep(0.2)
                going_on(s)
                await asyncio.sleep(0.2)
                self.assertEqual(self.told(s), [{"say": "wait", "why": why}])
                s.busy, s._dictation, s._act = False, None, None

    async def test_nor_while_an_arm_moves(self):
        s = await self.talk()

        async def running(within_s=0.6, kinds=None):
            return ["Jacques"]
        with mock.patch.object(freeze, "running", running):
            await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
            await asyncio.sleep(0.2)
            self.assertEqual(self.told(s), [{"say": "wait", "why": "Jacques is running"}], "at once: it isn't announced for nothing")
            await asyncio.sleep(4)
        self.assertEqual(len(self.told(s)), 1)

    @staticmethod
    def arm(after_s, runs=lambda: True):
        """A robot that takes so long to answer."""
        async def running(within_s=0.6, kinds=None):
            running.asked += 1
            await asyncio.sleep(min(after_s, within_s))
            return ["Jacques"] if after_s <= within_s and runs() else []
        running.asked = 0
        return mock.patch.object(freeze, "running", running)

    async def test_an_arm_that_is_slow_to_say_so_moves_all_the_same(self):
        for after_s, comes in ((1.5, {"say": "wait", "why": "Jacques is running"}), (2.4, {"say": "wait", "why": "Jacques is running"}),
                               (60, {"say": "go"})):   # (one that says nothing is switched off: nobody waits for it)
            with self.subTest(after_s), self.arm(after_s):
                s, began = await self.talk(), time.monotonic()
                await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
                while not self.told(s):
                    await asyncio.sleep(0.05)
                self.assertEqual(self.told(s), [comes])
                self.assertLess(time.monotonic() - began, updating.QUIET_S + 0.5)

    async def test_while_it_is_fetched_the_arm_is_asked_again(self):
        began = time.monotonic()
        with self.arm(0.1, lambda: time.monotonic() - began > 5):
            s = await self.talk()
            await s.handle_text('{"type": "update", "state": "coming", "version": "1.13.0"}')
            await asyncio.sleep(12)
            self.assertEqual(self.told(s), [{"say": "wait", "why": "Jacques is running"}], "it began in the middle of it")
        with self.arm(60):   # (switched off: once it is all here nobody waits for its answer again)
            s = await self.talk()
            await s.handle_text('{"type": "update", "state": "coming", "version": "1.13.0"}')
            await asyncio.sleep(6)
            await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
            await asyncio.sleep(0.2)
            self.assertEqual(self.told(s), [{"say": "go"}])
            self.assertGreater(freeze.running.asked, 1)

    async def test_somebody_who_begins_to_talk_while_the_arm_is_asked_is_heard_first(self):
        async def not_now(within_s=2.5):   # (it takes a little longer than that)
            await asyncio.sleep(updating.QUIET_S + 0.6)
            s.endpointer.in_speech = True
            return ""
        s = await self.talk()
        with mock.patch.object(watchapp, "not_now", not_now):
            await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
            await asyncio.sleep(5)
        self.assertEqual(self.told(s), [{"say": "wait", "why": "they are talking"}])

    async def test_gone_in_that_very_moment(self):
        for coming in ("go", "wait"):
            with self.subTest(coming):
                s = await self.talk()
                s.send_json = mock.AsyncMock(side_effect=ConnectionResetError("Cannot write to closing transport"))
                await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
                turn, s.busy = s._update_turn, coming == "wait"
                await asyncio.sleep(4)
                self.assertTrue(turn.done())
                self.assertIsNone(turn.exception())
                s.send_json.assert_awaited_once()
                s.busy = False

    async def test_asked_twice_it_is_answered_once(self):
        s = await self.talk()
        for _ in range(3):
            await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
            await asyncio.sleep(0.4)
        await asyncio.sleep(5)
        self.assertEqual(self.told(s), [{"say": "go"}])

    async def test_tapped_away_or_gone_nothing_more_is_said(self):
        for then in ('{"type": "update", "state": "later"}', '{"type": "update", "state": "going"}', None):
            s = await self.talk()
            await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
            await asyncio.sleep(1)
            if then is None:
                s.ws.closed = True
            else:
                await s.handle_text(then)
            await asyncio.sleep(5)
            self.assertEqual(self.told(s), [], then)

    async def test_odd_messages(self):
        s = await self.talk()
        for odd in ('{"type": "update"}', '{"type": "update", "state": 5, "version": [1]}', '{"type": "update", "state": "ready?", "why": {"a": 1}}',
                    '{"type": "update", "state": ["ready"], "version": null}'):
            await s.handle_text(odd)
        self.assertEqual(self.told(s), [])

    async def test_not_now_is_done_without_a_word_and_puck_listens(self):
        s = await self.talk("Not now.")
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        await asyncio.sleep(0.5)
        await self.say(s)
        self.assertEqual(self.told(s)[-1], {"say": "later"})
        self.assertNotIn("audio", s.ws.kinds())
        stop = [o for _, k, o in s.ws.sent if k == "json" and o["type"] == "tts" and o["state"] == "stop"]
        self.assertEqual([o.get("listening") for o in stop], [True], "they need Puck now: its microphone stays on")

    async def test_what_they_say_with_it_is_done_too(self):
        s = await self.talk("I need you now. What time is it?")
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        await self.say(s)
        self.assertIn({"say": "later"}, self.told(s))
        self.assertIn("audio", s.ws.kinds())
        stop = [o for _, k, o in s.ws.sent if k == "json" and o["type"] == "tts" and o["state"] == "stop"]
        self.assertEqual([o.get("listening") for o in stop], [None], "that was what they needed: the microphone goes off as ever")
        s = await self.talk("Not now. What's EDTA?")
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        self.assertIsNone(s.command_for("Not now. What's EDTA?"), "a question for the model")

    def kinds(self, s, text) -> list[str]:
        return [c.kind for c in commands.parts(s.command_for(text))]

    async def test_an_order_is_no_answer_to_it(self):
        """"Okay, set a timer for five minutes" put the update in, and set none (a review, 2026-12-26). And "No, in London" was
        a no to the update."""
        s = await self.talk()
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        for text, kinds in (("Okay, set a timer for five minutes.", ["timer_set"]), ("Yes, what time is it?", ["time"]), ("No, in London.", []),
                            ("Sure. Set a timer for five minutes.", ["timer_set"]), ("Never mind. How do I make TAE?", []),
                            ("Remind me in ten minutes.", ["timer_set"]), ("Not now, set a timer for five minutes.", ["update_later", "timer_set"]),
                            ("Remind me tomorrow.", ["update_later"]), ("Okay, do it later.", ["update_later"]), ("Okay.", ["update_now"])):
            with self.subTest(text):
                self.assertEqual(self.kinds(s, text), kinds)

    async def test_a_stop_is_for_whatever_runs(self):
        """The warning that a machine still runs was lost with it, or "Okay, stop." began the update."""
        s = await self.talk()
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        for text in ("Stop.", "Okay, stop.", "Cancel.", "Never mind.", "Stop it.", "No, stop!"):
            with self.subTest(text):
                self.assertEqual(self.kinds(s, text), ["stop"])
        self.assertNotIn("update_later", self.kinds(s, "Stop. What time is it?"))
        s = await self.talk("Stop.")
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        with mock.patch.object(s, "_after_a_stop", mock.AsyncMock(return_value="Jacques is still running.")) as after:
            s.endpointer.in_speech = True   # (they talk ...)
            await asyncio.sleep(0.2)
            s.endpointer.in_speech = False
            await self.say(s)
        after.assert_awaited()
        self.assertIn("Jacques is still running.", " ".join(o.get("text", "") for _, k, o in s.ws.sent if k == "json" and o["type"] == "tts"))
        self.assertEqual(self.told(s), [{"say": "wait", "why": "they are talking"}], "and the update waits, now that something was said")

    async def test_the_answer_to_something_else_that_is_open(self):
        from puck_server.session import READ_BACK_REST

        def asked(s, words):
            s.conversation.last_said, s.conversation.spoke_at = words, time.monotonic() - 40   # (before this wake)

        def read_back(s):
            asked(s, "Entry of today. " + READ_BACK_REST)
            s.conversation.entry_left = ["The rest of it."]
        for what, begins in (("a protocol", lambda s: setattr(s, "_open_protocol", lambda: (object(), object()))),
                             ("the model asked", lambda s: asked(s, "Did you autoclave the medium?")), ("an entry that is read out", read_back),
                             ("a timer rings", lambda s: setattr(s, "_ringing_at_wake", True)),
                             ("a timer's own conversation", lambda s: setattr(s, "_alarm_session", True)),
                             ("the microphone is measured", lambda s: setattr(s, "_mic_check", object())),
                             ("words are recorded", lambda s: setattr(s, "_training", "menu")),
                             ("a lab entry", lambda s: setattr(s, "_dictation", types.SimpleNamespace(over=False)))):
            with self.subTest(what):
                s = await self.talk()
                await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
                self.assertIsNotNone(s._says_of_the_update("Yes, go on."))
                begins(s)
                for text in ("Yes, go on.", "Okay.", "No.", "Later.", "Tomorrow."):
                    self.assertIsNone(s._says_of_the_update(text), text)
                s._dictation = s._mic_check = None

    async def test_one_word_is_enough(self):
        """What a recognizer hears in noise, "Okay." too, is dropped where it answers nothing."""
        from puck_server import speech
        for word, comes in (("Okay.", [{"say": "now"}]), ("Thanks.", [{"say": "wait", "why": "they are talking"}, {"say": "go"}])):
            with self.subTest(word):
                self.publish()
                s = await self.talk()
                s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, keep_all=False, w=word: speech._filtered(w, keep_all))
                await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
                await asyncio.sleep(0.5)
                s.endpointer.in_speech = True
                await asyncio.sleep(0.2)
                s.endpointer.in_speech = False
                await self.say(s)
                self.assertEqual([t for t in self.told(s) if t["say"] != "wait"], [t for t in comes if t["say"] == "now"])

    async def test_a_bare_no_is_about_it_only_right_behind_it(self):
        s = await self.talk("What time is it?")
        self.assertIsNone(s.command_for("Not now."), "nothing was said of an update")
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        self.assertEqual(s.command_for("Not now.").kind, "update_later")
        self.assertEqual(s.command_for("Okay.").kind, "update_now")
        self.assertEqual(s.command_for("What time is it?").kind, "time")
        await self.say(s)
        self.assertNotEqual(getattr(s.command_for("Okay."), "kind", ""), "update_now", "an okay to the time of day")
        self.assertNotEqual(getattr(s.command_for("No."), "kind", ""), "update_later")
        await s.handle_text('{"type": "update", "state": "ready", "version": "1.13.0"}')
        s._timer_ask = ("gel", time.monotonic())
        self.assertNotEqual(getattr(s.command_for("No."), "kind", ""), "update_later", "Puck has asked something else since")
        s._timer_ask = None
        await asyncio.sleep(updating.SPOKEN_OF_S + 1)
        self.assertNotEqual(getattr(s.command_for("No."), "kind", ""), "update_later")

    async def test_download_latest_right_after_puck_has_told_of_it(self):
        """"A newer one, 1.8.0, is out." "Download latest." "I can't download updates myself." (2026-12-24 17:17)"""
        self.publish()
        for asked in ("What version are you running?", "Any new updates for you to download?"):
            with self.subTest(asked):
                s = await self.talk(asked)
                self.assertIsNone(s.command_for("Download latest."), "nothing was said of one")
                await self.say(s)
                for text, kind in (("Download latest.", "update_now"), ("Okay, install it.", "update_now"), ("Do it tonight.", "update_later")):
                    self.assertEqual(getattr(s.command_for(text), "kind", ""), kind, text)
                for text in ("Okay.", "No.", "Go on.", "Thanks."):   # (nobody has asked them)
                    self.assertFalse(getattr(s.command_for(text), "kind", "").startswith("update_"), text)
                s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, keep_all=False: "Download latest.")
                await self.say(s)
                self.assertEqual(self.told(s), [{"say": "now"}])
                s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, keep_all=False: "What time is it?")
                await self.say(s)
                self.assertIsNone(s.command_for("Download latest."), "after something else it may be anything's")
        s = await self.talk("What version are you running?")
        await self.say(s)
        await asyncio.sleep(updating.SPOKEN_OF_S + 1)
        self.assertIsNone(s.command_for("Download latest."))
        s = await self.talk("What version are you running?")
        s.ctx.watch_apps[WATCH] = "1.13.0"
        s.ctx.watches.heard(WATCH, {"version": "1.13.0", "code": 40, "updates": {"can": True, "android": 37, "signer": SIGNER}})
        await self.say(s)
        self.assertIsNone(s.command_for("Download latest."), "it has the newest")

    async def test_put_off_until_a_time(self):
        self.publish()
        s = await self.talk("Update tomorrow at eight.")
        await self.say(s)
        at = datetime.fromtimestamp(self.told(s)[-1]["at"])
        self.assertEqual((at.date(), at.hour, at.minute), (date.today() + timedelta(days=1), 8, 0))
        self.assertIn("audio", s.ws.kinds())
        # (and asked about it right after that, it says so, though the watch hasn't asked for updates since)
        self.assertEqual(s.ctx.watches.get(WATCH).put_off, self.told(s)[-1]["at"])
        self.assertIn("goes in tomorrow at 8 AM, or later,", Context.describe_updates(s.ctx, WATCH))

    async def test_not_then(self):
        """"Don't update tonight." was answered with "I'll update tonight"."""
        self.publish()
        s = await self.talk("Don't update tomorrow.")
        await self.say(s)
        at = datetime.fromtimestamp(self.told(s)[-1]["at"])
        self.assertEqual((at.date(), at.hour), (date.today() + timedelta(days=2), update_words.MORNING))
        said = " ".join(o.get("text", "") for _, k, o in s.ws.sent if k == "json" and o["type"] == "tts")
        self.assertIn("Okay, not tomorrow. I'll update on", said)
        s = await self.talk()
        [line] = await self.lines(s, commands.Command("update_later", text="in ten days"))
        self.assertIn("I can't put it off for longer than a week.", line)
        self.assertLess(self.told(s)[-1]["at"], time.time() + 7 * 24 * 3600)

    async def lines(self, s, cmd) -> list[str]:
        return [line async for line in s._about_the_update(commands.Command(cmd) if isinstance(cmd, str) else cmd)]

    async def test_asked_for_it_goes_in_after_puck_has_said_so(self):
        self.publish()
        s = await self.talk("Update yourself.")
        await self.say(s)
        self.assertEqual(self.told(s), [{"say": "now"}])
        at = {o["type"] + o.get("state", ""): when for when, k, o in s.ws.sent if k == "json"}
        self.assertGreaterEqual(at["update"], at["ttssentence_start"] + 0.12, "not in the middle of its own words")   # (FakeCtx: 0.12 s of them)
        self.assertEqual(await self.lines(s, "update_now"), ["Updating my watch app to 1.13.0. Back in a few seconds."])

    async def test_asked_for_with_an_arm_that_is_slow_to_say_that_it_moves(self):
        self.publish()
        s = await self.talk("Update yourself.")
        began = time.monotonic()
        with self.arm(1.5):
            lines = [(line, time.monotonic() - began) async for line in s._about_the_update(commands.Command("update_now"))]
        self.assertEqual([line[:32] for line, _ in lines], ["Updating my watch app to 1.13.0.", "Not while Jacques is running: I'"])
        self.assertLess(lines[0][1], 1, "nobody waits for that in silence")
        self.assertEqual(self.told(s), [])

    async def test_asked_for_when_it_cannot_be(self):
        s = await self.talk()
        self.assertIn("None that I know of.", (await self.lines(s, "update_now"))[0].replace("There's one for your watch", "None that I know of."))
        self.assertEqual(await self.lines(s, "update_later"), ["There's no update waiting."])
        self.publish()
        for cmd in ("update_now", "update_later", commands.Command("update_later", text="tonight")):   # (no promise that it can't keep)
            s = await self.talk(can=False)
            self.assertIn("installed from your computer this once, with Wireless debugging on", (await self.lines(s, cmd))[0])
            self.assertEqual(self.told(s), [])
        s = await self.talk(signer="ab" * 32)
        self.assertIn("another key", (await self.lines(s, "update_now"))[0])
        s = await self.talk()
        s.own_key = False
        self.assertEqual(await self.lines(s, "update_now"), ["I only do that for your own watch."])
        with mock.patch.object(watchapp, "not_now", mock.AsyncMock(return_value="Jacques is running")):
            s.own_key = True
            self.assertIn("Not while Jacques is running", (await self.lines(s, "update_now"))[0])
        self.assertEqual(self.told(s), [])
        s.body = bodies.Body()
        self.assertIn("I'm Puck", (await self.lines(s, "update_now"))[0], "the puck on the bench: as ever")

    async def test_later_said_out_of_the_blue_is_answered(self):
        self.publish()
        s = await self.talk()
        [line] = await self.lines(s, "update_later")
        self.assertNotIsInstance(line, Quietly)
        self.assertEqual(self.told(s), [{"say": "later"}])


class HowItIsDescribed(Published):
    def ctx(self, version="1.12.0", code=39, **says):
        ctx = types.SimpleNamespace(watch_apps={WATCH: version}, devices={}, watches=watchapp.Watches())
        ctx.describe_firmware = types.MethodType(Context.describe_firmware, ctx)
        ctx.watches.heard(WATCH, {"version": version, "code": code, "updates": {"can": True, "android": 37, "signer": SIGNER, **says}})
        return ctx

    def test_it(self):
        with mock.patch.object(changelog, "latest", return_value=changelog.Release("9.1.0", date.today().isoformat(), "")):
            up = lambda **says: Context.describe_updates(self.ctx(**says), WATCH)   # noqa: E731
            version = lambda **says: Context.describe_firmware(self.ctx(**says), WATCH)   # noqa: E731
            self.assertIn("published from your computer first", up())
            self.assertEqual(up(version="1.13.0", code=40), "None that I know of. I'm Puck 9.1.0, from today, and your watch app is 1.13.0, the "
                                                            "newest. I look for one each time you wake me.")
            self.publish()
            self.assertEqual(up(), "There's one for your watch: its app is 1.12.0, and 1.13.0 goes in by itself when you aren't using me. "
                                   "Or say update now. I'm Puck 9.1.0, from today.")
            self.assertIn("It didn't go in last time: there's too little room.", up(trouble="there's too little room."))
            # Put off until a time: they were told "by itself when you aren't using me", and it was three days until then.
            at = datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).replace(hour=20)
            off = int(at.timestamp())
            self.assertIn("1.13.0 goes in tomorrow at 8 PM, or later, when you aren't using me. Or say update now. I'm Puck", up(not_before=off))
            self.assertTrue(version(not_before=off).endswith("A newer one, 1.13.0, goes in tomorrow at 8 PM, or later, when you aren't using me. Or say "
                                                             "update now."), version(not_before=off))
            for over in (int(time.time()) - 5, 0, -1, "tomorrow", True, 2 ** 40, None):
                self.assertEqual(up(not_before=over), up(), over)
            self.assertIn("It has to be installed from your computer this once, with Wireless debugging on.", up(can=False))
            self.assertIn("another key", up(signer="ab" * 32))
            self.assertEqual(version(), "I'm Puck 9.1.0, and your watch app is version 1.12.0. A newer one, 1.13.0, goes in by itself when you "
                                        "aren't using me. Or say update now.")
            self.assertEqual(version(version="1.13.0", code=40), "I'm Puck 9.1.0, and your watch app is version 1.13.0.")
            self.assertIn("it has to be installed from your computer this once", version(can=False))
            self.assertIn("1.13.0, is out, but it's signed with another key than the app on it, and Android doesn't take that.", version(signer="ab" * 32))
            self.assertNotIn("your computer", version(signer="ab" * 32), "installing it from there wouldn't help")


class PublishingIt(Published):
    """tools/watch-publish, where the server is: python -m puck_server.watchapp"""

    def run_it(self, what, data=b""):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(data))), redirect_stdout(out), redirect_stderr(err), \
                mock.patch.object(watchapp, "_here", return_value=HOST):
            code = watchapp.main([what] if isinstance(what, str) else what)
        return code, (out.getvalue() + err.getvalue()).strip()

    def test_it_is_looked_over_first(self):
        old = small_apk.make(version="1.12.0", code=39)
        self.assertEqual(self.run_it("publish", old)[0], 0)
        for bad, why in ((b"", "whole Android app"), (b"<html>", "whole Android app"), (old[:-300], "whole Android app"),
                         (small_apk.make(package="com.example.other"), "it is com.example.other"),
                         (small_apk.make(target=34), "from 35 on"), (small_apk.make(certificates=(small_apk.OTHER,)), "another key than 1.12.0")):
            code, said = self.run_it("publish", bad)
            self.assertEqual(code, 1, said)
            self.assertIn(why, said)
            self.assertEqual(watchapp.published().version, "1.12.0")
        self.assertEqual([p.name for p in self.apk.parent.iterdir()], ["puck-watch.apk"])

    def test_never_one_that_would_look_for_another_puck(self):
        """Put in, it couldn't be reached any more: no update would ever bring that watch back."""
        code, said = self.run_it("publish", small_apk.make(looks=("192.0.2.7:8000", "https://10.0.2.2:8443")))
        self.assertEqual((code, watchapp.published()), (1, None), said)
        self.assertIn(f"built for the Puck at https://10.0.2.2:8443, and this one is at {HOST}", said)
        code, said = self.run_it("publish", small_apk.make(looks=("192.0.2.7:8000", f"https://{HOST.upper()}/")))
        self.assertEqual((code, "no address" in said), (0, False), said)
        self.assertIn(f"It looks for Puck at 192.0.2.7:8000 and https://{HOST.upper()}/.", self.run_it("status")[1])
        # GitHub's: for a watch that was told the address itself. Whether this one was, it knows (Setup.astray), and nobody here.
        code, said = self.run_it("publish", small_apk.make(looks=("", "")))
        self.assertEqual((code, "It has no address of any Puck in it" in said), (0, True), said)
        self.assertIn("It looks for Puck at no address.", self.run_it("status")[1])
        with mock.patch.dict("os.environ", {"PUCK_AWAY_HOST": "puck.example.org."}):
            self.assertEqual(watchapp._here(), "puck.example.org")

    def test_nor_one_for_a_virtual_watch(self):
        """A trial's version is a newer one of the same code, and looks for its Puck on the computer that it runs on."""
        trial = small_apk.make(version="1.13.0.44", code=44, looks=("", ""))
        code, said = self.run_it("publish", trial)
        self.assertEqual((code, watchapp.published()), (1, None), said)
        self.assertIn("1.13.0.44 is a version for trying things out", said)
        self.assertEqual(watchapp.publish(trial, watchapp.VIRTUAL).version, "1.13.0.44")

    def test_an_older_one_over_a_newer_one(self):
        self.run_it("publish", small_apk.make(version="1.13.0", code=40))
        code, said = self.run_it("publish", small_apk.make(version="1.12.0", code=39))
        self.assertEqual(code, 0)
        self.assertIn("It is older than 1.13.0 (40), which was published until now: a watch that has that one keeps it.", said)
        self.assertNotIn("older than", self.run_it("publish", small_apk.make(version="1.13.0", code=40))[1])

    def test_published_seen_and_taken_back(self):
        self.apk.parent.rmdir()   # (the first ever)
        self.assertEqual(self.run_it("status"), (0, "No watch app is published."))
        data = small_apk.make()
        code, said = self.run_it("publish", data)
        self.assertEqual((code, self.apk.read_bytes()), (0, data))
        self.assertIn("The watch app 1.13.0 (40) is published", said)
        self.assertIn("gets it when it next asks", said)
        self.assertIn(hashlib.sha256(data).hexdigest(), self.run_it("status")[1])
        self.assertIn("goes with 1.13.0", self.run_it("publish", small_apk.make(version="1.14.0", code=41))[1])
        self.assertEqual(self.run_it("withdraw")[0], 0)
        self.assertEqual(self.run_it("withdraw")[0], 0)
        self.assertIsNone(watchapp.published())
        self.assertEqual([self.run_it(odd)[0] for odd in ("", "remove", ["publish", "x"], [])], [2, 2, 2, 2])


class OnTheDashboard(Published):
    def test_what_each_watch_has_and_what_waits(self):
        from puck_server import dash
        ctx = types.SimpleNamespace(watches=watchapp.Watches())
        ctx.watches.heard(WATCH, {"version": "1.12.0", "code": 39, "updates": {"can": True, "signer": SIGNER, "has": 40}})
        self.assertEqual(dash._watch_app(ctx), {"published": "", "wrong": "", "ahead_of_this_server": False, "watches": [
            {"app": "1.12.0", "update": "", "why_not": "", "when": "by itself", "fetched": False, "trouble": ""}]})
        self.publish()
        self.assertEqual(dash._watch_app(ctx)["watches"], [{"app": "1.12.0", "update": "1.13.0", "why_not": "", "when": "by itself", "fetched": True,
                                                            "trouble": ""}])
        ctx.watches.get(WATCH).put_off = int(datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).replace(hour=9).timestamp())
        self.assertEqual(dash._watch_app(ctx)["watches"][0]["when"], "tomorrow at 9 AM, or later,")
        self.publish(version="2.0.0")
        self.assertEqual((dash._watch_app(ctx)["published"], dash._watch_app(ctx)["ahead_of_this_server"]), ("2.0.0", True))
        self.publish(b"<html>")
        self.assertIn("whole Android app", dash._watch_app(ctx)["wrong"])
        self.assertEqual(dash._watch_app(types.SimpleNamespace())["watches"], [])


if __name__ == "__main__":
    unittest.main()
