"""The dashboard (dash/): only the token's holder gets in, by Puck's own names only, every change asked for on purpose;
nothing secret ever comes out; the settings it changes are kept and checked; the notebook keeps what it replaced, where
forget.py looks; and the away listener never has any of it."""

import asyncio
import json
import os
import shutil
import stat
import tempfile
import threading
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from puck_server import app as app_mod
from puck_server import config, dash, forget, machines, memory, notebook, privlog, todo
from puck_server.dash import auth

import quick

SECRETS = ("device-token-0123456789abcdef", "machine-secret-41f9c2", "pairing-key-7e7e7e7e")


def fake_ctx(**more):
    settings = types.SimpleNamespace(away_host="", tiiny_model="tiiny/Qwen/Qwen4-35B-A3B", brain="tiiny",
                                     model_place="on your Tiiny box", port=8000, token=SECRETS[0], public_host="192.0.2.1",
                                     away_port=0)
    persona = types.SimpleNamespace(humor=40, honesty=90, set=lambda h=None, o=None: (h or 40, o or 90))
    return types.SimpleNamespace(settings=settings, away=None, live_sessions={}, watch_apps={}, voice_ready=True,
                                 voice_error=None, personality=persona, voices=None, voiceprint=None,
                                 _conversations={}, **more)


class Dash(quick.Case):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data, self.nb = self.tmp / "data", self.tmp / "notebook"
        self.data.mkdir()
        self.nb.mkdir()
        env = {"PUCK_MACHINES": str(self.data / "machines.json"), "PUCK_FIXES": str(self.data / "fixes")}
        for p in (mock.patch.object(config, "DATA_DIR", self.data), mock.patch.object(notebook, "NOTEBOOK_DIR", self.nb),
                  mock.patch.object(memory, "STATE_DIR", self.data / "memory"),
                  mock.patch.object(forget, "RECEIPTS_DIR", self.data / "receipts"),
                  mock.patch.object(forget, "DATA_DIR", self.data), mock.patch.object(privlog, "LOG_DIR", self.data / "log"),
                  mock.patch.object(dash, "WRONG_PAUSE_S", 0), mock.patch.dict(os.environ, env)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("INVOCATION_ID", None)
        self.ctx = fake_ctx()
        self.app = app_mod.build_app(self.ctx, warm_up=False)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.token = self.app["dash_keys"].token()

    async def asyncTearDown(self):
        await self.client.close()

    def agent(self, writes=False, **more):
        return {"Authorization": f"Bearer {self.token}", **({"X-Puck": "1"} if writes else {}), **more}

    async def get(self, path, **headers):
        r = await self.client.get(path, headers=self.agent(**headers))
        return r.status, (await r.json() if r.content_type == "application/json" else await r.text())

    async def post(self, path, body=None, **headers):
        r = await self.client.post(path, json=body or {}, headers=self.agent(writes=True, **headers))
        return r.status, await r.json()


class WhoGetsIn(Dash):
    async def test_nothing_without_the_token(self):
        r = await self.client.get("/api/v1/status")
        self.assertEqual(r.status, 401)
        self.assertNotIn("brain", await r.text())
        status, body = await self.get("/api/v1/status")
        self.assertEqual(status, 200, body)
        self.assertIn("brain", body)

    async def test_the_token_is_256_bits_for_puck_s_user_only(self):
        f = self.data / auth.TOKEN_NAME
        self.assertRegex(f.read_text().strip(), r"^[0-9a-f]{64}$")
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)

    async def test_wrong_tokens_from_one_place_wait(self):
        statuses = []
        for _ in range(auth.FAILS_FREE + 2):
            r = await self.client.get("/api/v1/status", headers={"Authorization": "Bearer " + "0" * 64})
            statuses.append(r.status)
        self.assertEqual(statuses[:auth.FAILS_FREE], [401] * auth.FAILS_FREE)
        self.assertEqual(statuses[-1], 429)

    async def test_only_by_puck_s_own_names(self):
        for host in ("evil.example", "puck.attacker.test"):
            r = await self.client.get("/api/v1/status", headers=self.agent(Host=host))
            self.assertEqual(r.status, 403, host)
            r = await self.client.get("/dash/", headers={"Host": host})
            self.assertEqual(r.status, 403, host)
        for host in ("localhost:8000", "192.0.2.1:8000", "[::1]:8000"):
            r = await self.client.get("/api/v1/status", headers=self.agent(Host=host))
            self.assertEqual(r.status, 200, host)
        with mock.patch.dict(os.environ, {"PUCK_DASH_HOSTS": "lab-box.example"}):
            r = await self.client.get("/api/v1/status", headers=self.agent(Host="lab-box.example"))
            self.assertEqual(r.status, 200)

    async def test_a_browser_signs_in_once_and_out(self):
        r = await self.client.post("/api/v1/login", json={"token": self.token}, headers={"X-Puck": "1"})
        self.assertEqual(r.status, 200)
        cookie = r.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn(self.token, cookie)
        r = await self.client.get("/api/v1/whoami")
        self.assertEqual((r.status, (await r.json())["via"]), (200, "session"))
        kept = json.loads((self.data / auth.SESSIONS_NAME).read_text())
        self.assertNotIn(self.client.session.cookie_jar.filter_cookies(self.client.make_url("/"))[auth.COOKIE].value,
                         json.dumps(kept), "only the cookie's hash is kept")
        r = await self.client.post("/api/v1/logout", headers={"X-Puck": "1"})
        self.assertEqual(r.status, 200)
        r = await self.client.get("/api/v1/whoami")
        self.assertEqual(r.status, 401)

    async def test_a_wrong_token_gets_no_session(self):
        r = await self.client.post("/api/v1/login", json={"token": "nope"}, headers={"X-Puck": "1"})
        self.assertEqual(r.status, 401)
        self.assertNotIn("Set-Cookie", r.headers)

    async def test_sessions_ended_elsewhere_end_here(self):
        await self.client.post("/api/v1/login", json={"token": self.token}, headers={"X-Puck": "1"})
        auth.Keys(self.data).end_all()   # (python -m puck_server.dash new-token, in another process)
        r = await self.client.get("/api/v1/whoami")
        self.assertEqual(r.status, 401)

    async def test_every_change_is_asked_for_on_purpose(self):
        r = await self.client.post("/api/v1/todo", json={"text": "pour plates"}, headers=self.agent())
        self.assertEqual(r.status, 403, "no X-Puck: a form on another site could have sent it")
        r = await self.client.post("/api/v1/login", json={"token": self.token})
        self.assertEqual(r.status, 403)
        r = await self.client.post("/api/v1/todo", json={"text": "pour plates"},
                                   headers=self.agent(writes=True, Origin="http://evil.example"))
        self.assertEqual(r.status, 403)
        status, _ = await self.post("/api/v1/todo", {"text": "pour plates"})
        self.assertEqual(status, 200)

    async def test_a_new_token_signs_everyone_out(self):
        old = self.token
        status, body = await self.post("/api/v1/token/new")
        self.assertEqual(status, 200)
        self.assertNotIn(self.app["dash_keys"].token(), json.dumps(body))
        r = await self.client.get("/api/v1/status", headers={"Authorization": f"Bearer {old}"})
        self.assertEqual(r.status, 401)

    async def test_a_sign_in_racing_a_new_token_opens_nothing(self):
        """A sign-in that had checked the old token just before a new one was made kept its session, for 30 days,
        after "every session ended" (the audit, 2026-12-21)."""
        keys = self.app["dash_keys"]
        checked, go_on = threading.Event(), threading.Event()
        keep = keys.new_session

        def held(*args, **kwargs):   # (the sign-in, between checking the token and keeping its session)
            checked.set()
            go_on.wait(5)
            return keep(*args, **kwargs)
        keys.new_session = held
        signing_in = asyncio.ensure_future(self.client.post("/api/v1/login", json={"token": self.token},
                                                            headers={"X-Puck": "1"}))
        while not checked.is_set():
            await asyncio.sleep(0.01)
        self.assertEqual((await self.post("/api/v1/token/new"))[0], 200)
        go_on.set()
        self.assertEqual((await signing_in).status, 200)
        r = await self.client.get("/api/v1/whoami")
        self.assertEqual(r.status, 401, "a session of the old token")
        self.assertEqual(keys.listing(), [])

    async def test_over_https_the_cookie_is_this_host_s_own(self):
        """A Secure session cookie is named with the __Host- prefix: only this host may set it, over HTTPS, for every
        path, so no other machine on the tailnet's domain can put one in its place. One under the old name still
        opens until it runs out, and signing out clears both (the audit, 2026-12-21)."""
        r = await self.client.post("/api/v1/login", json={"token": self.token},
                                   headers={"X-Puck": "1", "X-Forwarded-Proto": "https"})
        self.assertEqual(r.status, 200)
        made = r.headers["Set-Cookie"]
        self.assertTrue(made.startswith(auth.COOKIE_SECURE + "="), made)
        for part in ("Secure", "Path=/", "HttpOnly", "SameSite=Strict"):
            self.assertIn(part, made)
        self.assertNotIn("Domain", made)
        new = made.split(";", 1)[0].split("=", 1)[1]
        old = self.app["dash_keys"].new_session("a browser signed in before")
        self.client.session.cookie_jar.clear()
        for cookie in (f"{auth.COOKIE_SECURE}={new}", f"{auth.COOKIE}={old}"):
            r = await self.client.get("/api/v1/whoami", headers={"Cookie": cookie})
            self.assertEqual((r.status, (await r.json())["via"]), (200, "session"), cookie)
        both = f"{auth.COOKIE_SECURE}={new}; {auth.COOKIE}={old}"
        r = await self.client.post("/api/v1/logout", headers={"X-Puck": "1", "Cookie": both})
        self.assertEqual((r.status, (await r.json())["ended"]), (200, True))
        cleared = {c.split("=", 1)[0]: c for c in r.headers.getall("Set-Cookie")}
        self.assertEqual(set(cleared), {auth.COOKIE, auth.COOKIE_SECURE})
        self.assertIn("Secure", cleared[auth.COOKIE_SECURE], "a __Host- cookie goes only with Secure")
        self.assertIn("Max-Age=0", cleared[auth.COOKIE])
        for cookie in both.split("; "):
            r = await self.client.get("/api/v1/whoami", headers={"Cookie": cookie})
            self.assertEqual(r.status, 401, cookie)

    async def test_a_session_kept_before_sessions_named_their_token_still_opens(self):
        cookie = self.app["dash_keys"].new_session("a browser")
        f = self.data / auth.SESSIONS_NAME
        kept = json.loads(f.read_text())
        for s in kept["sessions"].values():
            del s["of"]
        f.write_text(json.dumps(kept))
        self.assertIsNotNone(self.app["dash_keys"].session(cookie), "nobody is signed out by the update")

    async def test_an_agent_with_an_old_token_keeps_nobody_else_out(self):
        """Behind `tailscale serve` every request comes from 127.0.0.1: an agent still sending the old token made the
        right one wait too, and the owner couldn't sign in with it (the audit, 2026-12-21)."""
        for _ in range(auth.FAILS_FREE + 2):
            r = await self.client.get("/api/v1/status", headers={"Authorization": "Bearer " + "0" * 64})
        self.assertEqual(r.status, 429, "a wrong one still waits")
        r = await self.client.post("/api/v1/login", json={"token": "0" * 64}, headers={"X-Puck": "1"})
        self.assertEqual(r.status, 429)
        r = await self.client.post("/api/v1/login", json={"token": self.token}, headers={"X-Puck": "1"})
        self.assertEqual(r.status, 200)
        status, _ = await self.get("/api/v1/status")
        self.assertEqual(status, 200)


