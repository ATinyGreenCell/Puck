"""The server keeps answering config checks and serving updates when its own state or models are
broken: a bad devices.json is set aside (not a crash loop), records are type-checked, a speech model
that fails to load leaves the OTA routes up, and only PUCK_BRAIN=claude spends API credits."""

import asyncio
import json
import tempfile
import types
import unittest
from pathlib import Path

from puck_server import app as app_mod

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


class SpeechModelsFailing(unittest.IsolatedAsyncioTestCase):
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
            resp = await client.get("/xiaozhi/v1/", headers={"Authorization": "Bearer t"})
            self.assertEqual(resp.status, 503, "voice is refused cleanly, not a crash mid-session")
            self.broken = False  # e.g. the model file is back: the retry loop picks it up
            app_mod.VOICE_RETRY_S = 0
            await asyncio.wait_for(app_mod._load_voice_until_ready(ctx), 5)
            self.assertTrue(ctx.voice_ready)
            self.assertIn(app_mod.GREETINGS[0], ctx._tts_cache, "greetings are cached as before")
        finally:
            await client.close()
            ctx.stt_pool.shutdown()
            ctx.tts_pool.shutdown()


if __name__ == "__main__":
    unittest.main()
