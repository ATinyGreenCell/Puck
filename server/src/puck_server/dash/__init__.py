"""Puck's dashboard: all of Puck, for an agent through one JSON API and for a person through a page built on that API
alone, so both see the same things.

    GET  /api/v1                 every endpoint, what it does and whether it changes anything (start here)
    GET  /dash/                  the page

On the home network (the LAN listener, which the tailnet reaches too), never on the away listener: Funnel reaches
that one from the whole internet. Who may come in, and how, is in auth.py: the token in data/dashboard_token
(tools/puck dash fetches it to the laptop; tools/puck api calls the API with it).

What it may change: the notebook (each change keeps the version it replaced: notebook.change_entry), the memory, the
to-do list, the settings that may be tuned (config.TUNABLES, kept in data/settings.json), Puck's personality and
voice (and, in its Voice tab, the voice tuner -- voice.py), whether it only answers you, and whether it stands down
from your machines. And it may ask of a machine with a tab of its own what its panel offers (panels.py): a NanoDrop's
blanks and measurements, since 2026-12-23. On every page is the emergency stop (red_button.py, since 2026-12-25): it
freezes what your machines are doing, lets go on what it froze, and ends it for good. What it never does: approve a fix to
Puck's code (only the watch's screen does, signed with its key), start a print or a robot's run (a print starts by voice,
after "Is the bed clear?"), or ask the box's model or NPU for anything -- that is Puck's voice's, which comes first.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path

from aiohttp import web

from .. import bugs, changelog, config, cultures, fixes, health, machines, memory, notebook, privlog, recipes, reminders, routines, skills, swap, todo, usual, watchapp, wishes
from .. import forget as forget_mod
from .. import red_button
from ..brain import text_of
from ..machines.kinds import kind_of
from . import auth, look

log = logging.getLogger(__name__)

STATIC = Path(__file__).resolve().parent / "static"
FILES = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8",
         "app.css": "text/css; charset=utf-8", "fonts/fredoka-400.woff2": "font/woff2",
         "fonts/fredoka-600.woff2": "font/woff2"}
# (media-src: the recordings of what Puck heard. Without it no browser played one -- 2026-12-22)
PAGE_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; "
               "media-src 'self'; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; "
               "frame-ancestors 'none'")
# The page is cross-origin isolated (everything it loads is its own), so the Voice tab's tuner, framed in it, may run
# its model on several threads: a framed page is isolated only when the page around it is.
PAGE_ISOLATED = {"Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Embedder-Policy": "require-corp"}
LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
_LINE = re.compile(r"(?s)^(\d\d:\d\d:\d\d) (\w+)\s+(\S+?): (.*)$")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_ID = re.compile(r"[\w-]{8,64}", re.ASCII)   # (what the page makes up for something it sends)
KEPT_ADDED = 50
MOST_TEXT = 20_000            # one entry, one fact, one item
VOICE_EVERY_S = 20.0          # one voice change from here at most this often
MACHINES_KEPT_S = 60.0        # a machine is asked again at most this often (fresh: every FRESH_S)
FRESH_S = 15.0
REPORTS = "puck-review"       # in the notebook (review.FOLDER)
WRONG_PAUSE_S = 0.5           # a wrong token waits this long for its answer


class Refused(Exception):
    def __init__(self, status: int, message: str, **more) -> None:
        super().__init__(message)
        self.status, self.message, self.more = status, message, more


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    about: str
    writes: bool
    handler: object
    open_door: bool = False   # the one way in without the token: signing in with it
    stream: bool = False      # an answer that doesn't end (Server-Sent Events): read it as it comes


ROUTES: list[Route] = []


def route(method: str, path: str, about: str, writes: bool = False, open_door: bool = False, stream: bool = False):
    def put(handler):
        # Two handlers on one method and path: the page asks for one and is answered by the other, with no complaint
        # anywhere. /api/v1/bench was the fix-loop benchmark and was quietly taken over by a second one, so the Nightly
        # tab read a register where it wanted runs (2026-12-25).
        if any(r.method == method and r.path == path for r in ROUTES):
            raise RuntimeError(f"{method} {path} is already answered by another handler")
        ROUTES.append(Route(method, path, about, writes, handler, open_door, stream))
        return handler
    return put


def _json(data, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=partial(json.dumps, ensure_ascii=False, default=str),
                             headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                      "Referrer-Policy": "no-referrer"})


def _error(status: int, message: str, **more) -> web.Response:
    return _json({"error": message, **more}, status)


def _keys(app: web.Application) -> auth.Keys:
    return app["dash_keys"]


def _names(request: web.Request) -> set[str]:
    ctx = request.app["ctx"]
    away = getattr(ctx, "away", None)
    try:
        tailnet = away.host() if away is not None else ""
    except Exception:  # noqa: BLE001 -- only a name it answers to
        tailnet = ""
    settings = getattr(ctx, "settings", None)
    return auth.own_names((tailnet or "", getattr(settings, "away_host", "") or ""))


def _remote(request: web.Request) -> str:
    return request.remote or "?"


async def _who(request: web.Request) -> dict | None:
    """How this request is signed in, or None. A wrong token counts against where it came from (auth.Doorman)."""
    keys, door = _keys(request.app), request.app["dash_door"]
    header = request.headers.get("Authorization", "")
    if header:
        given = header[7:].strip() if header[:7].lower() == "bearer " else ""
        if given and await asyncio.to_thread(keys.is_token, given):
            door.passed(_remote(request))
            return {"via": "token"}
        # (only a wrong token waits: behind `tailscale serve` every request comes from this machine itself, and an
        # agent still sending an old token kept every right one out with it, the owner's too -- the audit, 2026-12-21)
        if door.wait(_remote(request)) > 0:
            raise Refused(429, "too many wrong tokens from here: wait a while")
        door.failed(_remote(request))
        await asyncio.sleep(WRONG_PAUSE_S)
        return None
    for cookie in _cookies(request):
        found = await asyncio.to_thread(keys.session, cookie)
        if found is not None:
            return {"via": "session", "session": found["id"], "until": found["until"]}
    return None


def _cookies(request: web.Request) -> list[str]:
    """The session cookies a request carries: the Secure one first, then one under the old name (auth.COOKIE_SECURE)."""
    return [c for c in (request.cookies.get(auth.COOKIE_SECURE, ""), request.cookies.get(auth.COOKIE, "")) if c]


def _forget_cookies(out: web.StreamResponse) -> web.StreamResponse:
    """This browser's session cookies, both names, gone from it (a __Host- one goes only with Secure, as it came)."""
    out.del_cookie(auth.COOKIE, path="/")
    out.del_cookie(auth.COOKIE_SECURE, path="/", secure=True)
    return out


def _guarded(r: Route):
    async def handle(request: web.Request) -> web.StreamResponse:
        if not auth.host_ok(request.host, _names(request)):
            return _error(403, "this isn't one of Puck's own names or addresses")
        try:
            if r.method != "GET" and request.headers.get("X-Puck") != "1":
                raise Refused(403, "a change needs the header X-Puck: 1")
            origin = request.headers.get("Origin")
            if r.method != "GET" and origin and not auth.same_origin(origin, request.host):
                raise Refused(403, "not from another site's page")
            who = None if r.open_door else await _who(request)
            if who is None and not r.open_door:
                return web.json_response({"error": "sign in: the dashboard's token (tools/puck dash fetches it)"},
                                         status=401, headers={"WWW-Authenticate": 'Bearer realm="puck"',
                                                              "Cache-Control": "no-store"})
            out = await r.handler(request, who)
            return out if isinstance(out, web.StreamResponse) else _json(out)
        except Refused as e:
            return _error(e.status, e.message, **e.more)
        except web.HTTPException:
            raise
        except Exception:  # noqa: BLE001 -- one part of the dashboard going wrong is said, and Puck goes on
            log.exception("dashboard: %s %s failed", r.method, r.path)
            return _error(500, "that went wrong: Puck's own log says why")
    handle.__name__ = getattr(r.handler, "__name__", "handle")
    return handle


# ---- the page ----

def _load_static() -> dict[str, tuple[bytes, str, str]]:
    out = {}
    for name, kind in FILES.items():
        try:
            data = (STATIC / name).read_bytes()
        except OSError:
            continue
        out[name] = (data, kind, '"' + hashlib.sha256(data).hexdigest()[:20] + '"')
    return out


