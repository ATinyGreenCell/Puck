"""What anyone at home could do with the voice channel, after an audit (2026-12-19): be a paired body with the
token every LAN client is handed (and so end its connection from away, and write readings under its name),
hold channels open without ever saying hello, push the day's conversation out with made-up simulators, and
leave a conversation that had ended on disk."""

import asyncio
import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from puck_server import app as app_mod

import quick
from test_away import HOST, KEY, away_ctx
from test_updates import PUCK, ReleaseDir

WATCH = "02:00:00:00:00:0c"
WATCH_KEY = "33" * 32
WATCH_HELLO = {"application": {"version": "1.6.10", "name": "puck-watch"},
               "board": {"type": "puck-watch", "name": "puck-watch"}}


class FakeSession:
    """Stands in for session.Session: what the voice channel does around it is what is tested here."""

    def __init__(self, ws, ctx, device, own_key=False, **_):
        self.ws, self.device, self.ended, self.own_key = ws, device, False, own_key

    async def handle_text(self, raw):
        pass

    async def handle_audio(self, data):
        pass

    async def close(self):
        self.ended = True


class Listeners(quick.Case):
    async def asyncSetUp(self):
        self.release = ReleaseDir()   # (devices.json and the rest in a temporary folder)
        self.addCleanup(self.release.close)
        self.ctx = away_ctx(self.release.root / "away")
        self.away = self.ctx.away
        for device, key in ((PUCK, KEY), (WATCH, WATCH_KEY)):
            self.away.check_key(device, key)
            self.away.approve(self.away.code_for(device, key), device)
        self.enterContext(mock.patch.object(app_mod, "Session", FakeSession))
        self.lan = TestClient(TestServer(app_mod.build_app(self.ctx, warm_up=False)))
        self.public = TestClient(TestServer(app_mod.build_away_app(self.ctx)))
        await self.lan.start_server()
        await self.public.start_server()
        self.addAsyncCleanup(self.lan.close)
        self.addAsyncCleanup(self.public.close)

    def live(self):
        return app_mod._live_sessions(self.ctx)

    async def until(self, what, seconds=3.0):
        for _ in range(int(seconds / 0.02)):
            if what():
                return True
            await asyncio.sleep(0.02)
        return False

    def bearer(self, token, device=WATCH):
        return {"Device-Id": device, "Authorization": f"Bearer {token}"}


