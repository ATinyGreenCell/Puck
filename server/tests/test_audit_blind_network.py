"""What an audit done without a look at the ones before it found in who can reach Puck, and what they can then do
(2026-12-22): one class a finding, said as what must hold."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import aiohttp
import zeroconf
from aiohttp import WSMsgType, web

from puck_server import announce
from puck_server import app as app_mod
from puck_server import away as away_mod
from puck_server import homenet, location, privlog
from puck_server.dash import auth

import quick
import test_audit_net
import test_dash
from test_audit_net import WATCH, WATCH_HELLO, WATCH_KEY, FakeSession, Listeners
from test_away import HOST, KEY, new_away
from test_updates import NEW, NEW_BYTE, OLD, PUCK

PUCK_HELLO = {"application": {"version": "2.6.0", "elf_sha256": OLD}, "board": {"type": "puck-os"}}
WISH = "5ea1ed5ea1ed"   # how the nonce of a watch app that works its token out itself begins (the app has it too)


class Network(Listeners):
    """The server's listeners, asked from other machines too: 127.0.0.2 and up, which aren't "this machine" to Puck."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.heard = []

        async def handle_text(session, raw):
            self.heard.append(raw)
        self.enterContext(mock.patch.object(FakeSession, "handle_text", handle_text))

    async def machine(self, address: str) -> aiohttp.ClientSession:
        http = aiohttp.ClientSession(connector=aiohttp.TCPConnector(local_addr=(address, 0)))
        self.addAsyncCleanup(http.close)
        return http

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.lan.server.port}{path}"

    async def check(self, http, device: str = WATCH, body=None, **headers) -> tuple[int, dict]:
        async with http.post(self.url("/xiaozhi/ota/"), json=WATCH_HELLO if body is None else body,
                             headers={"Device-Id": device, **headers}) as r:
            return r.status, await r.json()

    def proving(self, nonce: str, key: str = WATCH_KEY, device: str = WATCH) -> dict:
        return {"X-Puck-Nonce": nonce, "X-Puck-Proof": test_audit_net.OffHome.proof(nonce, device, key)}

    _asked = 0

    async def proved_token(self, http, device: str = WATCH, key: str = WATCH_KEY, body=None) -> str:
        """What the device itself gets at home, proving its key with a number of its own each time."""
        Network._asked += 1
        status, got = await self.check(http, device, body, **self.proving(f"{Network._asked:032x}", key, device))
        self.assertEqual(status, 200)
        return got["websocket"]["token"]

    async def hello(self, ws) -> None:
        """What a body says first in its channel: Puck has heard it when this is over."""
        heard = len(self.heard)
        await ws.send_str(json.dumps({"type": "hello"}))
        self.assertTrue(await self.until(lambda: len(self.heard) > heard))

    def restart(self) -> None:
        """Puck stops and starts again, with the same data folder: what it had only in memory is gone."""
        self.away = self.ctx.away = new_away(self.release.root / "away")

    async def unproven_token(self, http, device: str = WATCH) -> str:
        """What anyone at home gets by saying a paired device's Device-Id."""
        status, got = await self.check(http, device)
        self.assertEqual(status, 200)
        return got["websocket"]["token"]

    async def open(self, http, token: str, device: str = WATCH):
        """(the status, and the channel when it opened)"""
        try:
            return 101, await http.ws_connect(self.url("/xiaozhi/v1/"), headers=self.bearer(token, device))
        except aiohttp.WSServerHandshakeError as e:
            return e.status, None


class AVisitorsTokenStaysAtHome(Network):
    """At home a watch app too old to prove its key is let in by its Device-Id, which is on the air: anyone at home can
    be given that token, and it is the same for as long as the watch stays paired."""

    async def test_what_a_visitor_was_given_at_home_opens_nothing_in_a_cafe(self):
        visitor = await self.machine("127.0.0.2")
        token = await self.unproven_token(visitor)
        self.ctx.at_home = False
        self.assertEqual((await self.check(visitor))[0], 403)
        self.assertEqual((await self.open(visitor, self.ctx.settings.token, "someone"))[0], 403)
        self.assertEqual((await self.open(visitor, token))[0], 403, "the notebook, read to a stranger in a cafe")
        self.assertNotIn(WATCH, self.live())

    async def test_an_older_watch_app_goes_on_talking_at_home(self):
        watch = await self.machine("127.0.0.2")
        status, ws = await self.open(watch, await self.unproven_token(watch))
        self.assertEqual(status, 101)
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        # its connection is lost, and it is back before Puck has noticed
        again, ws2 = await self.open(watch, await self.unproven_token(watch))
        self.assertEqual(again, 101)
        self.assertIn((await asyncio.wait_for(ws.receive(), 3)).type, (WSMsgType.CLOSE, WSMsgType.CLOSED))
        await ws2.close()


class NobodyTakesTheWatchsPlace(Network):
    """A device that connects again ends its older connection. Anyone at home could be "the watch again", and so end the
    lab entry being dictated into it, as often as it came back."""

    async def on_the_wrist(self):
        ws = await self.lan.ws_connect("/xiaozhi/v1/", headers=self.bearer(self.away.lan_token(WATCH)))
        self.assertTrue(await self.until(lambda: WATCH in self.live() and self.live()[WATCH].own_key))
        return ws, self.live()[WATCH]

    async def test_a_stranger_at_home_who_says_its_id_is_refused_while_it_talks(self):
        stranger = await self.machine("127.0.0.66")
        token = await self.unproven_token(stranger)
        ws, session = await self.on_the_wrist()
        for _ in range(3):
            self.assertEqual((await self.open(stranger, token))[0], 409)
        await asyncio.sleep(0.1)
        self.assertIs(self.live().get(WATCH), session)
        self.assertFalse(session.ended)
        await ws.close()

    async def test_nor_while_it_talks_from_away(self):
        stranger = await self.machine("127.0.0.66")
        token = await self.unproven_token(stranger)
        ws = await self.public.ws_connect(
            "/xiaozhi/v1/", headers={**self.bearer(self.away.voice_token(WATCH)), "Host": HOST})
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        session = self.live()[WATCH]
        self.assertEqual((await self.open(stranger, token))[0], 409)
        self.assertFalse(session.ended)
        await ws.close()

    async def test_nor_when_both_come_in_at_the_same_moment(self):
        stranger = await self.machine("127.0.0.66")
        token = await self.unproven_token(stranger)
        held, go, prepare = asyncio.Event(), asyncio.Event(), web.WebSocketResponse.prepare

        async def slowly(ws, request):
            if request.remote == "127.0.0.66":
                held.set()
                await go.wait()
            return await prepare(ws, request)
        with mock.patch.object(web.WebSocketResponse, "prepare", slowly):
            coming = asyncio.create_task(self.open(stranger, token))
            await asyncio.wait_for(held.wait(), 3)       # (let in, and its channel not open yet)
            ws, session = await self.on_the_wrist()
            go.set()
            _, other = await asyncio.wait_for(coming, 3)
            msg = await asyncio.wait_for(other.receive(), 3)
        self.assertEqual((msg.type, msg.data), (WSMsgType.CLOSE, 4003))
        self.assertIs(self.live().get(WATCH), session)
        self.assertFalse(session.ended)
        await ws.close()

    async def test_the_watch_itself_takes_its_place_back_from_anyone(self):
        stranger = await self.machine("127.0.0.66")
        status, ws = await self.open(stranger, await self.unproven_token(stranger))
        self.assertEqual(status, 101)
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        in_its_place = self.live()[WATCH]
        mine, session = await self.on_the_wrist()
        self.assertTrue(await self.until(lambda: in_its_place.ended))
        back, second = await self.on_the_wrist()         # (and its own older connection, as before)
        self.assertTrue(await self.until(lambda: session.ended))
        self.assertIsNot(second, session)
        for one in (ws, mine, back):
            await one.close()

    async def test_nor_keeps_it_out_by_holding_as_many_as_it_may_have(self):
        done = asyncio.Event()
        self.addCleanup(done.set)

        class Stuck(FakeSession):   # (as one whose answers nobody reads: it stays, though another took its place)
            async def handle_text(self, raw):
                await done.wait()
        stranger = await self.machine("127.0.0.66")
        token, held = await self.unproven_token(stranger), []
        with mock.patch.object(app_mod, "Session", Stuck):
            for _ in range(app_mod.MAX_CHANNELS_PER_DEVICE + 1):
                status, ws = await self.open(stranger, token)
                self.assertEqual(status, 101)
                held.append(ws)
                await ws.send_str(json.dumps({"type": "hello"}))
                await asyncio.sleep(0.05)
            self.assertEqual((await self.open(stranger, token))[0], 503, "more than a device may have")
        ws, _ = await self.on_the_wrist()
        done.set()
        for one in (ws, *held):
            await one.close()


