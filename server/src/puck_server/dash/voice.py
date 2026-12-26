"""The voice tuner as the dashboard's Voice tab: the page in voice-tuner/ (the one at atinygreencell.github.io/Puck),
served by the dashboard itself, so it reaches no other host, and able to give the voice it makes to this Puck.

    GET  /dash/voice/                the tuner, pointed at what is here (config.js in place of its inline block)
    GET  /dash/voice/config.js       where its libraries and Puck's model files are, and Puck's voices API
    GET  /dash/voice/lib/NAME        ONNX Runtime Web and the phonemizer: copies kept in <data>/voice-tuner-lib/
    GET  /dash/voice/models/NAME     the model and voices Puck speaks with (server/models)
    GET  /api/v1/voices              Puck's voices, each one's recipe, and which it speaks with
    POST /api/v1/voices              keep a voice the tuner made, and speak as it (use: false only keeps it)

Nothing on the page comes from anywhere else. The runtime and the phonemizer are fetched once, by the server, from
the same versions the public page loads (jsDelivr) and kept only when their sha256 is the one pinned here; the model
is the very file Puck speaks with, and the page checks it against the hash in its engine. The page is
cross-origin isolated by its own headers (the public page needs a service worker for that), so the model runs on
several threads, and its policy lets it run WebAssembly and nothing from another host. The libraries and the model
files are for a signed-in page only: 15 MB and 325 MB are nobody else's to fetch.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
import urllib.request
from pathlib import Path

from aiohttp import web

from .. import card, config
from . import Refused, _body, _ctx, _names, _shared, _who, auth, route

log = logging.getLogger(__name__)

TUNER = Path(os.environ.get("PUCK_VOICE_TUNER") or Path(__file__).resolve().parents[4] / "voice-tuner")
JS = "text/javascript; charset=utf-8"
PAGE = {"tuner.js": JS, "widgets.js": JS, "dsp.js": JS, "engines/kokoro.js": JS, "engines/onnx-patch.js": JS}
_ORT = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/"
_PHONEMIZER = "https://cdn.jsdelivr.net/npm/phonemizer@1.2.1/dist/"
# The versions voice-tuner/index.html loads from jsDelivr, pinned by what they hashed to on 2026-12-21.
LIBS = {"ort.wasm.min.js": (_ORT + "ort.wasm.min.js", 53796, JS,
                            "b8a78c408c40da65fdc8ba0846f7b2948e92a4c6d6b23cc8e4165e428ad95443"),
        "ort-wasm-simd-threaded.mjs": (_ORT + "ort-wasm-simd-threaded.mjs", 24738, JS,
                                       "30ed0b5cd1182ede931fea448afb567d4dc705ec957af09f108a2be5f770dac3"),
        "ort-wasm-simd-threaded.wasm": (_ORT + "ort-wasm-simd-threaded.wasm", 14848852, "application/wasm",
                                        "4b884c203b0fa48d057be3332c65513ff85aa3c5bddd6946acc0fab7ecda001d"),
        "phonemizer.js": (_PHONEMIZER + "phonemizer.js", 1322380, JS,
                          "193481f474f7c1ea81df3195d18b45df8ef7254dbdccb3f193d60215c4897bec")}
# Puck's own model files, as the tuner's engine names them (it checks each against its own pinned hash).
MODEL_FILES = {"kokoro-v1.0.onnx": "application/octet-stream", "kokoro-v1.0.int8.onnx": "application/octet-stream",
               "voices-v1.0.bin": "application/octet-stream"}
FETCH_S = 120.0
POLICY = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; "
          "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; "
          "media-src 'self' blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
ISOLATED = {"Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Embedder-Policy": "require-corp",
            "Cross-Origin-Resource-Policy": "same-origin", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer"}
# The public page's inline block that says where the libraries are: replaced by config.js (the policy runs no
# inline script).
_INLINE = re.compile(r"<script>\s*// Where the libraries come from\..*?</script>", re.S)


def lib_dir() -> Path:
    return config.DATA_DIR / "voice-tuner-lib"


def _fetch(name: str) -> Path:
    """One library, from jsDelivr into lib_dir(), kept only if it is exactly the file pinned in LIBS."""
    url, size, _, sha = LIBS[name]
    req = urllib.request.Request(url, headers={"User-Agent": "puck-dashboard"})
    with urllib.request.urlopen(req, timeout=FETCH_S) as r:   # noqa: S310 -- a fixed https URL
        data = r.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f"{name} from jsDelivr isn't the file pinned here ({len(data)} bytes): not kept")
    folder = lib_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{name}.part"
    tmp.write_bytes(data)
    os.replace(tmp, folder / name)
    log.info("dashboard: fetched %s for the voice tuner (%d bytes, sha256 as pinned)", name, size)
    return folder / name


def _kept(name: str) -> bool:
    """The library is here and is the pinned file (checked by size; its hash was checked when it was fetched)."""
    try:
        return (lib_dir() / name).stat().st_size == LIBS[name][1]
    except OSError:
        return False


def _page() -> bytes:
    """voice-tuner/index.html with its inline block swapped for config.js."""
    html = (TUNER / "index.html").read_text(encoding="utf-8")
    swapped, n = _INLINE.subn('<script src="config.js"></script>', html, count=1)
    if n != 1:
        raise ValueError("the tuner's page changed: the block that says where its libraries are isn't there")
    return swapped.encode("utf-8")


def speaks_like(request: web.Request) -> str:
    """The model file whose melody Puck's voice follows, for the page to start from: the full model when the Tiiny
    box's NPU or a graphics card speaks (both follow it: speech.py, voice_card.py), else the file the processor
    speaks with (PUCK_VOICE_MODEL, as speech.VOICE_MODEL reads it). The quantized model reads about half a semitone
    under the full one, so a voice tuned on the other would come out that much off on this Puck."""
    tts = getattr(_ctx(request), "tts", None)
    sess = getattr(getattr(tts, "kokoro", None), "sess", None)
    if type(sess).__name__ in ("NpuVoice", "CardVoice"):
        return "kokoro-v1.0.onnx"
    # Still loading, a quarter of a minute after a start: by what is going to speak. The tuner keeps what it is told first.
    if tts is None and (os.environ.get("PUCK_VOICE_NPU") or card.PYTHON.exists()):
        return "kokoro-v1.0.onnx"
    return os.environ.get("PUCK_VOICE_MODEL", "kokoro-v1.0.onnx")


def _config(request: web.Request) -> bytes:
    has = sorted(name for name in MODEL_FILES if (config.MODELS_DIR / name).is_file())
    data = {"paths": {"ort": "/dash/voice/lib/", "phonemizer": "/dash/voice/lib/phonemizer.js"},
            "host": {"files": "/dash/voice/models/", "has": has, "puck": "/api/v1/voices", "engine": "kokoro-v1.0",
                     "prefer": speaks_like(request)}}
    return ("/* Written by Puck's dashboard: the tuner runs from this Puck's own files. */\n"
            f"window.VoiceTuner = {json.dumps(data)};\n").encode("utf-8")


def _headers(kind: str, page: bool = False) -> dict:
    out = {**ISOLATED, "Content-Type": kind, "Cache-Control": "no-cache"}
    if page:
        out.update({"Content-Security-Policy": POLICY, "X-Frame-Options": "SAMEORIGIN"})
    return out


async def _signed_in(request: web.Request) -> bool:
    try:
        return await _who(request) is not None
    except Refused:
        return False


async def serve(request: web.Request) -> web.StreamResponse:
    """GET /dash/voice/{name}: the tuner's page and code, its libraries, and Puck's model files."""
    if not auth.host_ok(request.host, _names(request)):
        return web.Response(status=403, text="not one of Puck's own names\n")
    name = request.match_info.get("name") or "index.html"
    try:
        if name == "index.html":
            return web.Response(body=await asyncio.to_thread(_page), headers=_headers("text/html; charset=utf-8", True))
        if name == "config.js":
            return web.Response(body=_config(request), headers=_headers(JS))
        if name in PAGE:
            data = await asyncio.to_thread((TUNER / name).read_bytes)
            return web.Response(body=data, headers=_headers(PAGE[name]))
    except (OSError, ValueError) as e:
        log.warning("dashboard: the voice tuner's %s couldn't be served: %s", name, e)
        return web.Response(status=503, text=f"the voice tuner isn't here: {e}\n", headers=_headers("text/plain"))
    lib = name[len("lib/"):] if name.startswith("lib/") else None
    model = name[len("models/"):] if name.startswith("models/") else None
    if lib not in LIBS and model not in MODEL_FILES:
        raise web.HTTPNotFound()
    if not await _signed_in(request):   # (big, and nobody else's: the page that asks for them is signed in)
        return web.Response(status=401, text="sign in to the dashboard first\n", headers=_headers("text/plain"))
    if lib is not None:
        if not _kept(lib):
            async with request.app["dash_voice_fetching"]:
                if not _kept(lib):
                    try:
                        await asyncio.to_thread(_fetch, lib)
                    except (OSError, ValueError) as e:
                        log.warning("dashboard: couldn't fetch %s for the voice tuner: %s", lib, e)
                        return web.Response(status=502, text=f"{lib} couldn't be fetched: {e}\n",
                                            headers=_headers("text/plain"))
        return web.FileResponse(lib_dir() / lib, headers=_headers(LIBS[lib][2]))
    path = config.MODELS_DIR / model
    if not path.is_file():
        raise web.HTTPNotFound()
    # (kept by the page itself, in the browser's own store: not twice, in its cache as well)
    return web.FileResponse(path, headers={**_headers(MODEL_FILES[model]), "Cache-Control": "no-store"})


def add_routes(app: web.Application) -> None:
    app["dash_voice_fetching"] = _shared(app).voice_fetching   # (one download of a library at a time, both listeners')
    app.router.add_get("/dash/voice", _to_tab)
    app.router.add_get("/dash/voice/", serve)
    app.router.add_get(r"/dash/voice/{name:(?:[a-z0-9_.-]+/)?[a-z0-9_.-]+}", serve)


async def _to_tab(request: web.Request) -> web.StreamResponse:
    raise web.HTTPPermanentRedirect("/dash/voice/")


# ---- Puck's voices, for the tab ----

VOICE_KEYS = ("mix", "speed", "pitch", "inflection", "formant", "highpass", "eq", "about")


@route("GET", "/api/v1/voices", "Puck's voices: each one's recipe (its blend of Kokoro voices, pace, pitch, "
                                "inflection, formant and tone), whether it is built in, which one Puck speaks with, "
                                "and Kokoro's English voices to blend.")
async def voices_list(request, who):
    book = getattr(_ctx(request), "voices", None)
    if book is None:
        raise Refused(503, "speech isn't loaded yet")
    return await asyncio.to_thread(book.listing)


@route("POST", "/api/v1/voices", "Keep a voice as the voice tuner saves it ({name, mix, speed, pitch, inflection, "
                                 "formant, highpass, eq, about}; its other keys are ignored) and speak as it at once, "
                                 "or {..., use: false} to only keep it. A voice of yours of the same name is "
                                 "replaced; a built-in one can't be. With {replaces: NAME}, or \"\" for none, only "
                                 "that one is: 412 when it would be another. As tools/puck-voice apply.", writes=True)
async def voices_keep(request, who):
    from .. import voices
    from . import VOICE_EVERY_S
    body = await _body(request)
    ctx = _ctx(request)
    book = getattr(ctx, "voices", None)
    if book is None:
        raise Refused(503, "speech isn't loaded yet")
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise Refused(400, "a voice needs a name")
    engine = body.get("engine", "kokoro-v1.0")
    if engine != "kokoro-v1.0":
        raise Refused(400, f"this Puck speaks with kokoro-v1.0, and this voice is for {str(engine)[:40]!r}")
    use = body.get("use", True)
    if not isinstance(use, bool):
        raise Refused(400, "use is true or false")
    try:
        voice = voices.from_recipe(name.strip(), {k: body[k] for k in VOICE_KEYS if k in body}, known=book.kokoro_ids)
    except ValueError as e:
        raise Refused(400, str(e))
    # (by its very name: find() is for what was said aloud, and took "my gravel" for your "gravel" -- reported as
    # replacing it while both were kept -- and "onyx please" for Kokoro's onyx, refused: the audit, 2026-12-21)
    existing = book.get(voice.name)
    if existing is not None and existing.builtin:
        raise Refused(409, f"{voice.name} is one of Puck's own voices: give yours another name")
    if existing is not None and "replaces" in body and body["replaces"] != existing.name:
        raise Refused(412, f"you have a voice called {existing.name} already, and this isn't said to replace it")
    speaks = use or book.current == voice.name
    changed, before = request.app["dash_voice_changed"], None
    if speaks:   # (each change records the greetings again, in the voice, on the NPU if it speaks there)
        if time.monotonic() - changed["at"] < VOICE_EVERY_S:
            raise Refused(429, f"one voice change every {VOICE_EVERY_S:.0f} seconds: Puck is still recording its "
                               "greetings")
        before, changed["at"] = changed["at"], time.monotonic()
    try:
        await asyncio.to_thread(book.put, voice)
    except ValueError as e:   # (one voice too many, say: nothing changed, so the clock goes back)
        if before is not None:
            changed["at"] = before
        raise Refused(400, str(e))
    if speaks:
        await ctx.set_voice(voice.name)
    log.info("dashboard: voice %s kept%s (%s)", voice.name, " and in use" if speaks else "",
             "replaced" if existing is not None else "new")
    return {"kept": voice.recipe(), "replaced": existing is not None, "current": book.current}