class APairedBodyIsNotEveryone(Listeners):
    async def test_it_gets_a_token_of_its_own_at_home_in_a_signed_reply(self):
        nonce = "0f" * 16
        resp = await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO, headers={"Device-Id": WATCH, "X-Puck-Nonce": nonce})
        body = await resp.read()
        token = json.loads(body)["websocket"]["token"]
        # (no proof of its key: a token of its own, but the one that decides nothing only the key may -- fixes/)
        self.assertEqual(token, self.away.lan_token(WATCH, proved=False))
        self.assertNotEqual(token, self.away.lan_token(WATCH))
        self.assertNotEqual(token, self.ctx.settings.token)
        self.assertNotEqual(token, self.away.voice_token(WATCH), "overheard at home, it must not open Funnel too")
        mac = hmac.new(bytes.fromhex(WATCH_KEY), b"nonce:" + nonce.encode() + b"\n" + body, hashlib.sha256).hexdigest()
        self.assertEqual(resp.headers["X-Puck-Sig"], mac, "the watch believes it only signed (Way.kt)")
        # the bench puck, as its firmware asks (it keeps url and token from the same reply)
        puck = {"application": {"version": "2.6.0", "elf_sha256": "aa" * 32}, "board": {"type": "puck-os"}}
        resp = await self.lan.post("/xiaozhi/ota/", json=puck, headers={"Device-Id": PUCK})
        self.assertEqual((await resp.json())["websocket"]["token"], self.away.lan_token(PUCK, proved=False))
        # a body with no key here yet still gets the shared one (devsim, a watch not yet paired)
        resp = await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO, headers={"Device-Id": "02:00:00:00:00:99"})
        self.assertEqual((await resp.json())["websocket"]["token"], self.ctx.settings.token)

    async def test_the_shared_token_does_not_open_its_channel(self):
        shared, own = self.ctx.settings.token, self.away.lan_token(WATCH)
        for headers in (self.bearer(shared), self.bearer(shared, WATCH.upper()), self.bearer(own, WATCH.upper()),
                        self.bearer(self.away.voice_token(WATCH)), self.bearer(self.away.lan_token(PUCK))):
            resp = await self.lan.get("/xiaozhi/v1/", headers=headers)
            self.assertEqual(resp.status, 401, headers)
        ws = await self.lan.ws_connect("/xiaozhi/v1/", headers=self.bearer(own))
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        self.assertTrue(self.live()[WATCH].own_key)
        await ws.close()

    async def test_a_channel_opened_without_a_proof_of_the_key_talks_but_decides_nothing(self):
        """An older watch app, or anyone at home who says the watch's Device-Id: the config check hands it the
        unproved token, which opens the channel -- and a fix to Puck's code can't be decided over it (fixes/)."""
        ws = await self.lan.ws_connect("/xiaozhi/v1/", headers=self.bearer(self.away.lan_token(WATCH, proved=False)))
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        self.assertFalse(self.live()[WATCH].own_key)
        await ws.close()

    async def test_nor_end_its_connection_from_away(self):
        watch = await self.public.ws_connect("/xiaozhi/v1/", headers={**self.bearer(self.away.voice_token(WATCH)),
                                                                     "Host": HOST})
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        on_the_wrist = self.live()[WATCH]
        resp = await self.lan.get("/xiaozhi/v1/", headers=self.bearer(self.ctx.settings.token))
        self.assertEqual(resp.status, 401)
        await asyncio.sleep(0.2)
        self.assertIs(self.live().get(WATCH), on_the_wrist)
        self.assertFalse(on_the_wrist.ended)
        await watch.close()

    async def test_unpairing_ends_its_channel_at_home_too_and_voids_its_token(self):
        own = self.away.lan_token(WATCH)
        ws = await self.lan.ws_connect("/xiaozhi/v1/", headers=self.bearer(own))
        self.assertTrue(await self.until(lambda: app_mod._away_sessions(self.ctx).get(WATCH)))
        resp = await self.lan.post("/puck/debug/net/unpair", json={"device": WATCH}, headers={"X-Puck-Debug": "1"})
        self.assertEqual(resp.status, 200)
        msg = await asyncio.wait_for(ws.receive(), 5)
        self.assertIn(msg.type, (WSMsgType.CLOSE, WSMsgType.CLOSED))
        await ws.close()
        self.assertEqual((await self.lan.get("/xiaozhi/v1/", headers=self.bearer(own))).status, 401)

    async def test_tokens_and_keys_are_compared_in_constant_time(self):
        with mock.patch("hmac.compare_digest", wraps=hmac.compare_digest) as compared:
            resp = await self.lan.get("/xiaozhi/v1/", headers=self.bearer("not-the-token", "someone"))
            self.assertEqual(resp.status, 401)
            self.assertTrue(compared.called, "the shared token was compared with !=")
            compared.reset_mock()
            self.away.check_key("02:00:00:00:00:07", "ab" * 32, "203.0.113.9")
            self.away.check_key("02:00:00:00:00:07", "ab" * 32, "203.0.113.9")   # the same key, waiting
            self.assertTrue(compared.called, "a waiting key (the puck's own once approved) was compared with ==")