class TheOneTheWatchAskedForLast(Network):
    """From app 1.13.0 on a tap opens its channel over the way that was got ready for it, and if that doesn't answer soon,
    another one over a way of its own. What was sent for the first can still come in after the second: it was taken for the
    watch being back, and ended the conversation that had begun, a few seconds into it and without a word. (An audit,
    2026-12-27.) So the app numbers what it asks for."""

    RUN = "9f3a7c21"

    async def asks(self, tried: str | None, http=None, token: str | None = None):
        headers = self.bearer(token or self.away.voice_token(WATCH)) | ({} if tried is None else {"X-Puck-Try": tried})
        if http is not None:
            return await http.ws_connect(self.url("/xiaozhi/v1/"), headers=headers)
        return await self.public.ws_connect("/xiaozhi/v1/", headers=headers | {"Host": HOST})

    async def goes_on(self, ws, session) -> None:
        """Its conversation is the watch's, and nobody has closed it."""
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(ws.receive(), 0.3)
        self.assertIs(self.live().get(WATCH), session)
        self.assertFalse(session.ended)

    async def closed(self, ws, code: int) -> None:
        msg = await asyncio.wait_for(ws.receive(), 3)
        self.assertEqual((msg.type, msg.data), (WSMsgType.CLOSE, code))

    async def test_one_given_up_that_comes_in_late_ends_nothing(self):
        talks = await self.asks(f"{self.RUN}.2")
        await self.hello(talks)
        session = self.live()[WATCH]
        late = await self.asks(f"{self.RUN}.1")
        await self.closed(late, 4004)
        await self.goes_on(talks, session)
        self.assertEqual(len(app_mod._open_channels(self.ctx)), 1, "and it takes no room")
        for ws in (talks, late):
            await ws.close()

    async def test_nor_before_the_other_has_said_hello(self):
        talks = await self.asks(f"{self.RUN}.2")
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        session = self.live()[WATCH]
        late = await self.asks(f"{self.RUN}.1")
        await self.closed(late, 4004)
        await self.hello(talks)
        await self.goes_on(talks, session)
        for ws in (talks, late):
            await ws.close()

    async def test_nor_at_home(self):
        watch = await self.machine("127.0.0.3")
        first, second = await self.proved_token(watch, body={**WATCH_HELLO, "ahead": True}), await self.proved_token(watch)
        talks = await self.asks(f"{self.RUN}.2", watch, second)
        await self.hello(talks)
        session = self.live()[WATCH]
        late = await self.asks(f"{self.RUN}.1", watch, first)
        await self.closed(late, 4004)
        await self.goes_on(talks, session)
        for ws in (talks, late):
            await ws.close()

    async def test_whichever_comes_through_first_while_the_voice_is_being_loaded(self):
        """Puck has just restarted: both wait for its voice, each looking every 50 ms."""
        for first, second in ((1, 2), (2, 1)):
            self.ctx.voice_ready = False
            asked = [asyncio.create_task(self.asks(f"{self.RUN}.{first}"))]
            await asyncio.sleep(0.02)
            asked.append(asyncio.create_task(self.asks(f"{self.RUN}.{second}")))
            await asyncio.sleep(0.1)
            self.ctx.voice_ready = True
            by_number = dict(zip((first, second), await asyncio.gather(*asked)))
            await self.hello(by_number[2])
            self.assertTrue(await self.until(lambda: self.live()[WATCH].tried == (self.RUN, 2)))
            await self.goes_on(by_number[2], self.live()[WATCH])
            for ws in by_number.values():
                await ws.close()
            self.assertTrue(await self.until(lambda: WATCH not in self.live()))

    async def test_the_watch_that_is_back_still_ends_its_older_connection(self):
        """The next tap; the same request, sent again because its answer never came; the app begun anew, which counts from
        one again; and an app that numbers nothing, or that a stranger has written."""
        at, before = None, None
        for tried in (f"{self.RUN}.7", f"{self.RUN}.8", f"{self.RUN}.8", "00c0ffee.1", None, f"{self.RUN}.1", "00c0ffee.0", "x" * 300, "9F3A7C21.1"):
            ws = await self.asks(tried)
            await self.hello(ws)
            self.assertTrue(await self.until(lambda: self.live().get(WATCH) not in (None, before)), tried)
            session = self.live()[WATCH]
            if before is not None:
                self.assertTrue(await self.until(lambda: before.ended), tried)
                await self.closed(at, 1000)
                await at.close()
            await self.goes_on(ws, session)
            at, before = ws, session
        await at.close()

    async def test_a_stranger_with_a_high_number_does_not_keep_the_watch_out(self):
        """The number crosses the Wi-Fi at home for all to read: only a channel that proved the watch's key has a say."""
        stranger = await self.machine("127.0.0.66")
        held = await self.asks(f"{self.RUN}.999999999", stranger, await self.unproven_token(stranger))
        await self.hello(held)
        in_its_place = self.live()[WATCH]
        talks = await self.asks(f"{self.RUN}.1")
        await self.hello(talks)
        self.assertTrue(await self.until(lambda: in_its_place.ended))
        await self.goes_on(talks, self.live()[WATCH])
        for ws in (held, talks):
            await ws.close()