class BothListeners(Dash):
    """With PUCK_DASH_LAN=on the home listener has the dashboard as well as its own listener: each had its own sessions
    in memory, its own wait for wrong tokens, its own 20 s between voice changes (the audit, 2026-12-21). One of each
    now, for both."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.own = TestClient(TestServer(app_mod.build_dash_app(self.ctx)))   # (self.app is the home listener's)
        await self.own.start_server()
        self.addAsyncCleanup(self.own.close)

    async def test_one_door_one_set_of_sessions_one_clock(self):
        self.assertIs(self.own.app["dash_keys"], self.app["dash_keys"])
        for _ in range(auth.FAILS_FREE + 1):
            await self.own.get("/api/v1/status", headers={"Authorization": "Bearer " + "0" * 64})
        r = await self.client.get("/api/v1/status", headers={"Authorization": "Bearer " + "1" * 64})
        self.assertEqual(r.status, 429, "wrong tokens on one listener wait on the other too")
        voices = types.SimpleNamespace(find=lambda name: types.SimpleNamespace(name=name), current="default",
                                       speed_percent=lambda name: 100)

        async def set_voice(name):
            voices.current = name
        self.ctx.voices, self.ctx.set_voice = voices, set_voice
        r = await self.own.post("/api/v1/settings/voice", json={"name": "tars"}, headers=self.agent(writes=True))
        self.assertEqual(r.status, 200)
        r = await self.client.post("/api/v1/settings/voice", json={"name": "case"}, headers=self.agent(writes=True))
        self.assertEqual(r.status, 429, "Puck is still recording its greetings, whichever listener asks")
        self.assertEqual(voices.current, "tars")
        r = await self.client.post("/api/v1/login", json={"token": self.token}, headers={"X-Puck": "1"})
        self.assertEqual(r.status, 200)
        r = await self.own.post("/api/v1/logout/everywhere", headers=self.agent(writes=True))
        self.assertEqual(r.status, 200)
        r = await self.client.get("/api/v1/whoami")
        self.assertEqual(r.status, 401, "signed out everywhere: on the other listener too")


class WhatComesOut(Dash):
    async def test_the_away_listener_has_none_of_it(self):
        away = app_mod.build_away_app(self.ctx)
        paths = [r.canonical for r in away.router.resources()]
        self.assertFalse([p for p in paths if p.startswith(("/api", "/dash"))], paths)

    async def test_the_index_lists_every_endpoint(self):
        status, body = await self.get("/api/v1")
        self.assertEqual(status, 200)
        listed = {(e["method"], e["path"]) for e in body["endpoints"]}
        served = {(r.method, r.resource.canonical) for r in self.app.router.routes()
                  if r.resource is not None and r.resource.canonical.startswith("/api/") or
                  r.resource is not None and r.resource.canonical == "/api/v1"}
        self.assertEqual(listed, served)
        self.assertTrue(all(e["about"] for e in body["endpoints"]))
        self.assertTrue(all(e["writes"] == (e["method"] != "GET") for e in body["endpoints"]))

    async def test_nothing_secret_in_any_answer(self):
        (self.data / "machine-keys.json").write_text(json.dumps({"jacques": {"password": SECRETS[1]}}))
        (self.data / "puck_keys.json").write_text(json.dumps({"aa:bb:cc:dd:ee:ff": {"key": SECRETS[2]}}))
        (self.data / "machines.json").write_text(json.dumps({"jacques": {
            "called": "Jacques", "kind": "opentrons", "address": "192.0.2.10:31950", "scopes": ["read"],
            "extra": {"password": SECRETS[1]}}}))
        self.assertEqual([m.id for m in machines.read()], ["jacques"])
        notebook.add_entry("Spun the minipreps")
        secrets_here = [*SECRETS, self.token, (self.data / auth.TOKEN_NAME).read_text().strip()]
        day = f"{date.today():%Y-%m-%d}"
        seen = []
        for e in (await self.get("/api/v1"))[1]["endpoints"]:
            if e["method"] != "GET" or e["path"] in ("/api/v1/machines/status", "/api/v1/timers") or e.get("stream"):
                continue   # (those ask the machines and the bodies themselves: none here; a stream never ends)
            path = e["path"].replace("{day}", day)
            status, body = await self.get(path + ("?q=minipreps" if path.endswith("/search") else ""))
            text = json.dumps(body) if not isinstance(body, str) else body
            seen.append(path)
            for s in secrets_here:
                self.assertNotIn(s, text, f"{path} gave out a secret")
        self.assertIn("/api/v1/settings", seen)
        self.assertEqual([m["id"] for m in (await self.get("/api/v1/machines"))[1]["machines"]], ["jacques"])

    async def test_the_page_is_served_with_its_policy(self):
        r = await self.client.get("/dash/")
        self.assertEqual(r.status, 200)
        self.assertIn("script-src 'self'", r.headers["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
        etag = r.headers["ETag"]
        r = await self.client.get("/dash/", headers={"If-None-Match": etag})
        self.assertEqual(r.status, 304)
        r = await self.client.get("/dash/app.js")
        self.assertEqual(r.status, 200)
        self.assertIn("javascript", r.headers["Content-Type"])
        for bad in ("/dash/../config.py", "/dash/missing.js", "/dash/fonts/OFL.txt"):
            r = await self.client.get(bad)
            self.assertEqual(r.status, 404, bad)
        r = await self.client.get("/dash", allow_redirects=False)
        self.assertIn(r.status, (301, 308))


class Settings(Dash):
    async def test_only_what_may_be_tuned_with_values_it_can_take(self):
        for body in ({"key": "PUCK_PORT", "value": 1}, {"key": "PUCK_TIINY_MODEL", "value": "x"},
                     {"key": "PUCK_LOG_DAYS", "value": 0}, {"key": "PUCK_LOG_DAYS", "value": 400},
                     {"key": "PUCK_LOG_DAYS", "value": "14"}, {"key": "PUCK_LOOKUPS", "value": "off"},
                     {"key": "PUCK_LOG_DAYS", "value": True}):
            status, _ = await self.post("/api/v1/settings", body)
            self.assertEqual(status, 400, body)
        self.assertFalse((self.data / "settings.json").exists())
        keys = {t["key"] for t in (await self.get("/api/v1/settings"))[1]["tunables"]}
        self.assertFalse(keys & {"PUCK_PORT", "PUCK_PUBLIC_HOST", "PUCK_TIINY_URL", "PUCK_TIINY_MODEL", "PUCK_DATA_DIR",
                                 "PUCK_HOME_NET", "PUCK_JOURNAL_DETAIL", "PUCK_BRAIN"})

    async def test_printer_alerts_switched_on_say_when_the_watch_will_know(self):
        """A review, 2026-12-22: "Saved: Puck tells your watch at once... (at once)", and the watch, told half an hour
        before that they are off, had not asked since."""
        with mock.patch.dict(os.environ, {}):
            for url in ("/api/v1/settings/preview", "/api/v1/settings"):
                status, p = await self.post(url, {"key": "PUCK_PRINTER_ALERTS", "value": True})
                self.assertEqual(status, 200)
                self.assertIn("your watch learns of it when it next asks, within half an hour or so", p["takes"])

    async def test_a_change_is_shown_then_kept_then_taken_back(self):
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("PUCK_LOG_DAYS", None)
            status, p = await self.post("/api/v1/settings/preview", {"key": "PUCK_LOG_DAYS", "value": 14})
            self.assertEqual((status, p["to"], p["takes"]), (200, 14, "at once"))
            self.assertFalse((self.data / "settings.json").exists(), "a preview changes nothing")
            status, s = await self.post("/api/v1/settings", {"key": "PUCK_LOG_DAYS", "value": 14})
            self.assertEqual((status, s["value"], s["running"], s["waiting"]), (200, 14, 14, False))
            self.assertEqual(os.environ["PUCK_LOG_DAYS"], "14")
            self.assertEqual(privlog.keep_days(), 14)
            f = self.data / "settings.json"
            self.assertEqual(json.loads(f.read_text()), {"PUCK_LOG_DAYS": 14})
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
            env = {}
            self.assertEqual(config.apply_overrides(f, env), {"PUCK_LOG_DAYS": "14"}, "what the next start reads")
            status, s = await self.post("/api/v1/settings", {"key": "PUCK_LOG_DAYS", "value": None})
            self.assertEqual(status, 200)
            self.assertNotIn("PUCK_LOG_DAYS", os.environ)
            self.assertEqual(json.loads(f.read_text()), {})

    async def test_one_that_takes_a_restart_says_it_is_waiting(self):
        status, s = await self.post("/api/v1/settings", {"key": "PUCK_LOOKUPS", "value": False})
        self.assertEqual(status, 200)
        self.assertTrue(s["waiting"])
        self.assertEqual(s["takes"], "the next time Puck starts")
        self.assertEqual(config.apply_overrides(self.data / "settings.json", {}), {"PUCK_LOOKUPS": "0"})
        for t in config.TUNABLES:   # every reader takes "0" for off, and "1" for on
            if t.kind == "switch":
                self.assertFalse(t.value("0"), t.key)
                self.assertTrue(t.value("1"), t.key)

    async def test_a_damaged_file_is_left_out_not_obeyed(self):
        f = self.data / "settings.json"
        f.write_text(json.dumps({"PUCK_PORT": 1, "PUCK_LOG_DAYS": 9999, "PUCK_SAVE_AUDIO": False}))
        self.assertEqual(config.apply_overrides(f, {}), {"PUCK_SAVE_AUDIO": "0"})
        f.write_text("{not json")
        self.assertEqual(config.apply_overrides(f, {}), {})

    async def test_a_restart_only_where_systemd_starts_puck_again(self):
        for unit in ({"unit": "", "restart": "", "possible": False},
                     {"unit": "puck.service", "restart": "on-failure", "possible": False}):
            with mock.patch.object(dash.look, "restarts", return_value=unit), \
                    mock.patch.object(dash.fixes, "restart_soon") as soon:
                status, _ = await self.post("/api/v1/restart")
            self.assertEqual(status, 409, unit)
            soon.assert_not_called()
        with mock.patch.object(dash.look, "restarts", return_value={"unit": "puck.service", "restart": "always",
                                                                    "possible": True}), \
                mock.patch.object(dash.fixes, "restart_soon") as soon:
            status, body = await self.post("/api/v1/restart")
        self.assertEqual((status, body["restarting"]), (200, True))
        soon.assert_called_once()

    def test_puck_s_own_unit_is_asked_whether_it_restarts(self):
        dash.look.forget_kept()
        cgroup = "0::/system.slice/puck.service\n"
        with mock.patch.object(dash.look, "_read", return_value=cgroup), \
                mock.patch.object(dash.look, "_systemctl", return_value="always\n") as ask:
            self.assertEqual(dash.look.restarts(), {"unit": "puck.service", "restart": "always", "possible": True})
        self.assertIn("puck.service", ask.call_args.args)
        self.assertFalse(ask.call_args.kwargs["user"])
        dash.look.forget_kept()
        with mock.patch.object(dash.look, "_read", return_value="0::/user.slice/user-1000.slice/session-2.scope\n"):
            self.assertFalse(dash.look.restarts()["possible"])
        dash.look.forget_kept()


class Notebook(Dash):
    async def day(self):
        return (await self.get(f"/api/v1/notebook/day/{date.today():%Y-%m-%d}"))[1]

    async def test_half_a_character_is_turned_down_not_an_error(self):
        """"\\ud800" is half a Unicode pair: no file can keep it, and it came back as the server's own error (500)."""
        for path, body in (("/api/v1/notebook/entries", {"text": "x \ud800"}), ("/api/v1/memory/remember", {"text": "I like \udfff"}),
                           ("/api/v1/readings/qubit/import", {"csv": "Sample \ud800,1"}), ("/api/v1/notebook/entries", {"\ud800": 1})):
            with self.subTest(path):
                status, _ = await self.post(path, body)
                self.assertEqual(status, 400)

    async def test_a_change_keeps_what_it_replaced(self):
        await self.post("/api/v1/notebook/entries", {"text": "Eluted in 30 microliters"})
        await self.post("/api/v1/notebook/entries", {"text": "Gel at 120 V"})
        day = await self.day()
        e = day["entries"][0]
        status, _ = await self.post(f"/api/v1/notebook/day/{day['day']}/entry",
                                    {"index": e["index"], "sha": e["sha"], "text": "Eluted in 50 microliters"})
        self.assertEqual(status, 200)
        status, _ = await self.post(f"/api/v1/notebook/day/{day['day']}/entry",
                                    {"index": e["index"], "sha": e["sha"], "text": "again"})
        self.assertEqual(status, 409, "the entry read first isn't there any more")
        self.assertEqual([x["text"] for x in (await self.day())["entries"]], ["Eluted in 50 microliters", "Gel at 120 V"])
        versions = (await self.get(f"/api/v1/notebook/day/{day['day']}/history"))[1]["versions"]
        self.assertEqual([v["text"] for v in versions], ["Eluted in 30 microliters"])
        e2 = (await self.day())["entries"][1]
        await self.post(f"/api/v1/notebook/day/{day['day']}/entry/remove", {"index": 1, "sha": e2["sha"]})
        self.assertEqual([x["text"] for x in (await self.day())["entries"]], ["Eluted in 50 microliters"])
        gel = next(v for v in (await self.get(f"/api/v1/notebook/day/{day['day']}/history"))[1]["versions"]
                   if v["text"] == "Gel at 120 V")
        await self.post(f"/api/v1/notebook/day/{day['day']}/history/put-back", {"id": gel["id"]})
        self.assertEqual([x["text"] for x in (await self.day())["entries"]], ["Eluted in 50 microliters", "Gel at 120 V"])
        status, body = await self.post(f"/api/v1/notebook/day/{day['day']}/history/delete", {"all": True})
        self.assertEqual((status, body["deleted"]), (200, 2))
        self.assertEqual((await self.get(f"/api/v1/notebook/day/{day['day']}/history"))[1]["versions"], [])

    async def test_an_entry_can_t_start_another(self):
        await self.post("/api/v1/notebook/entries", {"text": "first"})
        e = (await self.day())["entries"][0]
        await self.post(f"/api/v1/notebook/day/{date.today():%Y-%m-%d}/entry",
                        {"index": 0, "sha": e["sha"], "text": "changed\n## 23:59\nforged"})
        self.assertEqual(len((await self.day())["entries"]), 1)

    async def test_the_history_is_part_of_the_notebook_where_forget_looks(self):
        await self.post("/api/v1/notebook/entries", {"text": "The old words"})
        e = (await self.day())["entries"][0]
        await self.post(f"/api/v1/notebook/day/{date.today():%Y-%m-%d}/entry", {"index": 0, "sha": e["sha"], "text": "New"})
        kept = list((self.nb / notebook.HISTORY).rglob("*.md"))
        self.assertEqual(len(kept), 1)
        self.assertIn("The old words", kept[0].read_text())
        self.assertIn(kept[0], list(forget._files()), "forget.py's check reads it")
        self.assertTrue(forget._why_yours(kept[0]), "kept as yours, as the day it came from is")
        self.assertFalse(notebook.is_day_file(kept[0]), "never taken for a day of notes")
        self.assertEqual(notebook.last_entry()[1], "New")

    async def test_search_finds_words_in_entries(self):
        await self.post("/api/v1/notebook/entries", {"text": "Lettuce leaf discs on kanamycin"})
        status, body = await self.get("/api/v1/notebook/search?q=KANAMYCIN")
        self.assertEqual((status, len(body["found"])), (200, 1))
        status, _ = await self.get("/api/v1/notebook/search?q=")
        self.assertEqual(status, 400)
        status, _ = await self.get("/api/v1/notebook/day/2026-13-45")
        self.assertEqual(status, 400)


