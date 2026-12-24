"""Away from home: only a paired puck gets through the Funnel listener (config check, voice, downloads),
pairing needs the code the puck shows, the debug endpoints are never reachable from away, and the
Wi-Fi list reaches the puck sealed with its key, only when it is out of date, never in the clear."""

import asyncio
import json
import logging
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from cryptography.exceptions import InvalidTag

from puck_server import app as app_mod
from puck_server import away as away_mod
from puck_server.away import Away, unseal

import quick
from test_updates import NEW, NEW_BYTE, OLD, PUCK, ReleaseDir, make_ctx

logging.getLogger("puck.away").setLevel(logging.ERROR)  # pairing requests are expected here

KEY = "11" * 32
OTHER_KEY = "22" * 32
HOST = "your-server.your-tailnet.ts.net"


def new_away(root: Path) -> Away:
    return Away(root, HOST, detect=False)


class Pairing(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.away = new_away(self.root)

    def test_an_unknown_key_waits_for_its_code(self):
        self.assertFalse(self.away.check_key(PUCK, KEY, "203.0.113.5"))
        [pending] = self.away.pending_list()
        self.assertEqual((pending["device"], pending["code"], pending["from"]), (PUCK, self.away.code_for(PUCK, KEY), "203.0.113.5"))
        with self.assertRaises(ValueError):
            self.away.approve("000000")
        self.assertEqual(self.away.approve(self.away.code_for(PUCK, KEY).lower()), PUCK)  # as typed
        self.assertTrue(self.away.check_key(PUCK, KEY))
        self.assertEqual(self.away.pending_list(), [])
        # kept across restarts, in a file only this user can read
        self.assertTrue(new_away(self.root).check_key(PUCK, KEY))
        self.assertEqual((self.root / "puck_keys.json").stat().st_mode & 0o777, 0o600)

    def test_a_new_key_needs_approving_again_and_the_old_one_works_until_then(self):
        self.away.check_key(PUCK, KEY)
        self.away.approve(self.away.code_for(PUCK, KEY))
        self.assertFalse(self.away.check_key(PUCK, OTHER_KEY))
        self.assertTrue(self.away.check_key(PUCK, KEY))
        with self.assertRaisesRegex(ValueError, "already paired"):  # a paired puck keeps its key...
            self.away.approve(self.away.code_for(PUCK, OTHER_KEY), PUCK)
        self.assertTrue(self.away.check_key(PUCK, KEY))
        self.away.approve(self.away.code_for(PUCK, OTHER_KEY), PUCK, replace=True)  # ...unless replaced
        self.assertFalse(self.away.check_key(PUCK, KEY))

    def test_strangers_cannot_crowd_out_the_puck_or_grow_the_list(self):
        self.away.check_key(PUCK, KEY)
        for i in range(100):
            self.away.check_key(PUCK, f"{i:064x}")
            self.away.check_key(f"02:00:00:00:{i // 256:02x}:{i % 256:02x}", f"{i:064x}")
        pending = self.away.pending_list()
        self.assertLessEqual(len(pending), away_mod.PENDING_TOTAL)
        self.assertLessEqual(sum(p["device"] == PUCK for p in pending), away_mod.PENDING_PER_DEVICE)
        self.assertIn(self.away.code_for(PUCK, KEY), [p["code"] for p in pending if p["device"] == PUCK])  # never pushed out
        # ...but with other keys asking as the puck, nothing is approved for it
        with self.assertRaises(ValueError):
            self.away.approve(self.away.code_for(PUCK, KEY), PUCK)
        self.assertIsNone(self.away.key_for(PUCK))
        # unpairing clears it; the puck asks again and is approved
        self.away.unpair(PUCK)
        self.away.check_key(PUCK, KEY)
        self.assertEqual(self.away.approve(self.away.code_for(PUCK, KEY), PUCK), PUCK)

    def test_a_key_ground_to_match_the_code_on_screen_is_not_approved(self):
        self.away.check_key(PUCK, KEY)
        # Grinding a key whose code matches takes ~2^24 tries; any second key asking as the puck shows
        # the rule, since the code is never what decides.
        self.away.check_key(PUCK, OTHER_KEY)
        with self.assertRaises(ValueError) as e:
            self.away.approve(self.away.code_for(PUCK, KEY), PUCK)
        self.assertIn("someone else", str(e.exception))
        self.assertIsNone(self.away.key_for(PUCK))

    def test_pending_requests_expire(self):
        self.away.check_key(PUCK, KEY)
        later = time.time() + away_mod.PENDING_TTL_S + 1
        with mock.patch.object(away_mod.time, "time", return_value=later):
            self.assertEqual(self.away.pending_list(), [])

    def test_tokens_and_links_die_with_the_pairing(self):
        self.away.check_key(PUCK, KEY)
        self.away.approve(self.away.code_for(PUCK, KEY))
        token = self.away.voice_token(PUCK)
        self.assertTrue(self.away.voice_token_ok(PUCK, token))
        self.assertFalse(self.away.voice_token_ok("02:00:00:00:00:01", token))
        url = self.away.sign("/puck/firmware.bin", PUCK)
        query = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))
        query["d"] = PUCK
        self.assertEqual(self.away.signed_device("/puck/firmware.bin", query), PUCK)
        self.assertIsNone(self.away.signed_device("/puck/assets.bin", query))  # another file
        self.assertIsNone(self.away.signed_device("/puck/firmware.bin", {**query, "e": str(int(time.time()) + 99999)}))
        with mock.patch.object(away_mod.time, "time", return_value=time.time() + away_mod.DOWNLOAD_TTL_S + 5):
            self.assertIsNone(self.away.signed_device("/puck/firmware.bin", query))
        # whatever strangers send is refused, never an error
        for bad in ("\xff" * 32, "é" * 32, token.upper(), token + "0", ""):
            self.assertFalse(self.away.voice_token_ok(PUCK, bad))
        for field, value in (("e", "²"), ("e", "9" * 5000), ("t", "é" * 32), ("t", "\xff"), ("d", "é")):
            self.assertIsNone(self.away.signed_device("/puck/firmware.bin", {**query, field: value}), field)
        self.away.unpair(PUCK)
        self.assertFalse(self.away.voice_token_ok(PUCK, token))
        self.assertIsNone(self.away.signed_device("/puck/firmware.bin", query))