class OneConversationsToken(Network):
    """At home a watch's token crosses the Wi-Fi in plain HTTP, in the answer to its config check and again as it opens
    its channel. It was the same until the watch was paired again: whoever listened to one conversation was that watch
    from then on, at home and off it. The watch asks before every conversation, so it gets one for each."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.watch, self.listener = await self.machine("127.0.0.3"), await self.machine("127.0.0.66")

    async def talks(self, token: str, http=None):
        status, ws = await self.open(http or self.watch, token)
        self.assertEqual(status, 101)
        self.assertTrue(await self.until(lambda: WATCH in self.live() and self.live()[WATCH].own_key))
        return ws

    async def refused_everywhere(self, token: str) -> None:
        for http in (self.listener, self.watch):
            self.assertEqual((await self.open(http, token))[0], 401)

    async def test_overheard_it_opens_nothing_once_the_watch_talks(self):
        token = await self.proved_token(self.watch)
        ws = await self.talks(token)
        self.assertEqual((await self.open(self.listener, token))[0], 401, "nor before the watch has said a word")
        await self.hello(ws)
        await self.refused_everywhere(token)
        await ws.close()
        await self.refused_everywhere(token)
        self.restart()
        self.ctx.at_home = False
        await self.refused_everywhere(token)

    async def test_a_listener_quicker_than_the_watch_does_not_get_in_either(self):
        token = await self.proved_token(self.watch)
        self.assertEqual((await self.open(self.listener, token))[0], 401)
        await (await self.talks(token)).close()

    async def test_the_lasting_one_overheard_before_opens_nothing_once_the_watch_has_asked(self):
        lasting = self.away.lan_token(WATCH)
        await self.proved_token(self.watch)
        await self.refused_everywhere(lasting)
        self.restart()
        await self.refused_everywhere(lasting)

    async def test_nor_once_it_has_asked_from_away(self):
        lasting = self.away.lan_token(WATCH)
        resp = await self.public.post("/xiaozhi/ota/", json=WATCH_HELLO,
                                      headers={"Device-Id": WATCH, "X-Puck-Key": WATCH_KEY, "Host": HOST})
        self.assertEqual((await resp.json())["websocket"]["token"], self.away.voice_token(WATCH), "https: as before")
        await self.refused_everywhere(lasting)

    async def test_a_proof_played_back_buys_none_however_much_later(self):
        proof = self.proving("0f" * 16)
        self.assertEqual((await self.check(self.watch, **proof))[0], 200)
        for i in range(300):   # (a few days of questions)
            nonce = f"{i + 1:032x}"
            self.assertTrue(self.away.proof_ok(WATCH, nonce, self.proving(nonce)["X-Puck-Proof"]))
        self.assertEqual((await self.check(self.listener, **proof))[0], 403)
        self.restart()
        self.assertEqual((await self.check(self.listener, **proof))[0], 403)
        self.assertEqual((self.release.root / "away" / "proofs_used").stat().st_mode & 0o777, 0o600)

    # what must stay as it was

    async def test_the_watch_as_the_last_server_left_it_talks_at_once_and_again(self):
        """The watch has the app it has, and the server is new: its key is in the file as the last server wrote it."""
        keys = self.release.root / "away" / "puck_keys.json"
        keys.write_text(json.dumps({WATCH: {"key": WATCH_KEY, "paired": "2026-12-15 10:00:00"}}))
        self.restart()
        for _ in range(3):
            ws = await self.talks(await self.proved_token(self.watch))
            await self.hello(ws)
            await ws.close()
        self.restart()
        await (await self.talks(await self.proved_token(self.watch))).close()

    async def test_a_channel_that_broke_as_it_opened_is_opened_again_with_the_same_request(self):
        token = await self.proved_token(self.watch)
        first = await self.talks(token)         # (open for Puck; the watch never saw it open, and sends the same again)
        session = self.live()[WATCH]
        second = await self.talks(token)
        self.assertTrue(await self.until(lambda: session.ended))
        await self.hello(second)
        await self.refused_everywhere(token)
        for ws in (first, second):
            await ws.close()

    async def test_asked_at_several_addresses_at_once_any_answer_will_do(self):
        tokens = [await self.proved_token(self.watch) for _ in range(away_mod.CHECK_TOKENS_KEPT)]
        self.assertEqual(len(set(tokens)), len(tokens))
        for token in (tokens[0], tokens[-1]):
            ws = await self.talks(token)
            await self.hello(ws)
            await ws.close()

    async def test_a_slow_link_has_two_minutes(self):
        start, clock = time.monotonic(), mock.Mock(wraps=time)
        with mock.patch.object(away_mod, "time", clock):
            token = await self.proved_token(self.watch)
            clock.monotonic = lambda: start + 110
            await (await self.talks(token)).close()
            clock.monotonic = lambda: start + 130
            await self.refused_everywhere(token)

    async def test_the_bench_puck_keeps_the_one_it_got_as_it_started(self):
        puck = await self.machine("127.0.0.9")
        token = await self.proved_token(puck, PUCK, KEY, PUCK_HELLO)
        self.assertEqual(token, self.away.lan_token(PUCK))
        for _ in range(2):
            for _ in range(2):   # (conversation after conversation, without asking again)
                status, ws = await self.open(puck, token, PUCK)
                self.assertEqual(status, 101)
                self.assertTrue(await self.until(lambda: PUCK in self.live() and self.live()[PUCK].own_key))
                await self.hello(ws)
                await ws.close()
            self.restart()

    async def test_unpaired_or_paired_again_the_ones_out_are_void(self):
        token = await self.proved_token(self.watch)
        self.away.unpair(WATCH)
        self.assertEqual((await self.open(self.watch, token))[0], 401)
        self.away.check_key(WATCH, WATCH_KEY)
        self.away.approve(self.away.code_for(WATCH, WATCH_KEY), WATCH)
        self.assertEqual((await self.open(self.watch, token))[0], 401)
        await (await self.talks(await self.proved_token(self.watch))).close()

    async def test_on_a_full_disk_the_watch_goes_on_talking(self):
        with mock.patch.object(away_mod.os, "open", side_effect=OSError(28, "No space left on device")), \
                self.assertLogs("puck.away", "WARNING") as said:
            for _ in range(3):
                proof = self.proving(f"{time.time_ns():032x}")
                status, got = await self.check(self.watch, **proof)
                self.assertEqual(status, 200)
                await (await self.talks(got["websocket"]["token"])).close()
                self.assertEqual((await self.check(self.listener, **proof))[0], 403)
        self.assertEqual(sum("proofs_used" in line for line in said.output), 1, "said once, not at every question")
        # and with room again, what couldn't be written then is
        await self.proved_token(self.watch)
        self.restart()
        self.assertEqual((await self.check(self.listener, **proof))[0], 403)


class AProofPassedOn(Network):
    """Off home the watch sends its proof to whatever has the address it was set up with, before it knows who that is.
    A stand-in there passed it on to the real Puck and got the watch's voice token for it. A watch app that works its
    token out itself (its nonce says so, and its proof covers that) is sent nothing a stand-in could use."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ctx.at_home = False
        self.watch, self.stand_in = await self.machine("127.0.0.3"), await self.machine("127.0.0.66")

    def asks(self, seals: bool = True) -> dict:
        """The headers of a config check, as today's app makes them or (`seals`) as a newer one does."""
        return self.proving(WISH + secrets.token_hex(10) if seals else secrets.token_hex(16))

    def works_out(self, asked: dict, got: dict, key: str = WATCH_KEY) -> str:
        """The watch's side: its token for this answer."""
        nonce, salt = asked["X-Puck-Nonce"], got["websocket"]["salt"]
        return hmac.new(bytes.fromhex(key), f"voice:{nonce}\n{WATCH}\n{salt}".encode(), hashlib.sha256).hexdigest()

    async def opens(self, token: str, http=None):
        status, ws = await self.open(http or self.watch, token)
        self.assertEqual(status, 101)
        self.assertTrue(await self.until(lambda: WATCH in self.live() and self.live()[WATCH].own_key))
        return ws

    async def test_whoever_passes_it_on_gets_nothing_to_open_a_channel_with(self):
        asked = self.asks()
        status, got = await self.check(self.stand_in, **asked)
        self.assertEqual(status, 200)
        self.assertEqual(set(got["websocket"]), {"url", "salt"})
        for guess in ("", got["websocket"]["salt"], asked["X-Puck-Proof"], self.works_out(asked, got, "00" * 32)):
            self.assertEqual((await self.open(self.stand_in, guess))[0], 401)
        self.assertEqual((await self.open(self.watch, self.works_out(asked, got)))[0], 401, "nor for another address")

    async def test_nor_by_taking_the_wish_out(self):
        asked = self.asks()
        plain = "0" * 12 + asked["X-Puck-Nonce"][12:]
        self.assertEqual((await self.check(self.stand_in, **{**asked, "X-Puck-Nonce": plain}))[0], 403)

    async def test_nor_by_taking_the_proof_out_at_home(self):
        """Without one Puck answers with the token anyone at home gets, signed: for the watch's own nonce, that was an
        answer the watch would believe, and its conversation was then no more its own than anybody's."""
        self.ctx.at_home = True
        asked = self.asks()
        self.assertEqual((await self.check(self.stand_in, **{"X-Puck-Nonce": asked["X-Puck-Nonce"]}))[0], 403)
        status, got = await self.check(self.stand_in, **{"X-Puck-Nonce": "0" * 32})
        self.assertEqual((status, set(got["websocket"])), (200, {"url", "token"}), "anyone at home: as before")
        status, got = await self.check(self.watch, **asked)
        self.assertEqual((status, set(got["websocket"])), (200, {"url", "salt"}), "and the watch's own still counts")

    async def test_nor_with_a_proof_from_before_the_watch_had_the_newer_app(self):
        kept = [self.asks(seals=False) for _ in range(2)]
        self.assertEqual((await self.check(self.watch, **self.asks()))[0], 200)
        self.assertNotIn("token", (await self.check(self.stand_in, **kept[0]))[1]["websocket"])
        self.restart()
        self.assertNotIn("token", (await self.check(self.stand_in, **kept[1]))[1]["websocket"])
        self.assertEqual((await self.open(self.stand_in, self.away.lan_token(WATCH)))[0], 401)

    async def test_the_watch_itself_talks_and_each_token_is_for_one_conversation(self):
        tokens = []
        for at_home in (True, False, False):
            self.ctx.at_home = at_home
            asked = self.asks()
            _, got = await self.check(self.watch, **asked)
            tokens.append(self.works_out(asked, got))
            ws = await self.opens(tokens[-1])
            await self.hello(ws)
            await ws.close()
        self.assertEqual(len(set(tokens)), 3)
        for token in tokens:
            self.assertEqual((await self.open(self.watch, token))[0], 401)

    async def test_todays_app_is_sent_its_token_as_before(self):
        _, got = await self.check(self.watch, **self.asks(seals=False))
        await (await self.opens(got["websocket"]["token"])).close()

    async def test_paired_again_it_may_have_either_app(self):
        await self.check(self.watch, **self.asks())
        self.away.unpair(WATCH)
        self.away.check_key(WATCH, WATCH_KEY)
        self.away.approve(self.away.code_for(WATCH, WATCH_KEY), WATCH)
        await self.test_todays_app_is_sent_its_token_as_before()

    async def test_from_away_the_token_comes_as_before(self):
        """Over https, and to whoever sent the key itself."""
        await self.check(self.watch, **self.asks())
        resp = await self.public.post("/xiaozhi/ota/", json=WATCH_HELLO,
                                      headers={"Device-Id": WATCH, "X-Puck-Key": WATCH_KEY, "Host": HOST})
        self.assertEqual((await resp.json())["websocket"]["token"], self.away.voice_token(WATCH))

    async def test_the_bytes_the_watchs_own_test_expects(self):
        """One example, the same in the watch app's tests: what either side changes alone fails here or there."""
        key, device = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f", "0a:bb:cc:dd:ee:01"
        nonce, salt = "5ea1ed5ea1ed00112233445566778899", "ffeeddccbbaa99887766554433221100"
        body = ('{"websocket": {"url": "ws://192.168.1.10:8000/xiaozhi/v1/", '
                '"salt": "ffeeddccbbaa99887766554433221100"}, '
                '"server_time": {"timestamp": 1798000000000, "timezone_offset": 0}, '
                '"firmware": {"version": "1.8.0", "url": ""}}').encode()
        self.away.check_key(device, key)
        self.away.approve(self.away.code_for(device, key), device)
        self.assertTrue(nonce.startswith(WISH))
        self.assertTrue(self.away.proof_ok(
            device, nonce, "3ec32c9162bf66e4fa2bf7b7f14f3be946daa38a4863be35b818034a3a0839da"))
        self.assertEqual(self.away.sign_lan(device, body, nonce),
                         "dbcfa005dd617eb4d8d9fe5f72a0e7189043be423c653efce052247f8e8c41e9")
        with mock.patch.object(away_mod.secrets, "token_hex", return_value=salt):
            self.assertEqual(self.away.sealed_token(device, "192.168.0.20", nonce), salt)
        self.assertTrue(self.away.check_token_ok(
            device, "5eb399c4ebce220fede7222dcac62a72f1c281e648b66839c0411cee51a71eab", "192.168.0.20"))


