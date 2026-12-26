"""What the emergency stop says to a machine (freeze.py): how are you doing, and then pause, go on, or stop.

One line (Line) is one go at one machine: it is opened, asked how it is, told one thing at most, and closed. It decides
nothing. It says in one of seven words that all of them share what the machine says of itself (Seen.how), and whether what
it was told was taken. Whether that did anything only the next look says: a Prusa answers 204 to a stop it then ignores.

All of it is on the event loop and none of it in a thread, so that a go which hangs can be dropped, or have another one
beside it (freeze.HEDGE_S). Requests are the smallest the machine has: an OT-2's web server and its motion share one
processor, and one big question held up every answer after it for eight seconds (2026-12-25).

What each does was read in the published source of the versions the machines run (2026-12-25), not tried on them:

- **OT-2** (robot server 26.6.0): a pause lets the move it is in come to its end and holds before the next, plunger
  moves too; "paused" is what it says from the moment it has been told. A stop halts the motors in the middle of a move,
  and then the robot homes by itself, over the trash first if it holds a tip. Both only while a run is on: what somebody
  moves by hand from the Opentrons app (a maintenance run) can't be paused or stopped from outside.
- **Prusa MK4S** (firmware 6.5.7, PrusaLink): a pause lets the moves already planned come to an end, then lifts and
  parks -- and the command it is in, so a bed being probed is probed to the end. It says PAUSED as soon as it begins to
  pause, and still while it gets ready to go on: after a long pause it heats its nozzle up first, and takes no pause
  until it moves. A stop halts at once -- but not while it is pausing: then it is taken (204) and nothing comes of it, so
  it is said again until the printer says STOPPED. While it stops it says PRINTING.
- **Elegoo** (firmware V1.5.7, SDCP 3): a pause and a stop are taken, with the lift or the descent brought to an end.

A kind of machine of your own is held the same way: a Line for it, and `halts` in its record (kinds.py, PUCKIFY.md).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import struct
import time
import uuid
from dataclasses import dataclass

import aiohttp

from . import Machine
from .instruments import _stale, digest_header

log = logging.getLogger(__name__)

CONNECT_S = 2.0          # a machine on the same network that is there at all answers in milliseconds
ANSWER_S = 8.0           # ...and one that is slow is still waited for, with other goes beside this one
MOST_BYTES = 2_000_000

# How a machine is doing, as far as the emergency stop cares
RUNS = "runs"            # at work: a pause is what it takes
BUSY = "busy"            # at work with something that comes before or between: it may not take a pause yet
PAUSING = "pausing"      # on its way to standing still (only some tell)
STILL = "still"          # its job isn't over, and it stands
ENDING = "ending"        # its job is over, or being stopped, and it may still move
NOTHING = "nothing"      # no job
THEIRS = "theirs"        # moved by somebody at its screen, or from its own app: out of Puck's hands


@dataclass(frozen=True)
class Seen:
    """What a machine says it is doing."""
    how: str
    job: str = ""               # its job's own id, there
    name: str = ""              # ...and what that is called, where it was asked for
    percent: int | None = None
    waits: bool = False         # it stands because it wants somebody: Puck can't have it go on
    levels_s: float = 0.0       # it may be levelling its bed for so long yet, and a pause waits for the end of that
    mark: float | None = None   # how far its job has got, by its own measure: that grows only while it runs (Line.SLACK)
    at_it_s: float | None = None    # ...and how long it has been at it, in seconds, for one that says so
    warms: bool = False         # it says that it is paused, and heats up to go on: no pause is taken before it moves
    says: str = ""              # its own word for it


class Odd(Exception):
    """It answered, and there is nothing to be made of that. words: what is wrong, after its name."""

    def __init__(self, words: str) -> None:
        super().__init__(words)
        self.words = words


class Line:
    """One go at one machine. `async with` it."""

    # It says that it is paused as soon as it has been told, and may be in motion this long after that: until the move
    # it is in is over. 0: it says so when it stands.
    ENDS_ITS_MOVE_S = 0.0
    # As much as Seen.mark may still grow: from the moment it is told to pause until it stands, and once it does. More than
    # that, and somebody has had it go on since: who paused it after that had a reason of their own.
    SLACK = (0.0, 0.0)
    # Let go on, it says for a while yet that it is paused, and then it moves: so long after it was told, or was last seen
    # to heat up. 0: it says so at once.
    GETS_READY_S = 0.0
    # Told to stop, it goes home by itself, and takes as long as this for it: whoever is at it has to keep clear, and it may
    # be too busy to answer. 0: it stays where it is.
    HOMES_S = 0.0

    def __init__(self, m: Machine, key: dict) -> None:
        self.m, self.key = m, key

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_) -> None:
        pass

    async def look(self, more: bool = False) -> Seen:
        """How it is doing. more: with what its job is called, if that takes another request."""
        raise NotImplementedError

    async def tell(self, what: str, seen: Seen) -> bool:
        """"pause", "go on" or "stop", to the job that was seen. Was it taken?"""
        raise NotImplementedError


def _now_or_never(sock, on: bool = True) -> None:
    """What is sent on this isn't delivered any more once it is closed. Else the computer goes on trying by itself, for a
    hundred seconds: a "go on" that was given up long ago got there when the Wi-Fi was back."""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", on, 0))


class _Http(Line):
    """A machine with a web server: a connection for each request, so that none waits behind another."""

    PORT = 80
    HEADERS: dict[str, str] = {}
    _going_on = False       # it is being told to go on: now or never

    async def __aenter__(self):
        address = self.m.address if ":" in self.m.address or self.PORT == 80 else f"{self.m.address}:{self.PORT}"
        self.base = f"http://{address}"
        self.session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=ANSWER_S, sock_connect=CONNECT_S), cookie_jar=aiohttp.DummyCookieJar(),
            connector=aiohttp.TCPConnector(force_close=True, socket_factory=self._socket), headers=self.HEADERS)
        # (when a connection breaks behind a PUT, aiohttp sends that once more by itself: a second "go on" that nobody knew
        # of, and a pause that was refused because it had been taken)
        self.session._retry_connection = False
        return self

    def _socket(self, info) -> socket.socket:
        self._sock = socket.socket(*info[:3])
        if self._going_on:
            _now_or_never(self._sock)
        return self._sock

    async def __aexit__(self, *_) -> None:
        await self.session.close()

    async def _ask(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        """(status, decoded JSON or None, its headers). Never follows a redirect (instruments._NoRedirect)."""
        async with self.session.request(method, self.base + path, json=body, headers=headers,
                                        allow_redirects=False) as r:
            raw = bytearray()
            async for part in r.content.iter_any():
                raw += part
                if len(raw) > MOST_BYTES:
                    raise Odd("answers with far too much")
            if self._going_on:
                _now_or_never(self._sock, False)   # (it has answered: goodbye as usual)
        try:
            return r.status, json.loads(raw) if raw else None, r.headers
        except ValueError:
            return r.status, None, r.headers


# ---- Opentrons OT-2 ----

class OT2(_Http):
    PORT, HEADERS = 31950, {"Opentrons-Version": "3"}
    ENDS_ITS_MOVE_S = 10.0      # (a slow mix is the longest)
    HOMES_S = 20.0
    SLACK = (1, 0)              # (its mark is the number of times it was told anything: the pause itself is one)
    _HOW = {"running": RUNS, "paused": STILL, "blocked-by-open-door": STILL, "awaiting-recovery": STILL,
            "awaiting-recovery-paused": STILL, "awaiting-recovery-blocked-by-open-door": STILL,
            "finishing": ENDING, "stop-requested": ENDING,
            "idle": NOTHING, "stopped": NOTHING, "failed": NOTHING, "succeeded": NOTHING}
    _ACTION = {"pause": "pause", "go on": "play", "stop": "stop"}

    async def look(self, more: bool = False) -> Seen:
        # (the newest run is the current one, if any is: a new one can't be made before the last is over)
        status, got, _ = await self._ask("GET", "/runs?pageLength=1")
        runs = got.get("data") if isinstance(got, dict) else None
        if status != 200 or not isinstance(runs, list):
            raise Odd(f"answers with an error ({status})")
        run = runs[-1] if runs and isinstance(runs[-1], dict) else {}
        says = str(run.get("status") or "")
        # (a word it has learned since is taken for running: told to pause for nothing is better than left running)
        how = self._HOW.get(says, RUNS) if run.get("current") else NOTHING
        if how == NOTHING:
            status, _, _ = await self._ask("GET", "/maintenance_runs/current_run")
            return Seen(THEIRS, says="a maintenance run") if status == 200 else Seen(NOTHING, says=says)
        told = run.get("actions")
        return Seen(how, str(run.get("id") or ""), await self._name(run) if more else "",
                    waits=how == STILL and says != "paused", says=says, mark=len(told) if isinstance(told, list) else None)

    async def _name(self, run: dict) -> str:
        if not (protocol := run.get("protocolId")):
            return ""
        _, got, _ = await self._ask("GET", f"/protocols/{protocol}")
        data = got.get("data") if isinstance(got, dict) else None
        data = data if isinstance(data, dict) else {}
        files = data.get("files") or [{}]
        return str((data.get("metadata") or {}).get("protocolName") or files[0].get("name") or "")[:60]

    async def tell(self, what: str, seen: Seen) -> bool:
        self._going_on = what == "go on"
        status, _, _ = await self._ask("POST", f"/runs/{seen.job}/actions", {"data": {"actionType": self._ACTION[what]}})
        if status not in (201, 404, 409):   # (404, 409: no longer its run, or nothing to pause: the next look says which)
            raise Odd(f"answers with an error ({status})")
        return status == 201


# ---- Prusa (PrusaLink) ----

_challenges: dict[str, str] = {}   # address -> the last number it gave to sign with. It takes one more than once, for a while


class Prusa(_Http):
    ENDS_ITS_MOVE_S = 8.0       # the moves it has planned, then up and to the side
    LEVELS_S = 600.0            # ...but so long into a print it may still be heating up and probing its bed
    SLACK = (10.0, 1.0)         # (its mark is how long it has been printing, in seconds: that stands still in a pause)
    WARMS_BY = 10.0             # so many degrees below what it is to be: a nozzle that was let cool down, and is heated again
    GETS_READY_S = 45.0         # (the last of those degrees, and back over the print)
    _HOW = {"PRINTING": RUNS, "BUSY": BUSY, "PAUSED": STILL, "ATTENTION": STILL,
            "IDLE": NOTHING, "READY": NOTHING, "FINISHED": NOTHING, "STOPPED": NOTHING, "ERROR": NOTHING}
    _SAID = {"pause": ("PUT", "/pause"), "go on": ("PUT", "/resume"), "stop": ("DELETE", "")}

    async def _signed(self, method: str, path: str):
        """One request, signed in: at most asked for a number first, and once more for a newer one."""
        for asked in range(3):
            challenge, headers = _challenges.get(self.m.address, ""), {}
            if challenge:
                headers["Authorization"] = digest_header(method, path, self.key.get("user", "maker"),
                                                         self.key.get("password", ""), challenge)
            status, got, answered = await self._ask(method, path, headers=headers)
            if status != 401:
                return status, got
            new = next((c for c in answered.getall("WWW-Authenticate", []) if c.lower().startswith("digest ")), "")
            _challenges[self.m.address] = new
            if not new or challenge and asked and not _stale(new):
                break
        _challenges.pop(self.m.address, None)
        raise Odd("turned my password away")

    async def look(self, more: bool = False) -> Seen:
        status, got = await self._signed("GET", "/api/v1/status")
        printer = got.get("printer") if isinstance(got, dict) else None
        says = str(printer.get("state") or "") if isinstance(printer, dict) else ""
        if status != 200 or not says:
            raise Odd(f"answers with an error ({status})")
        job = got.get("job") if isinstance(got.get("job"), dict) else {}
        mine, done = str(job.get("id") or ""), job.get("progress")
        how = self._HOW.get(says, RUNS)
        if not mine and how != NOTHING:   # (somebody loads filament, or calibrates it. One that only asks something
            how = NOTHING if how == STILL else THEIRS   # at its screen stands still, and has no print to lose)
        name = ""
        if more and mine:
            _, about = await self._signed("GET", "/api/v1/job")
            file = about.get("file") if isinstance(about, dict) else None
            if isinstance(file, dict):
                name = str(file.get("display_name") or file.get("name") or "").rsplit(".", 1)[0][:60]
        at_it = job.get("time_printing") if mine and isinstance(job.get("time_printing"), (int, float)) else None
        levels = self.LEVELS_S - at_it if at_it is not None else 0.0
        # (in a pause that lasts, it lets the nozzle cool down: what it is to be is 0 then, and set again only to go on)
        warms = says == "PAUSED" and any(self._below(printer.get(f"temp_{part}"), printer.get(f"target_{part}")) for part in ("nozzle", "bed"))
        return Seen(how, mine, name, int(done) if isinstance(done, (int, float)) else None,
                    waits=how == STILL and says != "PAUSED", says=says, levels_s=max(0.0, levels), mark=at_it, at_it_s=at_it, warms=warms)

    def _below(self, is_now, is_to_be) -> bool:
        return isinstance(is_now, (int, float)) and isinstance(is_to_be, (int, float)) and is_now < is_to_be - self.WARMS_BY

    async def tell(self, what: str, seen: Seen) -> bool:
        method, end = self._SAID[what]
        self._going_on = what == "go on"
        status, _ = await self._signed(method, f"/api/v1/job/{int(seen.job)}{end}")
        if status not in (200, 204, 404, 409):
            raise Odd(f"answers with an error ({status})")
        return status in (200, 204)


# ---- Elegoo resin printer (SDCP 3) ----

class Elegoo(Line):
    SLACK = (1, 0)              # (its mark is the layer it is at)
    _HOW = {1: RUNS, 2: RUNS, 3: RUNS, 4: RUNS, 5: PAUSING, 6: STILL, 7: ENDING, 10: BUSY}
    _SAYS = {0: "idle", 1: "homing", 2: "going down", 3: "exposing", 4: "lifting", 5: "pausing", 6: "paused",
             7: "stopping", 8: "stopped", 9: "finished", 10: "checking its file"}
    _CMD = {"pause": 129, "stop": 130, "go on": 131}

    async def __aenter__(self):
        host, _, port = self.m.address.partition(":")
        self.board = str(self.m.extra.get("mainboard", ""))
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=ANSWER_S, sock_connect=CONNECT_S))
        try:
            async with asyncio.timeout(ANSWER_S):
                self.ws = await self.session.ws_connect(f"ws://{host}:{port or 3030}/websocket", max_msg_size=1_000_000)
        except BaseException:
            await self.session.close()
            raise
        return self

    async def __aexit__(self, *_) -> None:
        """Hung up in the background: saying goodbye may take a slow printer seconds, and somebody waits for the answer."""
        async def bye() -> None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.ws.close(), CONNECT_S)
            await self.session.close()
        task = asyncio.create_task(bye())
        _leaving.add(task)
        task.add_done_callback(_leaving.discard)

    async def _say(self, cmd: int, until) -> dict:
        """One request, and the first message that `until` takes."""
        mine = uuid.uuid4().hex
        await self.ws.send_str(json.dumps({
            "Id": str(self.m.extra.get("brand_id", "")),
            "Data": {"Cmd": cmd, "Data": {}, "RequestID": mine, "MainboardID": self.board,
                     "TimeStamp": int(time.time()), "From": 0},
            "Topic": f"sdcp/request/{self.board}"}))
        async with asyncio.timeout(ANSWER_S):
            while True:
                msg = await self.ws.receive()
                if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.ERROR):
                    raise ConnectionError("the printer hung up")
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    said = json.loads(msg.data)
                except ValueError:   # ("pong")
                    continue
                if isinstance(said, dict) and until(str(said.get("Topic", "")), said, mine):
                    return said

    async def look(self, more: bool = False) -> Seen:
        said = await self._say(0, lambda topic, said, mine: topic.startswith("sdcp/status/"))
        data = said.get("Data")
        st = said.get("Status") or (data.get("Status") if isinstance(data, dict) else None)
        if not isinstance(st, dict):
            raise Odd("answers, but not with how it is")
        now = st.get("CurrentStatus")
        now = now if isinstance(now, list) else [now]
        info = st.get("PrintInfo") if isinstance(st.get("PrintInfo"), dict) else {}
        sub = info.get("Status")
        # (the last print's word stays until the next one: "finished" of an idle printer; and one that says it prints,
        # with a word for it that isn't known, does)
        how = self._HOW.get(sub) or (RUNS if 1 in now else THEIRS if 3 in now or 4 in now else NOTHING)
        layers, layer = info.get("TotalLayer"), info.get("CurrentLayer")
        percent = int(100 * layer / layers) if isinstance(layers, int) and layers > 0 and isinstance(layer, int) else None
        if how in (NOTHING, THEIRS):
            return Seen(how, says=self._SAYS.get(sub, "") if how == NOTHING else "a test of its own")
        return Seen(how, str(info.get("TaskId") or ""), str(info.get("Filename") or "").rsplit("/", 1)[-1].rsplit(".", 1)[0][:60],
                    percent, says=self._SAYS.get(sub, str(sub)), mark=layer if isinstance(layer, int) else None)

    async def tell(self, what: str, seen: Seen) -> bool:
        cmd = self._CMD[what]

        def mine(topic: str, said: dict, asked: str) -> bool:   # (what it answered to the look before comes first)
            data = said.get("Data")
            return topic.startswith("sdcp/response/") and isinstance(data, dict) and data.get("Cmd") == cmd and \
                data.get("RequestID") in (None, asked)
        if what == "go on":
            _now_or_never(self.ws.get_extra_info("socket"))
        said = await self._say(cmd, mine)
        if what == "go on":
            _now_or_never(self.ws.get_extra_info("socket"), False)
        inner = said["Data"].get("Data")
        return isinstance(inner, dict) and inner.get("Ack") == 0


_leaving: set[asyncio.Task] = set()   # (held here: Python may drop a task nobody holds, half way)