class AddedOnce(Dash):
    """The connection broke just before the answer, and the browser sent the request again by itself: one touch of "Note it"
    had made two entries (2027-01-01)."""

    WHERE = {"/api/v1/notebook/entries": lambda: [e.text for e in notebook.read_day(notebook.day_of(date.today()))[1]],
             "/api/v1/todo": todo.open_items}

    async def test_the_same_again_is_the_same_thing(self):
        for path, there in self.WHERE.items():
            async def add(text="Gel one is done", **more):
                return await self.post(path, {"text": text, **more})
            with self.subTest(path):
                first, again = await asyncio.gather(add(id="one-touch"), add(id="one-touch"))   # (the second while the first is at it)
                self.assertEqual((first[0], again), (200, first))
                self.assertEqual(await add(id="one-touch"), first)
                self.assertEqual(there(), ["Gel one is done"])
                for more in ({"id": "another-touch"}, {}, {"text": "Gel two is done", "id": "one-touch"}):   # (none of these is)
                    self.assertEqual((await add(**more))[0], 200)
                self.assertEqual(there(), ["Gel one is done"] * 3 + ["Gel two is done"])
                self.assertEqual((await add(id="../etc"))[0], 400)

    async def test_one_that_failed_can_be_tried_again(self):
        path, there = next(iter(self.WHERE.items()))
        with mock.patch.object(notebook, "add_entry", side_effect=OSError("no space left")):
            self.assertEqual((await self.post(path, {"text": "Gel one is done", "id": "one-touch"}))[0], 500)
        self.assertEqual((await self.post(path, {"text": "Gel one is done", "id": "one-touch"}))[0], 200)
        self.assertEqual(there(), ["Gel one is done"])

    async def test_only_the_last_few_are_remembered(self):
        with mock.patch.object(dash, "KEPT_ADDED", 3):
            for n in range(5):
                await self.post("/api/v1/todo", {"text": f"plate {n}", "id": f"touch-{n}-of-5"})
        self.assertEqual([mark for _, _, mark, _ in self.app["dash_added"]], ["touch-2-of-5", "touch-3-of-5", "touch-4-of-5"])