async def _static(request: web.Request) -> web.StreamResponse:
    if not auth.host_ok(request.host, _names(request)):
        return web.Response(status=403, text="not one of Puck's own names\n")
    name = request.match_info.get("name") or "index.html"
    found = request.app["dash_files"].get(name)
    if found is None:
        raise web.HTTPNotFound()
    data, kind, etag = found
    headers = {"ETag": etag, "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff",
               "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}
    if name == "index.html":
        headers.update({"Content-Security-Policy": PAGE_POLICY, **PAGE_ISOLATED})
    if etag in request.headers.get("If-None-Match", ""):
        return web.Response(status=304, headers=headers)
    out = web.Response(body=data, headers={**headers, "Content-Type": kind})
    if not kind.startswith("font/"):
        out.enable_compression()   # (by what the browser accepts: the page's script is a quarter of its size packed)
    return out


async def _to_page(request: web.Request) -> web.StreamResponse:
    raise web.HTTPPermanentRedirect("/dash/")


@dataclass
class Shared:
    """What every listener with the dashboard on it shares, for one Puck: its own listener and, with PUCK_DASH_LAN=on,
    the home listener too. Each had its own until 2026-12-21 (the audit): its own sessions, kept apart in memory, so
    "sign out everywhere" on one could be undone by the other writing back what it had read; its own wait for wrong
    tokens; its own 20 s between voice changes; its own locks for deleting for good and fetching the tuner's
    libraries; its own minute between asking the machines."""
    keys: auth.Keys
    door: auth.Doorman
    started: float
    forgetting: asyncio.Lock
    voice_changed: dict    # {"at": monotonic}: changed in place
    voice_fetching: asyncio.Lock
    readings: dict         # {"kept": (monotonic, the machines' answers)}: changed in place
    nights: dict           # {a setting for the nights: (when it was changed, what the night before ran with)}: in place
    added: dict            # {what was added with an id of its own: its answer}, the last ones (_add_once): in place


def _shared(app: web.Application) -> Shared:
    """This Puck's (its context's): made by the first listener that has the dashboard, found by the next."""
    ctx = app["ctx"]
    found = getattr(ctx, "dash_shared", None)
    if not isinstance(found, Shared):
        found = Shared(keys=auth.Keys(config.DATA_DIR), door=auth.Doorman(), started=time.time(),
                       forgetting=asyncio.Lock(), voice_changed={"at": float("-inf")}, voice_fetching=asyncio.Lock(),
                       readings={}, nights={}, added={})
        ctx.dash_shared = found
    return found


def add_routes(app: web.Application) -> None:
    """The dashboard on this app: its own listener's (app.build_dash_app, behind `tailscale serve` HTTPS), and the
    home listener's with PUCK_DASH_LAN=on. Never on build_away_app."""
    shared = _shared(app)
    app["dash_keys"], app["dash_door"], app["dash_started"] = shared.keys, shared.door, shared.started
    app["dash_files"] = _load_static()
    app["dash_forgetting"] = shared.forgetting
    app["dash_voice_changed"] = shared.voice_changed   # (changed in place: an app's own keys are set before it starts)
    app["dash_readings"] = shared.readings
    app["dash_nights"] = shared.nights
    app["dash_added"] = shared.added
    for r in ROUTES:
        app.router.add_route(r.method, r.path, _guarded(r))
    app.router.add_get("/dash", _to_page)
    from . import voice   # (before the page's own files: /dash/{name} would take /dash/voice/... too)
    voice.add_routes(app)
    app.router.add_get("/dash/", _static)
    app.router.add_get("/dash/{name:[a-z0-9/._-]+}", _static)


# ---- small helpers ----

async def _body(request: web.Request) -> dict:
    try:
        body = await request.json()
        json.dumps(body, ensure_ascii=False).encode()   # ("\\ud800" is half a character: no file can keep it)
    except (ValueError, LookupError, RecursionError):
        raise Refused(400, "the body must be a JSON object, of whole characters")
    if not isinstance(body, dict):
        raise Refused(400, "the body must be a JSON object")
    return body


def _text(body: dict, key: str, most: int = MOST_TEXT) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise Refused(400, f"{key}: some words")
    if len(value) > most:
        raise Refused(400, f"{key}: at most {most} characters")
    return value


def _mark(body: dict) -> str:
    """The id that the page made up for what it sends."""
    mark = body.get("id")
    if not isinstance(mark, str) or not _ID.fullmatch(mark):
        raise Refused(400, "id: 8 to 64 letters, digits, - or _")
    return mark


async def _add_once(request: web.Request, who: dict, body: dict, text: str, add) -> dict:
    """Adds something once for each {id} and its words: the same again gets the answer of the first. A browser sends a request
    again by itself when the connection breaks just before the answer, and one touch had made two entries (2027-01-01).
    Only the last few are remembered, without their words; and one that failed isn't, so that it can be tried again."""
    if body.get("id") is None:
        return await add()
    added, key = request.app["dash_added"], (who.get("session", ""), request.path, _mark(body), hash(text))
    task = added.get(key)
    if task is None:
        task = added[key] = asyncio.ensure_future(add())
        for old in list(added)[:-KEPT_ADDED]:
            del added[old]
    try:
        return await asyncio.shield(task)
    except Exception:
        if added.get(key) is task:
            del added[key]
        raise


def _day(value: str) -> date:
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise Refused(400, "a day is YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise Refused(400, "no such day")


def _ago(monotonic_at) -> float | None:
    return round(time.monotonic() - monotonic_at, 1) if isinstance(monotonic_at, (int, float)) else None


def _ctx(request: web.Request):
    return request.app["ctx"]


def _home(request: web.Request) -> Path:
    return _keys(request.app).folder


# ---- the index, and signing in ----

@route("GET", "/api/v1", "This list: every endpoint, what it does, and whether it changes anything.")
async def index(request, who):
    return {"api": "Puck's dashboard", "version": 1, "page": "/dash/",
            "auth": "Authorization: Bearer <token> (data/dashboard_token on the box: tools/puck dash fetches it), or a "
                    "session cookie from POST /api/v1/login. Every change needs the header X-Puck: 1.",
            "endpoints": [{"method": r.method, "path": r.path, "about": r.about, "writes": r.writes,
                           **({"stream": True} if r.stream else {})} for r in ROUTES]}


@route("POST", "/api/v1/login", "Sign in with the token {token}: a session cookie for this browser, 30 days.",
       writes=True, open_door=True)
async def login(request, who):
    door, keys = request.app["dash_door"], _keys(request.app)
    body = await _body(request)
    given = body.get("token")
    if not isinstance(given, str) or not await asyncio.to_thread(keys.is_token, given.strip()):
        if (wait := door.wait(_remote(request))) > 0:   # (a wrong token only, as in _who)
            raise Refused(429, "too many wrong tokens from here: wait a while", wait_s=round(wait))
        door.failed(_remote(request))
        await asyncio.sleep(WRONG_PAUSE_S)
        log.warning("dashboard: a wrong token, from %s", _remote(request))
        raise Refused(401, "that isn't the token")
    door.passed(_remote(request))
    agent = re.sub(r"[^\w ./;()-]", "", request.headers.get("User-Agent", ""))[:80]
    # (bound to the token it was given: one replaced meanwhile, by POST /api/v1/token/new, opens nothing -- auth.py)
    cookie = await asyncio.to_thread(partial(keys.new_session, agent, made_with=given.strip()))
    out = _json({"signed_in": True, "for_days": auth.SESSION_S // 86400})
    secure = request.secure or request.headers.get("X-Forwarded-Proto") == "https"
    out.set_cookie(auth.COOKIE_SECURE if secure else auth.COOKIE, cookie, max_age=auth.SESSION_S, httponly=True,
                   samesite="Strict", path="/", secure=secure)
    log.info("dashboard: a browser signed in, from %s", _remote(request))
    return out


@route("POST", "/api/v1/logout", "End this browser's session.", writes=True)
async def logout(request, who):
    ended = False
    for cookie in _cookies(request):   # (both names: one may be from before the Secure one had its own)
        ended = await asyncio.to_thread(_keys(request.app).end, cookie) or ended
    return _forget_cookies(_json({"ended": ended}))


@route("POST", "/api/v1/logout/everywhere", "End every browser's session (the token still works).", writes=True)
async def logout_everywhere(request, who):
    n = await asyncio.to_thread(_keys(request.app).end_all)
    log.info("dashboard: every session ended (%d)", n)
    return _forget_cookies(_json({"ended": n}))


@route("GET", "/api/v1/whoami", "How this request is signed in.")
async def whoami(request, who):
    return who


@route("GET", "/api/v1/sessions", "The browsers signed in: when, until when, last seen (never a cookie).")
async def sessions(request, who):
    return {"sessions": await asyncio.to_thread(_keys(request.app).listing)}


@route("POST", "/api/v1/token/new", "A new token: every session ends; agents fetch it again (tools/puck dash). "
                                    "The token itself is never sent.", writes=True)
async def new_token(request, who):
    await asyncio.to_thread(_keys(request.app).new_token)
    log.warning("dashboard: a new token was made: every session ended")
    return _forget_cookies(_json({"new_token": True, "fetch_it_with": "tools/puck dash"}))


# ---- how Puck is ----

def _brain(ctx) -> dict:
    brain = getattr(ctx, "brain", None)
    settings = getattr(ctx, "settings", None)
    checks = health.server_checks(ctx)
    box = getattr(brain, "box", None)
    squatter = ""
    try:
        squatter = box.knows_a_squatter() if box is not None and hasattr(box, "knows_a_squatter") else ""
    except Exception:  # noqa: BLE001 -- what is known, or nothing
        squatter = ""
    try:
        place = settings.model_place if settings is not None else ""
    except Exception:  # noqa: BLE001
        place = ""
    return {"model": getattr(brain, "model", None) or getattr(settings, "tiiny_model", ""),
            "kind": getattr(settings, "brain", ""), "place": place, "ok": checks.get("brain"),
            "trouble": checks.get("brain_why") or "", "worked_s_ago": _ago(getattr(brain, "last_worked_at", None)),
            "failed_s_ago": _ago(getattr(brain, "last_failure_at", None)), "crowded_out_by": squatter,
            "lent": checks.get("brain_lent") or ""}


def _speech(ctx) -> dict:
    stt = getattr(ctx, "stt", None)
    hears = {"CohereSTT": "Cohere Transcribe", "ParakeetSTT": "Parakeet", "SpeechToText": "Whisper"}.get(
        type(stt).__name__, None if stt is None else type(stt).__name__)
    sess = getattr(getattr(getattr(ctx, "tts", None), "kokoro", None), "sess", None)
    book = getattr(ctx, "voices", None)
    return {"ready": getattr(ctx, "voice_ready", None), "trouble": getattr(ctx, "voice_error", None) or "",
            "hears_with": hears, "hearing_trouble": bool(getattr(stt, "trouble", None)),
            "voice": getattr(book, "current", None), "voice_on": "NPU" if type(sess).__name__ == "NpuVoice" else
            ("processor" if sess is not None else None)}


def _bodies(ctx) -> list[dict]:
    out = []
    apps = getattr(ctx, "watch_apps", {}) or {}
    for device, s in list((getattr(ctx, "live_sessions", None) or {}).items()):
        body = getattr(s, "body", None)
        out.append({"kind": getattr(body, "kind", "?"), "model": getattr(body, "model", ""),
                    "away": bool(getattr(s, "via", "")), "listening": bool(getattr(s, "listening", False)),
                    "busy": bool(getattr(s, "busy", False)), "sim": str(device).startswith("sim"),
                    "app": apps.get(device, "")})
    return out


def _watch_app(ctx) -> dict:
    """Which app each watch has, as it last said, and how the one published here gets on it (watchapp.py)."""
    app, wrong = watchapp.look()
    watches = []
    for w in list(getattr(getattr(ctx, "watches", None), "all", {}).values()):
        newer, why = watchapp.update_for(w)
        watches.append({"app": w.version, "update": newer.version if newer is not None else "", "why_not": why, "when": w.goes_in(),
                        "fetched": newer is not None and w.has == newer.code, "trouble": w.trouble})
    return {"published": app.version if app is not None else "", "wrong": wrong,
            "ahead_of_this_server": app is not None and watchapp.ahead(app), "watches": watches}


def _counts() -> dict:
    """What is waiting or kept, counted: files read, off the loop."""
    out = {}
    for name, count in (("machines", lambda: len(machines.read())), ("fixes_waiting", lambda: len(fixes.ready())),
                        ("todo_open", lambda: len(todo.open_items())), ("reminders", lambda: len(reminders.waiting())),
                        ("bugs_open", lambda: len(bugs.waiting())), ("facts", lambda: len(memory.read())),
                        ("routines", lambda: len(routines.read())),
                        ("wishes_open", lambda: sum(not w.done for w in wishes.read()))):
        try:
            out[name] = count()
        except Exception:  # noqa: BLE001 -- a count that can't be had is left out, not made up
            out[name] = None
    out["standing_down"], out["frozen"] = machines.standing_down(), machines.frozen()
    return out


@route("GET", "/api/v1/status", "Everything at a glance: the code, the brain, hearing and voice, who's connected, "
                                "the machine Puck runs on, what is waiting. Cheap: the page asks every few seconds.")
async def status(request, who):
    ctx, app = _ctx(request), request.app
    here = {"brain": _brain(ctx), "speech": _speech(ctx), "bodies": _bodies(ctx), "watch_app": _watch_app(ctx),
            "away_listener": bool(getattr(ctx, "away_listening", False)),
            "reached_from_away": bool(getattr(ctx, "away_listening", False)) and ctx.away.reached()}

    def files() -> dict:
        return {"system": look.system(), "disk": look.disk(_home(request)), "code": look.code(config.SERVER_ROOT),
                "release": changelog.latest(), "unit": look.restarts(), **_counts()}
    there = await asyncio.to_thread(files)
    release = there.pop("release")
    return {"puck": {"version": release.version if release else None, "released": release.date if release else None,
                     "news": list(release.headlines[:3]) if release else [], "code": there.pop("code"),
                     "up_s": round(time.time() - app["dash_started"]), "pid": os.getpid(),
                     "unit": there.pop("unit")},
            **here, **there, "now": datetime.now().astimezone().isoformat(timespec="seconds")}


@route("GET", "/api/v1/storage", "What each part of Puck's data folder holds, and the notebook (kept a minute; "
                                 "?fresh=1 to count again).")
async def storage(request, who):
    fresh = request.query.get("fresh") == "1"
    home = _home(request)
    sizes = await asyncio.to_thread(look.sizes, home, notebook.NOTEBOOK_DIR, fresh)
    return {**sizes, "disk": await asyncio.to_thread(look.disk, home)}


@route("GET", "/api/v1/nightly", "The nightly jobs: when each last ran and how it went, and when it runs next.")
async def nightly(request, who):
    return {"jobs": await asyncio.to_thread(look.nightly, request.query.get("fresh") == "1")}


@route("GET", "/api/v1/timers", "The timers on the bodies connected now (they live on the watch and the puck).")
async def timers(request, who):
    out = []
    for device, s in list((getattr(_ctx(request), "live_sessions", None) or {}).items()):
        kind = getattr(getattr(s, "body", None), "kind", "?")
        if kind not in ("watch", "puck") or str(device).startswith("sim"):
            continue
        try:
            said, value = await asyncio.wait_for(s.device_tool("self.timer.list", {}, wait_s=2.0), 3.0)
        except Exception:  # noqa: BLE001 -- a body that doesn't answer has no timers to show
            said, value = "none", None
        out.append({"body": kind, "answered": said == "ok", "timers": value if said == "ok" else None})
    return {"bodies": out, "note": "" if out else "No body is connected: the timers are on the watch."}


# ---- the notebook ----

@route("GET", "/api/v1/notebook/days", "Every day of the notebook, newest first, with how many entries each has.")
async def notebook_days(request, who):
    def make() -> list[dict]:
        out = []
        for p in notebook.days():
            try:
                text = p.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            hist = notebook.NOTEBOOK_DIR / notebook.HISTORY / p.stem
            out.append({"day": p.stem, "entries": len(re.findall(r"(?m)^## ", text)), "bytes": len(text.encode()),
                        "changed": datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
                        "history": len(list(hist.glob("*.md"))) if hist.is_dir() else 0})
        return out
    return {"days": await asyncio.to_thread(make)}


@route("GET", "/api/v1/notebook/day/{day}", "One day: its entries, each with the sha a change must name. Where Puck put "
                                             "lines on top of one: puck, and words without them.")
async def notebook_day(request, who):
    day = _day(request.match_info["day"])
    try:
        title, entries = await asyncio.to_thread(notebook.read_day, notebook.day_of(day))
    except FileNotFoundError:
        raise Refused(404, "no notes that day")
    return {"day": f"{day:%Y-%m-%d}", "title": title,
            "entries": [{"index": e.index, "heading": e.heading, "text": e.text, "sha": e.sha, **_by_puck(e.text)} for e in entries]}


def _by_puck(text: str) -> dict:
    """An entry's own words, and what Puck put on top of them (entries.py), apart: the page shows them so. "text" stays all
    of it, as the file has it and as a change gives it back."""
    block, words = notebook.parted(text)
    return {"words": words, "puck": notebook.pucks(block) | {"block": block}} if block else {}


@route("GET", "/api/v1/notebook/search", "Entries with all of these words in them, those that have them side by side "
       "first: ?q=words.")
async def notebook_search(request, who):
    q = request.query.get("q", "")
    if not q.strip() or len(q) > 200:
        raise Refused(400, "q: the words to look for (at most 200 characters)")
    return {"q": q, "found": [{**f, **_by_puck(f["text"])} for f in await asyncio.to_thread(notebook.search, q)]}


@route("POST", "/api/v1/notebook/entries", "A new entry, now: {text}. As if you had said \"note that ...\". With an {id} of "
                                           "its own (8 to 64 letters, digits, - or _) it is added once, however often it "
                                           "is sent.", writes=True)
async def notebook_add(request, who):
    body = await _body(request)
    text = _text(body, "text")

    async def add() -> dict:
        try:
            path = await asyncio.to_thread(notebook.add_entry, text)
        except (OSError, ValueError) as e:
            raise Refused(500, f"it couldn't be written ({type(e).__name__}): nothing was lost on Puck's side")
        log.info("dashboard: an entry added to %s", path.stem)
        return {"day": path.stem}
    return await _add_once(request, who, body, text, add)


@route("POST", "/api/v1/notebook/day/{day}/entry", "Change an entry's words: {index, sha, text}. The old version "
                                                   "goes into the day's history.", writes=True)
async def notebook_change(request, who):
    return await _change(request, remove=False)


@route("POST", "/api/v1/notebook/day/{day}/entry/remove", "Take an entry out: {index, sha}. It goes into the day's "
                                                          "history, from where it can be put back.", writes=True)
async def notebook_remove(request, who):
    return await _change(request, remove=True)


async def _change(request: web.Request, remove: bool) -> dict:
    day = _day(request.match_info["day"])
    body = await _body(request)
    index, sha = body.get("index"), body.get("sha")
    if isinstance(index, bool) or not isinstance(index, int) or not isinstance(sha, str):
        raise Refused(400, "index (a number) and sha (as the day gave it)")
    text = None if remove else _text(body, "text")
    try:
        hid = await asyncio.to_thread(notebook.change_entry, notebook.day_of(day), index, sha, text)
    except FileNotFoundError:
        raise Refused(404, "no notes that day")
    except notebook.Changed:
        raise Refused(409, "that entry changed since it was read (Puck may be taking dictation): read the day again")
    except notebook.Unreadable:
        raise Refused(409, "that day has characters that aren't UTF-8 (a hand edit?), so changing one entry could "
                           "damage another: change it in the file itself")
    except ValueError as e:
        raise Refused(400, str(e))
    log.info("dashboard: an entry of %s %s (the old version kept)", f"{day:%Y-%m-%d}", "taken out" if remove else
             "changed")
    return {"day": f"{day:%Y-%m-%d}", "kept_as": hid}


@route("GET", "/api/v1/notebook/day/{day}/history", "The day's earlier versions of entries changed or taken out.")
async def notebook_history(request, who):
    day = _day(request.match_info["day"])
    versions = await asyncio.to_thread(notebook.history, f"{day:%Y-%m-%d}")
    return {"day": f"{day:%Y-%m-%d}", "versions": [{**v, **_by_puck(v["text"]), "at": look.in_full(v["at"])} for v in versions]}


@route("POST", "/api/v1/notebook/day/{day}/history/put-back", "Put an earlier version back where it was, as an "
                                                              "entry of its own: {id}.", writes=True)
async def notebook_put_back(request, who):
    day = _day(request.match_info["day"])
    hid = (await _body(request)).get("id")
    try:
        at = await asyncio.to_thread(notebook.put_back, f"{day:%Y-%m-%d}", str(hid))
    except KeyError:
        raise Refused(404, "no such earlier version")
    except notebook.Unreadable:
        raise Refused(409, "that day has characters that aren't UTF-8 (a hand edit?), so it isn't rewritten from here")
    return {"day": f"{day:%Y-%m-%d}", "index": at}


@route("POST", "/api/v1/notebook/day/{day}/history/delete", "Delete earlier versions for good: {id} for one, "
                                                            "{all: true} for the whole day's.", writes=True)
async def notebook_drop_history(request, who):
    day = _day(request.match_info["day"])
    body = await _body(request)
    if body.get("all") is True:
        gone = await asyncio.to_thread(notebook.drop_history, f"{day:%Y-%m-%d}", None)
    elif isinstance(body.get("id"), str):
        gone = await asyncio.to_thread(notebook.drop_history, f"{day:%Y-%m-%d}", body["id"])
    else:
        raise Refused(400, "{id} for one version, {all: true} for all of the day's")
    log.info("dashboard: %d earlier version(s) of %s deleted for good", gone, f"{day:%Y-%m-%d}")
    return {"deleted": gone}


# ---- the memory ----

@route("GET", "/api/v1/memory", "What Puck remembers for good: each fact, when it was learned, what it is about, "
                                "and the words it was learned from.")
async def memory_facts(request, who):
    def make() -> list[dict]:
        known = memory.links()
        return [{"text": f.text, "on": f.on, "kind": known.get(f.text, {}).get("kind", ""),
                 "about": known.get(f.text, {}).get("about", []), "told": bool(known.get(f.text, {}).get("told")),
                 "from": known.get(f.text, {}).get("from", [])} for f in memory.read()]
    return {"facts": await asyncio.to_thread(make), "file": "notebook/memory.md"}


def _fact(body: dict) -> tuple[str, str]:
    text, on = body.get("text"), body.get("on", "")
    if not isinstance(text, str) or not text.strip() or not isinstance(on, str):
        raise Refused(400, "text (the fact as it is) and on (its day, as it was given)")
    return text, on


@route("POST", "/api/v1/memory/remember", "Remember a fact: {text}. As if you had said \"remember that ...\".",
       writes=True)
async def memory_remember(request, who):
    text = _text(await _body(request), "text", memory.MAX_TOLD_CHARS)
    added = await asyncio.to_thread(partial(memory.add, text, told=True))
    return {"added": added, "said": "Kept." if added else "Puck knew that already."}


@route("POST", "/api/v1/memory/change", "Change a fact's words: {text, on, new}.", writes=True)
async def memory_change(request, who):
    body = await _body(request)
    text, on = _fact(body)
    new = _text(body, "new", memory.MAX_TOLD_CHARS)
    if not any(f.text == text and f.on == on for f in await asyncio.to_thread(memory.read)):
        raise Refused(409, "that fact isn't there any more: read the memory again")
    added = await asyncio.to_thread(partial(memory.add, new, instead_of=memory.Fact(text, on), told=True))
    if not added:
        raise Refused(409, "Puck knows that already, in another fact")
    return {"changed": True}


@route("POST", "/api/v1/memory/forget", "Forget a fact: {text, on}. Puck stops using it and won't learn it again "
                                        "(its words stay in the memory's own log, and what it was learned from stays "
                                        "kept: to delete those too, delete it for good instead, before forgetting it).",
       writes=True)
async def memory_forget(request, who):
    text, on = _fact(await _body(request))
    gone = await asyncio.to_thread(memory.forget_exactly, text, on)
    if gone is None:
        raise Refused(404, "that fact isn't there any more")
    return {"forgotten": True}


@route("POST", "/api/v1/memory/delete/preview", "What deleting a fact for good would delete: {text, on} -> the "
                                                "exchanges it was learned from (your words, when), the other facts "
                                                "that go with them, as they were learned from them too, and a confirm "
                                                "key to delete exactly those. Deletes nothing.", writes=True)
async def memory_delete_preview(request, who):
    text, on = _fact(await _body(request))
    async with request.app["dash_forgetting"]:
        found = await asyncio.to_thread(_learned_from, text, on)
        others = await asyncio.to_thread(_others, text, found)
    return {"exchanges": [_shown(e) for e in found], "facts": others, "confirm": _key_of(found, others)}


@route("POST", "/api/v1/memory/delete", "Delete a fact for good: {text, on, confirm} (confirm: the key "
                                        "/memory/delete/preview gave, for exactly the exchanges and the other facts "
                                        "it showed). What was said that it was learned from goes from everywhere Puck "
                                        "keeps it, every file is checked, and a receipt says so (forget.py). Takes a "
                                        "while.",
       writes=True)
async def memory_delete(request, who):
    body = await _body(request)
    text, on = _fact(body)
    ctx = _ctx(request)
    async with request.app["dash_forgetting"]:
        gone = await asyncio.to_thread(_learned_from, text, on)
        if not gone:
            raise Refused(404, "Puck has nothing kept that this fact was learned from (you wrote it, its words were too "
                               "short to tell apart, or what it came from is gone already): forget it instead.")
        others = await asyncio.to_thread(_others, text, gone)
        if body.get("confirm") != _key_of(gone, others):
            raise Refused(409, "what it would delete isn't what was shown: preview it again",
                          exchanges=[_shown(e) for e in gone], facts=others, confirm=_key_of(gone, others))
        before = await asyncio.to_thread(memory.read)
        stripped = forget_mod.strip_conversations(gone, ctx)   # here, on the server's own thread
        receipt = await asyncio.to_thread(forget_mod.forget, gone, True, stripped, len(gone))
        left = {f.text for f in await asyncio.to_thread(memory.read)}
        if text in left:
            await asyncio.to_thread(memory.forget_exactly, text, on)
    went = [f.text for f in before if f.text not in left and f.text != text]
    log.info("dashboard: a fact deleted for good with %d exchange(s): %s", len(gone), receipt.get("verdict"))
    said = forget_mod.spoken(receipt)
    if went:
        said += " What else was learned from it went too: " + "; ".join(f'"{t.rstrip(".")}"' for t in went) + "."
    return {"verdict": receipt.get("verdict"), "said": said, "facts": went,
            "receipt": Path(str(receipt.get("file", ""))).name}


MIN_SOURCE_WORDS = 3   # a fact's source shorter than this ("yes", "okay then") could be anyone's, any day


def _sources(text: str, on: str) -> list[tuple[dict, datetime | None]]:
    """What the memory has on what a fact was learned from, each with when it had been learned at the latest: its link
    (the last dozen words it is from), and its lines in the memory's own log (all of them), those of the facts it took
    the place of too. Without words that can't be told apart: too short, and nothing says when they were said."""
    out, chain = [(memory.links().get(text, {}), forget_mod.learned_by(on))], {text}
    try:
        lines = (memory.STATE_DIR / "log.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()[-20000:]
    except OSError:
        lines = []
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or not isinstance(e.get("added"), str) \
                or forget_mod.fact_text(e["added"]) not in chain:
            continue
        chain |= {forget_mod.fact_text(f) for f in str(e.get("instead_of") or "").split(" / ")} - {""}
        try:
            out.append((e, datetime.fromisoformat(str(e.get("at")))))
        except ValueError:
            continue
    told_apart = [[(w, t) for w, t in memory.said_when(link)
                   if len(t) > 10 or len(forget_mod.norm(w).split()) >= MIN_SOURCE_WORDS] for link, _ in out]
    return [({"from": [w for w, _ in said], "when": [[t] for _, t in said]}, by)
            for said, (_, by) in zip(told_apart, out) if said]


def _source_days(sources: list[tuple[dict, datetime | None]]) -> set[date]:
    """The days to look in: those its words were said on (and the day before, for what began before midnight). Where
    the memory doesn't say, as it didn't before 2026-12-22, every day kept up to when the fact had been learned: the
    night's big read learns from weeks, and only the last two days were searched, with the rest called gone."""
    days = set()
    for link, by in sources:
        for _, when in memory.said_when(link):
            try:
                days |= {date.fromisoformat(when[:10]) - timedelta(days=n) for n in (0, 1)}
            except ValueError:
                days |= {d for d in forget_mod.days_kept() if by is None or d <= by.date()}
    return days


def _learned_from(text: str, on: str) -> list:
    """The exchanges a fact was learned from: where what you said (never what Puck said back) is one of the words it
    was learned from, and was said then."""
    sources, out = _sources(text, on), []
    for d in sorted(_source_days(sources)):
        found = forget_mod.exchanges(d)
        said = forget_mod.Sources(found, [forget_mod.users_own_texts(e) for e in found])
        out += [found[i] for i in sorted(set().union(*(said.of(link, by) for link, by in sources)))]
    return out


def _others(text: str, gone: list) -> list[str]:
    """The other facts that go with these exchanges: deleting one took others out of the memory, and nothing said so,
    before or after (2026-12-22)."""
    return [t for t in forget_mod.facts_from(gone) if t != text]


def _shown(e) -> dict:
    return {"day": f"{e.day:%Y-%m-%d}", "at": e.at.strftime("%H:%M"), "heard": e.heard[:300],
            "said": " ".join(e.said)[:200]}


def _key_of(found: list, others: list[str]) -> str:
    """Which exchanges, and which facts go with them, as a key: a delete goes ahead only for what was shown."""
    ids = sorted(f"{e.day}|{e.at.isoformat()}|{e.turn}|{forget_mod.norm(e.heard)[:80]}" for e in found) + sorted(others)
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()[:24]


@route("GET", "/api/v1/conversations", "The conversations Puck holds now (the last day's), their latest messages (typed: the id "
                                       "one came with on the Chat page). asked: what this sign-in typed there and isn't in "
                                       "them yet, {id, text} each.")
async def conversations(request, who):
    from .. import ask
    out = []
    for key, convo in list((getattr(_ctx(request), "_conversations", None) or {}).items()):
        msgs = list(getattr(convo, "messages", []))
        try:
            full = convo.fullness()
        except Exception:  # noqa: BLE001
            full = None
        out.append({"key": key, "sim": str(key).startswith("sim"), "messages": len(msgs), "fullness": full,
                    "idle_s": round(convo.idle_seconds()) if hasattr(convo, "idle_seconds") else None,
                    "latest": [{"role": m.get("role"), "text": text_of(m.get("content"))[:4000],
                                "marks": [k for k in ("own", "dictated", "quiet") if m.get(k)],
                                **({"typed": m["typed"]} if m.get("typed") else {})}
                               for m in msgs[-40:] if isinstance(m, dict)]})
    return {"conversations": out, "asked": ask.not_joined(_ctx(request), who.get("session", ""))}


def _still_there(found: dict) -> dict:
    """What a check of a deletion found that should have gone, and what it couldn't read: files and line numbers, never
    the words ("I deleted it, but my check still found some of it. The receipt says where", and nothing showed where)."""
    left: dict[str, list[int]] = {}
    for x in found.get("left_behind") or found.get("found") or []:   # (a reset's are files' names alone)
        where, line = (x.get("where"), x.get("line")) if isinstance(x, dict) else (x, 0)
        lines = left.setdefault(str(where), [])
        if line and line not in lines and where != "the system journal":   # (its numbers count the check's own reading)
            lines.append(line)
    read = found.get("checked") if isinstance(found.get("checked"), dict) else found
    return {"left_behind": [{"where": where, "lines": lines} for where, lines in left.items()],
            "unread": [str(name) for name in read.get("unreadable") or []]}


@route("GET", "/api/v1/receipts", "Receipts of what was deleted for good, and how it was checked: anything still found "
                                  "by its file and lines (never the words).")
async def receipts(request, who):
    def make() -> list[dict]:
        out = []
        for p in sorted(forget_mod.RECEIPTS_DIR.glob("*.json"), reverse=True)[:200]:
            try:
                r = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(r, dict):
                continue
            try:
                said = forget_mod.spoken(r)
            except Exception:  # noqa: BLE001 -- an older receipt's shape
                said = ""
            out.append({"name": p.name, "verdict": r.get("verdict"), "said": said,
                        "when": look.in_full(r.get("made") or r.get("when") or r.get("at") or p.stem),
                        "deleted": (r.get("deleted") or {}).get("count") if isinstance(r.get("deleted"), dict) else None,
                        **_still_there(r)})
        return out
    return {"receipts": await asyncio.to_thread(make)}


@route("POST", "/api/v1/receipts/check", "Check a receipt again now: {name}. Reads every file: takes a while. Says where "
                                         "anything is still found, as the list of receipts does.", writes=True)
async def receipt_check(request, who):
    name = (await _body(request)).get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[\w.-]{1,120}\.json", name):
        raise Refused(400, "name: a receipt's file name, as listed")
    path = forget_mod.RECEIPTS_DIR / name
    if not path.is_file():
        raise Refused(404, "no such receipt")
    async with request.app["dash_forgetting"]:
        result = await asyncio.to_thread(forget_mod.verify, path)
    return {"verdict": result.get("verdict"), "why": result.get("why", ""), **_still_there(result)}


# ---- settings ----

def _has_run_since(job: str, at: float) -> bool:
    """Whether this nightly job has begun since then (False when systemd doesn't say)."""
    try:
        return any(j["unit"] == job and j["last"] and datetime.fromisoformat(j["last"]).timestamp() > at
                   for j in look.nightly())
    except ValueError:   # (an older systemd's own way of writing a time)
        return False


def _tuned(request: web.Request) -> list[dict]:
    saved = config.read_overrides(_home(request) / "settings.json", quiet=True)
    out = []
    for t in config.TUNABLES:
        from_env = config.FROM_ENV.get(t.key)
        value = saved[t.key] if t.key in saved else t.value(from_env)
        running = t.value(os.environ.get(t.key) if t.takes == "now" else config.AT_START.get(t.key))
        if t.takes == "night" and t.key in request.app["dash_nights"]:
            # A job is a process of its own, which reads the settings as it starts: once it has, nothing waits any more.
            at, before = request.app["dash_nights"][t.key]
            running = value if _has_run_since(t.job, at) else before
        out.append({"key": t.key, "name": t.name, "kind": t.kind, "about": t.about, "on": t.on, "off": t.off,
                    "low": t.low, "high": t.high, "unit": t.unit, "takes": t.takes, "default": t.value(t.default),
                    "puck_env": None if from_env is None else t.value(from_env), "saved": saved.get(t.key),
                    "value": value, "running": running, "waiting": value != running})
    return out


def _effect(t: config.Tunable, value) -> str:
    if t.kind == "switch":
        return t.on if value else t.off
    return f"{t.name}: {value:g} {t.unit}".strip()


def _older_days(files: list[Path], what: str) -> str:
    """What fewer days of log do to those there are ("; 18 older ones deleted"), and nothing when none is older."""
    n = len({p.stem[-10:] for p in files})   # (a day has the server's file, and the nightly jobs' beside it)
    return f"; {n} older {'one' if n == 1 else 'ones'} {what}" if n else ""


_TAKES = {"now": "at once", "restart": "the next time Puck starts", "night": "at the nightly jobs' next run"}


def _when(t: config.Tunable) -> str:
    return t.when or _TAKES[t.takes]


def _checked(body: dict) -> tuple[config.Tunable, object]:
    key = body.get("key")
    t = config.tunable(key) if isinstance(key, str) else None
    if t is None:
        raise Refused(400, f"{key!r} can't be changed here: the tunable ones are listed at GET /api/v1/settings")
    value = body.get("value")
    if value is not None:
        try:
            t.encoded(value)
        except ValueError as e:
            raise Refused(400, str(e))
    return t, value


@route("GET", "/api/v1/settings", "What can be tuned, as it is (puck.env, what you saved, what Puck runs with), what "
                                  "each does and when a change takes effect; Puck's personality, voice, and whether "
                                  "it only answers you.")
async def settings(request, who):
    ctx = _ctx(request)
    persona = getattr(ctx, "personality", None)
    book = getattr(ctx, "voices", None)
    vp = getattr(ctx, "voiceprint", None)
    voice = None
    if book is not None:
        voice = {"current": book.current, "names": book.names(), "speed_percent": book.speed_percent(book.current)}
    only_me = None
    if vp is not None:
        only_me = await asyncio.to_thread(lambda: {"available": vp.available(), "known": bool(vp.known),
                                                   "on": bool(vp.only_them), "said": vp.describe()})
    unit = await asyncio.to_thread(look.restarts)
    return {"tunables": await asyncio.to_thread(_tuned, request),
            "personality": {"humor": persona.humor, "honesty": persona.honesty} if persona is not None else None,
            "voice": voice, "only_me": only_me,
            "restart": {"possible": unit["possible"], "unit": unit["unit"],
                        "how": f"Puck ends itself and systemd starts it again (Restart=always): back {fixes.back_in()}."
                        if unit["possible"] else "Nothing would start Puck again here (it isn't a systemd service that "
                        "restarts always): restart it by hand."}}


@route("POST", "/api/v1/settings/preview", "What a change would do, without making it: {key, value}.", writes=True)
async def settings_preview(request, who):
    t, value = _checked(await _body(request))
    state = next(s for s in await asyncio.to_thread(_tuned, request) if s["key"] == t.key)
    to = t.value(config.FROM_ENV.get(t.key)) if value is None else value
    effect = _effect(t, to)
    if t.key == "PUCK_LOG_DAYS":
        effect += _older_days(await asyncio.to_thread(privlog.older, to), "will be deleted for good")
    return {"key": t.key, "from": state["value"], "to": to, "effect": effect, "takes": _when(t),
            "restart_needed": t.takes == "restart" and to != state["running"], "back_to_puck_env": value is None}


@route("POST", "/api/v1/settings", "Change a setting for good: {key, value} (value null: back to what puck.env "
                                   "says). Kept in data/settings.json.", writes=True)
async def settings_save(request, who):
    t, value = _checked(await _body(request))
    path = _home(request) / "settings.json"
    before = next(s for s in await asyncio.to_thread(_tuned, request) if s["key"] == t.key)["running"]
    try:
        await asyncio.to_thread(config.save_override, t.key, value, path)
    except OSError as e:
        raise Refused(500, f"it couldn't be saved ({type(e).__name__})")
    if t.takes == "night":
        request.app["dash_nights"][t.key] = (time.time(), before)
    if t.takes == "now":
        if value is not None:
            os.environ[t.key] = t.encoded(value)
        elif config.FROM_ENV.get(t.key) is None:
            os.environ.pop(t.key, None)
        else:
            os.environ[t.key] = config.FROM_ENV[t.key]
    log.info("dashboard: %s set to %s (%s)", t.key, "puck.env's" if value is None else value, t.takes)
    state = next(s for s in await asyncio.to_thread(_tuned, request) if s["key"] == t.key)
    effect = _effect(t, state["value"])
    if t.key == "PUCK_LOG_DAYS":   # (the log itself looks once a day: what was to be gone stayed until after midnight)
        effect += _older_days(await asyncio.to_thread(privlog.prune), "deleted")
    return {**state, "effect": effect, "takes": _when(t)}


@route("POST", "/api/v1/settings/personality", "Puck's humor and honesty, 0-100: {humor?, honesty?}. At once.",
       writes=True)
async def settings_personality(request, who):
    body = await _body(request)
    persona = getattr(_ctx(request), "personality", None)
    if persona is None:
        raise Refused(503, "Puck's personality isn't loaded")
    for key in ("humor", "honesty"):
        value = body.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100):
            raise Refused(400, f"{key} is a number from 0 to 100")
    humor, honesty = await asyncio.to_thread(persona.set, body.get("humor"), body.get("honesty"))
    return {"humor": humor, "honesty": honesty}


@route("POST", "/api/v1/settings/voice", "Which voice Puck speaks with, {name}, and how fast, {percent} (10-400, "
                                         "100: the voice's own pace). At once (Puck records its greetings again in "
                                         "it, a few seconds of its voice's time).", writes=True)
async def settings_voice(request, who):
    body = await _body(request)
    ctx = _ctx(request)
    book = getattr(ctx, "voices", None)
    if book is None:
        raise Refused(503, "speech isn't loaded yet")
    # The whole change is checked before any of it is made, and before the clock: a change refused for a name that
    # isn't there started the clock (the right one then waited 20 s), and a pace refused came after the voice had
    # changed already, said as a failure (the audit, 2026-12-21).
    voice = None
    if isinstance(body.get("name"), str):
        voice = book.find(body["name"])
        if voice is None:
            raise Refused(404, f"no voice called {body['name']!r}")
    percent = body.get("percent")
    if percent is not None and (isinstance(percent, bool) or not isinstance(percent, (int, float))
                                or not 10 <= percent <= 400):
        raise Refused(400, "percent is a number from 10 to 400 (100: the voice's own pace)")
    if voice is None and percent is None:
        raise Refused(400, "name (a voice's), percent (its pace, 10-400), or both")
    changed = request.app["dash_voice_changed"]   # (shared with the Voice tab's: one clock for both)
    if time.monotonic() - changed["at"] < VOICE_EVERY_S:   # (each change records the greetings again, on the NPU if it speaks there)
        raise Refused(429, f"one voice change every {VOICE_EVERY_S:.0f} seconds: Puck is still recording its greetings")
    changed["at"] = time.monotonic()
    if voice is not None:
        await ctx.set_voice(voice.name)
    if percent is not None:
        await ctx.set_voice_speed(percent=float(percent))
    return {"current": book.current, "speed_percent": book.speed_percent(book.current)}


@route("POST", "/api/v1/settings/only-me", "Answer only your voice, {on: true}, or anyone, {on: false}: as \"only "
                                           "answer me\" said aloud.", writes=True)
async def settings_only_me(request, who):
    on = (await _body(request)).get("on")
    if not isinstance(on, bool):
        raise Refused(400, "on: true or false")
    vp = getattr(_ctx(request), "voiceprint", None)
    if vp is None:
        raise Refused(503, "Puck can't tell voices apart here")
    said = await asyncio.to_thread(vp.switch, on)
    return {"on": bool(vp.only_them), "said": said}


@route("POST", "/api/v1/restart", "Restart Puck: it ends itself and systemd starts it again (back_in_s: about how long that takes). "
                                  "A conversation going on ends.", writes=True)
async def restart(request, who):
    unit = await asyncio.to_thread(look.restarts)
    if not unit["possible"]:
        raise Refused(409, "nothing would start Puck again here (it isn't a systemd service that restarts always): "
                           "restart it yourself")
    log.warning("dashboard: restarting Puck, as asked")
    fixes.restart_soon(1.5)
    return {"restarting": True, "back_in_s": fixes.back_s()}


# ---- machines ----

def _machine(m: machines.Machine) -> dict:
    return {"id": m.id, "called": m.called, "kind": m.kind, "address": m.address, "scopes": list(m.scopes),
            "names": list(m.names), "enrolled": look.in_full(m.enrolled),
            "panel": (kind := kind_of(m.kind)) is not None and kind.has_panel}   # (a tab of its own: panels.py)


@route("GET", "/api/v1/machines", "Your machines: how Puck reaches each and what it may do, whether it stands "
                                  "down from them, the Puck net (each stick connected now and what is on it, and the "
                                  "ones that are away), and "
                                  "the prints waiting in a printer's queue (started by voice only).")
async def machines_list(request, who):
    from ..machines import prints, sticks
    found = await asyncio.to_thread(machines.read)
    kept, now = await asyncio.to_thread(prints.kept), sticks.status()
    return {"machines": [_machine(m) for m in found], "standing_down": machines.standing_down(), "frozen": machines.frozen(),
            "sticks": [{"stick": s["stick"], "fw": s["fw"], "since": s["since"], "devices": s["devices"],
                        "on_it": sticks.on_it(s, found), "ethernet": sticks.wire_said(s["wire"]) if s["wire"] else ""}
                       for s in now],
            "sticks_away": sorted(set(await asyncio.to_thread(sticks.stick_keys)) - {s["stick"] for s in now}),
            # (shown, never started from here: a print starts by voice, on your own watch, after "Is the bed clear?")
            "prints_waiting": [{"name": j.name, "called": j.called, "printer": j.printer, "minutes": j.minutes,
                                "grams": j.grams, "material": j.material, "nozzle": j.nozzle, "model": j.model,
                                "staged": look.in_full(j.staged), "sha": j.sha}
                               for j in kept if not j.sent or j.going_to],
            # (sent to a printer, and nobody can say whether it started: prints.doubt)
            "prints_in_doubt": [{"name": j.name, "called": j.called, "sent": look.in_full(j.sent)}
                                for j in kept if j.sent and not j.going_to]}


@route("GET", "/api/v1/machines/status", "How each machine is, asked of the machine itself (kept a minute; "
                                         "?fresh=1 to ask again, at most every 15 s).")
async def machines_status(request, who):
    readings_kept = request.app["dash_readings"]   # (both listeners': Shared)
    kept = readings_kept.get("kept")
    age = time.monotonic() - kept[0] if kept else float("inf")
    if kept and (age < FRESH_S or (age < MACHINES_KEPT_S and request.query.get("fresh") != "1")):
        return {**kept[1], "age_s": round(age)}
    found = await asyncio.to_thread(machines.read)
    readings = await asyncio.gather(*(machines.status(m) for m in found))
    out = {"machines": [{"id": m.id, "called": m.called, "kind": m.kind, "ok": r.ok, "busy": r.busy,
                         "printing": r.printing, "trouble": r.trouble, "lines": r.lines}
                        for m, r in zip(found, readings)], "standing_down": machines.standing_down()}
    readings_kept["kept"] = (time.monotonic(), out)
    return {**out, "age_s": 0}


@route("POST", "/api/v1/machines/stand-down", "Stand down from your machines, {on: true} (Puck acts on none of them), "
                                              "or stand up again, {on: false}. As \"stand down\" said aloud.",
       writes=True)
async def machines_stand_down(request, who):
    on = (await _body(request)).get("on")
    if not isinstance(on, bool):
        raise Refused(400, "on: true or false")
    await asyncio.to_thread(machines.stand_down, on)
    log.warning("dashboard: Puck %s from the machines", "stands down" if on else "stands up again")
    request.app["dash_readings"].pop("kept", None)
    return {"standing_down": machines.standing_down()}


# ---- the emergency stop ----

async def _red(request: web.Request, asked: dict) -> dict:
    """What the red button asks (red_button.py), for whoever is signed in here: their owner."""
    try:
        told = await red_button.carried_out(asked, "the dashboard", "the dashboard", own=True)
    except red_button.Refused as e:
        raise Refused(e.status, e.words) from None
    if asked["do"] != "look":
        request.app["dash_readings"].pop("kept", None)
    return told


@route("GET", "/api/v1/machines/freeze", "The emergency stop, as it stands: what is frozen, how each of those machines is "
                                         "(asked of it now), and the ticket that resume, kill and release want. ?seen=N, the "
                                         "n of your last look: waits for news, a second at most.")
async def freeze_look(request, who):
    seen = request.query.get("seen", "")
    return await _red(request, {"do": "look", **({"seen": int(seen)} if re.fullmatch(r"[0-9]{1,12}", seen) else {})})


@route("POST", "/api/v1/machines/freeze", "THE EMERGENCY STOP: every machine that can stands still, now, and Puck does nothing "
                                          "on any until it is let go. {machines: [ids]} for some of them only; {press: any "
                                          "text} may be sent again and counts once.", writes=True)
async def freeze_now(request, who):
    try:
        body = await _body(request)
    except Refused:   # (in doubt, everything)
        body = {}
    return await _red(request, {**body, "do": "freeze"})


@route("POST", "/api/v1/machines/resume", "Let go on what the freeze paused, and nothing else: {ticket} from a look a few "
                                          "seconds ago at most, {machines: [ids]} for some of them only. Things MOVE.", writes=True)
async def freeze_resume(request, who):
    return await _red(request, {**await _body(request), "do": "resume"})


@route("POST", "/api/v1/machines/kill", "End what they are doing FOR GOOD, prints and runs: {ticket}, {machines: [ids]}. An "
                                        "OT-2 homes itself after that.", writes=True)
async def freeze_kill(request, who):
    return await _red(request, {**await _body(request), "do": "kill"})


@route("POST", "/api/v1/machines/release", "Puck may act on them again, and what stands stays standing: {ticket}.", writes=True)
async def freeze_release(request, who):
    return await _red(request, {**await _body(request), "do": "release"})


# ---- Puck's own lists ----

@route("GET", "/api/v1/skills", "Puck's skills: its own, the routines you taught it, yours you approved, and yours "
                                "waiting (approve those with tools/puck skills approve, which shows them first).")
async def skills_list(request, who):
    def make() -> dict:
        reg = skills.registry()
        approved = {name: look.in_full(a.get("at", "")) for name, a in skills.read_approved().items() if a}
        return {"skills": [{"name": s.name, "said": s.said, "origin": s.origin, "does": s.does, "needs": list(s.needs),
                            "examples": list(s.examples[:4]), "file": Path(s.file).name if s.file else "",
                            "approved": approved.get(s.name, "") if s.origin == "yours" else ""}
                           for s in reg.all()],
                "waiting": [{"name": k, "why": v} for k, v in sorted(getattr(reg, "waiting", {}).items())]}
    return await asyncio.to_thread(make)


@route("GET", "/api/v1/routines", "The routines you taught Puck (\"when I say X, ...\").")
async def routines_list(request, who):
    def make() -> list[dict]:
        return [{"words": r.words, "steps": list(r.steps), "taught": r.taught} for r in routines.read()]
    return {"routines": await asyncio.to_thread(make)}


@route("GET", "/api/v1/wishes", "Your wish list (\"I wish you could ...\") and what became of each wish.")
async def wishes_list(request, who):
    def make() -> list[dict]:
        return [{"text": w.text, "wished": w.wished, "done": w.done, "draft": w.draft, "question": w.question,
                 "notes": [{"what": n.what, "day": n.day, "rest": n.rest} for n in w.notes]} for w in wishes.read()]
    return {"wishes": await asyncio.to_thread(make)}


@route("GET", "/api/v1/fixes", "Fixes Puck drafted to its own code, newest first. fits: a yes puts it in now (else its code "
                               "changed since, and it is checked again first). Approving one happens on the watch's "
                               "screen only, signed with its key: never here.")
async def fixes_list(request, who):
    def make() -> list[dict]:
        out, ready = [], {f.id for f in fixes.ready()}
        for f in reversed(fixes.all_fixes()):
            seen = f.for_watch()
            out.append({"id": f.id, "state": f.state, "fits": f.id in ready, "title": f.title, "heard": f.heard, "does": f.does,
                        "meant": f.meant, "said_on": f.day, "why": f.why, "changed": seen.get("changed"),
                        "checked": seen.get("checked"),
                        **{k: look.in_full(getattr(f, k)) for k in ("made", "decided", "shipped", "undone")}})
        return out
    return {"fixes": await asyncio.to_thread(make), "approve_on": "the watch"}


# ---- the bug list ----

@route("GET", "/api/v1/bugs", "What you reported going wrong with Puck, open ones first, and what became of each.")
async def bugs_list(request, who):
    def make() -> list[dict]:
        bugs.refresh()
        every = bugs.read()
        return [{"key": b.key, "text": b.text, "reported": b.said, "about": b.about, "done": b.done, "state": bugs.state(b),
                 "notes": [{"what": n.what, "day": n.day, "rest": n.rest} for n in b.notes]}
                for b in (*(b for b in every if not b.done), *(b for b in every[::-1] if b.done))]
    return {"bugs": await asyncio.to_thread(make)}


@route("POST", "/api/v1/bugs", "Report one: {text: what went wrong, should: what Puck should have done (may be left out)}.", writes=True)
async def bug_add(request, who):
    body = await _body(request)
    text, should = _text(body, "text", bugs.LONGEST), _text(body, "should", bugs.LONGEST) if body.get("should") else ""
    if len(await asyncio.to_thread(bugs.waiting)) >= bugs.MOST:
        raise Refused(409, f"the bug list is full: {bugs.MOST} bugs. Take some off first")
    bug, new = await asyncio.to_thread(bugs.add, text)
    if should:
        await asyncio.to_thread(bugs.note, bug, "Should", should)
    return {"key": bug.key, "new": new}


async def _its_bug(request):
    key = (await _body(request)).get("key")
    if (bug := await asyncio.to_thread(bugs.by_key, key if isinstance(key, str) else "")) is None:
        raise Refused(404, "no such bug on the list (any more)")
    return bug


@route("POST", "/api/v1/bugs/fixed", "Tick one off: {key}, as the list gives it.", writes=True)
async def bug_fixed(request, who):
    bug = await _its_bug(request)
    if not bug.done:
        await asyncio.to_thread(bugs.note, bug, "Fixed", bugs.BY_THEM)
    return {"done": True}


@route("POST", "/api/v1/bugs/remove", "Take one off the list: {key}.", writes=True)
async def bug_remove(request, who):
    if not await asyncio.to_thread(bugs.remove, await _its_bug(request)):
        raise Refused(404, "no such bug on the list (any more)")
    return {"removed": True}


# ---- the to-do list ----

@route("GET", "/api/v1/todo", "The to-do list, open and done.")
async def todo_list(request, who):
    return {"items": await asyncio.to_thread(todo.items)}


@route("POST", "/api/v1/todo", "Add to the to-do list: {text}. Once for each {id}, as a new entry.", writes=True)
async def todo_add(request, who):
    body = await _body(request)
    text = _text(body, "text", 500)

    async def add() -> dict:
        try:
            return {"open": await asyncio.to_thread(todo.add, text)}
        except ValueError:
            raise Refused(400, "text: something to do")
    return await _add_once(request, who, body, text, add)


@route("POST", "/api/v1/todo/done", "Cross an open item off: {text} (as listed).", writes=True)
async def todo_done(request, who):
    text = _text(await _body(request), "text", 500)
    if not await asyncio.to_thread(todo.complete, text):
        raise Refused(404, "no open item says that (any more)")
    return {"done": True}


@route("POST", "/api/v1/todo/remove", "Take an open item off the list: {text} (as listed).", writes=True)
async def todo_remove(request, who):
    text = _text(await _body(request), "text", 500)
    if not await asyncio.to_thread(todo.remove, text):
        raise Refused(404, "no open item says that (any more)")
    return {"removed": True}


# ---- the bench: what is growing, and what it was made on ----

def _a_culture(c: "cultures.Culture", today: date) -> dict:
    last = c.last()
    return {"name": c.name, "what": c.what, "medium": c.medium, "moved": c.moved,
            "days": c.days_since(today), "how_long": cultures.how_long(c.days_since(today)),
            "names": list(c.names), "extra": list(c.extra),
            "seen": [{"day": s.day, "said": s.said} for s in c.seen],
            "last": {"day": last.day, "said": last.said} if last else None}


def _a_recipe(r: "recipes.Recipe") -> dict:
    last = r.last()
    return {"name": r.name, "extra": list(r.extra), "last_day": last.day if last else "",
            "batches": [{"day": b.day, "volume": b.volume, "parts": list(b.parts), "gel": b.gel()}
                        for b in sorted(r.batches, key=lambda b: b.day, reverse=True)]}


@route("GET", "/api/v1/registers", "The bench registers: every culture and every medium, as the markdown beside the notebook holds them.")
async def bench_all(request, who):
    today = date.today()
    known, made = await asyncio.to_thread(cultures.all), await asyncio.to_thread(recipes.all)
    due = {c.name for c in cultures.due(today, known)}
    return {"today": today.isoformat(), "long_enough_ago": cultures.LONG_ENOUGH_AGO,
            "cultures": [{**_a_culture(c, today), "due": c.name in due} for c in known],
            "recipes": [_a_recipe(r) for r in made]}


@route("POST", "/api/v1/registers/forget", "Take one thing out of a register: {kind} culture|recipe, {name} as listed.", writes=True)
async def bench_forget(request, who):
    body = await _body(request)
    kind, name = _text(body, "kind", 20).lower(), _text(body, "name", 200)
    if kind not in ("culture", "recipe"):
        raise Refused(400, "kind: culture or recipe")
    gone = await asyncio.to_thread(cultures.forget if kind == "culture" else recipes.forget, name)
    if not gone:
        raise Refused(404, f"no {kind} of that name is in the register (any more)")
    return {"forgotten": name}


# ---- reminders, and what Puck has learned from the lab entries ----

@route("GET", "/api/v1/reminders", "The reminders: those waiting, soonest first, and the last ones told or cancelled.")
async def reminders_list(request, who):
    def make() -> dict:
        every = reminders.items()
        done = [r for r in every if r.done]
        return {"waiting": [_reminder(r) for r in sorted((r for r in every if not r.done), key=lambda r: r.at)],
                "done": [_reminder(r) for r in done[-20:][::-1]]}
    return await asyncio.to_thread(make)


def _reminder(r: reminders.Reminder) -> dict:
    return {"key": r.key, "text": r.text, "at": f"{r.at:%Y-%m-%dT%H:%M}", "set": r.day, "done": r.done}


@route("POST", "/api/v1/reminders", "A new reminder, as you would say it: {text: \"check the plates\", when: \"on Friday at "
                                    "ten\"}.", writes=True)
async def reminder_add(request, who):
    body = await _body(request)
    text, when = _text(body, "text", reminders.MOST_CHARS), _text(body, "when", 100)
    now = datetime.now()
    at = await asyncio.to_thread(reminders.its_time, when, now)
    if at is None or at.at is None or at.at <= now:
        raise Refused(400, "when: a day or a time ahead, as you would say it (\"tomorrow at nine\", \"on Friday\", \"in three days\")")
    r, new = await asyncio.to_thread(reminders.add, text, at.at, now)
    return {**_reminder(r), "new": new}


@route("POST", "/api/v1/reminders/cancel", "Cancel one that is waiting: {key}, as the list gives it.", writes=True)
async def reminder_cancel(request, who):
    key = (await _body(request)).get("key")
    r = next((r for r in await asyncio.to_thread(reminders.waiting) if r.key == key), None)
    if r is None or not await asyncio.to_thread(reminders.cancel, r):
        raise Refused(404, "no such reminder is waiting (any more)")
    return {"cancelled": True}


@route("GET", "/api/v1/usual", "What Puck has learned from your lab entries and your answers (usual.md): one line a thing.")
async def usual_list(request, who):
    known = await asyncio.to_thread(usual.known)
    return {"lines": [{"what": x.what, "value": x.value, "days": [*x.days]} for x in known.lines],
            "asks": known.asks, "writes": known.writes}


@route("POST", "/api/v1/usual/remove", "Have one of those lines forgotten: {what, value}, as listed.", writes=True)
async def usual_remove(request, who):
    body = await _body(request)
    if not await asyncio.to_thread(usual.drop, str(body.get("what")), str(body.get("value"))):
        raise Refused(404, "no such line (any more)")
    return {"removed": True}


# ---- logs and reports ----

@route("GET", "/api/v1/logs", "Puck's own log: ?day=YYYY-MM-DD (today), stream=server|nightly, level=INFO|WARNING|"
                              "ERROR (that and worse), q=words, limit=300 (at most 2000): the newest lines.")
async def logs(request, who):
    q = request.query
    day = _day(q["day"]) if q.get("day") else date.today()
    stream = q.get("stream", "server")
    if stream not in ("server", "nightly"):
        raise Refused(400, "stream: server or nightly")
    level = LEVELS.get(q.get("level", "DEBUG").upper())
    if level is None:
        raise Refused(400, "level: DEBUG, INFO, WARNING, ERROR or CRITICAL")
    try:
        limit = max(1, min(2000, int(q.get("limit", "300"))))
    except ValueError:
        raise Refused(400, "limit: a number")
    words = q.get("q", "").lower()

    def make() -> dict:
        lines = []
        for e in privlog.read_lines(day, stream=stream):
            m = _LINE.match(e["MESSAGE"])
            at, lvl, name, msg = m.groups() if m else ("", "INFO", "", e["MESSAGE"])
            if LEVELS.get(lvl, 20) < level or (words and words not in e["MESSAGE"].lower()):
                continue
            lines.append({"at": at, "level": lvl, "from": name, "message": msg[:4000], "turn": e.get("turn", "")})
        days = sorted({m[0] for p in privlog.LOG_DIR.glob("*.jsonl") if (m := _DAY.search(p.name))}, reverse=True)
        return {"day": f"{day:%Y-%m-%d}", "stream": stream, "matched": len(lines), "lines": lines[-limit:],
                "days": days[:60], "kept_days": privlog.keep_days()}
    return await asyncio.to_thread(make)


@route("GET", "/api/v1/reports", "The nightly review's reports (what Puck got wrong, day by day).")
async def reports(request, who):
    folder = notebook.NOTEBOOK_DIR / REPORTS
    names = await asyncio.to_thread(lambda: sorted((p.stem for p in folder.glob("*.md") if _DAY.fullmatch(p.stem)),
                                                   reverse=True))
    return {"days": names}


@route("GET", "/api/v1/reports/{day}", "One night's report, as markdown.")
async def report(request, who):
    day = _day(request.match_info["day"])
    path = notebook.NOTEBOOK_DIR / REPORTS / f"{day:%Y-%m-%d}.md"
    try:
        text = await asyncio.to_thread(path.read_text, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise Refused(404, "no report that day")
    return {"day": f"{day:%Y-%m-%d}", "markdown": text}


def _bench_dirs() -> list[Path]:
    root = config.SERVER_ROOT
    wanted = os.environ.get("PUCK_BENCH_DIR")
    return [Path(wanted)] if wanted else [root.parent / "bench" / "puckcoder" / "results",
                                          root / "bench" / "20261220-puckcoder" / "results"]


def _called(run: Path) -> str:
    """What a run of the benchmark says it is (its ABOUT: which model, and how it was asked), or else its folder's name."""
    try:
        return str(json.loads((run / "ABOUT").read_text())["label"])[:200]
    except (OSError, ValueError, KeyError, TypeError):
        return run.name


def _at_first(row: dict):
    """What came of a model's first try: it may have looked at what the test said then, and tried again."""
    tries = row.get("tries")
    return tries[0].get("outcome") if isinstance(tries, list) and tries and isinstance(tries[0], dict) else row["outcome"]


@route("GET", "/api/v1/bench", "The puckcoder benchmark: how many past fixes each model drafted right, by shape.")
async def bench(request, who):
    def make() -> list[dict]:
        out = []
        for results in _bench_dirs():
            if not results.is_dir():
                continue
            for run in sorted(p for p in results.iterdir() if p.is_dir() and p.name != "work"):
                rows = []
                for f in run.glob("*.json"):
                    try:
                        r = json.loads(f.read_text())
                    except (OSError, ValueError):
                        continue
                    if isinstance(r, dict) and r.get("outcome") and not str(r["outcome"]).startswith("void"):   # (void: nothing was there to mend)
                        rows.append(r)
                if not rows:
                    continue
                shapes: dict[str, list] = {}
                for r in rows:
                    shapes.setdefault(str(r.get("shape", "?")), []).append(r)
                outcomes: dict[str, int] = {}
                for r in rows:
                    outcomes[str(r.get("outcome"))] = outcomes.get(str(r.get("outcome")), 0) + 1
                out.append({"run": run.name, "called": _called(run), "tasks": len(rows), "fixed": sum(r.get("outcome") == "fixed" for r in rows),
                            "first": sum(_at_first(r) == "fixed" for r in rows), "outcomes": outcomes,
                            "shapes": [{"shape": s, "tasks": len(rs), "fixed": sum(r.get("outcome") == "fixed" for r in rs)}
                                       for s, rs in sorted(shapes.items())]})
            break
        return out
    return {"runs": await asyncio.to_thread(make)}


# Instrument readings (readings.py), the Chat tab (chat.py) and the rest: their routes join the ones above when they
# are imported, here, at the end.
from . import chat, exchanges, panels, readings, voice  # noqa: E402,F401