class OnlyThePuckSaysWhereItIs(Network):
    """A config check that only named the paired puck's Device-Id, from anyone at home, was taken for the puck's: Puck
    then had it at the stranger's address, and downloads begun from there used up its goes at an update."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.release.publish(NEW_BYTE)
        self.puck, self.visitor = await self.machine("127.0.0.9"), await self.machine("127.0.0.66")

    async def puck_checks_in(self, **says) -> dict:
        Network._asked += 1
        proof = self.proving(f"{Network._asked:032x}", KEY, PUCK)
        return (await self.check(self.puck, PUCK, {**PUCK_HELLO, **says}, **proof))[1]

    async def begins_downloads(self, http) -> None:
        for _ in range(app_mod.MAX_UNFINISHED_OFFERS + 1):
            async with http.get(self.url("/puck/firmware.bin")) as r:
                await r.content.read(100)

    async def test_a_stranger_who_says_its_id_does_not_use_up_its_updates(self):
        self.assertTrue((await self.puck_checks_in())["firmware"]["url"])
        self.assertEqual((await self.check(self.visitor, PUCK, PUCK_HELLO))[0], 200)
        self.assertEqual(self.ctx.devices[PUCK]["ip"], "127.0.0.9")
        await self.begins_downloads(self.visitor)
        self.assertTrue((await self.puck_checks_in())["firmware"]["url"], "still offered")
        self.assertTrue(self.ctx.pending_update(PUCK)["app"])

    async def test_nor_says_what_it_runs_or_that_it_has_its_wifi_list(self):
        await self.puck_checks_in()
        self.away.set_network("Bench", "a password")
        before = json.dumps(self.ctx.devices[PUCK])
        self.restart()
        await self.check(self.visitor, PUCK, {"application": {"version": "9.9.9", "elf_sha256": "ee" * 32},
                                               "board": {"type": "puck-os"}, "puck_net": {"sync": "old"}})
        self.assertEqual(json.dumps(self.ctx.devices[PUCK]), before)

    async def test_nor_which_app_the_watch_has(self):
        watch = await self.machine("127.0.0.3")
        await self.proved_token(watch)
        said = self.ctx.watch_apps[WATCH]
        await self.check(self.visitor, WATCH, {"application": {"version": "9.9.9"}, "board": {"type": "puck-watch"}})
        self.assertEqual(self.ctx.watch_apps[WATCH], said)

    # what must stay as it was

    async def test_its_own_new_address_is_taken(self):
        await self.puck_checks_in()
        self.puck = await self.machine("127.0.0.10")
        await self.puck_checks_in()
        self.assertEqual(self.ctx.devices[PUCK]["ip"], "127.0.0.10")
        await self.begins_downloads(self.puck)
        self.assertFalse((await self.puck_checks_in())["firmware"]["url"], "its own goes are counted")

    async def test_a_firmware_that_sends_no_proof_is_known_and_offered_as_before(self):
        for _ in range(2):
            got = (await self.check(self.puck, PUCK, PUCK_HELLO))[1]
            self.assertTrue(got["firmware"]["url"])
            self.assertEqual(self.ctx.devices[PUCK]["ip"], "127.0.0.9")
            self.restart()

    async def test_from_away_it_is_known_by_its_key(self):
        await self.puck_checks_in()
        body = {"application": {"version": "2.7.0", "elf_sha256": "bb" * 32}, "board": {"type": "puck-os"}}
        resp = await self.public.post("/xiaozhi/ota/", json=body,
                                      headers={"Device-Id": PUCK, "X-Puck-Key": KEY, "Host": HOST})
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.ctx.devices[PUCK]["version"], "2.7.0")
        self.assertEqual(self.ctx.devices[PUCK]["net"]["via"], "away")


class ALostWatchOnAFullDisk(Network):
    """`puck-net unpair` for a lost watch, while nothing can be written: it failed, then said the watch "isn't paired",
    while its conversation went on; and after the next restart it was paired as before."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.full = mock.patch.object(away_mod, "_write_private", side_effect=OSError(28, "No space left on device"))

    async def net(self, what: str, **body) -> tuple[int, str]:
        """As tools/puck-net asks."""
        r = await self.lan.post(f"/puck/debug/net/{what}", json=body, headers={"X-Puck-Debug": "1"})
        return r.status, await r.text()

    async def from_away(self, key: str = WATCH_KEY) -> int:
        r = await self.public.post("/xiaozhi/ota/", json=WATCH_HELLO,
                                   headers={"Device-Id": WATCH, "X-Puck-Key": key, "Host": HOST})
        return r.status

    async def test_it_is_shut_out_at_once_and_puck_says_what_is_left_to_do(self):
        ws = await self.public.ws_connect(
            "/xiaozhi/v1/", headers={**self.bearer(self.away.voice_token(WATCH)), "Host": HOST})
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        with self.full, self.assertLogs("puck", "ERROR"):
            for _ in range(2):   # (the second time as the first: it isn't done)
                status, said = await self.net("unpair", device=WATCH)
                self.assertEqual(status, 500)
                self.assertIn("only until Puck restarts", said)
                self.assertIn("No space left on device", said)
            self.assertEqual((await ws.receive(timeout=2)).type, WSMsgType.CLOSE)
            self.assertEqual(await self.from_away(), 403)
        self.assertEqual((await self.net("unpair", device=WATCH))[0], 200)
        self.assertEqual((await self.net("unpair", device=WATCH))[0], 404)
        self.restart()
        self.assertIsNone(self.away.key_for(WATCH))
        self.assertIsNotNone(self.away.key_for(PUCK), "nobody else")

    async def test_whatever_is_written_next_takes_it_out_too(self):
        with self.full, self.assertLogs("puck", "ERROR"):
            await self.net("unpair", device=WATCH)
        await self.net("unpair", device=PUCK)
        self.assertEqual((await self.net("unpair", device=WATCH))[0], 404)
        self.restart()
        self.assertIsNone(self.away.key_for(WATCH))

    async def test_pairing_that_cannot_be_written_changes_nothing(self):
        new = "ee" * 32
        self.assertEqual(await self.from_away(new), 403)
        code = self.away.code_for(WATCH, new)
        with self.full, self.assertLogs("puck", "ERROR"):
            status, said = await self.net("pair", code=code, replace=True)
        self.assertEqual(status, 500)
        self.assertIn("nothing has changed", said)
        self.assertEqual(await self.from_away(), 200, "the old key is its key still")
        self.assertEqual((await self.net("pair", code=code, replace=True))[0], 200, "and it can be paired again")
        self.assertEqual(await self.from_away(new), 200)

    async def test_its_address_may_be_typed_in_capitals(self):
        self.assertEqual((await self.net("unpair", device=f" {WATCH.upper()} "))[0], 200)
        self.assertIsNone(self.away.key_for(WATCH))


class TheDashboardOnAFullDisk(test_dash.Dash):
    """The page one would open to see what is wrong: with nothing to be written, every request a session signed in was
    a 500 (when the session was last seen is written down), and so was signing in."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.full = mock.patch.object(auth, "_write_private", side_effect=OSError(28, "No space left on device"))

    async def signs_in(self) -> int:
        return (await self.client.post("/api/v1/login", json={"token": self.token}, headers={"X-Puck": "1"})).status

    async def page(self) -> int:
        return (await self.client.get("/api/v1/whoami")).status

    def restart(self) -> None:
        """Puck starts again: only the files are left."""
        keys = self.app["dash_keys"]
        keys._sessions = keys._sessions_key = None
        keys._written = 0.0

    async def test_a_browser_signed_in_before_goes_on(self):
        self.assertEqual(await self.signs_in(), 200)
        self.restart()
        with self.full, self.assertLogs("puck_server.dash.auth", "WARNING") as said:
            self.assertEqual([await self.page() for _ in range(3)], [200] * 3)
        self.assertEqual(len(said.output), 1, "said once, not at every request")

    async def test_signing_in_works_and_is_kept_once_there_is_room(self):
        with self.full, self.assertLogs("puck_server.dash.auth", "WARNING"):
            self.assertEqual(await self.signs_in(), 200)
            self.assertEqual(await self.page(), 200)
        self.app["dash_keys"]._written = 0.0   # (a quarter of an hour later)
        self.assertEqual(await self.page(), 200)
        self.restart()
        self.assertEqual(await self.page(), 200)

    async def test_ending_a_session_that_cannot_be_written_says_so(self):
        await self.signs_in()
        with self.full, self.assertLogs(level="ERROR"):
            for path in ("/api/v1/logout/everywhere", "/api/v1/token/new"):
                r = await self.client.post(path, headers=self.agent(writes=True))
                self.assertGreaterEqual(r.status, 500, path)


HOME_ROUTER, CAFE_ROUTER = "02:00:00:00:00:01", "02:00:00:00:00:02"


def by(dev: str, gateway: str, address: str = "", metric: int = 600) -> dict:
    """A default route, as `ip -j route show default` lists them, the lowest metric first."""
    return {"dst": "default", "gateway": gateway, "dev": dev, "protocol": "dhcp",
            **({"prefsrc": address} if address else {}), "metric": metric, "flags": []}


class Connections(unittest.TestCase):
    """What `ip` says this machine is connected to, as a test sets it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.routes, self.routers, self.links, self.works = [], {}, [], True
        self.ups = {}   # interface -> how often its link went up or down
        read = Path.read_text

        def carrier(path, *a, **k):
            if str(path).startswith("/sys/class/net/"):
                return f"{self.ups.get(path.parent.name, 1)}\n"
            if str(path) == "/proc/net/arp":
                raise OSError("not here")
            return read(path, *a, **k)
        for p in (mock.patch.object(homenet, "FILE", Path(self._tmp.name) / "home_net.json"),
                  mock.patch.dict(os.environ, {"PUCK_HOME_NET": ""}), mock.patch.object(homenet, "_run", self.ip),
                  mock.patch.object(homenet, "lan_ip", lambda: "10.8.0.2"),
                  mock.patch.object(Path, "read_text", carrier)):
            p.start()
            self.addCleanup(p.stop)
        self.home = homenet.Home()

    def ip(self, cmd: list[str]) -> str:
        if not self.works:
            return ""
        if cmd[:4] == ["ip", "-j", "neigh", "show"]:
            mac = self.routers.get((cmd[4], cmd[6] if len(cmd) > 6 else ""))
            return json.dumps([{"dst": cmd[4], "lladdr": mac, "state": ["STALE"]} if mac else
                               {"dst": cmd[4], "state": ["FAILED"]}])
        return json.dumps([r for r in self.links if any(d["dev"] == r["dev"] for d in self.routes)]
                          if "link" in cmd else self.routes)

    def wifi(self, router: str | None, address: str = "192.168.0.20", gateway: str = "192.168.0.1") -> dict:
        """On a Wi-Fi with this router (None: its hardware address isn't known just now)."""
        self.routers[gateway, "wlan0"] = router
        self.routes = [by("wlan0", gateway, address)]
        return self.routes[0]

    def joins(self, router: str | None, **more) -> dict:
        """Off the Wi-Fi it was on, and onto this one."""
        self.ups["wlan0"] = self.ups.get("wlan0", 1) + 2
        return self.wifi(router, **more)

    def at_home(self) -> bool:
        self.now = homenet._linux()
        return self.home.at_home(self.now)