class FoundInReview(Dash):
    async def test_a_lone_carriage_return_doesnt_forge_an_entry(self):
        status, _ = await self.post("/api/v1/notebook/entries", {"text": "real words\r## 08:15\r\rbackdated"})
        self.assertEqual(status, 200)
        _, entries = notebook.read_day(notebook.day_of(date.today()))
        self.assertEqual(len(entries), 1, entries)

    async def test_a_day_that_isnt_utf8_isnt_rewritten(self):
        path = notebook.day_of(date.today())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes("# Lab notebook\n\n## 09:00\n\nfirst\n\n## 10:00\n\n5 ".encode() + b"\xb5" + b"g of salt\n")
        _, entries = notebook.read_day(path)
        status, body = await self.post(f"/api/v1/notebook/day/{date.today():%Y-%m-%d}/entry",
                                       {"index": 0, "sha": entries[0].sha, "text": "first, changed"})
        self.assertEqual(status, 409, body)
        self.assertIn(b"\xb5g of salt", path.read_bytes())           # (the other entry, untouched)

    async def test_whole_days_only_for_the_log(self):
        status, _ = await self.post("/api/v1/settings", {"key": "PUCK_LOG_DAYS", "value": 1.5})
        self.assertEqual(status, 400)
        status, _ = await self.post("/api/v1/settings", {"key": "PUCK_LOG_DAYS", "value": 14})
        self.assertEqual(status, 200)

    async def test_an_origin_on_another_port_is_another_site(self):
        status, _ = await self.post("/api/v1/todo", {"text": "x"}, Origin="http://localhost:9999")
        self.assertEqual(status, 403)
        host = f"{self.client.host}:{self.client.port}"
        status, _ = await self.post("/api/v1/todo", {"text": "x"}, Origin=f"http://{host}")
        self.assertEqual(status, 200)


