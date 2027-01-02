"""An OT-2, a Prusa and an Elegoo that are nowhere but here, for the emergency stop (test_freeze.py): each does with a
pause, a "go on" and a stop what its published source says it does, the awkward parts first -- and each can be made as
bad a neighbour as a real network makes them.

They were written from the source of the versions the real ones run (halts.py says which), not from the driver: where
the two disagree, one of them has misread it.

`only_here()` goes around every test with one of these in it: a connection to any address that isn't this computer's
own is refused, loudly. The real machines are on the same network as whoever runs the tests, and one of them may be
eleven hours into a print.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hashlib
import ipaddress
import json
import math
import re
import socket
import time
import urllib.request
from unittest import mock

import aiohttp
from aiohttp import web

NEVER = math.inf


class NotHere(AssertionError):
    """A test was about to talk to something real."""


def _is_here(address) -> bool:
    if not isinstance(address, tuple):   # (a unix socket)
        return True
    host = str(address[0])
    if host in ("", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


# Addresses where a machine is switched off: a connection to one of them neither comes about nor fails
switched_off: set[str] = set()


@contextlib.contextmanager
def only_here():
    """Nobody but this computer can be reached. A list of what was tried, for the test to look at: what refuses may be
    caught by whoever tried it."""
    tried: list[str] = []
    real = {name: getattr(socket.socket, name) for name in ("connect", "connect_ex", "sendto")}
    loop_connect = asyncio.SelectorEventLoop.sock_connect

    def look(address) -> None:
        if not _is_here(address):
            tried.append(str(address))
            raise NotHere(f"a test wanted to reach {address}: only simulated machines here")

    def connect(self, address):
        look(address)
        return real["connect"](self, address)

    def connect_ex(self, address):
        look(address)
        return real["connect_ex"](self, address)

    def sendto(self, data, *args):
        look(args[-1])
        return real["sendto"](self, data, *args)

    async def sock_connect(self, sock, address):
        look(address)
        if f"{address[0]}:{address[1]}" in switched_off:
            await asyncio.sleep(3600)
        return await loop_connect(self, sock, address)
    with mock.patch.object(socket.socket, "connect", connect), mock.patch.object(socket.socket, "connect_ex", connect_ex), \
            mock.patch.object(socket.socket, "sendto", sendto), \
            mock.patch.object(asyncio.SelectorEventLoop, "sock_connect", sock_connect):
        yield tried


_came: contextvars.ContextVar[float] = contextvars.ContextVar("came")   # when what is in hand got here


class Machine:
    """What they have in common: where they are, what they were told and when, and what the network does to them."""

    def __init__(self) -> None:
        self.told: list[tuple[float, str, str]] = []    # (when, "pause" / "go on" / "stop", "taken" / "refused" / ...)
        self.came: list[float] = []                     # ...and when each of those had got here (late, delay)
        self.asked = 0                                  # how often it was asked how it is
        self.at_once = self.most_at_once = 0            # requests it had in hand
        self.answered: tuple[float, str] | None = None  # when it last said how it is, and how it really was at that moment
        # What the network, or the machine's own computer, does:
        self.delay = 0.0            # it takes this long to answer
        self.swallows = 0           # so many requests come to nothing, and get no answer
        self.swallows_all = False
        self.hangs_up = 0           # ...or are hung up on before anything is done
        self.loses: dict[str, int] = {}    # {"pause": 1}: done, and the answer is lost
        self.late: dict[str, float] = {}   # {"go on": 3.0}: what is told arrives only after so long
        self.broken = 0             # a status it answers everything with
        self.state, self.until, self.moving_since = "", NEVER, None
        self.moved: list[tuple[float, float]] = []      # when it was in motion: (from, to)
        self.ran_s, self.running_since = 0.0, None      # how long it has been at its job: not while it is paused
        self.began = self.warms_since = -NEVER          # when it last began to run, and to get ready for that
        self.runner: web.AppRunner | None = None
        self.address = ""

    async def open(self):
        app = web.Application(middlewares=[self._network])
        self._routes(app)
        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=0.1, handler_cancellation=True)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.address = "127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
        return self

    async def close(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    def switch_off(self) -> None:
        switched_off.add(self.address)

    def switch_on(self) -> None:
        switched_off.discard(self.address)

    @web.middleware
    async def _network(self, request, handler):
        self.at_once += 1
        self.most_at_once = max(self.most_at_once, self.at_once)
        _came.set(time.monotonic())
        try:
            if self.swallows_all or self.swallows > 0:
                self.swallows -= 1
                await asyncio.sleep(3600)
            if self.hangs_up > 0:
                self.hangs_up -= 1
                request.transport.close()
                raise ConnectionResetError
            if request.method == "GET":
                return await self._handled(request, handler)
            # (what has arrived is done, whether whoever sent it still waits for the answer or has hung up)
            await request.read()
            doing = asyncio.ensure_future(self._handled(request, handler))
            doing.add_done_callback(lambda t: t.cancelled() or t.exception())
            return await asyncio.shield(doing)
        finally:
            self.at_once -= 1

    async def _handled(self, request, handler):
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.broken:
            return web.json_response({"errors": [{"detail": "broken"}]}, status=self.broken)
        return await handler(request)

    def _says(self) -> None:
        """It says how it is, now (and not that it wants a password first)."""
        self.answered = time.monotonic(), self.now()

    async def _tell(self, what: str, do) -> bool | None:
        """What it is told: taken or not. None: nobody will hear which."""
        def now() -> bool | str:
            self.now()
            taken = do()
            self.told.append((time.monotonic(), what, taken if isinstance(taken, str) else "taken" if taken else "refused"))
            self.came.append(_came.get())
            self.now()
            return taken

        async def later() -> bool | str:
            await asyncio.sleep(self.late[what])
            return now()
        # (late: it gets there, whether whoever sent it still waits or not)
        taken = await asyncio.shield(asyncio.ensure_future(later())) if self.late.get(what) else now()
        if self.loses.get(what, 0) > 0:
            self.loses[what] -= 1
            return None
        return taken is not False

    def said(self, what: str = "") -> list[str]:
        """What it was told, in order: ["pause", "go on"]. Of one kind: how each was answered."""
        return [w for _, w, _ in self.told] if not what else [how for _, w, how in self.told if w == what]

    # ---- time goes by ----

    def now(self) -> str:
        """The state it is in by now."""
        while self.until <= time.monotonic():
            at = self.until
            self.until = NEVER
            self._next(at)
        return self.state

    def _to(self, state: str, for_s: float = NEVER, at: float | None = None) -> None:
        at = time.monotonic() if at is None else at
        self.state, self.until = state, at + for_s
        if self.running_since is not None:
            self.ran_s, self.running_since = self.ran_s + at - self.running_since, None
        if state in ("running", "printing"):
            self.running_since = self.began = at
        moves = state in self.MOVES
        if moves and self.moving_since is None:
            self.moving_since = at
        elif not moves and self.moving_since is not None:
            self.moved.append((self.moving_since, at))
            self.moving_since = None

    @property
    def moving(self) -> bool:
        self.now()
        return self.moving_since is not None

    @property
    def at_it_s(self) -> float:
        self.now()
        return self.ran_s + (time.monotonic() - self.running_since if self.running_since is not None else 0.0)

    def went_on(self) -> bool:
        """Has it got ready and then begun? (Puck may have paused it again since: it does so within moments. So nobody is to wait until they see it
        at it.)"""
        self.now()
        return self.began > self.warms_since > -NEVER

    def stood_at(self) -> float | None:
        """When it last came to stand still."""
        self.now()
        return self.moved[-1][1] if self.moved and self.moving_since is None else None

    MOVES: tuple[str, ...] = ()

    def _routes(self, app) -> None:
        raise NotImplementedError

    def _next(self, at: float) -> None:
        raise NotImplementedError


def _lost(request):
    if request.transport is not None:   # (whoever asked may have hung up already)
        request.transport.close()
    raise ConnectionResetError


class Robot(Machine):
    """An OT-2, robot server 26.6.0. A pause: the queue stops at once and says "paused", the arm ends the move it is in.
    A stop: the motors halt, then it homes and drops its tip."""

    MOVES = ("running", "pausing", "homing", "in the app's hands")

    def __init__(self, run: str = "", protocol: str = "Plaque assay", move_s: float = 1.5, home_s: float = 12.0) -> None:
        super().__init__()
        self.move_s, self.home_s, self.protocol = move_s, home_s, protocol
        self.runs: list[str] = []         # the ids, newest last
        self.finished = ""                # "succeeded", "failed": what its last run came to
        self.current = False
        self.maintenance = False
        self.busy_s = 0.0                 # one big question, and every answer after it waits (2026-12-25: 8 s)
        self.actions: list[str] = []      # what its run was told and has taken, whoever told it
        self._to("idle")
        if run:
            self.start(run)

    def start(self, run: str) -> None:
        """Somebody starts a run on it, from the Opentrons app."""
        self.runs.append(run)
        self.current, self.finished, self.actions = True, "", ["play"]
        self._to("running")

    def ends(self, how: str = "succeeded") -> None:
        self.finished = how
        self._to("over")

    def goes(self, state: str) -> None:
        """"door", "recovery", "loaded" (a run that was made and not started). Or by hand, in the app: "paused", "running"."""
        if state in ("paused", "running"):
            self.actions.append("pause" if state == "paused" else "play")
        self._to(state)

    def its_protocol_pauses(self) -> None:
        """"Put the next plate in." (No action: the protocol says so itself.)"""
        self._to("paused")

    def _next(self, at: float) -> None:
        if self.state == "pausing":
            self._to("paused", at=at)
        elif self.state == "homing":
            self.finished = "stopped"
            self._to("over", at=at)

    @property
    def status(self) -> str:
        return {"pausing": "paused", "homing": "stop-requested", "door": "blocked-by-open-door",
                "recovery": "awaiting-recovery", "loaded": "idle", "over": self.finished}.get(self.now(), self.state)

    def _routes(self, app) -> None:
        app.router.add_get("/runs", self._runs)
        app.router.add_get("/maintenance_runs/current_run", self._maintenance)
        app.router.add_get("/protocols/{id}", self._protocol)
        app.router.add_post("/runs/{id}/actions", self._actions)

    @staticmethod
    def _versioned(request) -> None:
        if not request.headers.get("Opentrons-Version"):
            raise web.HTTPUnprocessableEntity(text=json.dumps({"errors": [{"id": "HeaderMissing"}]}))

    async def _runs(self, request):
        self._versioned(request)
        self._says()
        self.asked += 1
        if request.query.get("pageLength") != "1":
            raise AssertionError("a big question, to a robot that may be moving")
        here = [{"id": run, "status": self.status if last else "stopped", "current": self.current and last,
                 "protocolId": "p1", "actions": [{"id": f"a{n}", "actionType": what} for n, what in enumerate(self.actions)]}
                for run in self.runs[-1:] for last in [True]]
        links = {"current": {"href": f"/runs/{self.runs[-1]}"}} if self.runs and self.current else {"current": None}
        return web.json_response({"data": here, "links": links, "meta": {"cursor": 0, "totalLength": len(self.runs)}})

    async def _maintenance(self, request):
        self._versioned(request)
        if self.maintenance:
            return web.json_response({"data": {"id": "m1", "status": "running", "current": True}})
        return web.json_response({"errors": [{"id": "NoCurrentRunFound"}]}, status=404)

    async def _protocol(self, request):
        return web.json_response({"data": {"id": "p1", "files": [{"name": "plaque_v3.py", "role": "main"}],
                                           "metadata": {"protocolName": self.protocol} if self.protocol else {}}})

    async def _actions(self, request):
        self._versioned(request)
        what = (await request.json())["data"]["actionType"]
        if request.match_info["id"] not in self.runs:
            return web.json_response({"errors": [{"id": "RunNotFound"}]}, status=404)
        said = {"pause": "pause", "play": "go on", "stop": "stop"}[what]
        def do() -> bool | str:
            if taken := self._do(what, request.match_info["id"]):
                self.actions.append(what)
            return taken
        taken = await self._tell(said, do)
        if taken is None:
            _lost(request)
        return web.json_response({"data": {"id": "a1", "actionType": what}} if taken else
                                 {"errors": [{"id": "RunActionNotAllowed"}]}, status=201 if taken else 409)

    def _do(self, what: str, run: str) -> bool | str:
        if run != self.runs[-1] or not self.current:
            return False
        if what == "pause" and self.state == "running":
            self._to("pausing", self.move_s)
            return True
        if what == "play" and self.state in ("paused", "pausing", "loaded"):
            started = self.state == "loaded"
            self._to("running")
            return "STARTED" if started else True
        if what == "stop" and self.state in ("running", "pausing", "paused", "door", "recovery", "loaded"):
            self._to("homing", self.home_s)
            return True
        return False


class Prusa(Machine):
    """An MK4S, firmware 6.5.7, behind PrusaLink. What it reports isn't what it does: PRINTING also while it aborts,
    PAUSED also while it pauses and while it warms up to go on, IDLE while it gets a print ready. And what it takes
    (204) it doesn't always do: Marlin looks at the wish only in some of its states."""

    MOVES = ("printing", "crash", "pausing", "unparking", "finishing", "aborting")
    _SAYS = {"idle": "IDLE", "preparing": "IDLE", "printing": "PRINTING", "crash": "BUSY", "pausing": "PAUSED",
             "paused": "PAUSED", "warming": "PAUSED", "unparking": "PAUSED", "finishing": "PRINTING",
             "finished": "FINISHED", "aborting": "PRINTING", "stopped": "STOPPED", "attention": "ATTENTION",
             "menu": "BUSY"}

    def __init__(self, job: str = "", pause_s: float = 2.0, warm_s: float = 20.0, abort_s: float = 6.0,
                 password: str = "pw") -> None:
        super().__init__()
        self.pause_s, self.warm_s, self.abort_s, self.password = pause_s, warm_s, abort_s, password
        self.command_until = 0.0          # the G-code it is in lasts until then: a bed being probed
        self.goes_on_later = False        # told to go on while it was still pausing
        self.id, self.name, self.percent, self.printing_s = 0, "", 41, 4090
        self.cools_s = 1e9                # in a pause of so long it lets its nozzle cool down (and heats it to go on)
        self.paused_at, self.cold = 0.0, False
        self.nonces: dict[str, int] = {}  # -> how many requests it is still good for
        self.good_for = 50
        self.turned_away = 0
        self._to("idle")
        if job:
            self.start(job)

    def start(self, job: str, after_s: float = 0.0) -> None:
        """Somebody starts a print, at its screen."""
        self.id, self.name, self.goes_on_later = self.id + 1 if self.id else 7, job, False
        if after_s:
            self._to("preparing", after_s)
        else:
            self._to("printing")

    def probes_its_bed(self, for_s: float) -> None:
        self.command_until = time.monotonic() + for_s

    def crashes(self, for_s: float) -> None:
        self._to("crash", for_s)

    def goes(self, state: str) -> None:
        if state in ("idle", "menu"):
            self.id_was, self.name = self.id, ""
        if state == "warming":   # (Resume, at its own screen)
            self._warm_up()
        else:
            self._to(state)

    def _to(self, state: str, for_s: float = NEVER, at: float | None = None) -> None:
        if state == "paused":
            self.paused_at = time.monotonic() if at is None else at
        super()._to(state, for_s, at)

    def _warm_up(self, at: float | None = None) -> None:
        self.warms_since = time.monotonic() if at is None else at
        self.cold = self.warms_since - self.paused_at >= self.cools_s
        self._to("warming", self.warm_s, at=at)

    @property
    def nozzle(self) -> tuple[float, float]:
        """How hot it is, and is to be. In a long pause it is let cool down, and to go on heated up again."""
        if self.now() == "paused" and time.monotonic() - self.paused_at >= self.cools_s:
            return 60.0, 0.0
        if self.state == "warming" and self.cold:
            return 215.0 - 150.0 * (self.until - time.monotonic()) / self.warm_s, 215.0
        return 214.8, 215.0

    def _next(self, at: float) -> None:
        if self.state in ("preparing", "crash", "unparking"):
            self._to("printing", at=at)
        elif self.state == "pausing":
            self._to("paused", at=at)
            if self.goes_on_later:
                self.goes_on_later = False
                self._warm_up(at)
        elif self.state == "warming":
            self._to("unparking", 3.0, at=at)
        elif self.state == "aborting":
            self._to("stopped", at=at)
        elif self.state == "finishing":
            self._to("finished", at=at)

    def _routes(self, app) -> None:
        app.router.add_get("/api/v1/status", self._status)
        app.router.add_get("/api/v1/job", self._job)
        app.router.add_put("/api/v1/job/{id}/{what}", self._order)
        app.router.add_delete("/api/v1/job/{id}", self._order)

    @property
    def has_job(self) -> bool:
        return self.now() not in ("idle", "menu", "preparing")

    def _let_in(self, request) -> None:
        """HTTP Digest without qop, a nonce good for more than one request, `stale` for one that no longer is."""
        given = request.headers.get("Authorization", "")
        stale = False
        if given.startswith("Digest "):
            f = urllib.request.parse_keqv_list(urllib.request.parse_http_list(given[7:]))
            md5 = lambda text: hashlib.md5(text.encode()).hexdigest()  # noqa: E731
            right = md5(f"{md5(f'maker:Printer API:{self.password}')}:{f['nonce']}:{md5(f'{request.method}:{request.path}')}")
            if f["response"] == right and f["uri"] == request.path:
                if self.nonces.get(f["nonce"], 0) > 0:
                    self.nonces[f["nonce"]] -= 1
                    return
                stale = True
        self.turned_away += 1
        new = f"{len(self.nonces):08x}{int(time.time()):08x}"
        self.nonces[new] = self.good_for
        raise web.HTTPUnauthorized(headers={"WWW-Authenticate": f'Digest realm="Printer API", nonce="{new}", '
                                                                f'stale="{str(stale).lower()}"'})

    async def _status(self, request):
        self._let_in(request)
        self._says()
        self.asked += 1
        job = {"job": {"id": self.id, "progress": self.percent, "time_remaining": 600,
                       "time_printing": int(self.printing_s + self.at_it_s)}} if self.has_job else {}
        hot, wanted = self.nozzle
        return web.json_response({"storage": {"path": "/usb/"}, **job, "printer": {
            "state": self._SAYS[self.now()], "temp_nozzle": round(hot, 1), "target_nozzle": wanted}})

    async def _job(self, request):
        self._let_in(request)
        if not self.has_job:
            return web.Response(status=204)
        return web.json_response({"id": self.id, "state": self._SAYS[self.now()], "progress": self.percent,
                                  "file": {"name": "CABLEC~1.BGC", "display_name": self.name + ".bgcode"}})

    async def _order(self, request):
        self._let_in(request)
        if not re.fullmatch(r"\d+", request.match_info["id"]):
            return web.Response(status=400)
        what = request.match_info.get("what", "")
        what = {"pause": "pause", "resume": "go on", "": "stop"}[what]
        if not self.has_job or int(request.match_info["id"]) != self.id:
            return web.Response(status=404)
        taken = await self._tell(what, lambda: self._do(what))
        if taken is None:
            _lost(request)
        return web.Response(status=204 if taken else 409)

    def _do(self, what: str) -> bool | str:
        says, now = self._SAYS[self.state], time.monotonic()
        if what == "pause":
            if says != "PRINTING":
                return False
            if self.state not in ("printing",):   # (it aborts, or finishes: 204, and nothing comes of it)
                return "ignored"
            self.goes_on_later = False
            self._to("pausing", max(self.pause_s, self.command_until - now + self.pause_s))
            return True
        if what == "go on":
            if says != "PAUSED":
                return False
            if self.state == "pausing":
                self.goes_on_later = True
                return "remembered"
            if self.state != "paused":
                return "ignored"
            self._warm_up()
            return True
        if says not in ("PRINTING", "PAUSED", "ATTENTION"):
            return False
        if self.state in ("pausing", "unparking", "aborting", "finishing"):
            return "ignored"
        self._to("aborting", self.abort_s)
        return True


