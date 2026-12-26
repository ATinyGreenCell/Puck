"""The server keeps answering config checks and serving updates when its own state or models are
broken: a bad devices.json is set aside (not a crash loop), records are type-checked, a speech model
that fails to load leaves the OTA routes up, and only PUCK_BRAIN=claude spends API credits."""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from puck_server import app as app_mod

import quick

PUCK = "02:00:00:00:00:0b"


class DevicesFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        saved = app_mod.DEVICES_FILE
        app_mod.DEVICES_FILE = Path(self.tmp.name) / "devices.json"
        self.addCleanup(setattr, app_mod, "DEVICES_FILE", saved)

    def asides(self):
        return sorted(p.name for p in Path(self.tmp.name).glob("devices.json.bad-*"))

    def test_a_good_file_loads_as_is_including_the_older_offer_format(self):
        record = {"board": "puck-os", "elf_sha256": "a" * 64, "assets_sha256": "b" * 64, "ip": "192.168.1.20",
                  "offer": {"elf": "c" * 64, "tries": 1}}
        app_mod.DEVICES_FILE.write_text(json.dumps({PUCK: record}))
        devices = app_mod.Context._load_devices()
        self.assertEqual(devices[PUCK]["offer"], {"elf": "c" * 64, "tries": 1, "offers": 0})
        self.assertEqual(devices[PUCK]["assets_sha256"], "b" * 64)
        self.assertEqual(self.asides(), [], "nothing was wrong with it")

    def test_an_unusable_file_is_moved_aside_not_a_crash(self):
        for text in ("[]", "{not json", '"just a string"'):
            app_mod.DEVICES_FILE.write_text(text)
            self.assertEqual(app_mod.Context._load_devices(), {}, text)
            self.assertFalse(app_mod.DEVICES_FILE.exists(), "moved aside, so the next save starts clean")
        self.assertTrue(self.asides())

    def test_records_are_type_checked(self):
        app_mod.DEVICES_FILE.write_text(json.dumps({
            PUCK: {"board": "puck-os", "elf_sha256": "a" * 64, "offer": 5, "assets_offer": {"sha": 1},
                   "ip": ["x"]},
            "junk": "x",
            "no-board": {"elf_sha256": "a" * 64},
            "ok": {"board": "puck-os", "offer": {"elf": "c" * 64, "tries": "2", "offers": -1}},
        }))
        devices = app_mod.Context._load_devices()
        self.assertEqual(devices[PUCK], {"board": "puck-os", "elf_sha256": "a" * 64})
        self.assertEqual(devices["ok"]["offer"], {"elf": "c" * 64, "tries": 0, "offers": 0})
        self.assertNotIn("junk", devices)
        self.assertNotIn("no-board", devices)
        self.assertTrue(self.asides(), "the original is kept for a look")
        self.assertTrue(app_mod.update_allowed(devices[PUCK], "c" * 64))  # no crash on what was "offer": 5


class BrainChoice(unittest.TestCase):
    def setUp(self):
        saved = app_mod.Brain, app_mod.TiinyBrain
        self.addCleanup(lambda: (setattr(app_mod, "Brain", saved[0]), setattr(app_mod, "TiinyBrain", saved[1])))
        app_mod.Brain = lambda settings: "claude"
        app_mod.TiinyBrain = lambda settings, web, own=None: "tiiny"

    def test_only_claude_selects_the_paid_brain(self):
        pick = lambda value: app_mod.make_brain(types.SimpleNamespace(brain=value, lookups=False))  # noqa: E731
        self.assertEqual(pick("claude"), "claude")
        self.assertEqual(pick(" Claude "), "claude")
        self.assertEqual(pick("tiiny"), "tiiny")
        with self.assertLogs("puck", "WARNING"):
            self.assertEqual(pick("tinny"), "tiiny", "a typo must not spend API credits")
        with self.assertLogs("puck", "WARNING"):
            self.assertEqual(pick(""), "tiiny")

    def test_only_the_tiiny_box_has_a_vault_to_ask(self):
        # Any other model server has no /tiiny/vault: asking it cost every search of their notes a failed request.
        app_mod.TiinyBrain = lambda settings, web, own=None: own
        def vault(url, on_tiiny):
            return app_mod.make_brain(types.SimpleNamespace(brain="tiiny", lookups=False, tiiny_url=url,
                                                            on_tiiny=on_tiiny)).vault_url
        self.assertEqual(vault("http://127.0.0.1:11435/", True), "http://127.0.0.1:11435/tiiny/vault")
        self.assertIsNone(vault("http://127.0.0.1:8080", False), "llama.cpp, LM Studio, vLLM: no vault")
        self.assertIsNone(vault("http://127.0.0.1:11434", False), "the user's own Ollama: no vault")