class OverHttps(unittest.TestCase):
    """`tailscale serve --https=8444` reaches the dashboard's own listener: it must have the dashboard and nothing else
    (its requests come from localhost, which the home listener's debug endpoints trust), and the plain-HTTP home
    listener has the dashboard only when PUCK_DASH_LAN=on."""

    def paths(self, app):
        return {r.resource.canonical for r in app.router.routes()}

    def test_its_own_listener_has_the_dashboard_and_nothing_else(self):
        found = self.paths(app_mod.build_dash_app(fake_ctx()))
        self.assertIn("/api/v1", found)
        self.assertTrue(all(p.startswith(("/api/v1", "/dash")) for p in found), sorted(found))

    def test_off_the_home_listener_unless_asked(self):
        for lan in (False, True):
            ctx = fake_ctx()
            ctx.settings.dash_lan = lan
            found = self.paths(app_mod.build_app(ctx, warm_up=False))
            self.assertEqual("/api/v1" in found, lan)
            self.assertIn("/xiaozhi/v1/", found)

    def test_by_default_its_own_port_and_not_on_the_wi_fi(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PUCK_DASH_LAN", None)
            os.environ.pop("PUCK_DASH_PORT", None)
            s = config.Settings.load()
        self.assertEqual((s.dash_port, s.dash_lan), (8445, False))


class Readings(Dash):
    """The NanoDrop's readings: listed newest first, each with the spectrum worked out from its raw file the way the
    watch's card is, the raw file itself to download, and no way out of data/instruments."""

    def keep(self, day, stem, ng, path_mm=1.0, machine="nanodrop"):
        import numpy as np
        from puck_server.machines import nanodrop
        p = np.arange(2048, dtype=float)
        nm = 179.089 + 0.376608 * p - 1.14216e-05 * p ** 2 - 3.00279e-09 * p ** 3
        shape = np.interp(nm, [220, 230, 240, 250, 260, 270, 280, 290, 300, 320, 900],
                          [0.9, 0.45, 0.55, 0.85, 1.0, 0.85, 0.54, 0.25, 0.08, 0.0, 0.0])
        a = ng / 50.0 * shape * path_mm / 10.0
        folder = self.data / "instruments" / machine / day[:4] / day
        folder.mkdir(parents=True, exist_ok=True)
        rows = ["pixel,nm,blank_dark,blank,sample_dark,sample,absorbance_instrument_path"]
        rows += [f"{i},{nm[i]:.3f},100,2000,100,{2000 * 10 ** -a[i]:.0f},{a[i]:.5f}" for i in range(2048)]
        (folder / f"{stem}.csv").write_text("\n".join(rows) + "\n")
        (folder / f"{stem}.json").write_text(json.dumps({"kind": "dsdna", "ng_ul": ng, "r280": 1.85, "r230": 2.2,
                                                         "path_mm": path_mm, "read_at": f"{path_mm:g} mm", "notes": []}))
        return nanodrop

    async def test_listed_newest_first_and_by_machine(self):
        self.keep("2026-12-20", "101500-dsdna", 50.0)
        self.keep("2026-12-21", "090000-dsdna", 120.0)
        self.keep("2026-12-21", "143000-dsdna", 1250.0, path_mm=0.2)
        self.keep("2026-12-21", "120000-dsdna", 80.0, machine="other_nd")
        status, body = await self.get("/api/v1/readings")
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in body["readings"]][:2], ["nanodrop/2026-12-21/143000-dsdna",
                                                                  "other_nd/2026-12-21/120000-dsdna"])
        self.assertEqual(body["machines"], ["nanodrop", "other_nd"])
        _, body = await self.get("/api/v1/readings?machine=nanodrop")
        self.assertEqual([r["time"] for r in body["readings"]], ["14:30:00", "09:00:00", "10:15:00"])
        self.assertEqual((await self.get("/api/v1/readings?machine=../x"))[0], 400)

    async def test_one_reading_is_drawn_from_its_raw_file(self):
        nanodrop = self.keep("2026-12-21", "143000-dsdna", 1000.0, path_mm=0.2)
        status, body = await self.get("/api/v1/readings/nanodrop/2026-12-21/143000-dsdna")
        self.assertEqual(status, 200, body)
        y = body["curve"]["y"]
        self.assertEqual((body["curve"]["x0"], len(y)), (220, 131))
        self.assertEqual(220 + y.index(max(y[20:60])), 260)                    # (the peak where DNA's is)
        self.assertAlmostEqual(max(y[20:60]), 20.0, delta=0.6)                  # (1000 ng/µL: A260 20 at 10 mm)
        self.assertEqual(len(body["wide"]["y"]), (750 - 220) // 2 + 1)
        self.assertEqual(body["read_at"], "0.2 mm")
        status, raw = await self.get(body["csv"])
        self.assertEqual(status, 200)
        self.assertTrue(raw.startswith("pixel,nm,"))

    async def test_no_way_out_and_nothing_made_up(self):
        self.keep("2026-12-21", "143000-dsdna", 100.0)
        for path in ("/api/v1/readings/nanodrop/2026-12-21/..%2F..%2Fmachines", "/api/v1/readings/nano drop/2026-12-21/143000-dsdna",
                     "/api/v1/readings/nanodrop/2026-13-40/143000-dsdna", "/api/v1/readings/nanodrop/2026-12-21/143000-dsdna.json"):
            status, _ = await self.get(path)
            self.assertIn(status, (400, 404), path)
        self.assertEqual((await self.get("/api/v1/readings/nanodrop/2026-12-21/090000-dsdna"))[0], 404)
        r = await self.client.get("/api/v1/readings")
        self.assertEqual(r.status, 401)


class QubitReadings(Dash):
    """The Qubit's readings, from the CSV it saves to its USB drive: found by their columns' names, each kept once (it
    saves everything it holds each time), out-of-range ones flagged, and the import in the notebook."""

    NEW_STYLE = ("Run ID,Assay Name,Test Name,Test Date,Qubit\u00ae tube conc.,Qubit tube conc. units,"
                 "Original sample conc.,Original sample conc. units,Sample Volume (uL),Dilution Factor,Std 1 RFU,"
                 "Std 2 RFU,Std 3 RFU,Excitation,Emission,Green RFU,Far Red RFU\n"
                 "2026-12-20_101503,dsDNA High Sensitivity,midiprep 1:10,2026-12-20 10:15:03,5.12,ng/mL,102.4,ng/\u00b5L,"
                 "10,20,50.3,7984.1,,Blue,Green,3712.6,\n"
                 "2026-12-20_101610,dsDNA High Sensitivity,water,2026-12-20 10:16:10,Out of range,,Out of range,,"
                 "10,20,50.3,7984.1,,Blue,Green,41.0,\n")
    OLD_STYLE = ("Name,Date,Time,Assay Type,Concentration,Units,Stock Conc.,Units,Sample Volume (uL)\n"
                 "SAMPLE_1,12/19/2026,10:15:30 AM,dsDNA BR,1250,ng/mL,,,2\n"
                 "SAMPLE_2,12/19/2026,10:17:02 AM,dsDNA BR,Too low,ng/mL,,,2\n")

    async def importing(self, text, name="QubitData.csv"):
        return await self.post("/api/v1/readings/qubit/import", {"csv": text, "name": name})

    async def test_read_once_and_listed_with_the_nanodrops(self):
        status, body = await self.importing(self.NEW_STYLE)
        self.assertEqual((status, body["added"], body["already"]), (200, 2, 0), body)
        _, listed = await self.get("/api/v1/readings")
        mine = {r["sample"]: r for r in listed["readings"] if r["instrument"] == "qubit"}
        self.assertAlmostEqual(mine["midiprep 1:10"]["ng_ul"], 102.4)
        self.assertEqual(mine["midiprep 1:10"]["kind"], "dsDNA High Sensitivity")
        self.assertIsNone(mine["water"]["ng_ul"])
        self.assertEqual(mine["water"]["notes"], ["Out of range"])
        status, again = await self.importing(self.NEW_STYLE)
        self.assertEqual((again["added"], again["already"]), (0, 2))
        status, one = await self.get(f"/api/v1/readings/{mine['midiprep 1:10']['id']}")
        self.assertEqual(status, 200)
        self.assertIsNone(one["curve"])
        self.assertEqual(one["summary"]["row"]["Green RFU"], "3712.6")
        day = notebook.day_of(date.today()).read_text()
        self.assertIn("Qubit readings taken off its USB drive (QubitData.csv), 2 new", day)
        self.assertEqual(day.count("Qubit readings"), 1)                   # (the second import added nothing)

    async def test_an_older_layout_with_its_own_date_and_time_and_ng_per_ml(self):
        status, body = await self.importing(self.OLD_STYLE)
        self.assertEqual((status, body["added"]), (200, 2), body)
        got = {r["sample"]: r for r in body["readings"]}
        self.assertAlmostEqual(got["SAMPLE_1"]["ng_ul"], 1250 / 1000 * 200 / 2)   # (tube conc, 2 µL in 200 µL)
        self.assertEqual(got["SAMPLE_1"]["time"], "10:15:30")
        self.assertEqual(got["SAMPLE_2"]["notes"], ["Too low"])

    async def test_a_european_spreadsheets_semicolons_and_decimal_commas(self):
        text = self.NEW_STYLE.replace(",", ";").replace("5.12", "5,12").replace("102.4", "102,4")
        status, body = await self.importing(text)
        self.assertEqual(status, 200, body)
        self.assertAlmostEqual(next(r for r in body["readings"] if r["sample"] == "midiprep 1:10")["ng_ul"], 102.4)

    def test_decimal_commas_wherever_the_spreadsheet_put_them(self):
        """A spreadsheet in a language with a decimal comma saves "0,105" quoted in a file split by commas, or splits
        it by tabs: read as thousands, it was kept as 105 ng/µL, and "2,5" as nothing (the audit, 2026-12-21)."""
        from puck_server.dash import qubit
        rows = [["Name", "Date", "Assay Type", "Qubit tube conc.", "Qubit tube conc. units", "Original sample conc.",
                 "Original sample conc. units"],
                ["S1", "12/13/2026 10:15:00", "dsDNA HS", "0,523", "ng/mL", "0,105", "ng/µL"],
                ["S2", "12/13/2026 10:16:00", "dsDNA HS", "12,5", "ng/mL", "2,5", "ng/µL"]]
        tabs = "".join("\t".join(r) + "\n" for r in rows)
        commas = "".join(",".join(f'"{c}"' if "," in c else c for c in r) + "\n" for r in rows)
        for text in (tabs, commas):
            records, problems, _ = qubit.parse(text)
            self.assertEqual([(r["sample"], r["tube"]["value"], r["ng_ul"]) for r in records],
                             [("S1", 0.523, 0.105), ("S2", 12.5, 2.5)], text)
            self.assertEqual(problems, [])
        points = (commas.replace('"0,523"', "0.523").replace('"0,105"', "0.105").replace('"12,5"', '"1,250.5"')
                  .replace('"2,5"', '"1,250"'))   # (a decimal point: a comma is thousands)
        records, problems, _ = qubit.parse(points)
        self.assertEqual([r["ng_ul"] for r in records], [0.105, 1250.0])
        both = points.replace("0.105", '"0,105"')   # (both kinds: "0,105" can't be thousands, nor known for sure)
        records, problems, _ = qubit.parse(both)
        self.assertIsNone(records[0]["ng_ul"])
        self.assertEqual(problems, ["line 2: '0,105' isn't a number Puck can read"])

    async def in_the_notebook(self, *rows) -> dict:
        """{sample: what the notebook says of it} for rows of NEW_STYLE's columns up to the dilution factor."""
        status, body = await self.importing(self.NEW_STYLE.split("\n")[0] + "\n" + "".join(
            f"r{i},dsDNA HS,{row}\n" for i, row in enumerate(rows)))
        self.assertEqual((status, body["added"]), (200, len(rows)), body)
        _, entries = notebook.read_day(notebook.day_of(date.today()))
        said = entries[-1].text.split(" new: ")[1].removesuffix(".").split("; ")
        return {name: rest.rsplit(" (", 1)[0] for name, _, rest in (s.partition(", dsDNA HS: ") for s in said)}

    async def test_a_strong_stock_is_written_in_plain_digits(self):
        """Any maxiprep: 1080 ng/µL was written "1.08e+03 ng/µL", which Puck itself read back as 3."""
        from puck_server import quickparse
        from puck_server.text import speakable, voice_text
        when = "2026-12-21 14:03:11,5.4,ng/uL"
        said = await self.in_the_notebook(f"maxiprep,{when},1080,ng/uL,1,200", f"midiprep,{when},999.6,ng/uL,1,200",
                                          f"miniprep,{when},104.6,ng/uL,1,200", f"PCR,{when},9.996,ng/uL,1,200",
                                          f"library,{when},0.0123,ng/uL,1,200", f"mg,{when},12.5,mg/mL,1,200")
        self.assertEqual(said, {"maxiprep": "1080 ng/µL", "midiprep": "1000 ng/µL", "miniprep": "105 ng/µL",
                                "PCR": "10 ng/µL", "library": "0.0123 ng/µL", "mg": "12500 ng/µL"})
        self.assertEqual(quickparse.written_quantities(said["maxiprep"]), {(1080.0, "ng/uL")})
        _, entries = notebook.read_day(notebook.day_of(date.today()))
        self.assertIn("maxiprep, dsDNA HS: 1080 nanograms per microliter (December 21, 2026 at 14:03)",
                      voice_text(speakable(entries[-1].text)))

    async def test_what_was_in_the_assay_tube_is_not_written_as_the_samples_strength(self):
        """With no stock worked out on the Qubit (left blank, or at 0), "523 ng/mL" went in the notebook: that was in
        the 200 µL of the assay, after 1 to 20 µL of the sample had gone into it."""
        when = "2026-12-21 14:03:11"
        said = await self.in_the_notebook(
            f"blank,{when},523,ng/mL,,,,", f"nought,{when},523,ng/mL,0,ng/uL,0,0", f"2 uL in,{when},523,ng/mL,0,,2,0",
            f"2 uL and no stock,{when},523,ng/mL,,,2,", f"known,{when},523,ng/mL,104.6,ng/uL,1,200",
            f"water,{when},0,ng/mL,0,ng/uL,2,100", f"too low,{when},Too low,ng/mL,0,ng/uL,2,100", f"none,{when},,,,,,")
        self.assertEqual(said, {
            "blank": "523 ng/mL in the assay tube", "nought": "523 ng/mL in the assay tube", "2 uL in": "52.3 ng/µL",
            "2 uL and no stock": "52.3 ng/µL", "known": "105 ng/µL", "water": "0 ng/µL", "too low": "Too low",
            "none": "no concentration Puck can read"})
        _, listed = await self.get("/api/v1/readings")
        self.assertEqual({r["sample"]: r["ng_ul"] for r in listed["readings"]}, {
            "blank": None, "nought": None, "2 uL in": 52.3, "2 uL and no stock": 52.3, "known": 104.6, "water": 0.0,
            "too low": None, "none": None})

    async def test_units_it_does_not_know_are_said_to_be_that(self):
        """A "µ" lost on the way left "ng/\ufffdL": what was in the tube was written down instead, and nothing said."""
        row = "r1,dsDNA HS,{},2026-12-21 14:03:11,0.523,{},104.6,{},1,200\n"
        text = (self.NEW_STYLE.split("\n")[0] + "\n" + row.format("lost", "ng/\ufffdL", "ng/\ufffdL")
                + row.format("none", "ng/uL", "") + row.format("fine", "ng/\ufffdL", "ng/\u03bcL"))
        status, body = await self.importing(text)
        self.assertEqual((status, body["added"]), (200, 3), body)
        self.assertEqual(body["problems"], [
            "line 2: 'ng/\ufffdL' isn't a unit Puck knows, so it is kept without its ng/\u00b5L",
            "line 3: its concentration has no units, so it is kept without its ng/\u00b5L"])
        self.assertEqual([r["ng_ul"] for r in body["readings"]], [None, None, 104.6])
        book = notebook.day_of(date.today()).read_text()
        self.assertIn("lost, dsDNA HS: 105 ng/\ufffdL (", book)
        self.assertIn("none, dsDNA HS: 105 with no units (", book)

    def test_the_dates_of_one_file_are_read_one_way(self):
        """Row by row, a file with the day first had its 13/12 filed under 13 December and its 05/12 under 12 May."""
        from puck_server.dash import qubit

        def days(*dates):
            text = "Name,Date,Original sample conc.,Units\n" + "".join(f"S,{d},5,ng/mL\n" for d in dates)
            records, problems, _ = qubit.parse(text)
            return [r["day"] for r in records], problems

        for dates, want in (
                (("05/12/2026 14:03", "13/12/2026 14:03"), ["2026-12-05", "2026-12-13"]),
                (("13/12/2026 2:03:11 PM", "05/12/2026 2:03:11 PM"), ["2026-12-13", "2026-12-05"]),
                (("05-12-2026 14:03:11", "13-12-2026 14:03:11"), ["2026-12-05", "2026-12-13"]),
                (("12/05/2026 14:03", "12/13/2026 14:03"), ["2026-12-05", "2026-12-13"]),   # the month first
                (("12/05/26 14:03", "12/13/26 14:03"), ["2026-12-05", "2026-12-13"]),
                (("05.12.2026 14:03",), ["2026-12-05"]), (("2026-12-05 14:03",), ["2026-12-05"]),
                (("2026/12/05 14:03:11", "2026/12/13 14:03:11"), ["2026-12-05", "2026-12-13"]),
                (("12/12/2026 14:03",), ["2026-12-12"])):
            self.assertEqual(days(*dates), (want, []), dates)
        for dates, want in ((("05/12/2026 14:03", "06/12/2026 14:03"), ["2026-05-12", "2026-06-12"]),
                            (("13/12/2026 14:03", "12/14/2026 14:03", "05/12/2026 14:03"),
                             ["2026-12-13", "2026-12-14", "2026-05-12"])):
            got, (said,) = days(*dates)
            self.assertEqual(got, want)       # (nothing in it tells, or it says both: as before, and that is said)
            self.assertIn("read month first, 05/12/2026 as May 12", said)
            self.assertIn("written both ways" if len(dates) == 3 else "Nothing in the file shows", said)
        got, problems = days("05/12/26 14:03", "13/12/26 14:03", "26/12/13 14:03")
        self.assertEqual((got, len(problems)), (["2026-12-05", "2026-12-13"], 1))   # (26/12/13: December 2026, or 2013?)

    async def test_its_name_is_a_file_s_name_in_the_notebook(self):
        """The name an import is given went whole into the notebook's entry: any length, line breaks and all (the
        audit, 2026-12-21)."""
        status, _ = await self.importing(self.NEW_STYLE, name="Qubit\nData " + "x" * 50_000 + ".csv")
        self.assertEqual(status, 200)
        _, entries = notebook.read_day(notebook.day_of(date.today()))
        self.assertEqual(len(entries), 1)
        self.assertLess(len(entries[0].text), 1000)
        self.assertIn("(Qubit Data xxx", entries[0].text)

    async def test_a_file_csv_itself_can_t_read_is_said_so(self):
        status, body = await self.importing("Name,Date,Qubit tube conc.\nS1,12/03/2026 10:15:00,\"" + "x" * 140_000 + "\"\n")
        self.assertEqual(status, 422, body)
        self.assertIn("isn't a table", body["error"])

    async def test_a_file_that_isnt_a_qubits_says_what_it_had(self):
        status, body = await self.importing("Plate,Well,OD600\nP1,A1,0.42\n")
        self.assertEqual(status, 422, body)
        self.assertIn("Plate, Well, OD600", body["error"])
        status, _ = await self.post("/api/v1/readings/qubit/import", {"name": "x.csv"})
        self.assertEqual(status, 400)


class Conversations(Dash):
    """Each exchange as the nightly review sees it, from Puck's own log: the way it took, what was said, the wait, its
    recording; flags that reach the night's report and go when the exchange is deleted; and the live stream."""

    WATCH = "02:00:00:00:00:0a"

    def line(self, hhmmss, text, turn="", logger="puck_server.session", level="INFO"):
        at = datetime.combine(date.today(), datetime.strptime(hhmmss, "%H:%M:%S").time())
        entry = {"__REALTIME_TIMESTAMP": str(int(at.timestamp() * 1e6)), "MESSAGE": f"{hhmmss} {level:<7} {logger}: {text}"}
        if turn:
            entry.update(turn=turn, device=self.WATCH)
        return json.dumps(entry) + "\n"

    def write_day(self, more=""):
        t1, t2 = "%s-152624-5dc0ed" % f"{date.today():%Y%m%d}", "%s-142837-07b7ee" % f"{date.today():%Y%m%d}"
        lines = [self.line("14:28:37", "listening (mode auto)", t2),
                 self.line("14:28:37", "this body: watch Pixel Watch 4, sensors ['heart_rate']"),   # (no device on it)
                 self.line("14:28:40", 'heard 2.0s of speech at -28 dBFS: "What\'s the pressure outside?"', t2),
                 self.line("14:28:40", "Tiiny first text after 0.57s", t2, "puck_server.tiiny_brain"),
                 self.line("14:28:41", "say: About 1013 hectopascals outside.", t2),
                 self.line("14:28:45", "turn (2.0s speech): stt 0.00s, first_sentence 0.87s, first_audio 0.87s | you stopped "
                                       "talking -> first audio 1.20s | 2 chunks", t2),
                 self.line("15:26:24", "listening (mode auto)", t1),
                 self.line("15:26:27", "heard 1.6s of speech at -29 dBFS: 'Measure.'", t1),
                 self.line("15:26:27", "command: Command(kind='machine_act', seconds=0, label='nanodrop', every=False, "
                                       "place='', text='measure', then=None, level=0, change=False)", t1),
                 self.line("15:26:27", "say: Measuring DNA on the NanoDrop.", t1),
                 self.line("15:26:31", "say: 1250 nanograms per microliter of double-stranded DNA.", t1),
                 self.line("15:26:45", "turn (1.6s speech): stt 0.00s, first_sentence 0.16s, first_audio 0.48s | you stopped "
                                       "talking -> first audio 1.47s | 3 chunks", t1)]
        privlog.LOG_DIR.mkdir(parents=True, exist_ok=True)
        privlog.path(date.today()).write_text("".join(lines) + more)
        audio = self.data / "audio" / f"{date.today():%Y-%m-%d}"
        audio.mkdir(parents=True, exist_ok=True)
        (audio / "152627-001.6s.wav").write_bytes(b"RIFF....WAVEfmt fake")
        (audio / "index.tsv").write_text("time\tfile\tseconds\tlevel_dbfs\tpeak\theard\tdevice\n"
                                         "15:26:27\t152627-001.6s.wav\t1.6\t-29\t0.3\tMeasure.\twatch\n")
        return t1, t2

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from puck_server import review
        from puck_server.dash import exchanges
        for p in (mock.patch.object(review, "AUDIO_DIR", self.data / "audio"),
                  mock.patch.object(review, "FLAGS_DIR", self.data / "review-flags"),
                  mock.patch.object(exchanges, "LOOK_S", 0.05)):
            p.start()
            self.addCleanup(p.stop)
        exchanges._cache.clear()

    async def test_the_days_exchanges_as_the_review_sees_them(self):
        t1, t2 = self.write_day()
        status, body = await self.get("/api/v1/conversations/turns")
        self.assertEqual(status, 200, body)
        got = {t["turn"]: t for t in body["turns"]}
        self.assertEqual([t["turn"] for t in body["turns"]], [t1, t2])            # (newest first)
        self.assertEqual((got[t1]["route"], got[t1]["command"], got[t1]["latency"]), ("command", "machine_act", 1.47))
        self.assertEqual(got[t1]["said"][1], "1250 nanograms per microliter of double-stranded DNA.")
        self.assertEqual(got[t1]["audio"], "152627-001.6s.wav")
        self.assertEqual((got[t2]["route"], got[t2]["body"]), ("model", "watch"))
        self.assertEqual(got[t1]["body"], "watch")                         # (the same device, later)
        status, raw = await self.get(f"/api/v1/conversations/audio/{date.today():%Y-%m-%d}/152627-001.6s.wav")
        self.assertEqual(status, 200)
        self.assertEqual((await self.get(f"/api/v1/conversations/audio/{date.today():%Y-%m-%d}/..%2Findex.tsv"))[0], 400)
        self.assertEqual((await self.get(f"/api/v1/conversations/audio/{date.today():%Y-%m-%d}/000000-001.0s.wav"))[0], 404)

    async def test_a_flag_reaches_the_nights_report_and_goes_with_the_exchange(self):
        from puck_server import review
        t1, _ = self.write_day()
        day = f"{date.today():%Y-%m-%d}"
        status, _ = await self.post("/api/v1/conversations/flag", {"day": day, "turn": t1, "note": "should say 1,250"})
        self.assertEqual(status, 200)
        self.assertEqual((await self.post("/api/v1/conversations/flag", {"day": day, "turn": t1.replace("5dc0ed", "aaaaaa")}))[0], 404)
        turns = (await self.get("/api/v1/conversations/turns"))[1]["turns"]
        self.assertEqual(next(t for t in turns if t["turn"] == t1)["flag"]["note"], "should say 1,250")
        lines = [line for e in privlog.read_lines(date.today()) if (line := review.parse_entry(e))]
        report = review.render(review.assemble(lines, date.today()))
        self.assertIn("## Flagged by you", report)
        self.assertIn("Should say 1,250", report)
        self.assertEqual(forget._from_flags({t1}), 1)                       # (deleted for good: its flag too)
        self.assertEqual(review.flags(date.today()), {})
        await self.post("/api/v1/conversations/flag", {"day": day, "turn": t1})
        await self.post("/api/v1/conversations/unflag", {"day": day, "turn": t1})
        self.assertEqual(review.flags(date.today()), {})

    async def test_live_a_new_exchange_comes_as_it_is_heard(self):
        import asyncio
        self.write_day()
        r = await self.client.get("/api/v1/conversations/live", headers=self.agent())
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers["Content-Type"], "text/event-stream")

        async def until(word):
            while True:
                line = (await r.content.readline()).decode()
                if line.startswith(word):
                    return line if word == "event" else line
                if line.startswith("data: ") and word == "data":
                    return line
        await asyncio.wait_for(until("event: ready"), 5)
        t3 = "%s-160000-abcdef" % f"{date.today():%Y%m%d}"
        with open(privlog.path(date.today()), "a") as f:
            f.write(self.line("16:00:00", "listening (mode auto)", t3) +
                    self.line("16:00:02", "heard 1.0s of speech at -30 dBFS: 'Blank.'", t3))
        while True:
            line = await asyncio.wait_for(until("data"), 5)
            got = json.loads(line[6:])
            if got.get("turn") == t3:
                break
        self.assertEqual(got["heard"], "Blank.")
        r.close()

    async def test_the_box_says_which_day_is_today_and_each_exchange_its_own(self):
        """The page took "today" from the browser's clock: in another time zone (or past midnight) it asked for a day
        with nothing in it beside a live stream of the box's, and flagged a live exchange on its own day, which wasn't
        the exchange's: 404 (the audit, 2026-12-21, in a browser at UTC+14)."""
        t1, _ = self.write_day()
        status, body = await self.get("/api/v1/conversations/turns")
        today = f"{date.today():%Y-%m-%d}"
        self.assertEqual((status, body["today"], body["day"]), (200, today, today))
        turn = next(t for t in body["turns"] if t["turn"] == t1)
        self.assertEqual(turn["day"], body["day"])
        status, _ = await self.post("/api/v1/conversations/flag", {"day": turn["day"], "turn": t1, "note": ""})
        self.assertEqual(status, 200)

    async def test_a_page_that_comes_back_is_sent_what_it_missed(self):
        """A page's EventSource connects again by itself when Puck restarts or the laptop sleeps, saying the id it was
        last sent: what was heard while it was away never came, and the page said "live" (the audit, 2026-12-21)."""
        self.write_day()

        async def lines(r, until):
            got = []
            while not got or not got[-1].startswith(until):
                got.append((await asyncio.wait_for(r.content.readline(), 5)).decode())
            return got
        r = await self.client.get("/api/v1/conversations/live", headers=self.agent())
        said = [line[4:].strip() for line in await lines(r, "event: ready") if line.startswith("id: ")]
        r.close()
        self.assertEqual(said, [f"{date.today():%Y-%m-%d}"], "the ready event has an id, so a page comes back with it")
        t3 = "%s-160000-abcdef" % f"{date.today():%Y%m%d}"
        with open(privlog.path(date.today()), "a") as f:   # (heard while the page was away)
            f.write(self.line("16:00:00", "listening (mode auto)", t3) +
                    self.line("16:00:02", "heard 1.0s of speech at -30 dBFS: 'Blank.'", t3))
        r = await self.client.get("/api/v1/conversations/live", headers=self.agent(**{"Last-Event-ID": said[0]}))
        await lines(r, "event: ready")
        turns = set()
        while t3 not in turns:
            turns |= {json.loads(line[6:])["turn"] for line in await lines(r, "data: ") if line.startswith("data: {\"")}
        self.assertEqual(len(turns), 3, "the whole day: the page put it together again")
        r.close()

    async def test_every_stream_taken_the_same_sign_in_s_oldest_makes_way(self):
        """With every live stream taken a new page was refused, "too many live pages open", even when they were its own
        pages gone without closing (a phone that slept: its connections held until TCP gave up on them). Now the same
        sign-in's oldest stream makes way, saying so; another sign-in's never does (the audit, 2026-12-21)."""
        from puck_server.dash import exchanges
        self.write_day()
        keys = self.app["dash_keys"]
        mine, theirs = keys.new_session("mine"), keys.new_session("theirs")

        async def stream(cookie):
            r = await self.client.get("/api/v1/conversations/live", headers={"Cookie": f"{auth.COOKIE}={cookie}"})
            if r.status == 200:
                while not (await asyncio.wait_for(r.content.readline(), 5)).startswith(b"event: ready"):
                    pass
            return r
        first = [await stream(mine) for _ in range(exchanges.MOST_STREAMS)]
        r = await stream(theirs)
        self.assertEqual(r.status, 429, "another sign-in's streams never end for it")
        newest = await stream(mine)
        self.assertEqual(newest.status, 200)
        said = (await asyncio.wait_for(first[0].content.read(), 5)).decode()   # (the oldest, to its end)
        self.assertIn("event: ended", said)
        self.assertEqual(len(exchanges._open), exchanges.MOST_STREAMS, "never more than that")
        for r in first[1:] + [newest]:
            r.close()

    def test_the_days_kept_are_safe_from_several_threads(self):
        """day_turns runs in several threads at once (a page's request, each live stream's look): two putting a day away
        together each took days out, one too many, while going through them (the audit, 2026-12-21)."""
        from puck_server.dash import exchanges
        both = threading.Barrier(2, timeout=0.5)

        class Kept(dict):
            def __iter__(self):   # (going through the days for the oldest: both threads at once, where they can be)
                try:
                    both.wait()
                except threading.BrokenBarrierError:
                    pass
                return super().__iter__()
        failed = []

        def put_away(day):
            try:
                exchanges.day_turns(day)
            except Exception as e:  # noqa: BLE001
                failed.append(repr(e))
        with mock.patch.object(exchanges, "_cache", Kept()):
            for n in range(exchanges.KEEP_DAYS):
                exchanges.day_turns(date(2026, 11, 1 + n))
            threads = [threading.Thread(target=put_away, args=(date(2026, 11, 20 + k),)) for k in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertEqual(len(exchanges._cache), exchanges.KEEP_DAYS)
        self.assertEqual(failed, [])

    def test_a_day_worked_out_before_a_deletion_is_never_kept_after_it(self):
        """A day read, every day kept let go of by a deletion for good (forget.AFTER_DELETING), and then the day read
        before it put away: the deleted words were in the server's memory again (the second review, 2026-12-21)."""
        from puck_server import review
        from puck_server.dash import exchanges
        self.write_day()
        read, go_on, real = threading.Event(), threading.Event(), review.flags

        def flags(day):   # (the day read, not yet put away: the deletion comes now)
            read.set()
            go_on.wait(5)
            return real(day)
        with mock.patch.object(review, "flags", flags):
            working = threading.Thread(target=exchanges.day_turns, args=(date.today(),))
            working.start()
            self.assertTrue(read.wait(5))
            exchanges.forget_cache()
            go_on.set()
            working.join(5)
        self.assertNotIn(date.today(), exchanges._cache)
        self.assertEqual(len(exchanges.day_turns(date.today())), 2, "read again, it is kept as it is now")
        self.assertIn(date.today(), exchanges._cache)

    async def test_a_stream_stuck_writing_to_a_page_that_is_gone_is_let_go(self):
        from puck_server.dash import exchanges
        dropped = []
        gone = types.SimpleNamespace(abort=lambda: dropped.append("aborted"))
        full = [exchanges._Stream("mine", float(n), gone) for n in range(exchanges.MOST_STREAMS)]
        with mock.patch.object(exchanges, "_open", list(full)), mock.patch.object(exchanges, "ENDING_S", 0.01):
            exchanges._make_way(exchanges._Stream("mine", 99.0, None))
            await asyncio.sleep(0.1)
        self.assertTrue(full[0].ended.is_set())
        self.assertEqual(dropped, ["aborted"], "the oldest, which never said it had ended: its connection dropped")

    async def test_an_exchange_deleted_for_good_goes_from_a_live_page_too(self):
        """Deleted for good while a page was live: the stream kept its words for as long as it stayed open, and the
        page went on showing them after "nothing of it is left" (the second review, 2026-12-21)."""
        t1, t2 = self.write_day()
        r = await self.client.get("/api/v1/conversations/live", headers=self.agent())
        while not (await asyncio.wait_for(r.content.readline(), 5)).startswith(b"event: ready"):
            pass
        day = privlog.path(date.today())   # (written again without it, as forget.py does)
        day.write_text("".join(line + "\n" for line in day.read_text().splitlines() if t1 not in line))
        while not (await asyncio.wait_for(r.content.readline(), 5)).startswith(b"event: gone"):
            pass
        said = json.loads((await asyncio.wait_for(r.content.readline(), 5))[len(b"data: "):])
        r.close()
        self.assertEqual(said, {"ids": [t1]})

    async def test_a_live_stream_ends_with_its_sign_in(self):
        """Its sign-in was looked at only as it opened: after every session ended (a new token made against a
        stranger's browser), the stream went on sending each exchange heard, words and all (the second review,
        2026-12-21). Token or session, it ends, saying so."""
        self.write_day()
        cookie = self.app["dash_keys"].new_session("a stranger's browser")
        streams = [await self.client.get("/api/v1/conversations/live", headers={"Cookie": f"{auth.COOKIE}={cookie}"}),
                   await self.client.get("/api/v1/conversations/live", headers=self.agent())]
        for r in streams:
            while not (await asyncio.wait_for(r.content.readline(), 5)).startswith(b"event: ready"):
                pass
        self.assertEqual((await self.post("/api/v1/token/new"))[0], 200)
        t3 = "%s-160000-abcdef" % f"{date.today():%Y%m%d}"
        with open(privlog.path(date.today()), "a") as f:   # (said after)
            f.write(self.line("16:00:00", "listening (mode auto)", t3) +
                    self.line("16:00:02", "heard 1.0s of speech at -30 dBFS: 'The plan for the Rivera isolate.'", t3))
        for r in streams:
            said = (await asyncio.wait_for(r.content.read(), 5)).decode()   # (to its end)
            self.assertIn('event: ended\ndata: {"signed_out": true}', said)
            self.assertNotIn("Rivera", said)

    async def test_a_live_stream_ends_with_puck_and_its_page_comes_back(self):
        """Nobody ended it as Puck restarted, and Puck waited six seconds for it (2026-12-26). An "ended" event would tell the
        page to stay away."""
        self.write_day()
        r = await self.client.get("/api/v1/conversations/live", headers=self.agent())
        while not (await asyncio.wait_for(r.content.readline(), 5)).startswith(b"event: ready"):
            pass
        dash.exchanges.let_go()
        self.assertNotIn(b"event: ended", await asyncio.wait_for(r.content.read(), 5))   # (to its end)
        self.assertFalse(dash.exchanges._open)

    async def test_a_page_that_made_its_stream_again_is_sent_the_whole_day(self):
        """An answer that isn't the stream ends an EventSource for good (tailscale serve's 502 while Puck restarts): the
        page stayed "reconnecting" and never showed what was heard meanwhile (the audit, 2026-12-21, in a browser). It
        makes a new one, which can't say Last-Event-ID: ?back=1 says it instead."""
        self.write_day()
        r = await self.client.get("/api/v1/conversations/live?back=1", headers=self.agent())
        turns = set()
        while len(turns) < 2:
            line = (await asyncio.wait_for(r.content.readline(), 5)).decode()
            if line.startswith('data: {"'):
                turns.add(json.loads(line[6:])["turn"])
        r.close()


PUCK = Path(__file__).resolve().parents[2] / "tools" / "puck"


@unittest.skipUnless(PUCK.exists(), "tools/ isn't here (Puck's box has the server alone)")
class TheAgentsWay(Dash):
    """tools/puck api: what an agent on the laptop uses, with the token tools/puck dash fetched."""

    async def run_api(self, *args):
        import asyncio
        conf = self.tmp / "conf"
        conf.mkdir(exist_ok=True)
        (conf / "dashboard-token").write_text(self.token + "\n")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.tmp), "PUCK_CONFIG": str(conf),
               "PUCK_DASH_URL": str(self.client.make_url("")).rstrip("/")}
        proc = await asyncio.create_subprocess_exec(str(PUCK), "api", *args, env=env, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 60)
        return proc.returncode, out.decode(), err.decode()

    async def test_an_agent_reads_and_writes_with_the_token(self):
        code, out, err = await self.run_api()
        self.assertEqual(code, 0, err)
        self.assertIn("/api/v1/status", out)
        code, out, err = await self.run_api("GET", "/api/v1/whoami")
        self.assertEqual((code, json.loads(out)), (0, {"via": "token"}), err)
        code, out, err = await self.run_api("POST", "/api/v1/todo", '{"text": "pour plates"}')
        self.assertEqual(code, 0, err)
        self.assertEqual([i["text"] for i in (await self.get("/api/v1/todo"))[1]["items"]], ["Pour plates"])
        code, out, err = await self.run_api("GET", "/api/v1/notebook/day/not-a-day")
        self.assertEqual(code, 1)
        self.assertNotIn(self.token, out + err, "the token is never printed")