class WifiList(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.away = new_away(Path(self._tmp.name))
        self.away.check_key(PUCK, KEY)
        self.away.approve(self.away.code_for(PUCK, KEY))

    def test_what_a_puck_can_store(self):
        bad = [("", "password1"), ("x" * 33, "password1"), ("Lab", "short"), ("Lab", "é" * 10),
               ("Lab", "x" * 64), ("Lab", 12345678)]
        for ssid, password in bad:
            with self.assertRaises(ValueError, msg=(ssid, password)):
                self.away.set_network(ssid, password)
        for ssid, password in [("Lab", "password1"), ("Café ☕", ""), ("Hex", "ab" * 32), ("Home", None)]:
            self.away.set_network(ssid, password)
        for i in range(away_mod.MAX_NETWORKS - 4):
            self.away.set_network(f"net{i}", "password1")
        with self.assertRaises(ValueError):
            self.away.set_network("one too many", "password1")
        with self.assertRaises(ValueError):
            self.away.set_network("Home 2", None, home=True)  # every entry counts: the puck holds 10
        self.away.set_network("Home", None, home=True)  # changing one that's there always works

    def test_the_puck_gets_it_sealed_and_only_when_it_is_behind(self):
        self.away.set_network("Lab Net", "labpassword", home=False)
        self.away.set_network("Home Net", None, home=True)
        reply = self.away.reply(PUCK, {})
        self.assertTrue(reply["paired"])
        self.assertNotIn("labpassword", json.dumps(reply))
        payload = unseal(KEY, PUCK, reply["box"])
        self.assertEqual(payload["networks"], [{"s": "Lab Net", "p": "labpassword"}])
        self.assertEqual(payload["home"], ["Home Net"])
        self.assertEqual(payload["away"], f"https://{HOST}/xiaozhi/ota/")
        with self.assertRaises(InvalidTag):
            unseal(KEY, "02:00:00:00:00:01", reply["box"])  # bound to this puck
        with self.assertRaises(InvalidTag):
            unseal(OTHER_KEY, PUCK, reply["box"])
        # up to date: nothing sent; a change, or a puck that couldn't open it, gets a new one
        self.assertNotIn("box", self.away.reply(PUCK, {"sync": payload["sync"]}))
        self.assertIn("box", self.away.reply(PUCK, {"sync": payload["sync"], "box_error": True}))
        self.away.remove_network("Lab Net")
        again = unseal(KEY, PUCK, self.away.reply(PUCK, {"sync": payload["sync"]})["box"])
        self.assertEqual((again["networks"], again["remove"]), ([], ["Lab Net"]))
        # an unpaired puck is told so, and gets nothing
        self.assertEqual(self.away.reply("02:00:00:00:00:01", {}), {"paired": False})

    def test_the_sync_value_does_not_reveal_the_passwords(self):
        self.away.set_network("Lab", "password1")
        first = self.away.payload()["sync"]
        self.assertEqual(first, self.away.payload()["sync"])  # stable while nothing changes
        other = Away(Path(self._tmp.name) / "elsewhere", HOST, detect=False)
        other.set_network("Lab", "password1")
        self.assertNotEqual(first, other.payload()["sync"])  # keyed with this server's secret

    def test_home_is_only_what_is_marked_by_hand(self):
        # The server's own Wi-Fi is only a hint: a laptop on a cafe's network must not make the puck
        # trust that network's LAN.
        self.away._set_home_wifi("Cafe Free WiFi")
        self.away.set_network("Lab", "password1", home=False)
        self.assertEqual(self.away.home_ssids(), [])
        self.away.set_network("Home Net", None, home=True)
        self.assertEqual(self.away.home_ssids(), ["Home Net"])
        self.assertEqual(self.away.status()["home_wifi"], "Cafe Free WiFi")

    def test_status_never_shows_a_password_or_a_key(self):
        self.away.set_network("Lab", "password1")
        self.away.check_key(PUCK, OTHER_KEY)
        text = json.dumps(self.away.status())
        for secret in ("password1", KEY, OTHER_KEY):
            self.assertNotIn(secret, text)


def away_ctx(root: Path, devices=None):
    ctx = make_ctx(devices)
    ctx.settings.away_port = 8443
    ctx.away = new_away(root)
    return ctx


class AwayListener(quick.Case):
    """The Funnel side, through a real aiohttp server, as the puck (and strangers) would reach it."""

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.release = ReleaseDir()
        self.release.publish(NEW_BYTE)
        self.ctx = away_ctx(self.release.root / "away")
        self.away = self.ctx.away
        self.client = TestClient(TestServer(app_mod.build_away_app(self.ctx)))
        await self.client.start_server()
        self.lan = TestClient(TestServer(app_mod.build_app(self.ctx, warm_up=False)))
        await self.lan.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        await self.lan.close()
        self.release.close()

    def check_in_body(self, elf=OLD, **net):
        return {"application": {"version": "2.6.0", "elf_sha256": elf},
                "board": {"type": "puck-os", "name": "puck-os", "ssid": "Lab Net"},
                "puck_net": {"ssid": "Lab Net", "ssids": ["Home Net", "Lab Net"], **net}}

    async def check_in(self, key=KEY, device=PUCK, client=None, **net):
        headers = {"Device-Id": device, "Host": HOST}
        if key is not None:
            headers["X-Puck-Key"] = key
        return await (client or self.client).post("/xiaozhi/ota/", json=self.check_in_body(**net), headers=headers)

    def pair(self):
        self.away.check_key(PUCK, KEY)
        self.away.approve(self.away.code_for(PUCK, KEY))

    async def test_strangers_get_nothing(self):
        for key, device in ((None, PUCK), ("nothex", PUCK), (KEY, "not-a-mac"), ("AB" * 32, PUCK), (KEY, PUCK.upper())):
            resp = await self.check_in(key, device)
            self.assertEqual(resp.status, 401, (key, device))
        self.assertEqual(self.ctx.devices, {})
        resp = await self.client.get("/xiaozhi/v1/", headers={"Device-Id": PUCK, "Authorization": "Bearer t"})
        self.assertEqual(resp.status, 401)  # not even the LAN's token
        for path in ("/puck/firmware.bin", "/puck/assets.bin"):
            self.assertEqual((await self.client.get(path)).status, 403)

    async def test_no_debug_endpoint_is_reachable_from_away(self):
        h = {"X-Puck-Debug": "1", "Host": "localhost:8000"}
        for path in ("/puck/debug/snapshot?count=1", "/puck/debug/tool", "/puck/debug/update",
                     "/puck/debug/net", "/puck/debug/net/pair", "/puck/debug/net/wifi"):
            resp = await self.client.post(path, headers=h, json={})
            self.assertEqual(resp.status, 404, path)

    async def test_pairing_then_everything_goes_back_through_funnel(self):
        resp = await self.check_in()
        self.assertEqual(resp.status, 403)
        self.assertEqual((await resp.json())["pair_code"], self.away.code_for(PUCK, KEY))
        self.assertNotIn(PUCK, self.ctx.devices)  # nothing recorded for an unpaired key
        self.away.approve(self.away.code_for(PUCK, KEY))

        resp = await self.check_in()
        self.assertEqual(resp.status, 200)
        reply = await resp.json()
        self.assertEqual(reply["websocket"]["url"], f"wss://{HOST}/xiaozhi/v1/")
        self.assertEqual(reply["websocket"]["token"], self.away.voice_token(PUCK))
        self.assertNotEqual(reply["websocket"]["token"], self.ctx.settings.token)
        self.assertTrue(reply["firmware"]["url"].startswith(f"https://{HOST}/puck/firmware.bin?d="))
        self.assertTrue(reply["puck_net"]["paired"])
        payload = unseal(KEY, PUCK, reply["puck_net"]["box"])
        self.assertEqual(payload["away"], f"https://{HOST}/xiaozhi/ota/")
        info = self.ctx.devices[PUCK]
        self.assertEqual(info["net"]["via"], "away")
        self.assertEqual(info["net"]["ssids"], ["Home Net", "Lab Net"])
        self.assertNotIn("ip", info)  # from away the address is Funnel's, not the puck's

        # the signed link downloads, and counts as that puck's install attempt
        url = reply["firmware"]["url"].removeprefix(f"https://{HOST}")
        resp = await self.client.get(url)
        self.assertEqual(resp.status, 200)
        await resp.read()
        self.assertEqual(self.ctx.devices[PUCK]["offer"]["tries"], 1)
        # up to date next time: no box
        reply = await (await self.check_in(sync=payload["sync"])).json()
        self.assertNotIn("box", reply["puck_net"])

    async def test_the_lan_says_whether_it_is_paired_and_seals_the_list(self):
        resp = await self.lan.post("/xiaozhi/ota/", json=self.check_in_body(), headers={"Device-Id": PUCK})
        reply = await resp.json()
        self.assertEqual(reply["puck_net"], {"paired": False})
        self.assertTrue(reply["websocket"]["url"].startswith("ws://"))
        self.pair()
        self.away.set_network("Lab Net", "labpassword")
        resp = await self.lan.post("/xiaozhi/ota/", json=self.check_in_body(), headers={"Device-Id": PUCK})
        text = await resp.text()
        self.assertNotIn("labpassword", text)
        payload = unseal(KEY, PUCK, json.loads(text)["puck_net"]["box"])
        self.assertEqual(payload["networks"], [{"s": "Lab Net", "p": "labpassword"}])
        self.assertEqual(self.ctx.devices[PUCK]["net"]["via"], "lan")

    async def test_the_watch_pairs_and_comes_in_as_the_puck_does(self):
        watch, body = "02:00:00:00:00:0c", {"application": {"version": "1.4.0", "name": "puck-watch"},
                                            "board": {"type": "puck-watch", "name": "puck-watch"}}
        headers = {"Device-Id": watch, "X-Puck-Key": OTHER_KEY, "Host": HOST}
        self.pair()  # the puck, already
        resp = await self.client.post("/xiaozhi/ota/", json=body, headers=headers)
        refusal = await resp.json()
        self.assertEqual((resp.status, refusal["error"]), (403, "not paired"))  # the watch (Way.kt) goes by these words
        with mock.patch.object(self.away, "pending_code", return_value=None):  # too many waiting
            busy = await self.client.post("/xiaozhi/ota/", json=body, headers=headers)
            self.assertEqual((busy.status, (await busy.json())["error"]), (429, "pairing busy"))  # and these
        self.away.approve(refusal["pair_code"])
        self.assertEqual(set(self.away.keys), {PUCK, watch})  # each its own key
        reply = await (await self.client.post("/xiaozhi/ota/", json=body, headers=headers)).json()
        self.assertEqual(reply["websocket"], {"url": f"wss://{HOST}/xiaozhi/v1/", "token": self.away.voice_token(watch)})
        self.assertNotIn("puck_net", reply)  # no Wi-Fi passwords for it
        self.assertEqual(reply["firmware"]["url"], "")
        self.assertNotIn(watch, self.ctx.devices)
        self.assertRegex(self.ctx.describe_firmware(watch), r"^I'm Puck [\d.]+, and your watch app is version 1\.4\.0\.$")
        body["application"]["version"] = "1.5 and <all> that"   # said aloud: only a version
        await self.client.post("/xiaozhi/ota/", json=body, headers=headers)
        self.assertIn("version 1.4.0", self.ctx.describe_firmware(watch))

    async def test_a_lan_reply_is_signed_for_the_number_the_watch_sent(self):
        import hashlib
        import hmac
        self.pair()

        async def ask(**headers):
            resp = await self.lan.post("/xiaozhi/ota/", json={}, headers={"Device-Id": PUCK, **headers})
            return await resp.read(), resp.headers["X-Puck-Sig"]

        def mac(data):
            return hmac.new(bytes.fromhex(KEY), data, hashlib.sha256).hexdigest()

        nonce = "0f" * 16
        body, signature = await ask(**{"X-Puck-Nonce": nonce})
        self.assertEqual(signature, mac(b"nonce:" + nonce.encode() + b"\n" + body))
        self.assertNotEqual(signature, mac(body))
        for headers in ({}, {"X-Puck-Nonce": "{}"}, {"X-Puck-Nonce": "0f" * 40}):  # the puck; nonsense
            body, signature = await ask(**headers)
            self.assertEqual(signature, mac(body))

    async def test_unpairing_ends_a_voice_channel_opened_from_away(self):
        self.pair()
        headers = {"Device-Id": PUCK, "Authorization": f"Bearer {self.away.voice_token(PUCK)}", "Host": HOST}
        self.ctx.voice_ready = False  # refused after the token check: proves the token passed
        resp = await self.client.get("/xiaozhi/v1/", headers=headers)
        self.assertEqual(resp.status, 503)
        self.ctx.voice_ready = True
        from puck_server import app as app_mod2
        with mock.patch.object(app_mod2, "Session") as session:
            session.return_value.close = mock.AsyncMock()
            ws = await self.client.ws_connect("/xiaozhi/v1/", headers=headers)
            for _ in range(50):
                if app_mod2._away_sessions(self.ctx).get(PUCK):
                    break
                await asyncio.sleep(0.02)
            resp = await self.lan.post("/puck/debug/net/unpair", json={"device": PUCK}, headers={"X-Puck-Debug": "1"})
            self.assertEqual(resp.status, 200)
            msg = await asyncio.wait_for(ws.receive(), 5)
            self.assertIn(msg.type, (__import__("aiohttp").WSMsgType.CLOSE, __import__("aiohttp").WSMsgType.CLOSED))
            await ws.close()
        resp = await self.client.get("/xiaozhi/v1/", headers=headers)
        self.assertEqual(resp.status, 401)  # and the old token is dead

    async def test_unpairing_or_pairing_again_drops_a_print_offer_it_heard(self):
        """The decision, 2026-12-21: a print offer the watch heard was kept by device (session._PRINT_OFFERS) through
        unpairing it, and pairing it again: its first conversation under the new key had it to say yes to."""
        from puck_server import commands
        from puck_server import session as session_mod
        h = {"X-Puck-Debug": "1"}

        def heard():
            session_mod._PRINT_OFFERS[PUCK] = (commands.Command("machine_print_go", label="prusa",
                                                                text="lid@0123456789abcdef"), time.monotonic(), "start it")
        with mock.patch.dict(session_mod._PRINT_OFFERS, clear=True):
            self.pair()
            heard()
            resp = await self.lan.post("/puck/debug/net/unpair", json={"device": PUCK}, headers=h)
            self.assertEqual(resp.status, 200)
            self.assertNotIn(PUCK, session_mod._PRINT_OFFERS, "unpaired")
            heard()
            await self.check_in()   # (asking to pair again)
            resp = await self.lan.post("/puck/debug/net/pair", json={"code": self.away.code_for(PUCK, KEY)}, headers=h)
            self.assertEqual((await resp.json())["paired"], PUCK)
            self.assertNotIn(PUCK, session_mod._PRINT_OFFERS, "paired again")
            from test_session import FakeCtx, FakeWS
            self.assertIsNone(session_mod.Session(FakeWS(), FakeCtx(), PUCK, own_key=True)._meant, "its next one")

    async def test_managing_the_list_and_pairing_is_local_only(self):
        h = {"X-Puck-Debug": "1"}
        resp = await self.lan.post("/puck/debug/net/wifi", json={"op": "add", "ssid": "Lab", "password": "pw"}, headers=h)
        self.assertEqual(resp.status, 400)
        resp = await self.lan.post("/puck/debug/net/wifi", json={"op": "add", "ssid": "Lab", "password": "labpassword",
                                                                 "home": False}, headers=h)
        self.assertEqual(resp.status, 200)
        self.assertNotIn("labpassword", await resp.text())
        resp = await self.lan.post("/puck/debug/net/wifi", json={"op": "add", "ssid": "Lab", "password": "x" * 8},
                                   headers={**h, "Host": "rebind.example:8000"})
        self.assertEqual(resp.status, 403)
        await self.check_in()  # the puck asks from away: pending
        resp = await self.lan.post("/puck/debug/net/pair", json={"code": "ABCDEF"}, headers=h)
        self.assertEqual(resp.status, 400)
        resp = await self.lan.post("/puck/debug/net/pair", json={"code": self.away.code_for(PUCK, KEY)}, headers=h)
        self.assertEqual((await resp.json())["paired"], PUCK)
        status = await (await self.lan.post("/puck/debug/net", headers=h)).json()
        self.assertEqual([p["device"] for p in status["paired"]], [PUCK])
        self.assertNotIn(KEY, json.dumps(status))


if __name__ == "__main__":
    unittest.main()


class NudgeAndAnswers(quick.Case):
    """A puck holding an older Wi-Fi list is asked to check in (once per session); asked how it is
    connected or what it runs, Puck answers from facts instead of making something up."""

    async def asyncSetUp(self):
        import test_session
        from puck_server import session as session_mod
        self.test_session, self.session_mod = test_session, session_mod
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0
        self._tmp = tempfile.TemporaryDirectory()
        self.away = new_away(Path(self._tmp.name))
        self.away.check_key(PUCK, KEY)
        self.away.approve(self.away.code_for(PUCK, KEY))

    async def asyncTearDown(self):
        self.session_mod.TAIL_MARGIN_S = self._tail
        self._tmp.cleanup()

    def ctx(self, text="How do I store competent cells?", net=None):
        ctx = self.test_session.FakeCtx(text=text)
        ctx.away = self.away
        ctx.devices = {PUCK: {"board": "puck-os", "net": net or {}}}
        ctx.pending_update = lambda device_id, host=None, links=None: ctx.pending  # as the real one
        return ctx

    async def turn(self, ctx, links=None, turns=1):
        ws = self.test_session.FakeWS()
        s = self.session_mod.Session(ws, ctx, PUCK, links=links)
        for _ in range(turns):
            s.start(s.reply_to_audio(__import__("numpy").zeros(16000, "float32"), endpoint_s=0.55))
            await asyncio.wait_for(s.task, 10)
        sent = [o for _, k, o in ws.sent if k == "json"]
        tools = [o["payload"]["params"]["name"] for o in sent if o.get("type") == "mcp"]
        spoken = " ".join(o["text"] for o in sent if o.get("type") == "tts" and o.get("state") == "sentence_start")
        return tools, spoken

    async def test_an_older_list_gets_one_nudge_per_session(self):
        with mock.patch.object(self.session_mod.Session, "timers_running", self.test_session.no_timers):
            tools, _ = await self.turn(self.ctx(net={"sync": "old"}), turns=2)
        self.assertEqual(tools.count("self.network.check_in"), 1)

    async def test_no_nudge_when_up_to_date_sent_or_unpaired(self):
        current = self.away.payload()["sync"]
        for net in ({"sync": current}, {"sync": "old", "sent": current}):
            with mock.patch.object(self.session_mod.Session, "timers_running", self.test_session.no_timers):
                tools, _ = await self.turn(self.ctx(net=net))
            self.assertNotIn("self.network.check_in", tools, net)
        self.away.unpair(PUCK)
        with mock.patch.object(self.session_mod.Session, "timers_running", self.test_session.no_timers):
            tools, _ = await self.turn(self.ctx(net={"sync": "old"}))
        self.assertNotIn("self.network.check_in", tools)

    async def test_how_it_is_connected_comes_from_its_check_in(self):
        ctx = self.ctx("What connection modality are you using?", net={"ssid": "Cafe Guest", "via": "away"})
        links = self.away.links(PUCK)
        with mock.patch.object(self.session_mod.Session, "timers_running", self.test_session.no_timers):
            _, spoken = await self.turn(ctx, links=links)
        self.assertIn("Cafe Guest", spoken)
        self.assertIn("Tailscale Funnel", spoken)
        ctx = self.ctx("How are you connected?", net={"ssid": "Home Net", "via": "lan"})
        with mock.patch.object(self.session_mod.Session, "timers_running", self.test_session.no_timers):
            _, spoken = await self.turn(ctx)
        self.assertIn("home network", spoken)
        self.assertEqual(ctx.brain.calls if hasattr(ctx.brain, "calls") else 0, 0)


class AskingAboutItself(unittest.TestCase):
    """How it's connected, which firmware, which model: answered from facts (2026-12-13 it searched the
    web for "Puck" and read out someone else's product)."""

    def test_phrasings(self):
        from puck_server import commands
        cases = {
            "about_net": ["And what connection modality are you using?", "How are you connected?",
                          "What network are you currently on?", "How are you connected to the internet right now?",
                          "Which wifi are you connected to?", "Are you on the home network?"],
            "about_firmware": ["What version firmware are you using?", "What's the version number of that build?",
                               "What firmware are you currently running?", "When were you last updated?",
                               "What's your firmware version?", "What version of Puck OS are you running?",
                               "What version of the watch app are you running?", "What's your app version?",
                               "What version of the app are you running?", "What version of Puck is this?",
                               "What version of the watch are you running?", "What version is the watch on?",
                               "What version is the watch app running?", "What's the watch app version?"],
            "about": ["What large language model are you currently running?", "What model are you running?"],
            None: ["How are you?", "What version of the protocol is this?", "What version is that?",
                   "What's the version?", "What's the version of the kit?", "What version of the app is this?",
                   "What version of the app should I install?", "Which puck are you on?",
                   "What version of the watch should I buy?", "What version of the watch is that?",
                   "Which firmware does the centrifuge use?", "What network should I use for the plate reader?",
                   "What do you currently use?", "How is the network doing?"],
        }
        for kind, phrases in cases.items():
            for text in phrases:
                cmd = commands.parse(text)
                self.assertEqual(cmd.kind if cmd else None, kind, text)