class ANetworkThatCannotBeTold(Connections):
    """Home is told by the default route's router. One that couldn't be told was taken for home: with a VPN on, or on a
    Wi-Fi that names no router, anybody in a cafe was handed the token that opens everything."""

    VPN = by("tun0", "10.8.0.1", metric=50)

    def setUp(self):
        super().setUp()
        self.wifi(HOME_ROUTER)
        with self.assertLogs("puck_server.homenet", "INFO"):
            self.assertTrue(self.at_home(), "the first one is home")

    def test_a_vpn_makes_no_cafe_home(self):
        cafe = self.joins(CAFE_ROUTER)
        self.assertFalse(self.at_home())
        self.routes = [self.VPN, cafe]
        self.assertFalse(self.at_home())
        self.assertEqual(self.now.address, "192.168.0.20", "Puck is found at the Wi-Fi's address, not the VPN's")

    def test_nor_away_from_home_either(self):
        self.routes = [self.VPN, self.routes[0]]
        self.assertTrue(self.at_home())
        self.assertEqual(self.now.address, "192.168.0.20")

    def test_a_wifi_that_names_no_router_is_not_home(self):
        self.ups["wlan0"] = 3
        self.routes = []
        with self.assertLogs("puck_server.homenet", "WARNING") as said:
            self.assertEqual([self.at_home() for _ in range(3)], [False] * 3)
        self.assertEqual(len(said.output), 1)
        self.assertIn("not taken as home", said.output[0])

    def test_nor_one_with_only_a_vpn_to_go_by(self):
        self.routes = [self.VPN]
        with self.assertLogs("puck_server.homenet", "WARNING"):
            self.assertFalse(self.at_home())

    def test_nor_a_cafe_whose_router_is_not_known_yet(self):
        """The same range, the same address even, as at home: another connection all the same."""
        self.joins(None)
        with self.assertLogs("puck_server.homenet", "WARNING"):
            self.assertFalse(self.at_home())
        self.wifi(CAFE_ROUTER)
        self.assertFalse(self.at_home())

    # what must stay as it was

    def test_at_home_it_stays_home_while_its_router_restarts(self):
        self.wifi(None)
        with self.assertNoLogs("puck_server.homenet", "INFO"):
            self.assertTrue(self.at_home())
            self.routes = [self.VPN, self.routes[0]]
            self.assertTrue(self.at_home(), "nor with the VPN switched on meanwhile")
        self.wifi(HOME_ROUTER)
        self.assertTrue(self.at_home())

    def test_and_in_a_cafe_it_stays_a_cafe(self):
        self.joins(CAFE_ROUTER)
        self.assertFalse(self.at_home())
        self.wifi(None)
        self.assertFalse(self.at_home())

    def test_a_computer_too_busy_to_be_asked_changes_nothing_for_a_while(self):
        self.works = False
        self.assertTrue(self.at_home())
        later = time.monotonic() + homenet.UNASKED_S + 1
        with mock.patch.object(homenet.time, "monotonic", lambda: later), \
                self.assertLogs("puck_server.homenet", "WARNING"):
            self.assertFalse(self.at_home())
        self.works = True
        self.assertTrue(self.at_home())

    def test_with_no_home_recorded_it_is_home_as_before(self):
        homenet.forget_all()
        self.home = homenet.Home()
        self.routes = []
        with self.assertLogs("puck_server.homenet", "WARNING"):
            self.assertTrue(self.at_home())
        self.assertFalse(homenet.FILE.exists())

    def test_the_command_says_the_same(self):
        import io
        self.joins(None)
        with mock.patch("sys.stdout", io.StringIO()) as out, mock.patch.object(homenet, "current", homenet._linux):
            homenet.main([])
            self.assertIn("NOT home", out.getvalue().splitlines()[-1])
            homenet.forget_all()
            homenet.main([])
            self.assertIn("taken as home", out.getvalue().splitlines()[-1])

    def test_on_a_mac_too(self):
        """(What macOS prints, as remembered: nobody has tried this on one.)"""
        table = ("Routing tables\n\nInternet:\n"
                 "Destination        Gateway            Flags               Netif Expire\n"
                 "default            link#20            UCSg                utun4\n"
                 "default            192.168.0.1        UGScIg                en0\n"
                 "127                127.0.0.1          UCS                   lo0\n")
        en0 = ("en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
               "\tinet6 fe80::1%en0 prefixlen 64 secured scopeid 0xb\n"
               "\tinet 192.168.0.20 netmask 0xffffff00 broadcast 192.168.0.255\n\tstatus: active\n")
        says = {"route -n get default": "   route to: default\ndestination: default\n  interface: utun4\n",
                "netstat -rn -f inet": table, "ifconfig en0": en0,
                "arp -n 192.168.0.1": f"? (192.168.0.1) at {CAFE_ROUTER} on en0 ifscope [ethernet]\n"}
        with mock.patch.object(homenet, "_run", lambda cmd: says.get(" ".join(cmd), "")):
            net = homenet._macos()
        self.assertEqual((net.mac, net.interface, net.address), (CAFE_ROUTER, "en0", "192.168.0.20"))
        self.assertEqual([n.interface for n in net.others], ["utun4"])


class JustStarted(Connections, quick.Case):
    async def test_the_network_is_looked_at_again_soon(self):
        """Puck starts with the computer, before its Wi-Fi is up: what is at home isn't refused for a whole minute."""
        homenet.remember(homenet.Network("192.168.0.1", HOME_ROUTER), "a test")
        keeper = announce.Keeper(types.SimpleNamespace(), 8000, "t")
        keeper.announcer = mock.AsyncMock()
        with mock.patch.object(homenet, "current", homenet._linux), mock.patch.object(announce, "SOON_S", 0.01), \
                self.assertLogs(level="WARNING"):
            await keeper.start()
            self.addAsyncCleanup(keeper.stop)
            self.assertFalse(keeper.ctx.at_home)
            self.wifi(HOME_ROUTER)
            for _ in range(100):
                await asyncio.sleep(0.01)
                if keeper.ctx.at_home:
                    break
        self.assertTrue(keeper.ctx.at_home)