class TheRest(Dash):
    async def test_to_do(self):
        await self.post("/api/v1/todo", {"text": "order ampicillin"})
        items = (await self.get("/api/v1/todo"))[1]["items"]
        self.assertEqual([(i["text"], i["done"]) for i in items], [("Order ampicillin", False)])
        status, _ = await self.post("/api/v1/todo/done", {"text": "Order ampicillin"})
        self.assertEqual(status, 200)
        self.assertTrue((await self.get("/api/v1/todo"))[1]["items"][0]["done"])
        status, _ = await self.post("/api/v1/todo/done", {"text": "Order ampicillin"})
        self.assertEqual(status, 404)

    async def test_memory(self):
        status, body = await self.post("/api/v1/memory/remember", {"text": "The incubator runs at 28 degrees"})
        self.assertEqual((status, body["added"]), (200, True))
        f = (await self.get("/api/v1/memory"))[1]["facts"][0]
        status, _ = await self.post("/api/v1/memory/change", {"text": f["text"], "on": f["on"], "new": "The incubator runs at 30 degrees"})
        self.assertEqual(status, 200)
        f = (await self.get("/api/v1/memory"))[1]["facts"][0]
        self.assertEqual(f["text"], "The incubator runs at 30 degrees")
        status, _ = await self.post("/api/v1/memory/forget", {"text": f["text"], "on": f["on"]})
        self.assertEqual(status, 200)
        self.assertEqual((await self.get("/api/v1/memory"))[1]["facts"], [])
        status, _ = await self.post("/api/v1/memory/forget", {"text": f["text"], "on": f["on"]})
        self.assertEqual(status, 404)

    async def test_delete_for_good_takes_your_own_words_only_and_exactly_what_was_shown(self):
        """The review: a fact learned from ["use 37 degrees ...", "yes"] took every "yes" that day, and every exchange
        Puck had answered "Yes." in -- deleted for good, with nothing shown first."""
        from datetime import datetime as dt
        today = date.today()
        memory.add("The overnight culture runs at 37 degrees", words=["use 37 degrees for the overnight culture", "yes"])
        mine = forget.Exchange(day=today, at=dt.now(), heard="use 37 degrees for the overnight culture", said=["Okay."],
                               turn="t1")
        puck_said_yes = forget.Exchange(day=today, at=dt.now(), heard="should I tell Dave about the plates",
                                        said=["Yes."], turn="t2")
        they_said_yes = forget.Exchange(day=today, at=dt.now(), heard="yes", said=["Done."], turn="t3")
        deleted = []

        def fake_forget(gone, *a, **k):
            deleted.extend(e.turn for e in gone)
            return {"verdict": "gone", "file": "r.json"}

        with mock.patch.object(forget, "exchanges", lambda d: [mine, puck_said_yes, they_said_yes] if d == today else []), \
                mock.patch.object(forget, "strip_conversations", lambda gone, ctx: 0), \
                mock.patch.object(forget, "forget", fake_forget), mock.patch.object(forget, "spoken", lambda r: "Gone."):
            f = (await self.get("/api/v1/memory"))[1]["facts"][0]
            status, preview = await self.post("/api/v1/memory/delete/preview", {"text": f["text"], "on": f["on"]})
            self.assertEqual(status, 200)
            self.assertEqual([x["heard"] for x in preview["exchanges"]], ["use 37 degrees for the overnight culture"])
            self.assertEqual(deleted, [])                                   # (a preview deletes nothing)
            status, body = await self.post("/api/v1/memory/delete", {"text": f["text"], "on": f["on"], "confirm": "x"})
            self.assertEqual(status, 409, body)                             # (not what was shown)
            self.assertEqual(deleted, [])
            status, body = await self.post("/api/v1/memory/delete",
                                           {"text": f["text"], "on": f["on"], "confirm": preview["confirm"]})
            self.assertEqual(status, 200, body)
        self.assertEqual(deleted, ["t1"])

    async def test_a_fact_nobody_said_isn_t_deleted_as_if_it_had_been(self):
        memory.add("Written by hand", told=True)
        f = (await self.get("/api/v1/memory"))[1]["facts"][0]
        status, body = await self.post("/api/v1/memory/delete", {"text": f["text"], "on": f["on"]})
        self.assertEqual(status, 404, body)

    async def test_the_log_by_level_and_words(self):
        privlog.LOG_DIR.mkdir(parents=True)
        lines = [("12:00:01 INFO    puck_server.session: heard 2.0s", ""), ("12:00:02 WARNING puck_server.brain: slow box", "t1"),
                 ("12:00:03 ERROR   puck_server.app: it broke\nTraceback ...", "")]
        with open(privlog.path(date.today()), "w") as out:
            for msg, turn in lines:
                out.write(json.dumps({"__REALTIME_TIMESTAMP": "1", "MESSAGE": msg, **({"turn": turn} if turn else {})}) + "\n")
        body = (await self.get("/api/v1/logs?level=WARNING"))[1]
        self.assertEqual([(x["level"], x["from"]) for x in body["lines"]],
                         [("WARNING", "puck_server.brain"), ("ERROR", "puck_server.app")])
        body = (await self.get("/api/v1/logs?q=SLOW"))[1]
        self.assertEqual([x["message"] for x in body["lines"]], ["slow box"])
        status, _ = await self.get("/api/v1/logs?stream=../etc")
        self.assertEqual(status, 400)

    async def test_standing_down_and_up(self):
        status, body = await self.post("/api/v1/machines/stand-down", {"on": True})
        self.assertEqual((status, body["standing_down"]), (200, True))
        self.assertTrue(machines.standing_down())
        await self.post("/api/v1/machines/stand-down", {"on": False})
        self.assertFalse(machines.standing_down())

    async def test_fixes_are_listed_and_never_approved_here(self):
        paths = [r.resource.canonical for r in self.app.router.routes() if r.resource is not None]
        self.assertFalse([p for p in paths if "approve" in p or "decide" in p], paths)
        status, body = await self.get("/api/v1/fixes")
        self.assertEqual((status, body["approve_on"]), (200, "the watch"))

    async def test_status_says_what_it_can_and_doesn_t_make_up_the_rest(self):
        status, body = await self.get("/api/v1/status")
        self.assertEqual(status, 200)
        self.assertEqual(body["brain"]["model"], "tiiny/Qwen/Qwen4-35B-A3B")
        self.assertIsNone(body["brain"]["worked_s_ago"])
        self.assertEqual(body["bodies"], [])
        self.assertIn("free", body["disk"])
        self.assertIn(body["puck"]["code"]["from"], ("installed", "repository", "unknown"))


if __name__ == "__main__":
    unittest.main()