class Resin(Machine):
    """An Elegoo Saturn 4 Ultra 16K, firmware V1.5.7: SDCP 3 over a websocket, no sign-in, and no job named in what it
    is told."""

    MOVES = ("printing", "pausing", "stopping")
    _PRINT = {"idle": 0, "printing": 3, "pausing": 5, "paused": 6, "stopping": 7, "stopped": 8, "finished": 9,
              "checking": 10, "test": 0}

    def __init__(self, job: str = "", pause_s: float = 4.0, stop_s: float = 5.0) -> None:
        super().__init__()
        self.pause_s, self.stop_s, self.board = pause_s, stop_s, "abcd1234"
        self.id, self.name, self.layer = "", "", 412
        self.refuses: dict[int, int] = {}       # {129: 1}: "busy", for this command
        self.chats = 0                          # it also says how it is by itself, in between
        self._to("idle")
        if job:
            self.start(job)

    def start(self, job: str, checks_s: float = 0.0) -> None:
        self.id, self.name = f"task-{len(self.moved) + 1}-{job}", job
        if checks_s:
            self._to("checking", checks_s)
        else:
            self._to("printing")

    def goes(self, state: str) -> None:
        self._to(state)

    def _next(self, at: float) -> None:
        self._to({"checking": "printing", "pausing": "paused", "stopping": "stopped"}[self.state], at=at)

    def _routes(self, app) -> None:
        app.router.add_get("/websocket", self._socket)

    def _how(self) -> dict:
        self._says()
        on = self.state in ("printing", "pausing", "paused", "stopping", "checking")
        return {"Status": {"CurrentStatus": [4 if self.state == "test" else 1 if on else 0], "TempOfUVLED": 30,
                           "PrintInfo": {"Status": self._PRINT[self.state], "CurrentLayer": self.layer + int(self.at_it_s / 9) if self.id else 0,
                                         "TotalLayer": 1000 if self.id else 0, "Filename": f"/local/{self.name}.ctb" if self.name else "",
                                         "TaskId": self.id}},
                "MainboardID": self.board, "TimeStamp": int(time.time()), "Topic": f"sdcp/status/{self.board}"}

    async def _socket(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            _came.set(time.monotonic())
            if msg.data == "ping":
                await ws.send_str("pong")
                continue
            asked = json.loads(msg.data)
            data = asked["Data"]
            cmd, ack = data["Cmd"], 0
            if asked["Topic"] != f"sdcp/request/{data['MainboardID']}":
                raise AssertionError(asked)
            if self.delay:
                await asyncio.sleep(self.delay)
            for _ in range(self.chats):
                await ws.send_str(json.dumps(self._how()))
            if cmd == 0:
                self.asked += 1
            else:
                what = {129: "pause", 130: "stop", 131: "go on"}[cmd]
                taken = await self._tell(what, lambda: self._do(what, cmd))
                if taken is None:
                    request.transport.close()
                    break
                ack = 0 if taken else 1
            await ws.send_str(json.dumps({"Id": asked["Id"], "Topic": f"sdcp/response/{self.board}", "Data": {
                "Cmd": cmd, "Data": {"Ack": ack}, "RequestID": data["RequestID"], "MainboardID": self.board,
                "TimeStamp": int(time.time())}}))
            await ws.send_str(json.dumps(self._how()))
        return ws

    def _do(self, what: str, cmd: int) -> bool | str:
        if self.refuses.get(cmd, 0) > 0:
            self.refuses[cmd] -= 1
            return False
        if what == "pause" and self.state == "printing":
            self._to("pausing", self.pause_s)
            return True
        if what == "go on" and self.state == "paused":
            self._to("printing")
            return True
        if what == "stop" and self.state in ("printing", "paused", "pausing"):
            self._to("stopping", self.stop_s)
            return True
        return False