class SpeechModelsFailing(quick.Case):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        names = ("DEVICES_FILE", "make_stt", "TextToSpeech", "TiinyBrain", "VOICE_RETRY_S")
        saved = {name: getattr(app_mod, name) for name in names}
        self.addCleanup(lambda: [setattr(app_mod, k, v) for k, v in saved.items()])
        app_mod.DEVICES_FILE = Path(self.tmp.name) / "devices.json"
        app_mod.TiinyBrain = lambda settings, web, own=None: types.SimpleNamespace()
        self.broken = True

        def make_stt(model):
            if self.broken:
                raise FileNotFoundError(f"no such model: {model}")
            return types.SimpleNamespace(transcribe=lambda audio: "")

        app_mod.make_stt = make_stt
        app_mod.TextToSpeech = lambda voice, speed: types.SimpleNamespace(synthesize=lambda text: b"pcm")
        self.settings = types.SimpleNamespace(stt_model="parakeet", voice="af_heart", speed=1.0, brain="tiiny", lookups=False,
                                              public_host="127.0.0.1", port=8000, token="t")

    async def test_updates_keep_working_and_voice_comes_back(self):
        from aiohttp.test_utils import TestClient, TestServer
        with self.assertLogs("puck", "ERROR"):
            ctx = app_mod.Context(self.settings)
        self.assertFalse(ctx.voice_ready)
        self.assertIn("no such model", ctx.voice_error)
        client = TestClient(TestServer(app_mod.build_app(ctx, warm_up=False)))
        await client.start_server()
        try:
            body = {"application": {"version": "2.6.0", "elf_sha256": "a" * 64}, "board": {"type": "puck-os"}}
            resp = await client.post("/xiaozhi/ota/", json=body, headers={"Device-Id": PUCK})
            self.assertEqual(resp.status, 200, "the config check (and so a fix over Wi-Fi) still works")
            began = time.monotonic()
            resp = await client.get("/xiaozhi/v1/", headers={"Authorization": "Bearer t"})
            self.assertEqual(resp.status, 503, "voice is refused cleanly, not a crash mid-session")
            self.assertLess(time.monotonic() - began, 1, "at once: only a voice on its way is waited for")
            self.broken = False  # e.g. the model file is back: the retry loop picks it up
            app_mod.VOICE_RETRY_S = 0
            await asyncio.wait_for(app_mod._load_voice_until_ready(ctx), 5)
            self.assertTrue(ctx.voice_ready)
            self.assertIn(app_mod.GREETINGS[0], ctx._tts_cache, "greetings are cached as before")
        finally:
            await client.close()
            ctx.stt_pool.shutdown()
            ctx.tts_pool.shutdown()

    async def test_the_door_is_open_before_the_voice_is_there(self):
        """Puck took no call before its voice was loaded, a quarter of a minute after it had begun: not a Freeze either."""
        from aiohttp.test_utils import TestClient, TestServer
        self.broken, there, make = False, threading.Event(), app_mod.make_stt
        app_mod.make_stt = lambda model: make(model) if there.wait(20) else None
        self.addCleanup(there.set)
        ctx = app_mod.Context(self.settings, load_voice=False)
        self.addCleanup(ctx.stt_pool.shutdown)
        self.addCleanup(ctx.tts_pool.shutdown)
        client = TestClient(TestServer(app_mod.build_app(ctx, warm_up=False)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        loading = asyncio.create_task(app_mod._load_voice_until_ready(ctx))
        resp = await client.post("/puck/freeze", json={"do": "look"}, headers={"Device-Id": PUCK})
        self.assertEqual(resp.status, 200, "the red button waits for nothing")
        with mock.patch.object(app_mod, "VOICE_WAIT_S", 0.1):
            resp = await client.get("/xiaozhi/v1/", headers={"Authorization": "Bearer t"})
            self.assertEqual(resp.status, 503, "it isn't here in a moment")
        talk = asyncio.create_task(client.ws_connect("/xiaozhi/v1/", headers={"Authorization": "Bearer t"}))
        await asyncio.sleep(0.2)
        self.assertFalse(talk.done(), "whoever comes to talk waits for it, not long")
        there.set()
        ws = await asyncio.wait_for(talk, 5)
        self.assertTrue(ctx.voice_ready)
        await ws.close()
        await asyncio.wait_for(loading, 5)

    async def test_no_other_voice_before_it_has_made_sure_of_its_own(self):
        """The loading thread still spoke when another voice could be chosen: two at once in the one synthesizer, which kept
        the wrong pitch until the next restart, or lost the NPU (a review, 2026-12-26)."""
        self.broken, seen, mute = False, [], [True]
        ctx = app_mod.Context(self.settings, load_voice=False)
        self.addCleanup(ctx.stt_pool.shutdown)
        self.addCleanup(ctx.tts_pool.shutdown)

        def says(text):
            seen.append(ctx.voices)
            if mute:
                raise RuntimeError("no sound")
            return b"pcm"
        app_mod.TextToSpeech = lambda voice, speed: types.SimpleNamespace(synthesize=says, use=lambda voice: seen.append(ctx.voices))
        with self.assertLogs("puck", "ERROR"):
            self.assertFalse(ctx.load_voice())
        for changes in (ctx.set_voice("tars"), ctx.set_voice_speed(percent=120)):
            with self.assertRaisesRegex(RuntimeError, "isn't loaded"):   # (nor between two tries)
                await changes
        mute.clear()
        self.assertTrue(ctx.load_voice())
        self.assertEqual(seen, [None] * 4)
        self.assertTrue(ctx.voices.names())

    def test_told_to_end_while_its_voice_is_loaded_it_ends(self):
        """The whole of Puck, in a process of its own. It waited for the speech models before it was gone: 40 s on a busy
        computer, and a stop button that nobody answered meanwhile."""
        ports = []
        for _ in range(3):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                ports.append(s.getsockname()[1])
        with tempfile.TemporaryDirectory() as own:
            env = {**os.environ, "PYTHONPATH": str(Path(app_mod.__file__).parents[1]), "HOME": own, "PUCK_DATA_DIR": f"{own}/data",
                   "PUCK_NOTEBOOK_DIR": f"{own}/notebook", "PUCK_MACHINES": f"{own}/machines.json", "PUCK_FIXES": f"{own}/fixes",
                   "PUCK_ANNOUNCE": "off", "PUCK_LOOKUPS": "off", "PUCK_MODEL_URL": "http://127.0.0.1:9", "PUCK_PUBLIC_HOST": "127.0.0.1",
                   **dict(zip(("PUCK_PORT", "PUCK_AWAY_PORT", "PUCK_DASH_PORT"), map(str, ports)))}
            # (It goes when this test does, however that ends: one that was cut off left its Puck running for an hour.)
            p = subprocess.Popen([sys.executable, "-c", "import os, threading, time; from puck_server import app; app.CALLS_FIRST_S = 0; "
                                  "threading.Thread(target=lambda: os.read(0, 1) or os._exit(3), daemon=True).start(); "
                                  "app.Context.load_voice = lambda self: print('loading', flush=True) or time.sleep(100); app.main()"],
                                 env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.addCleanup(p.stdout.close)
            self.addCleanup(p.stdin.close)
            self.addCleanup(p.kill)
            said = []
            while (line := p.stdout.readline()) and line != "loading\n":
                said.append(line)
            self.assertTrue(line, said)
            look = urllib.request.Request(f"http://127.0.0.1:{ports[0]}/puck/freeze", json.dumps({"do": "look"}).encode(),
                                          {"Content-Type": "application/json", "Device-Id": PUCK})
            for _ in range(200):   # (the door opens a moment later)
                try:
                    with urllib.request.urlopen(look, timeout=20) as answer:
                        self.assertEqual(answer.status, 200)
                    break
                except OSError:
                    quick.real_sleep(0.1)
            else:
                self.fail("the red button isn't answered while its voice is loaded")
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(30), 0)

    async def test_whatever_goes_wrong_as_it_is_loaded_it_is_tried_again(self):
        ctx = types.SimpleNamespace(load_voice=mock.Mock(side_effect=[SystemExit("a model's own idea"), True]), voice_error=None,
                                    pin_lines=mock.AsyncMock())
        with mock.patch.object(app_mod, "VOICE_RETRY_S", 0), self.assertLogs("puck", "ERROR"):
            await asyncio.wait_for(app_mod._load_voice_until_ready(ctx), 10)
        ctx.pin_lines.assert_awaited_once()

    def test_nor_is_it_brought_down_by_the_voice_as_it_ends(self):
        """A model that is being loaded while Python ends brings it down (meaning.finish): Puck goes before that."""
        with mock.patch.object(app_mod.os, "_exit") as gone, mock.patch.object(app_mod.logging, "shutdown"), \
                mock.patch.object(app_mod.meaning, "finish") as finished:
            app_mod._without_the_voice()
            gone.assert_not_called()   # (its voice is there: it ends as anything does)
            there = threading.Event()
            t = threading.Thread(target=there.wait, args=(20,), name=app_mod.VOICE_LOADER, daemon=True)
            t.start()
            app_mod._without_the_voice()
            there.set()
            t.join()
        finished.assert_called_once()
        gone.assert_called_once_with(0)

    async def test_what_was_being_stopped_comes_before_the_voice(self):
        """One of the models holds the whole of Puck up for two seconds as it is loaded: a press that was waiting for Puck to
        come back is taken before that, and seen through."""
        done, began = [], time.monotonic()

        async def settled(within_s):
            done.append(time.monotonic() - began >= 1)   # (a watch asks every 0.6 s, once the door is open: 0.4)
            await asyncio.sleep(within_s)
            done.append("stopped")
        ctx = types.SimpleNamespace(load_voice=lambda: done.append("voice") or True, pin_lines=mock.AsyncMock())
        with mock.patch.object(app_mod.freeze.FREEZER, "settled", settled):
            await app_mod._load_voice_until_ready(ctx)
        self.assertEqual(done, [True, "stopped", "voice"])


if __name__ == "__main__":
    unittest.main()