class Channels(Listeners):
    async def test_one_that_never_says_hello_is_closed(self):
        with mock.patch.object(app_mod, "HELLO_WITHIN_S", 0.3):
            quiet = await self.lan.ws_connect("/xiaozhi/v1/", headers=self.bearer(self.ctx.settings.token, "quiet"))
            polite = await self.lan.ws_connect("/xiaozhi/v1/", headers=self.bearer(self.ctx.settings.token, "polite"))
            await polite.send_str(json.dumps({"type": "hello"}))
            msg = await asyncio.wait_for(quiet.receive(), 3)
            self.assertEqual((msg.type, msg.data), (WSMsgType.CLOSE, 4002))
            self.assertTrue(await self.until(lambda: "quiet" not in self.live()))
            await asyncio.sleep(0.4)
            self.assertIn("polite", self.live(), "a hello keeps it, as before")
            await polite.close()

    async def connect(self, device, token=None):
        return await self.lan.ws_connect("/xiaozhi/v1/", headers=self.bearer(token or self.ctx.settings.token, device))

    async def test_one_that_goes_while_it_is_answered_is_no_error(self):
        """The watch had sent what it measured, and Puck was restarted while it kept that. In its log it stood as an error, and
        so in the night's report (2026-12-24)."""
        async def too_late(session, raw):
            if "hello" not in raw:
                await session.ws.close()
                raise ConnectionResetError("puck disconnected")   # (as Session.send_json does)

        with mock.patch.object(FakeSession, "handle_text", too_late), self.assertNoLogs("aiohttp.server", "ERROR"):
            ws = await self.connect("watch")
            session = self.live()["watch"]
            await ws.send_str(json.dumps({"type": "hello"}))
            await ws.send_str(json.dumps({"type": "body_log"}))
            self.assertEqual((await asyncio.wait_for(ws.receive(), 3)).type, WSMsgType.CLOSE)
            self.assertTrue(await self.until(lambda: session.ended), "and all it held is let go of, as always")
            await asyncio.sleep(0.2)   # (the error came a moment later)
        self.assertNotIn("watch", self.live())

    async def test_from_one_address_only_so_many(self):
        with mock.patch.object(app_mod, "MAX_CHANNELS_PER_ADDRESS", 2), mock.patch.object(app_mod, "MAX_SHARED_CHANNELS", 10):
            socks = [await self.connect("a"), await self.connect("b")]
            resp = await self.lan.get("/xiaozhi/v1/", headers=self.bearer(self.ctx.settings.token, "c"))
            self.assertEqual(resp.status, 503)
            socks.append(await self.connect("a"))   # the same body again: its old one ends, so it doesn't count
            socks.append(await self.connect(WATCH, self.away.lan_token(WATCH)))   # a paired body's own: counted apart
            for ws in socks:
                await ws.close()

    async def test_and_only_so_many_in_all(self):
        with mock.patch.object(app_mod, "MAX_CHANNELS_PER_ADDRESS", 10), mock.patch.object(app_mod, "MAX_SHARED_CHANNELS", 3):
            socks = [await self.connect(d) for d in "abc"]
            resp = await self.lan.get("/xiaozhi/v1/", headers=self.bearer(self.ctx.settings.token, "d"))
            self.assertEqual(resp.status, 503)
            socks.append(await self.connect(WATCH, self.away.lan_token(WATCH)))   # strangers can't keep it out
            for ws in socks:
                await ws.close()
            self.assertTrue(await self.until(lambda: not app_mod._channel_info(self.ctx)), "and closed, they are let go of")


def bare_context() -> app_mod.Context:
    ctx = object.__new__(app_mod.Context)
    ctx._conversations, ctx._saving, ctx._save_again = {}, None, False
    return ctx


class SimulatorsKeepToThemselves(unittest.TestCase):
    def test_they_never_push_the_days_conversation_out(self):
        ctx = bare_context()
        day = ctx.conversation_for(WATCH)
        day.messages.append({"role": "user", "content": "The titer on plate 3 was 4 times 10 to the 9."})
        day._touched -= 600   # they last spoke ten minutes ago: the one idle longest
        for i in range(app_mod.MAX_CONVERSATIONS + 4):
            ctx.conversation_for(f"sim:{i}")
        self.assertIs(ctx.conversation_for(WATCH), day)
        self.assertLessEqual(sum(d.startswith("sim:") for d in ctx._conversations), app_mod.MAX_SIM_CONVERSATIONS)


