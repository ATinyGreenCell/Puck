"""The dashboard's Voice tab (dash/voice.py): the voice tuner served by Puck itself.

What these hold:
- the page is cross-origin isolated and runs nothing from another host: its inline block is swapped for config.js, and
  its policy names no other host;
- the libraries and Puck's model files are for a signed-in page only, and a library is kept only when it is the file
  pinned by hash (one that isn't is never served);
- a voice the tuner made is kept and spoken with, as tools/puck-voice apply does it: never over a built-in one, never
  for another engine, and no more often than the greetings can be recorded again;
- the dashboard's own page may frame the tuner, and is isolated so the framed tuner is too.
"""

import hashlib
import io
import json
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from test_dash import Dash  # noqa: E402

from puck_server import config, voices  # noqa: E402
from puck_server.dash import voice  # noqa: E402

KOKORO = {"af_heart", "am_onyx", "bm_george", "am_michael"}


class Tab(Dash):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.models = self.tmp / "models"
        self.models.mkdir()
        (self.models / "voices-v1.0.bin").write_bytes(b"voices" * 100)
        (self.models / "kokoro-v1.0.onnx").write_bytes(b"model" * 100)
        p = mock.patch.object(config, "MODELS_DIR", self.models)
        p.start()
        self.addCleanup(p.stop)
        self.book = voices.VoiceBook(self.data / "voices.json",
                                     voices.make(voices.DEFAULT, {"af_heart": 1.0}, speed=1.05, known=None, builtin=True),
                                     kokoro_ids=KOKORO)
        self.used = []

        async def set_voice(name):
            self.used.append(name)
            self.book.choose(name)
        self.ctx.voices, self.ctx.set_voice = self.book, set_voice
        self.app["dash_voice_changed"]["at"] = float("-inf")

    async def page(self, path, **headers):
        r = await self.client.get(path, headers=headers)
        return r, await r.read()