class TwoNetworksAtOnce(Connections):
    """A laptop on its own cable, at home or in the lab, and on somebody else's Wi-Fi too. Whether Puck was at home was
    asked of the machine, once a minute, and anybody on that Wi-Fi was handed the token that opens everything."""

    CABLE, WIFI = by("eth0", "192.168.0.1", "192.168.0.20", 100), by("wlan0", "10.20.0.1", "10.20.0.23")

    def setUp(self):
        super().setUp()
        self.routers = {("192.168.0.1", "eth0"): HOME_ROUTER, ("10.20.0.1", "wlan0"): CAFE_ROUTER}
        self.links = [{"dst": "192.168.0.0/24", "dev": "eth0", "prefsrc": "192.168.0.20", "metric": 100},
                      {"dst": "10.20.0.0/16", "dev": "wlan0", "prefsrc": "10.20.0.23", "metric": 600},
                      {"dst": "10.8.0.0/24", "dev": "tun0", "prefsrc": "10.8.0.2"},
                      {"dst": "172.17.0.0/16", "dev": "docker0", "prefsrc": "172.17.0.1"}]
        self.routes = [self.CABLE]
        with self.assertLogs("puck_server.homenet", "INFO"):
            self.assertTrue(self.at_home())
        self.routes = [self.CABLE, self.WIFI]

    def strange(self, here: str, peer: str) -> bool:
        """Whether a connection to this address of the laptop's, from there, came by a network that isn't home."""
        self.assertTrue(self.at_home())
        strange = self.home.strange(self.now)
        return strange is not None and strange.brought(here, peer)

    def test_somebody_on_the_buildings_wifi_is_not_at_home(self):
        self.assertTrue(self.strange("10.20.0.23", "10.20.7.7"))
        self.assertTrue(self.strange("10.20.0.23", "10.99.0.7"), "from beyond its router")
        self.assertTrue(self.strange("192.168.0.20", "10.20.7.7"), "nor by asking at the cable's address")
        self.assertFalse(self.strange("192.168.0.20", "192.168.0.31"), "what is on the cable is")

    def test_nor_is_somebody_on_a_vpn(self):
        self.routes = [by("tun0", "10.8.0.1", metric=50), self.CABLE]
        self.assertTrue(self.strange("10.8.0.2", "10.8.0.77"))
        self.assertFalse(self.strange("192.168.0.20", "192.168.0.31"))

    def test_nor_on_a_wifi_with_the_same_range_as_home(self):
        self.routes = [self.CABLE, by("wlan0", "192.168.0.1", "192.168.0.77")]
        self.routers["192.168.0.1", "wlan0"] = CAFE_ROUTER
        self.links[1] = {"dst": "192.168.0.0/24", "dev": "wlan0", "prefsrc": "192.168.0.77", "metric": 600}
        self.assertTrue(self.strange("192.168.0.77", "192.168.0.31"))
        self.assertFalse(self.strange("192.168.0.20", "192.168.0.31"), "the answers go out by the cable: it is there")

    # what must stay as it was

    def test_on_the_cable_and_the_wifi_of_one_home_everything_is_at_home(self):
        self.routes = [self.CABLE, by("wlan0", "192.168.0.1", "192.168.0.77")]
        self.links[1] = {"dst": "192.168.0.0/24", "dev": "wlan0", "prefsrc": "192.168.0.77", "metric": 600}
        for router in (HOME_ROUTER, None):   # (nothing goes out by the Wi-Fi: its router may never have been asked for)
            self.routers["192.168.0.1", "wlan0"] = router
            for here in ("192.168.0.20", "192.168.0.77"):
                self.assertFalse(self.strange(here, "192.168.0.31"), (router, here))

    def test_two_homes_are_both_home(self):
        homenet.remember(homenet.Network("10.20.0.1", CAFE_ROUTER), "added by hand")
        self.assertFalse(self.strange("10.20.0.23", "10.20.7.7"))

    def test_a_network_without_a_router_goes_with_the_one_it_goes_out_by(self):
        self.assertFalse(self.strange("172.17.0.1", "172.17.0.2"))

    def test_every_network_home_is_every_network(self):
        with mock.patch.dict(os.environ, {"PUCK_HOME_NET": "always"}):
            self.assertFalse(self.strange("10.20.0.23", "10.20.7.7"))

    def test_the_command_names_the_other_one(self):
        import io
        with mock.patch("sys.stdout", io.StringIO()) as out, mock.patch.object(homenet, "current", homenet._linux):
            homenet.main([])
        *_, this, other = out.getvalue().splitlines()
        self.assertIn(f"{HOME_ROUTER} on eth0, home", this)
        self.assertIn(f"{CAFE_ROUTER} on wlan0, NOT home", other)
        self.assertIn("--here", other)

    def test_and_says_of_a_vpn_nothing_that_it_would_then_refuse(self):
        import io
        self.routes.append(by("tun0", "10.8.0.1", metric=50))
        with mock.patch("sys.stdout", io.StringIO()) as out, mock.patch.object(homenet, "current", homenet._linux):
            homenet.main([])
        vpn = next(line for line in out.getvalue().splitlines() if "tun0" in line)
        self.assertIn("not known on tun0, NOT home", vpn)
        self.assertNotIn("--here", vpn)


class AskedByTheOtherNetwork(Connections, Network):
    """The same, asked of the server: on the cable at home, and on a Wi-Fi whose range here is 127.0.0.64/28."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        p = mock.patch.object(homenet, "current", homenet._linux)
        p.start()
        self.addCleanup(p.stop)
        self.keeper = announce.Keeper(self.ctx, 8000, "t")
        self.keeper.announcer = mock.AsyncMock()
        self.cable, self.wifi_ = by("eth0", "192.168.0.1", "192.168.0.20", 100), by("wlan0", "127.0.0.65", "127.0.0.64")
        self.routers = {("192.168.0.1", "eth0"): HOME_ROUTER, ("127.0.0.65", "wlan0"): CAFE_ROUTER}
        self.links = [{"dst": "192.168.0.0/24", "dev": "eth0", "prefsrc": "192.168.0.20", "metric": 100},
                      {"dst": "127.0.0.64/28", "dev": "wlan0", "prefsrc": "127.0.0.64", "metric": 600}]
        self.routes = [self.cable]
        await self.keeper.check()     # (home is recorded)
        self.routes = [self.cable, self.wifi_]
        await self.keeper.check()
        self.assertTrue(self.ctx.at_home)
        self.there, self.home_ = await self.machine("127.0.0.66"), await self.machine("127.0.0.9")

    async def test_a_stranger_there_gets_no_token_and_no_channel(self):
        self.assertEqual((await self.check(self.there, "0a:00:00:00:00:99"))[0], 403)
        self.assertEqual((await self.open(self.there, self.ctx.settings.token, "0a:00:00:00:00:99"))[0], 403)
        self.assertEqual((await self.check(self.there))[0], 403, "nor by saying the paired watch's id")
        self.assertEqual((await self.check(self.home_, "0a:00:00:00:00:99"))[0], 200, "at home as before")

    async def test_the_paired_watch_there_goes_on_talking(self):
        status, ws = await self.open(self.there, await self.proved_token(self.there))
        self.assertEqual(status, 101)
        await ws.close()

    async def test_the_log_says_so_once(self):
        self.routes = [self.cable]
        await self.keeper.check()
        self.routes = [self.cable, self.wifi_]
        with self.assertLogs("puck_server.announce", "WARNING") as said:
            await self.keeper.check()
            await self.keeper.check()
        self.assertEqual(len(said.output), 1)
        self.assertIn(CAFE_ROUTER, said.output[0])

    async def test_a_computer_too_busy_to_be_asked_is_where_it_was(self):
        self.works = False
        await self.keeper.check()
        self.assertTrue(self.ctx.at_home)
        self.assertEqual((await self.check(self.there, "0a:00:00:00:00:99"))[0], 403)

    async def test_off_that_wifi_everything_is_at_home_again(self):
        self.routes = [self.cable]
        await self.keeper.check()
        self.assertEqual((await self.check(self.there, "0a:00:00:00:00:99"))[0], 200)


class NamesOnTheNetwork(Connections, quick.Case):
    """Puck says on the home network where it is, under a name nobody there has. A device that said of every name that
    it was taken kept Puck looking for one, and it opened none of its listeners before it had it."""

    async def asyncSetUp(self):
        self.taken, self.tried, self.announced = (lambda name: False), [], []
        test = self

        class Zeroconf:
            """The library's way with a name that is taken: refused, or the next one and so on without an end."""
            def __init__(self, **_):
                pass

            async def async_register_service(self, info, allow_name_change=False):
                first, n = info.name.removesuffix("." + announce.SERVICE), 2
                while True:
                    await asyncio.sleep(0.001)
                    test.tried.append(info.name)
                    if not test.taken(info.name):
                        test.announced.append(info.name)
                        return
                    if not allow_name_change:
                        raise zeroconf.NonUniqueNameException
                    info.name, n = f"{first}-{n}.{announce.SERVICE}", n + 1

            async def async_unregister_service(self, info):
                pass

            async def async_close(self):
                pass
        for p in (mock.patch("zeroconf.asyncio.AsyncZeroconf", Zeroconf), mock.patch.object(announce, "EVERY_S", 0.02),
                  mock.patch.object(homenet, "current", homenet._linux),
                  mock.patch.dict(os.environ, {"PUCK_ANNOUNCE": "on"})):
            p.start()
            self.addCleanup(p.stop)
        self.wifi(HOME_ROUTER)
        self.keeper = announce.Keeper(types.SimpleNamespace(), 8000, "t")
        self.addAsyncCleanup(self.keeper.stop)

    async def until(self, so) -> bool:
        for _ in range(200):
            if so():
                return True
            await asyncio.sleep(0.01)
        return False

    async def test_puck_starts_whatever_a_device_there_says_of_its_name(self):
        self.taken = lambda name: True
        try:
            await asyncio.wait_for(self.keeper.start(), 2)
        except TimeoutError:
            self.fail("it is still looking for a name, and nothing answers the watch")
        self.assertTrue(self.keeper.ctx.at_home, "which has to be known by then")

    async def test_and_notices_that_it_left_home(self):
        self.taken = lambda name: True
        starting = asyncio.create_task(self.keeper.start())
        self.addCleanup(starting.cancel)
        self.assertTrue(await self.until(lambda: len(self.tried) > 60))   # (it has looked at the network a few times)
        self.wifi(CAFE_ROUTER)
        self.assertTrue(await self.until(lambda: not self.keeper.ctx.at_home), "at a cafe it is at home still")

    async def test_it_tries_a_few_names_a_minute_and_says_once_why_it_has_none(self):
        self.taken = lambda name: True
        with self.assertLogs("puck_server.announce", "WARNING") as said:
            for _ in range(3):
                await asyncio.wait_for(self.keeper.check(), 2)
        self.assertLessEqual(len(self.tried), 15)
        self.assertEqual(len(said.output), 1)
        self.assertIn("is taken", said.output[0])

    # what must stay as it was

    async def test_where_one_name_is_taken_it_takes_the_next(self):
        name = announce.info("192.168.0.20", 8000, "t").name
        self.taken = lambda n: n == name
        await self.keeper.start()
        self.assertTrue(await self.until(lambda: self.announced))
        self.assertEqual(self.announced, [name.replace("._puck", "-2._puck")])

    async def test_and_it_is_announced_when_they_stop(self):
        self.taken = lambda name: True
        await asyncio.wait_for(self.keeper.start(), 2)
        self.assertTrue(await self.until(lambda: len(self.tried) > 5))
        self.taken = lambda name: False
        self.assertTrue(await self.until(lambda: self.announced))