class AnEndedConversationIsNotKept(quick.Case):
    async def test_not_even_when_a_simulator_is_first_in_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "conversations.json"
            with mock.patch.object(app_mod, "CONVERSATIONS_FILE", file):
                ctx = bare_context()
                test = ctx.conversation_for("sim:00:00:00:00:01")   # devsim, first after a restart
                test.messages.append({"role": "user", "content": "a test"})
                day = ctx.conversation_for(WATCH)
                day.messages += [{"role": "user", "content": "The freezer log PIN is 4471."},
                                 {"role": "assistant", "content": "Got it."}]
                ctx.save_conversation(WATCH)
                await ctx._saving
                self.assertIn("4471", file.read_text())
                day._touched -= app_mod.CONVERSATION_TTL_S + 60   # a day and a minute later...
                for m in day.messages:
                    m["at"] -= app_mod.CONVERSATION_TTL_S + 60
                test._touched -= 3600                             # ...with the simulator used an hour ago
                ctx.forget_expired()
                if ctx._saving is not None:
                    await ctx._saving
                self.assertNotIn("4471", file.read_text() if file.exists() else "")
                self.assertEqual(list(ctx._conversations), ["sim:00:00:00:00:01"])


if __name__ == "__main__":
    unittest.main()


class OffHome(Listeners):
    """On a network that isn't home (homenet.py; an audit, 2026-12-20): a laptop at a cafe gave the token that opens a
    conversation with Puck to anything that asked. Now: none for a device that isn't paired, the paired watch as at
    home, and this machine's own simulator still welcome."""

    @staticmethod
    def stranger(**headers):
        return {"X-Forwarded-For": "192.168.7.20", **headers}   # (seen as another machine, not this one)

    async def another_machine(self):
        """One on the same network as Puck, which came through no proxy: 127.0.0.2, not this machine's 127.0.0.1."""
        import aiohttp
        http = aiohttp.ClientSession(f"http://127.0.0.1:{self.lan.server.port}",
                                     connector=aiohttp.TCPConnector(local_addr=("127.0.0.2", 0)))
        self.addAsyncCleanup(http.close)
        return http

    async def test_a_device_that_is_not_paired_gets_no_token(self):
        self.ctx.at_home = False
        resp = await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO,
                                   headers=self.stranger(**{"Device-Id": "02:00:00:00:00:98"}))
        self.assertEqual(resp.status, 403)
        reply = await resp.json()
        self.assertEqual(reply["error"], "not a home network")
        self.assertNotIn("websocket", reply)

    @staticmethod
    def proof(nonce: str, device: str = WATCH, key: str = WATCH_KEY) -> str:
        """What the watch sends (X-Puck-Proof): HMAC-SHA256 with its key of "proof:<nonce>\n<Device-Id>"."""
        return hmac.new(bytes.fromhex(key), b"proof:" + nonce.encode() + b"\n" + device.encode(), hashlib.sha256).hexdigest()

    def proven(self, nonce: str = "0f" * 16, **more):
        return self.stranger(**{"Device-Id": WATCH, "X-Puck-Nonce": nonce, "X-Puck-Proof": self.proof(nonce), **more})

    async def test_a_proof_of_the_key_gets_the_token_a_fix_may_be_decided_over(self):
        self.ctx.at_home = True
        resp = await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO, headers=self.proven("1f" * 16))
        token = json.loads(await resp.read())["websocket"]["token"]
        ws = await self.lan.ws_connect("/xiaozhi/v1/", headers=self.stranger(**self.bearer(token)))
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        self.assertTrue(self.live()[WATCH].own_key)
        await ws.close()

    async def test_the_paired_watch_goes_on_working(self):
        self.ctx.at_home = False
        resp = await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO, headers=self.proven())
        self.assertEqual(resp.status, 200)
        token = json.loads(await resp.read())["websocket"]["token"]   # (for this one check: Away.token_for_check)
        self.assertIn("X-Puck-Sig", resp.headers)
        ws = await self.lan.ws_connect("/xiaozhi/v1/", headers=self.stranger(**self.bearer(token)))
        self.assertTrue(await self.until(lambda: WATCH in self.live()))
        await ws.close()

    async def test_the_shared_token_opens_no_channel_off_home(self):
        self.ctx.at_home = False
        resp = await self.lan.get("/xiaozhi/v1/", headers=self.stranger(**self.bearer(self.ctx.settings.token, "someone")))
        self.assertEqual(resp.status, 403)

    async def test_this_machine_s_own_simulator_is_still_welcome(self):
        self.ctx.at_home = False
        resp = await self.lan.post("/xiaozhi/ota/", json={}, headers={"Device-Id": "sim:devsim"})
        self.assertEqual((await resp.json())["websocket"]["token"], self.ctx.settings.token)

    async def test_at_home_as_before(self):
        self.ctx.at_home = True
        resp = await (await self.another_machine()).post("/xiaozhi/ota/", json=WATCH_HELLO,
                                                         headers={"Device-Id": "02:00:00:00:00:98"})
        self.assertEqual((await resp.json())["websocket"]["token"], self.ctx.settings.token)

    async def test_off_home_naming_the_paired_watch_is_not_enough(self):
        """(a second audit: its Device-Id is on the air, and was all it took to be handed its own token off home)"""
        self.ctx.at_home = False
        for headers in ({"Device-Id": WATCH}, {"Device-Id": WATCH, "X-Puck-Nonce": "0f" * 16}):
            resp = await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO, headers=self.stranger(**headers))
            self.assertEqual(resp.status, 403, headers)
            self.assertNotIn(self.away.lan_token(WATCH), await resp.text())

    async def test_a_wrong_proof_is_refused_at_home_too(self):
        for at_home in (True, False):
            self.ctx.at_home = at_home
            for nonce, proof in (("0f" * 16, self.proof("0e" * 16)), ("0f" * 16, self.proof("0f" * 16, key="44" * 32)),
                                 ("not-hex", self.proof("not-hex"))):
                resp = await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO, headers=self.stranger(
                    **{"Device-Id": WATCH, "X-Puck-Nonce": nonce, "X-Puck-Proof": proof}))
                self.assertEqual(resp.status, 403, (at_home, nonce))
                self.assertEqual((await resp.json())["error"], "wrong proof")

    async def test_a_proof_is_good_once(self):
        self.ctx.at_home = False
        self.assertEqual((await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO, headers=self.proven("1a" * 16))).status, 200)
        again = await self.lan.post("/xiaozhi/ota/", json=WATCH_HELLO, headers=self.proven("1a" * 16))
        self.assertEqual(again.status, 403, "a proof overheard once, played back")

    async def test_at_home_an_older_watch_app_without_a_proof_is_taken_and_said_once(self):
        self.ctx.at_home = True
        app_mod._SAID_UNPROVEN.discard(WATCH)
        with self.assertLogs("puck", "INFO") as said:   # (app.py's logger)
            other = await self.another_machine()
            for _ in range(2):
                resp = await other.post("/xiaozhi/ota/", json=WATCH_HELLO,
                                        headers={"Device-Id": WATCH, "X-Puck-Nonce": "0f" * 16})
                self.assertEqual(json.loads(await resp.read())["websocket"]["token"],
                                 self.away.lan_token(WATCH, proved=False))
        self.assertEqual(sum("sent no proof of its key" in line for line in said.output), 1)

    async def test_from_another_machine_with_no_proxy_header(self):
        """(as the second audit asked: a client bound to 127.0.0.2, which is not this machine's 127.0.0.1)"""
        import aiohttp
        self.ctx.at_home = False
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(local_addr=("127.0.0.2", 0))) as other:
            base = f"http://127.0.0.1:{self.lan.server.port}"
            r = await other.post(base + "/xiaozhi/ota/", json=WATCH_HELLO, headers={"Device-Id": WATCH})
            self.assertEqual(r.status, 403)
            r = await other.post(base + "/xiaozhi/ota/", json=WATCH_HELLO, headers={"Device-Id": "02:00:00:00:00:98"})
            self.assertEqual(r.status, 403)
            nonce = "2b" * 16
            r = await other.post(base + "/xiaozhi/ota/", json=WATCH_HELLO, headers={
                "Device-Id": WATCH, "X-Puck-Nonce": nonce, "X-Puck-Proof": self.proof(nonce)})
            token = json.loads(await r.read())["websocket"]["token"]
            ws = await other.ws_connect(base + "/xiaozhi/v1/", headers=self.bearer(token))
            self.assertTrue(await self.until(lambda: WATCH in self.live()))
            self.assertTrue(self.live()[WATCH].own_key)
            await ws.close()