class ThePage(Tab):
    async def test_isolated_and_nothing_from_another_host(self):
        r, body = await self.page("/dash/voice/")
        self.assertEqual(r.status, 200)
        for k, v in {"Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Embedder-Policy": "require-corp",
                     "X-Frame-Options": "SAMEORIGIN"}.items():
            self.assertEqual(r.headers.get(k), v, k)
        policy = r.headers["Content-Security-Policy"]
        self.assertNotIn("http", policy)
        self.assertIn("frame-ancestors 'self'", policy)
        self.assertIn("script-src 'self' 'wasm-unsafe-eval';", policy)
        html = body.decode()
        self.assertIn('<script src="config.js"></script>', html)
        self.assertNotIn("window.VoiceTuner = { paths", html)   # (the public page's inline block, with jsDelivr in it)
        self.assertNotIn('src="https://', html)

    async def test_config_points_at_puck_s_own_files(self):
        r, body = await self.page("/dash/voice/config.js")
        data = json.loads(body.decode().split("window.VoiceTuner = ", 1)[1].rstrip().rstrip(";"))
        self.assertEqual(data["paths"], {"ort": "/dash/voice/lib/", "phonemizer": "/dash/voice/lib/phonemizer.js"})
        self.assertEqual(data["host"]["has"], ["kokoro-v1.0.onnx", "voices-v1.0.bin"])   # (only what is there)
        self.assertEqual((data["host"]["puck"], data["host"]["engine"]), ("/api/v1/voices", "kokoro-v1.0"))
        with mock.patch.dict("os.environ", {"PUCK_VOICE_MODEL": "kokoro-v1.0.int8.onnx", "PUCK_VOICE_NPU": ""}), \
                mock.patch.object(voice.card, "PYTHON", Path("/nowhere")):
            _, body = await self.page("/dash/voice/config.js")
            self.assertIn('"prefer": "kokoro-v1.0.int8.onnx"', body.decode())
            # Before the voice is loaded, by what is going to speak: the tuner keeps what it is told first.
            with mock.patch.dict("os.environ", {"PUCK_VOICE_NPU": "/data/puck/kokoro-npu"}):
                _, body = await self.page("/dash/voice/config.js")
                self.assertIn('"prefer": "kokoro-v1.0.onnx"', body.decode())
                self.ctx.tts = types.SimpleNamespace(kokoro=types.SimpleNamespace(sess=None))   # (the NPU didn't start)
                _, body = await self.page("/dash/voice/config.js")
                self.assertIn('"prefer": "kokoro-v1.0.int8.onnx"', body.decode())
                self.ctx.tts = None
            with mock.patch.object(voice.card, "PYTHON", Path(sys.executable)):
                _, body = await self.page("/dash/voice/config.js")
                self.assertIn('"prefer": "kokoro-v1.0.onnx"', body.decode())
        self.ctx.tts = types.SimpleNamespace(kokoro=types.SimpleNamespace(sess=type("NpuVoice", (), {})()))
        with mock.patch.dict("os.environ", {"PUCK_VOICE_MODEL": "kokoro-v1.0.int8.onnx"}):
            _, body = await self.page("/dash/voice/config.js")
        self.assertIn('"prefer": "kokoro-v1.0.onnx"', body.decode(), "the NPU's melody follows the full model")

    async def test_its_code_and_nothing_else(self):
        for name in voice.PAGE:
            r, _ = await self.page(f"/dash/voice/{name}")
            self.assertEqual((r.status, r.headers.get("Cross-Origin-Resource-Policy")), (200, "same-origin"), name)
        for name in ("sw.js", "README.md", "test/run.js", "lib/evil.js", "models/../machines.json", "models/secret.bin"):
            r, _ = await self.page(f"/dash/voice/{name}")
            self.assertEqual(r.status, 404, name)

    async def test_a_tuner_page_that_changed_shape_is_not_served_half_working(self):
        other = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, other, True)
        (other / "index.html").write_text("<html><script>window.VoiceTuner = {};</script></html>")
        with mock.patch.object(voice, "TUNER", other):
            r, body = await self.page("/dash/voice/")
        self.assertEqual(r.status, 503)
        self.assertIn(b"where its libraries are", body)

    async def test_the_dashboard_frames_it_and_is_isolated_for_it(self):
        r, _ = await self.page("/dash/")
        self.assertIn("frame-src 'self'", r.headers["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])   # (it is framed by nobody)
        self.assertEqual((r.headers.get("Cross-Origin-Opener-Policy"), r.headers.get("Cross-Origin-Embedder-Policy")),
                         ("same-origin", "require-corp"))

    async def test_only_puck_s_own_names(self):
        r, _ = await self.page("/dash/voice/", Host="evil.example")
        self.assertEqual(r.status, 403)


class BigFiles(Tab):
    async def test_the_model_files_are_for_a_signed_in_page(self):
        r, _ = await self.page("/dash/voice/models/voices-v1.0.bin")
        self.assertEqual(r.status, 401)
        r, body = await self.page("/dash/voice/models/voices-v1.0.bin", Authorization=f"Bearer {self.token}")
        self.assertEqual((r.status, body), (200, b"voices" * 100))
        await self.client.post("/api/v1/login", json={"token": self.token}, headers={"X-Puck": "1"})
        r, body = await self.page("/dash/voice/models/kokoro-v1.0.onnx")   # (the page's own sign-in: its cookie)
        self.assertEqual((r.status, len(body)), (200, 500))
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        r, _ = await self.page("/dash/voice/models/kokoro-v1.0.int8.onnx")   # (not here)
        self.assertEqual(r.status, 404)

    async def test_a_library_is_kept_only_as_the_file_pinned(self):
        good, bad = b"console.log('runtime')", b"console.log('something else')"
        pinned = {"ort.wasm.min.js": ("https://example.invalid/ort.wasm.min.js", len(good), voice.JS,
                                      hashlib.sha256(good).hexdigest())}
        fetched = []

        def opened(req, timeout):
            fetched.append(req.full_url)
            return io.BytesIO(served[0])
        served = [bad]
        with mock.patch.object(voice, "LIBS", pinned), mock.patch.object(voice.urllib.request, "urlopen", opened):
            r, _ = await self.page("/dash/voice/lib/ort.wasm.min.js")
            self.assertEqual(r.status, 401)
            self.assertEqual(fetched, [], "nothing is fetched for a page that isn't signed in")
            r, body = await self.page("/dash/voice/lib/ort.wasm.min.js", Authorization=f"Bearer {self.token}")
            self.assertEqual(r.status, 502)
            self.assertFalse((voice.lib_dir() / "ort.wasm.min.js").exists())
            served[0] = good
            r, body = await self.page("/dash/voice/lib/ort.wasm.min.js", Authorization=f"Bearer {self.token}")
            self.assertEqual((r.status, body), (200, good))
            r, body = await self.page("/dash/voice/lib/ort.wasm.min.js", Authorization=f"Bearer {self.token}")
            self.assertEqual(len(fetched), 2, "kept, not fetched again")


TUNED = {"format": "puck-voice", "version": 1, "name": "gravel", "about": "low and level", "engine": "kokoro-v1.0",
         "mix": {"am_onyx": 0.75, "bm_george": 0.25}, "speed": 0.9, "pitch": -1.5, "inflection": 0.8, "formant": -0.5,
         "highpass": 65, "eq": [{"f": 200, "g": 2, "w": 1}], "measured": {"pitch_hz": 81.2},
         "made": {"with": "Puck voice tuner"}, "apply": ["..."]}


class Voices(Tab):
    async def test_kept_and_spoken_as_the_apply_tool_does(self):
        status, got = await self.post("/api/v1/voices", TUNED)
        self.assertEqual(status, 200, got)
        self.assertEqual((got["kept"]["name"], got["current"], got["replaced"]), ("gravel", "gravel", False))
        kept = self.book.get("gravel")
        self.assertEqual((kept.pitch, kept.formant, kept.inflection, kept.highpass), (-1.5, -0.5, 0.8, 65))
        self.assertEqual(self.used, ["gravel"])
        status, listing = await self.get("/api/v1/voices")
        self.assertEqual(listing["current"], "gravel")
        self.assertIn({"gravel": False}, [{v["name"]: v["builtin"]} for v in listing["voices"]])

    async def test_kept_only_with_use_false_and_then_replaced(self):
        status, got = await self.post("/api/v1/voices", {**TUNED, "use": False})
        self.assertEqual((status, got["current"], self.used), (200, "default", []))
        status, got = await self.post("/api/v1/voices", {**TUNED, "speed": 1.1, "use": False})
        self.assertEqual((status, got["replaced"]), (200, True))
        self.assertEqual(self.book.get("gravel").speed, 1.1)

    async def test_refused(self):
        for body, code, said in (({**TUNED, "name": "tars"}, 409, "one of Puck's own voices"),
                                 ({**TUNED, "name": "  "}, 400, "needs a name"),
                                 ({**TUNED, "engine": "piper-1"}, 400, "speaks with kokoro-v1.0"),
                                 ({**TUNED, "mix": {"xx_nobody": 1}}, 400, ""),
                                 ({**TUNED, "use": "yes"}, 400, "true or false")):
            with self.subTest(body=body.get("name"), code=code):
                status, got = await self.post("/api/v1/voices", body)
                self.assertEqual(status, code, got)
                self.assertIn(said, got["error"])
        self.assertEqual(self.used, [])
        self.assertIsNone(self.book.get("gravel"))

    async def test_no_more_often_than_the_greetings_can_be_recorded(self):
        self.assertEqual((await self.post("/api/v1/voices", TUNED))[0], 200)
        status, got = await self.post("/api/v1/voices", {**TUNED, "name": "gravel two"})
        self.assertEqual(status, 429)
        self.assertEqual((await self.post("/api/v1/voices", {**TUNED, "name": "gravel two", "use": False}))[0], 200)
        self.assertEqual(self.used, ["gravel"])

    async def test_a_refused_change_changes_nothing_and_starts_no_clock(self):
        """Settings' voice: a name that isn't there started the 20 s clock (the right one then waited), and a pace
        refused came after the voice had changed already, said as a failure (the audit, 2026-12-21)."""
        async def set_speed(factor=1.0, percent=None):
            self.used.append(f"{percent:g}%")
        self.ctx.set_voice_speed = set_speed
        self.assertEqual((await self.post("/api/v1/voices", {**TUNED, "use": False}))[0], 200)
        for body, code in (({"name": "nobody"}, 404), ({"name": "gravel", "percent": 9999}, 400), ({}, 400)):
            status, got = await self.post("/api/v1/settings/voice", body)
            self.assertEqual(status, code, (body, got))
        self.assertEqual((self.used, self.book.current), ([], "default"))
        status, got = await self.post("/api/v1/settings/voice", {"name": "gravel", "percent": 120})
        self.assertEqual((status, got["current"]), (200, "gravel"), got)
        self.assertEqual(self.used, ["gravel", "120%"])

    async def test_another_voice_is_known_by_its_very_name(self):
        """It was looked up as a spoken request is, forgivingly: "my gravel" was said to replace "gravel" (both were
        kept), and "onyx please" was refused as Kokoro's onyx (the audit, 2026-12-21)."""
        self.assertEqual((await self.post("/api/v1/voices", {**TUNED, "use": False}))[0], 200)
        for name in ("my gravel", "onyx please"):
            status, got = await self.post("/api/v1/voices", {**TUNED, "name": name, "use": False})
            self.assertEqual((status, got.get("replaced")), (200, False), got)
        self.assertEqual(sorted(self.book.custom), ["gravel", "my gravel", "onyx please"])
        status, got = await self.post("/api/v1/voices", {**TUNED, "name": "onyx", "use": False})
        self.assertEqual(status, 409, "Kokoro's own")

    async def test_a_voice_that_cant_be_kept_starts_no_clock(self):
        for n in range(voices.MAX_CUSTOM):
            self.book.put(voices.make(f"voice {n}", {"af_heart": 1.0}))
        status, got = await self.post("/api/v1/voices", TUNED)
        self.assertEqual(status, 400, got)
        self.assertIn("at most", got["error"])
        status, got = await self.post("/api/v1/voices", {**TUNED, "name": "voice 3"})   # (one of yours, replaced)
        self.assertEqual((status, got["current"]), (200, "voice 3"), got)

    async def test_a_change_needs_x_puck_and_a_sign_in(self):
        r = await self.client.post("/api/v1/voices", json=TUNED, headers={"Authorization": f"Bearer {self.token}"})
        self.assertEqual(r.status, 403)
        r = await self.client.post("/api/v1/voices", json=TUNED, headers={"X-Puck": "1"})
        self.assertEqual(r.status, 401)
        self.assertIsNone(self.book.get("gravel"))


if __name__ == "__main__":
    unittest.main()