class FunnelAtTheWrongPort(Network):
    """Tailscale Funnel pointed at the home port by mistake, not at the away one. The debug routes there refuse what
    comes through a proxy; the config check asked that only off home, so at home anybody on the internet was handed the
    token that opens everything."""

    THROUGH = ({"X-Forwarded-For": "203.0.113.9"}, {"X-Forwarded-Host": "puck.example.ts.net"},
               {"Forwarded": "for=203.0.113.9"}, {"Tailscale-Funnel-Request": "?1"})   # (any one of them will do)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ctx.at_home = True
        self.here = self.lan.session   # (a proxy's requests come from this machine)

    async def test_the_internet_gets_no_token(self):
        for through in self.THROUGH:
            for device in ("0a:00:00:00:00:99", WATCH):
                status, got = await self.check(self.here, device, **through)
                self.assertEqual((status, "websocket" in got), (403, False), (through, device))

    async def test_nor_a_channel_with_one_it_has(self):
        for through in self.THROUGH:
            for device, token in (("0a:00:00:00:00:99", self.ctx.settings.token),
                                  (WATCH, self.away.lan_token(WATCH, proved=False))):
                with self.assertRaises(aiohttp.WSServerHandshakeError) as refused:
                    await self.here.ws_connect(self.url("/xiaozhi/v1/"), headers={
                        "Device-Id": device, "Authorization": f"Bearer {token}", **through})
                self.assertEqual(refused.exception.status, 403, (through, device))

    async def test_nor_an_answer_with_a_shortcut_s_token_for_home(self):
        with mock.patch.object(app_mod.ask_mod, "who", lambda token, door: "Lab iPad" if door == "home" else None), \
                mock.patch.object(app_mod.ask_mod, "answer", mock.AsyncMock(return_value={"say": "Your note."})):
            for headers, status in (({}, 200), *((through, 403) for through in self.THROUGH)):
                async with self.here.post(self.url("/puck/ask"), json={"text": "my last note?"}, headers=headers) as r:
                    self.assertEqual(r.status, status, headers)

    async def test_the_log_says_where_to_look(self):
        app_mod._WARNED.clear()
        with self.assertLogs("puck", "WARNING") as said:
            await self.check(self.here, "0a:00:00:00:00:99", **self.THROUGH[0])
        self.assertTrue(any("Funnel" in line for line in said.output), said.output)

    # what must stay as it was

    async def test_the_paired_watch_gets_in_that_way_too(self):
        through = self.THROUGH[0]
        _, got = await self.check(self.here, **self.proving("7e" * 16), **through)
        async with self.here.ws_connect(self.url("/xiaozhi/v1/"), headers={
                "Device-Id": WATCH, "Authorization": f"Bearer {got['websocket']['token']}", **through}):
            self.assertTrue(await self.until(lambda: WATCH in self.live()))

    async def test_everybody_at_home_and_on_this_machine_is_as_before(self):
        for http in (self.here, await self.machine("127.0.0.9")):
            status, got = await self.check(http, "0a:00:00:00:00:99")
            self.assertEqual((status, got["websocket"]["token"]), (200, self.ctx.settings.token))


class WhatAStrangerHasPuckWriteDown(Network):
    """Anybody at home, with no token or the one that everybody there is handed, had Puck write to its disk whatever
    they liked, of any length and as often as they liked: gigabytes a minute."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ctx.at_home = True
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root, mine = logging.getLogger(), privlog.PrivateLog(self.folder)
        mine.setFormatter(logging.Formatter("%(message)s"))
        mine.addFilter(lambda record: record.name != "aiohttp.access")   # (off in the server: app.LISTENER)
        root.addHandler(mine)
        self.addCleanup(mine.close)
        self.addCleanup(root.removeHandler, mine)
        self.addCleanup(root.setLevel, root.level)
        root.setLevel(logging.INFO)
        self.enterContext(mock.patch.multiple(privlog, create=True, _minute=time.monotonic(), _lines={}))
        app_mod._WARNED.clear()
        self.stranger, self.other = await self.machine("127.0.0.66"), await self.machine("127.0.0.9")

    def log(self) -> list[str]:
        return [e["MESSAGE"] for e in privlog.read_lines(date.today(), self.folder)]

    @staticmethod
    def hello(kind: str, version: str = "1.0", elf: str = OLD) -> dict:
        return {"application": {"version": version, "elf_sha256": elf}, "board": {"type": kind, "ip": version}}

    async def test_long_lines(self):
        for kind in ("puck-watch", "puck-os", "x" * 100_000):
            await self.check(self.stranger, "0a:00:00:00:00:99", self.hello(kind, "v" * 100_000, "e" * 100_000))
        await self.check(self.stranger, "d" * 7000, self.hello("puck-os"))
        self.assertGreaterEqual(len(self.log()), 4)
        self.assertLess(max(map(len, self.log())), 500)
        self.assertLess(app_mod.DEVICES_FILE.stat().st_size, 2000)

    async def test_many_lines(self):
        for i in range(300):
            await self.check(self.stranger, f"0a:00:00:00:{i // 250:02x}:{i % 250:02x}", self.hello("puck-os"))
        self.assertLess(len(self.log()), 210)

    async def test_or_through_a_channel(self):
        class Noting(FakeSession):
            async def handle_text(self, raw):
                asyncio.create_task(self.note())   # (as a session does much of its work)

            async def note(self):
                logging.getLogger("puck_server.session").info("abort (user)")
        with mock.patch.object(app_mod, "Session", Noting):
            _, ws = await self.open(self.stranger, self.ctx.settings.token, "0a:00:00:00:00:99")
            for _ in range(500):
                await ws.send_json({"type": "abort"})
            await ws.close()
        self.assertGreater(len(self.log()), 100)
        self.assertLess(len(self.log()), 210)

    async def test_nor_in_the_systems_journal(self):
        """(A program of Puck's as systemd runs it, whose stderr is the journal.)"""
        code = ("import logging, sys; from pathlib import Path; from puck_server import privlog\n"
                "privlog.LOG_DIR = Path(sys.argv[1]); privlog.setup(logging.Formatter('%(message)s'))\n"
                "getattr(privlog, 'STRANGER', privlog.DEVICE).set('192.168.0.66')\n"
                "for i in range(1000): logging.info('config check from %s', i)\n")
        done = subprocess.run([sys.executable, "-c", code, str(self.folder)], capture_output=True, text=True,
                              env={**os.environ, "PYTHONPATH": str(Path(privlog.__file__).parents[1])}, timeout=60)
        self.assertGreater(len(done.stderr.splitlines()), 100, done.stderr)
        self.assertLess(len(done.stderr.splitlines()), 210)
        self.assertLess(len(self.log()), 210)

    async def test_the_log_says_once_that_there_was_more(self):
        for _ in range(260):
            await self.check(self.stranger, "0a:00:00:00:00:99")
        self.assertEqual([line for line in self.log() if "no more of them" in line], self.log()[-1:])
        self.assertIn("127.0.0.66", self.log()[-1])

    async def test_the_paired_watchs_version_is_known_whatever_made_up_ones_there_are(self):
        for i in range(20):
            await self.check(self.stranger, f"0a:00:00:00:00:{i:02x}", self.hello("puck-watch"))
        await self.proved_token(self.other)
        self.assertEqual(self.ctx.watch_apps.get(WATCH), WATCH_HELLO["application"]["version"])
        self.assertLessEqual(len(self.ctx.watch_apps), 20)

    async def test_nobody_waits_for_the_disk_while_a_check_is_written_down(self):
        """(On the event loop each was a sync of the disk that every conversation waited for.)"""
        on, sync = [], os.fsync

        def slow(fd):
            on.append(threading.get_ident())
            for _ in range(500):   # (the first goes on until all of them have come, where they can)
                if len(on) > 1 or on[0] == threading.main_thread().ident or len(self.ctx.devices) >= 12:
                    break
                time.sleep(0.01)
            sync(fd)
        with mock.patch.object(app_mod.os, "fsync", slow):
            await asyncio.gather(*(self.check(self.stranger, f"0a:00:00:00:00:{i:02x}", self.hello("puck-os"))
                                   for i in range(12)))
        self.assertNotIn(threading.get_ident(), on)
        self.assertEqual(len(on), 2, "one write has all that came while the last was going on")
        self.assertEqual(json.loads(app_mod.DEVICES_FILE.read_text()), self.ctx.devices)

    # what must stay as it was

    async def test_a_device_that_is_really_there_is_in_the_log_all_the_same(self):
        for _ in range(260):
            await self.check(self.stranger, "0a:00:00:00:00:99")
        await self.check(self.other, "0a:00:00:00:00:01")
        self.assertIn("config check from 0a:00:00:00:00:01", self.log()[-1])

    async def test_and_so_is_everything_of_the_paired_watchs(self):
        for _ in range(260):
            await self.proved_token(self.other)
        self.assertEqual(sum(line.startswith(f"config check from {WATCH}") for line in self.log()), 260)

    async def test_and_the_next_minute_the_stranger_is_too(self):
        for _ in range(260):
            await self.check(self.stranger, "0a:00:00:00:00:99")
        privlog._minute -= 61
        await self.check(self.stranger, "0a:00:00:00:00:98")
        self.assertIn("config check from 0a:00:00:00:00:98", self.log()[-1])

    async def test_a_save_asked_for_later_is_the_one_kept(self):
        began, go_on, sync = threading.Event(), threading.Event(), os.fsync

        def held(fd):
            if not began.is_set():
                began.set()
                go_on.wait(5)
            sync(fd)
        with mock.patch.object(app_mod.os, "fsync", held):
            checking = asyncio.create_task(self.check(self.stranger, "0a:00:00:00:00:01", self.hello("puck-os")))
            self.assertTrue(await asyncio.to_thread(began.wait, 5))
            self.ctx.devices["0a:00:00:00:00:01"]["offer"] = {"elf": NEW, "tries": 1, "offers": 0}
            threading.Timer(0.05, go_on.set).start()
            self.assertTrue(self.ctx.save_devices())
            await checking
        self.assertEqual(json.loads(app_mod.DEVICES_FILE.read_text())["0a:00:00:00:00:01"]["offer"]["tries"], 1)


class InAnotherTown(Connections, quick.Case):
    """Where Puck itself is, looked up once, was kept for twelve hours of being awake. A laptop taken from one home to
    another noticed the other network within a minute, and went on with the first town's time and weather."""

    async def asyncSetUp(self):
        self.asked, self.town = [], "Baltimore"

        async def ask(ip):
            self.asked.append(ip)
            return location.Place(self.town, "", "France" if self.town == "Lyon" else "United States", "", "")
        self.locator = location.Locator()
        for p in (mock.patch.object(self.locator, "_ask", ask), mock.patch.object(homenet, "current", homenet._linux)):
            p.start()
            self.addCleanup(p.stop)
        self.keeper = announce.Keeper(types.SimpleNamespace(locator=self.locator), 8000, "t")
        self.keeper.announcer = mock.AsyncMock()
        self.wifi(HOME_ROUTER)
        await self.keeper.check()
        self.assertEqual((await self.locator.where("")).city, "Baltimore")

    async def test_it_is_looked_up_again(self):
        self.town = "Lyon"
        self.joins(CAFE_ROUTER, address="10.40.0.23", gateway="10.40.0.1")
        with self.assertLogs("puck_server.announce", "WARNING"):   # (not home, until it is made one)
            await self.keeper.check()
        self.assertEqual((await self.locator.where("")).city, "Lyon")
        self.assertEqual((await self.locator.where("192.168.0.31")).city, "Lyon")
        self.assertEqual(len(self.asked), 2)

    async def test_and_an_answer_on_its_way_from_before_isnt_kept(self):
        came, answer = asyncio.Event(), asyncio.get_running_loop().create_future()

        async def slow(ip):
            came.set()
            return await answer
        self.locator._cache.clear()
        with mock.patch.object(self.locator, "_ask", slow):
            asking = asyncio.create_task(self.locator.where(""))
            await came.wait()
            self.joins(CAFE_ROUTER)
            with self.assertLogs("puck_server.announce", "WARNING"):
                await self.keeper.check()
            answer.set_result(location.Place("Baltimore", "", "United States", "", ""))
            await asking
        self.town = "Lyon"
        self.assertEqual((await self.locator.where("")).city, "Lyon")

    async def test_a_look_up_that_failed_before_there_was_a_network_is_made_again_once_there_is(self):
        """A laptop just opened: a failure is kept for ten minutes, and the Wi-Fi is there in five seconds."""
        self.keeper = announce.Keeper(types.SimpleNamespace(locator=self.locator), 8000, "t")
        self.keeper.announcer = mock.AsyncMock()
        self.locator._cache.clear()
        self.routes.clear()
        with self.assertLogs("puck_server.homenet", "WARNING"), self.assertLogs("puck_server.announce", "WARNING"):
            await self.keeper.check()   # (no network: it can't be told which)
        with mock.patch.object(self.locator, "_ask", mock.AsyncMock(return_value=None)):
            self.assertIsNone(await self.locator.where(""))
        self.wifi(HOME_ROUTER)
        await self.keeper.check()
        self.assertEqual((await self.locator.where("")).city, "Baltimore")

    # what must stay as it was

    async def test_on_the_same_network_it_is_asked_once(self):
        await self.locator.where("8.8.8.8")   # (a watch away from home: that address's own place)
        for router in (HOME_ROUTER, None, HOME_ROUTER):   # (its router can't always be told)
            self.wifi(router)
            await self.keeper.check()
            await self.locator.where("")
        self.assertEqual(self.asked, ["", "8.8.8.8"])

    async def test_a_watch_s_own_place_away_is_kept_when_puck_moves(self):
        await self.locator.where("8.8.8.8")
        self.joins(CAFE_ROUTER)
        with self.assertLogs("puck_server.announce", "WARNING"):
            await self.keeper.check()
        await self.locator.where("8.8.8.8")
        self.assertEqual(self.asked, ["", "8.8.8.8"])


class InTheFirstMinuteInACafe(Connections, Network):
    """Puck looks at its network once a minute, and until it has it answers a cafe as it does its home. A stranger who
    began a conversation in that minute kept it, and went on being read the notebook once Puck knew where it was."""

    GUEST = "0a:00:00:00:00:99"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        p = mock.patch.object(homenet, "current", homenet._linux)
        p.start()
        self.addCleanup(p.stop)
        self.ctx.network_looked_at = types.MethodType(
            getattr(app_mod.Context, "network_looked_at", lambda ctx: None), self.ctx)
        self.keeper = announce.Keeper(self.ctx, 8000, "t")
        self.keeper.announcer = mock.AsyncMock()
        self.wifi(HOME_ROUTER)
        await self.keeper.check()
        self.assertTrue(self.ctx.at_home)
        self.there = await self.machine("127.0.0.66")

    async def in_the_cafe(self) -> None:
        self.joins(CAFE_ROUTER, address="10.40.0.23", gateway="10.40.0.1")
        with self.assertLogs(level="WARNING"):
            await self.keeper.check()
        self.assertFalse(self.ctx.at_home)

    async def ended(self, ws, within: float = 5.0) -> bool:
        try:
            return (await ws.receive(within)).type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED)
        except asyncio.TimeoutError:
            return False

    async def goes_on(self, ws) -> bool:
        return not await self.ended(ws, 0.3)

    async def test_a_strangers_conversation_ends_when_puck_knows_where_it_is(self):
        for token, device in ((self.ctx.settings.token, self.GUEST),
                              (self.away.lan_token(WATCH, proved=False), WATCH)):   # (anybody can say its id)
            self.wifi(HOME_ROUTER)
            await self.keeper.check()
            status, ws = await self.open(self.there, token, device)
            self.assertEqual(status, 101)
            await self.in_the_cafe()
            self.assertTrue(await self.ended(ws), device)
            self.assertTrue(await self.until(lambda: device not in self.live()))

    async def test_and_one_from_a_network_it_joined_beside_its_home(self):
        _, at_home = await self.open(await self.machine("127.0.0.9"), self.ctx.settings.token, "0a:00:00:00:00:01")
        _, stranger = await self.open(self.there, self.ctx.settings.token, self.GUEST)
        self.routers["127.0.0.65", "eth0"] = CAFE_ROUTER
        self.routes.append(by("eth0", "127.0.0.65", "127.0.0.64", 900))
        self.links.append({"dst": "127.0.0.64/28", "dev": "eth0", "prefsrc": "127.0.0.64"})
        with self.assertLogs(level="WARNING"):
            await self.keeper.check()
        self.assertTrue(await self.ended(stranger))
        self.assertTrue(await self.goes_on(at_home))
        await at_home.close()

    # what must stay as it was

    async def test_the_watchs_own_conversation_goes_on(self):
        _, ws = await self.open(self.there, await self.proved_token(self.there))
        await self.in_the_cafe()
        self.assertTrue(await self.goes_on(ws))
        await ws.close()

    async def test_wherever_the_watch_is(self):
        """From away it comes by this machine's own Funnel, which isn't at home by any look at the network."""
        ws = await self.public.ws_connect("/xiaozhi/v1/", headers={
            **self.bearer(self.away.voice_token(WATCH)), "Host": HOST, "X-Forwarded-For": "8.8.8.8"})
        await self.keeper.check()
        await self.in_the_cafe()
        await self.keeper.check()
        self.assertTrue(await self.goes_on(ws))
        await ws.close()

    async def test_and_this_machines_own_simulators(self):
        _, ws = await self.open(self.lan.session, self.ctx.settings.token, "sim:devsim")
        await self.in_the_cafe()
        self.assertTrue(await self.goes_on(ws))
        await ws.close()

    async def test_only_a_simulator_says_whether_it_is_reasoned_for(self):
        """devsim.py times it both ways. A watch gets what is set, whatever it says."""
        for device, said, reasons in (("sim:devsim", "1", True), ("sim:devsim", "0", False), ("sim:devsim", "yes", None),
                                      ("sim:devsim", None, None), (self.GUEST, "1", None)):
            headers = self.bearer(self.ctx.settings.token, device) | ({"Puck-Reason": said} if said else {})
            ws = await self.lan.session.ws_connect(self.url("/xiaozhi/v1/"), headers=headers)
            self.assertIs(getattr(app_mod._live_sessions(self.ctx)[device], "reasons", None), reasons, (device, said))
            await ws.close()

    async def test_at_home_a_look_at_the_network_ends_nobodys(self):
        _, ws = await self.open(self.there, self.ctx.settings.token, self.GUEST)
        for router in (HOME_ROUTER, None):   # (its router can't always be told)
            self.wifi(router)
            await self.keeper.check()
        self.assertTrue(await self.goes_on(ws))
        await ws.close()


if __name__ == "__main__":
    unittest.main()
