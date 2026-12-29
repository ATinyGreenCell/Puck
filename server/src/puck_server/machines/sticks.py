"""Puck sticks: small computers beside machines that aren't on any network, passing the machine's USB, or its Ethernet,
to Puck.

A stick dials Puck -- it listens on nothing -- at GET /puck/stick/v1 on the home listener: a WebSocket. Never on the
away listener (Funnel): a stick lives at home, and Funnel's requests come from localhost. A stick knows nothing about
the machine on it: it does the USB transfers Puck asks for, on the devices it was told to serve, and the driver
(nanodrop.py...) runs here, in Python, where it can be read, tested and fixed without flashing anything.

Each stick has its own key, 32 random bytes as hex: in <data>/stick-keys.json (Puck's user only) and on the stick.
Both ends prove they hold it, and then sign everything:

    Puck  -> stick  {"type": "challenge", "v": 1, "nonce": N}                          (N, C: 64 hex characters)
    stick -> Puck   {"type": "hello", "v": 1, "stick": ID, "cnonce": C, "fw": "...", "devices": [...],
                     "mac": HMAC(key, "puck-stick v1 hello|" N "|" C "|" ID)}
    Puck  -> stick  {"type": "welcome", "mac": HMAC(key, "puck-stick v1 welcome|" C "|" N)}

From then on each message is the text HMAC(S, DIR + json) + " " + json, with S = HMAC(key, "puck-stick v1 session|"
N "|" C) (as bytes, the session key), DIR "B" from Puck and "S" from the stick, and in the json a "seq" one more than
the last one sent that way. HMACs are SHA-256, written as lower-case hex. Anything that doesn't check out ends it.

    Puck  -> stick  {"type": "usb", "seq", "id": K, "op": OP, "dev": "2457:1002", "serial": "", ...}
        open        "lost": {"write": [[2, BASE64], ...], "reset": true}
                                                     claim the device (interface 0). "lost", for a device that needs it:
                                                     what to do with it if this connection ends while it is open. One
                                                     that has left by itself since is "gone", back or not, until it is
                                                     opened again: it may have forgotten what it was told
        write       "ep": 2, "data": BASE64, "timeout_ms"
        read        "ep": 130, "size": 4096, "timeout_ms"
        run         "steps": [["write", 2, BASE64], ["wait", MICROSECONDS], ["read", 130, 4160, TIMEOUT_MS], ...]
                                                     these, one after another with nothing in between: what has to be
                                                     timed can't be left to the network. 16 at most, 16 KB of reads in
                                                     all, a minute in all. The first that fails ends it
        clear_halt  "ep"
        reset                                         a USB reset (it comes back on its own)
        close                                         release it
    stick -> Puck   {"type": "usb", "seq", "id": K, "ok": true, "data": BASE64 (read, run), "n": BYTES (write),
                     "got": [BYTES, ...], "at": [MICROSECONDS, ...]}      of a run: how much of the data is each read's,
                                                                          and when each step was over, from its start
                    {"type": "usb", "seq", "id": K, "ok": false, "error": "timeout"|"gone"|"usb"|"refused", "why": "..",
                     "at": [...]}
    stick -> Puck   {"type": "devices", "seq", "devices": [{"dev": "2457:1002", "serial": "...", "product": "..."}]}
                    {"type": "note", "seq", "text": "..."}        for the log: how a device left, and what the stick did
                                                                  by itself (a NanoDrop's lamp that was left lit)
                    {"type": "lamp", "seq", "lit": 1|0|-1, "stuck": false, "ago_ms": 3, "on_us": N, "times": N,
                     "found": N}

A NanoDrop's lamp is next to impossible to replace, so a hardware stick looks after it whatever Puck does (main/
usb_dev.c). It lights it in a run that puts it out again within half a second, or not at all; it reads nothing while it is
lit; it asks the instrument whether it is out after every such run, as it is plugged in, and every ten seconds while
nobody uses it; and it passes on only the commands a NanoDrop is known to be safe with. "lamp" is what it found: lit, or
not, or -1 when the instrument doesn't say; stuck when it is lit and the stick can't put it out; and for how long and how
many times it has been lit since the stick started ("boot" in "about"). It was found lit so many of those times, with
nobody having told it to be: since when, the stick can't know.

A stick serves only the vendor:product pairs it was set up with, whatever it is asked: a laptop running the software
stick (softstick.py) never hands Puck its own keyboard or camera. A hardware stick, which has nothing else on its USB,
says so when it is something else that is plugged in, with "served": false in "devices".

A hardware stick has an Ethernet socket too, for a machine that is driven over that (wire.py; on the stick, main/net.c).
It is off until the stick is told to use it (stickware.ethernet). The machine on it is on a network of its own with the
stick, and the stick opens TCP connections to it, and to nothing that isn't on that cable:

    Puck  -> stick  {"type": "net", "seq", "id": K, "op": OP, "timeout_ms": 2000, ...}
        open        "to": "192.168.77.2", "port": 7000, "last": BASE64
                                                    to "" is the only machine there. last (it may be left out, 256 bytes
                                                    at most): sent to it, if the connection to Puck ends while this is open
        send        "sock": N, "data": BASE64       16 KB at most
        recv        "sock": N, "size": BYTES        what there is, as soon as there is any, 16 KB at most
        close       "sock": N
    stick -> Puck   {"type": "net", "seq", "id": K, "ok": true, ...}      open: "sock": N, "at": "192.168.77.2".
                                                    recv: "data": BASE64, empty when the machine has hung up
                    {"type": "net", "seq", "id": K, "ok": false, "error": "timeout"|"gone"|"net"|"refused", "why": ".."}
    stick -> Puck   {"type": "wire", "seq", "link": true, "mbps": 100, "role": "serves"|"guest"|"fixed"|"",
                     "ip": "192.168.77.1/24", "peers": [{"ip": "192.168.77.2", "name": ".."}], "heard": "192.168.0.10",
                     "why": ".."}                   when it changes. serves: the stick gives out the addresses there;
                                                    guest: something else does, and the stick took one; fixed: the
                                                    address it was told. heard: what a machine there goes by. why: what
                                                    is wrong with it

As many as four of them at a time, and on each of them one send and one recv at a time. They end with the connection to
Puck, and none of them holds up another, nor what the stick does on its USB.

The program on a hardware stick is replaced over the same connection, and so is the list of what it serves
(stickware.py; on the stick, main/update.c). One that can says what it runs, first thing on each connection:

    stick -> Puck   {"type": "about", "seq", "fw": "1.1.0", "build": 16 HEX, "chip": "esp32p4", "rev": 302,
                     "room": BYTES, "trial": false,
                     "started": "power"|"restart"|"crash"|"hang"|"low power"|"other",
                     "why": "TEXT" or "",           what was wrong, when it restarted by itself
                     "ran": 16 HEX or "",           the program that ran until this start, so whose crash, hang or restart it
                                                    was. "": its power was off (one from before 1.5.0 doesn't say)
                     "not_kept": 16 HEX or "",      the program that made way for this one, however long ago
                     "crash": "TASK at PC...",      where, if a crash is why it started
                     "allow": "2457:1002,...",      what it serves
                     "ethernet": "off"|"on"|"192.168.0.1/24",       (one from before 1.4.0 doesn't say, and has none)
                     "board": "p4-nano",            its type of board, for which its programs are built (one from before
                                                    1.5.0 doesn't say, and is this one)
                     "called": "tiinyhost" or "",   Puck's machine, by the name it has on the network at home
                     "boot": 8 HEX}                 another one each time it starts
    Puck  -> stick  {"type": "update", "seq", "id": K, "op": OP, ...}
        begin       "size": BYTES, "data": BASE64   its size and SHA-256. It goes beside the one that runs, and any
                                                    begun before it is dropped, as one is when the connection ends
        part        "at": OFFSET, "data": BASE64    the next of it, 16 KB at most
        install                                     that was all: check it, and restart into it, on trial
        keep                                        it works: it stays. One on trial that isn't told so within five
                                                    minutes, or that restarts, makes way for the one before it
        back                                        restart into the one before
        allow       "devices": "2457:1002,..."      serve these instead, from a restart now on
        ethernet    "to": "on"                      use that socket, or don't, from a restart now on
        called      "to": "tiinyhost"               Puck's machine is called this. When it isn't at the address the stick
                                                    was given, the stick looks for that name (1.5.0)
    stick -> Puck   {"type": "update", "seq", "id": K, "ok": true}
                    {"type": "update", "seq", "id": K, "ok": false, "error": "busy"|"refused", "why": ".."}
                                                    busy: a device is in use, and a restart would take it away
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import contextlib
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import socket
import threading
import time
from pathlib import Path

from .usb import RUN_WRITE_MS, Gone, Ran, Timeout, UsbError

log = logging.getLogger(__name__)

PATH = "/puck/stick/v1"
HELLO_S = 10.0          # from the challenge to a hello, at most
SLACK_S = 3.0           # a reply's time on the network, beyond the transfer's own timeout
LOOP_S = 10.0           # and the event loop's, to say that there was none. (With one second, one that was held up for that
                        # long had an answer all the same, and nobody took it)
MAX_MSG = 1 << 20
KEEP_AFTER_S = 75.0     # a stick's new program has been connected this long, and is well past its first minute
LOOK_FOR_S = 60.0       # after that, for what was plugged in before it to be there again
KEEP_ANSWER_S = 30.0    # to be told that it stays, or doesn't, before it is asked again
TELL_AGAIN_S = 60.0     # when what a stick runs couldn't be written down
STICK_ID = re.compile(r"[a-z][a-z0-9_-]{0,30}")
HEX64 = re.compile(r"[0-9a-f]{64}")
FIRST_BOARD = "p4-nano"  # a Waveshare ESP32-P4-NANO: what a stick is, and a program is for, that doesn't say


def _my_name() -> str:
    """What this machine is called on the network at home, "" for one that has no name there."""
    name = socket.gethostname().split(".")[0].lower()
    return name if re.fullmatch(r"(?!localhost$)[a-z0-9][a-z0-9-]{0,62}", name) else ""


MY_NAME = _my_name()


def mac(key: bytes, text: str) -> str:
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def session_key(key: bytes, nonce: str, cnonce: str) -> bytes:
    return hmac.new(key, f"puck-stick v1 session|{nonce}|{cnonce}".encode(), hashlib.sha256).digest()


def seal(skey: bytes, direction: bytes, obj: dict) -> str:
    text = json.dumps(obj, separators=(",", ":"))
    return hmac.new(skey, direction + text.encode(), hashlib.sha256).hexdigest() + " " + text


class Broken(Exception):
    """A frame that doesn't check out: the session ends."""


class Unheard(Timeout):
    """The stick itself didn't answer in time: what it was asked may have been done, and may not."""


def unseal(skey: bytes, direction: bytes, frame: str, last_seq: int) -> dict:
    tag, _, text = frame.partition(" ")
    want = hmac.new(skey, direction + text.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(tag, want):
        raise Broken("a frame's signature didn't check out")
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise Broken("a frame wasn't JSON") from e
    if not isinstance(obj, dict) or not isinstance(obj.get("seq"), int) or obj["seq"] != last_seq + 1:
        raise Broken("a frame came out of order")
    return obj


# ---- keys ----

def keys_file() -> Path:
    from . import machines_file
    return machines_file().with_name("stick-keys.json")


def stick_keys() -> dict[str, str]:
    try:
        data = json.loads(keys_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if STICK_ID.fullmatch(str(k)) and HEX64.fullmatch(str(v))} \
        if isinstance(data, dict) else {}


def write_whole(path: Path, what: dict) -> None:
    """For Puck's user only, and all of it or none."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(what, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    keep_names(path.parent)


def keep_names(folder: Path) -> None:
    """What a file in it is called now, too, is on the disk when this returns: whatever the power does then."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def set_stick_key(stick: str, key_hex: str | None) -> None:
    """Add (or replace) a stick's key; None forgets the stick."""
    if not STICK_ID.fullmatch(stick):
        raise ValueError(f"{stick!r} isn't a stick name: lower-case letters, digits, - and _")
    if key_hex is not None and not HEX64.fullmatch(key_hex):
        raise ValueError("a stick's key is 64 lower-case hex characters")
    from . import to_change
    path = keys_file()
    keys = to_change(path)
    if key_hex is None:
        keys.pop(stick, None)
    else:
        keys[stick] = key_hex
    write_whole(path, keys)


# ---- what was plugged into a stick as its new program was installed: that has to see it too (Hub._try_out) ----

def _trials_file() -> Path:
    return keys_file().with_name("stick-trials.json")


def _trials() -> dict[str, list[str]]:
    try:
        data = json.loads(_trials_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, list) and all(isinstance(d, str) for d in v)} \
        if isinstance(data, dict) else {}


def expected(stick: str) -> set[str]:
    return set(_trials().get(stick, ()))


def expect(stick: str, devices: set[str] | None) -> None:
    """None: its trial is over. In a file, for a Puck that is started again in the middle of one: that one kept a program
    that didn't see the machine any more (a review, 2026-12-23)."""
    now = _trials()
    then = {k: v for k, v in now.items() if k != stick} | ({stick: sorted(devices)} if devices else {})
    if then != now:
        write_whole(_trials_file(), then)


# ---- Puck's end ----

class Conn:
    """One stick, connected."""

    def __init__(self, ws, stick: str, skey: bytes, devices: list, fw: str, peer: str, key_hex: str = "") -> None:
        self.ws, self.stick, self.skey, self.fw, self.peer = ws, stick, skey, fw, peer
        self.key_hex = key_hex   # the key it proved it holds (Hub.live: still the stick's?)
        self.plugged(devices)
        self.seq_out = self.seq_in = 0
        self.pending: dict[int, asyncio.Future] = {}
        self.next_id = 0
        self.since = time.time()
        self.came = time.monotonic()     # (the same, by a clock that doesn't jump: the other does, after a power cut)
        self.used = -math.inf    # when Puck last did something on the machine there, by that one
        self.about: dict | None = None   # the program it runs, from a stick whose program can be replaced
        self.lamp: dict | None = None    # a NanoDrop's lamp, as its stick last found it (_lamp)
        self.wire: dict | None = None    # its Ethernet socket, and who is there (_wire)
        self.trying: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()

    def plugged(self, devices) -> None:
        seen = _devices(devices)
        self.devices = [d for d, served in seen if served]
        self.others = [d for d, served in seen if not served]   # there, and not one the stick was told to serve

    async def send(self, obj: dict) -> None:
        async with self._send_lock:
            self.seq_out += 1
            await self.ws.send_str(seal(self.skey, b"B", {**obj, "seq": self.seq_out}))

    async def request(self, op: str, wait_s: float, kind: str = "usb", **kw) -> dict:
        self.next_id += 1
        k = self.next_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[k] = fut
        try:
            await self.send({"type": kind, "id": k, "op": op, **kw})
            return await asyncio.wait_for(fut, wait_s)
        except asyncio.TimeoutError:
            raise Unheard(f"the {self.stick} stick didn't answer in time") from None
        except ConnectionError:   # (the connection had ended, and nobody had been told yet)
            raise Gone(f"the {self.stick} stick went away") from None
        finally:
            self.pending.pop(k, None)

    def fail_all(self) -> None:
        for fut in self.pending.values():
            if not fut.done():
                fut.set_exception(Gone(f"the {self.stick} stick went away"))


def found(conn: Conn) -> set[str]:
    """What a stick has found beside it, for a new program of its to find again: its USB devices, and whether there is a machine
    on its Ethernet. (A program that lost only that was kept: found on 2026-12-28, before one had.)"""
    w = conn.wire or {}
    return {d["dev"] for d in conn.devices} | ({"its Ethernet"} if w.get("link") and (w["peers"] or w["heard"]) else set())


def _devices(devices) -> list[tuple[dict, bool]]:
    out = []
    for d in devices if isinstance(devices, list) else []:
        if isinstance(d, dict) and isinstance(d.get("dev"), str) and re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", d["dev"]):
            out.append(({"dev": d["dev"], "serial": str(d.get("serial") or "")[:64],
                         "product": str(d.get("product") or "")[:64]}, d.get("served") is not False))
    return out[:16]


def _plugged(conn: Conn) -> str:
    """For the log."""
    return ", ".join([d["dev"] for d in conn.devices] + [f"{d['dev']}, which it doesn't serve" for d in conn.others]) \
        or "nothing plugged in"


def _about(obj: dict) -> dict | None:
    """What a stick says of the program it runs, or None where that makes no sense."""
    def text(k: str, n: int) -> str:
        return re.sub(r"[^ -~]", "?", str(obj.get(k) or ""))[:n]

    def number(k: str) -> int:
        return obj[k] if type(obj.get(k)) is int and obj[k] >= 0 else 0
    if not re.fullmatch(r"[0-9a-f]{16}", text("build", 17)):
        return None
    return {"fw": text("fw", 32), "build": text("build", 16), "chip": text("chip", 16), "rev": number("rev"),
            "room": number("room"), "trial": obj.get("trial") is True, "started": text("started", 16),
            "why": text("why", 100), "not_kept": text("not_kept", 16), "crash": text("crash", 160),
            "allow": text("allow", 100), "ethernet": text("ethernet", 20), "boot": text("boot", 8),
            "board": text("board", 27) or FIRST_BOARD,
            "called": text("called", 63) if isinstance(obj.get("called"), str) else None,      # (None: it can't be told)
            "ran": text("ran", 16) if isinstance(obj.get("ran"), str) else None}                # (None: it doesn't say)


def _lamp(obj: dict) -> dict | None:
    """What a stick says of a NanoDrop's lamp, with when it found that ("at"), or None where that makes no sense."""
    def number(k: str) -> int | None:
        return obj[k] if type(obj.get(k)) is int and 0 <= obj[k] < 1 << 53 else None
    ago, on, times = number("ago_ms"), number("on_us"), number("times")
    if type(obj.get("lit")) is not int or obj["lit"] not in (-1, 0, 1) or None in (ago, on, times):
        return None
    return {"lit": obj["lit"], "stuck": obj.get("stuck") is True, "at": time.time() - ago / 1000, "on_s": on / 1e6,
            "times": times, "found": number("found") or 0}


def _wire(obj: dict) -> dict:
    """What a stick says of its Ethernet socket, with nothing in it that isn't what it should be."""
    def text(v, n: int) -> str:
        return re.sub(r"[^ -~]", "?", v)[:n] if isinstance(v, str) else ""

    def ip(v) -> str:
        return v if isinstance(v, str) and re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?", v) else ""
    peers = [{"ip": ip(p.get("ip")), "name": text(p.get("name"), 64)} for p in obj.get("peers") or ()
             if isinstance(p, dict) and ip(p.get("ip"))] if isinstance(obj.get("peers"), list) else []
    return {"link": obj.get("link") is True, "mbps": obj["mbps"] if type(obj.get("mbps")) is int else 0,
            "role": obj["role"] if obj.get("role") in ("serves", "guest", "fixed") else "", "ip": ip(obj.get("ip")),
            "peers": peers[:8], "heard": ip(obj.get("heard")), "why": text(obj.get("why"), 200)}


def enrolled_on(stick: str, known: list) -> list:
    """Which of these machines are on that stick."""
    return [m for m in known if re.match(rf"stick:{re.escape(stick)}(?:$|[/:])", m.address)]


def _usb_of(m) -> str:
    """Which of a stick's USB devices this machine is, "" for one on its Ethernet."""
    from .kinds import kind_of
    kind = kind_of(m.kind)
    return str(m.extra.get("usb") or (kind.usb if kind and re.fullmatch(r"stick:[a-z0-9_-]+", m.address) else ""))


def on_it(s: dict, known: list) -> list[str]:
    """What is on this stick (one of status()), by the names of the machines enrolled there, or else as each calls
    itself."""
    mine = [(m.called, _usb_of(m)) for m in enrolled_on(s["stick"], known)]
    out = [next((called for called, usb in mine if usb == d["dev"]), d["product"] or d["dev"]) for d in s["devices"]]
    if (s.get("wire") or {}).get("link"):
        out += [called for called, usb in mine if not usb] or ["something on its Ethernet"]
    return out


def wire_said(w: dict) -> str:
    """Of _wire(): what is on its Ethernet, for a line in the log or on the command line."""
    if w["why"]:
        return f"its Ethernet: {w['why']}"
    if not w["link"]:
        return "nothing on its Ethernet"
    there = ", ".join(f"{p['ip']} {p['name']}".strip() for p in w["peers"])
    if not there and w["heard"]:
        there = f"{w['heard']}, by an address of its own"
    how = {"serves": "a cable of its own", "guest": f"a network, where it is {w['ip']}",
           "fixed": f"it is {w['ip']} there"}.get(w["role"], "it is finding out what the cable leads to")
    return f"on its Ethernet {there or 'something that says nothing yet'} ({how})"


class Hub:
    def __init__(self) -> None:
        self.conns: dict[str, Conn] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.loop_thread: threading.Thread | None = None
        self._tries: dict[str, list[float]] = {}
        self._closing: set[asyncio.Task] = set()   # (_hold)
        self._open: set = set()                    # every connection there is, before it has proved itself too
        self.sent_back: dict[str, str] = {}        # why Puck didn't keep a stick's new program
        self.net = None                            # what all of them are to run (sticknet.of)

    def here(self) -> None:
        """This is the Puck that runs, and the loop it runs on: from its start (app.py), not from the first stick that
        connects. With a stick's power off as it started, it said of itself that it wasn't running."""
        self.loop, self.loop_thread = asyncio.get_running_loop(), threading.current_thread()

    def _too_often(self, peer: str) -> bool:
        now = time.monotonic()
        recent = [t for t in self._tries.get(peer, []) if now - t < 60]
        recent.append(now)
        self._tries[peer] = recent[-20:]
        return len(recent) > 12

    async def handle(self, request):
        from aiohttp import web
        self.here()
        peer = request.remote or "?"
        if self._too_often(peer):
            return web.Response(status=429, text="too many tries\n")
        ws = web.WebSocketResponse(heartbeat=15.0, max_msg_size=MAX_MSG)
        await ws.prepare(request)
        self._open.add(ws)
        try:
            return await self._serve(ws, peer)
        finally:
            self._open.discard(ws)

    async def let_go(self, longest_s: float = 0.3) -> None:
        """Puck is about to end: the sticks' connections are closed, and each stick comes back by itself once Puck is up. Nobody
        closed them, and every restart waited six seconds for them (seen 2026-12-26). (Told at once; the wait is for its answer.)"""
        if self.net is not None and self.net.task is not None:
            self.net.task.cancel()                 # (what it was in the middle of giving is begun anew by the Puck after this)
        if closing := [asyncio.ensure_future(ws.close(code=1001, message=b"restarting")) for ws in list(self._open)]:
            await asyncio.wait(closing, timeout=longest_s)

    async def _serve(self, ws, peer: str):
        from aiohttp import WSMsgType
        nonce = secrets.token_hex(32)
        await ws.send_json({"type": "challenge", "v": 1, "nonce": nonce})
        try:
            msg = await ws.receive(timeout=HELLO_S)
            hello = json.loads(msg.data) if msg.type == WSMsgType.TEXT else None
        # (RecursionError: anyone on the network could send "[[[[..." -- it went up as an error in the log, and the
        # connection dropped, where a stick that proves nothing is turned away: the review, 2026-12-21)
        except (asyncio.TimeoutError, ValueError, TypeError, RecursionError):
            hello = None
        if ws.closed:                     # (it went, or Puck is ending)
            return ws
        if not isinstance(hello, dict):   # (nor a string or a number, which went up as errors too)
            hello = {}
        stick = str(hello.get("stick") or "")
        cnonce, proof = str(hello.get("cnonce") or ""), str(hello.get("mac") or "")
        key_hex = stick_keys().get(stick) if STICK_ID.fullmatch(stick) else None
        if (hello.get("type") != "hello" or not HEX64.fullmatch(cnonce) or not HEX64.fullmatch(proof)
                or key_hex is None
                or not hmac.compare_digest(proof, mac(bytes.fromhex(key_hex),
                                                      f"puck-stick v1 hello|{nonce}|{cnonce}|{stick}"))):
            log.warning("a stick from %s didn't prove who it is%s", peer,
                        f" (said {stick!r})" if STICK_ID.fullmatch(stick) else "")
            await ws.close(code=4401, message=b"who are you")
            return ws
        self._tries[peer].pop()   # (not one of the tries to be tired of: a stick may start again a few times in a row)
        key = bytes.fromhex(key_hex)
        await ws.send_json({"type": "welcome", "mac": mac(key, f"puck-stick v1 welcome|{cnonce}|{nonce}")})
        conn = Conn(ws, stick, session_key(key, nonce, cnonce), hello.get("devices"),
                    str(hello.get("fw") or "")[:40], peer, key_hex)
        old = self.conns.get(stick)
        self.conns[stick] = conn
        if old is not None:
            old.fail_all()
            await old.ws.close(code=4409, message=b"replaced")
        log.info("stick %s connected from %s (%s; %s)", stick, peer, conn.fw or "?", _plugged(conn))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                obj = unseal(conn.skey, b"S", msg.data, conn.seq_in)
                conn.seq_in = obj["seq"]
                if obj.get("type") in ("usb", "update", "net"):
                    fut = conn.pending.get(obj.get("id"))
                    if fut is not None and not fut.done():
                        fut.set_result(obj)
                    elif obj["type"] == "net" and obj.get("ok") is True and type(obj.get("sock")) is int:
                        # (opened after all, with nobody waiting for it any more: it would stand there for as long as the
                        # stick is connected, and some machines take one connection at a time)
                        self.shut(conn, obj["sock"])
                elif obj.get("type") == "devices":
                    conn.plugged(obj.get("devices"))
                    log.info("stick %s: %s", stick, _plugged(conn))
                elif obj.get("type") == "note":
                    log.info("stick %s: %s", stick, re.sub(r"[^ -~]", "?", str(obj.get("text") or ""))[:300])
                elif obj.get("type") == "about" and conn.about is None:
                    conn.about = _about(obj)
                    if conn.about:
                        self._heard_about(conn)
                elif obj.get("type") == "lamp" and (lamp := _lamp(obj)):
                    conn.lamp = lamp
                    from . import nanodrop
                    await nanodrop.lamp_news(stick, lamp, (conn.about or {}).get("boot", ""))
                elif obj.get("type") == "wire" and (wire := _wire(obj)) != conn.wire:
                    conn.wire = wire
                    log.info("stick %s: %s", stick, wire_said(wire))
        except Broken as e:
            log.warning("stick %s: %s; closing it", stick, e)
        finally:
            conn.fail_all()
            if conn.trying is not None:
                conn.trying.cancel()
            if self.conns.get(stick) is conn:
                del self.conns[stick]
            if conn.about:
                self._tell_the_net("gone", conn)
            if not ws.closed:
                await ws.close()
            log.info("stick %s disconnected", stick)
        return ws

    def shut(self, conn: Conn, sock: int) -> None:
        """A connection on the stick that nobody here has any more is closed there, as soon as the stick hears it."""
        async def close() -> None:
            with contextlib.suppress(Gone, Timeout):
                await conn.request("close", SLACK_S, kind="net", sock=sock)
        self._hold(close())

    def _heard_about(self, conn: Conn) -> None:
        a = conn.about
        log.info("stick %s runs %s (%s) on an %s v%d.%d%s%s", conn.stick, a["fw"], a["build"], a["chip"],
                 a["rev"] // 100, a["rev"] % 100, ", on trial" if a["trial"] else "",
                 f"; it went back to this from {a['not_kept']}" if a["not_kept"] else "")
        if a["crash"] or a["why"] or a["started"] in ("crash", "hang", "low power"):
            log.warning("stick %s started again after a %s%s", conn.stick,
                        {"low power": "dip in its power", "hang": "hang"}.get(a["started"])
                        or ("crash" if a["crash"] or not a["why"] else "restart of its own"),
                        "".join(f": {x}" for x in (a["why"], a["crash"]) if x))
        if a["trial"]:
            conn.trying = asyncio.create_task(self._try_out(conn))
        else:
            self._trial_over(conn.stick)
        if MY_NAME and a["called"] not in (None, MY_NAME):
            self._hold(self._say_my_name(conn))
        self._tell_the_net("heard", conn)

    def _tell_the_net(self, what: str, conn: Conn) -> None:
        """It keeps what each stick runs, and gives it what it is to run (sticknet.py). Whatever goes wrong there, the stick
        stays connected."""
        from . import sticknet
        try:
            getattr(sticknet.of(self), what)(conn)
        except Exception:  # noqa: BLE001
            log.exception("stick %s: what it runs isn't kept", conn.stick)
            if what == "heard":                    # (a full disk, say: it is told again, for as long as the stick is there)
                asyncio.get_running_loop().call_later(
                    TELL_AGAIN_S, lambda: self._tell_the_net(what, conn) if self.conns.get(conn.stick) is conn else None)

    @staticmethod
    async def _say_my_name(conn: Conn) -> None:
        """The router may give this machine another address, after a power cut say, and then the stick finds it by that."""
        with contextlib.suppress(Gone, Timeout):
            reply = await conn.request("called", KEEP_ANSWER_S, kind="update", to=MY_NAME)
            if reply.get("ok") is not True:
                log.warning("stick %s doesn't keep what this machine is called: %s", conn.stick, str(reply.get("why"))[:200])

    def _hold(self, doing) -> None:
        """Until it is done: a task nobody holds can be collected mid-way."""
        task = asyncio.ensure_future(doing)
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    @staticmethod
    def _trial_over(stick: str) -> None:
        try:
            expect(stick, None)
        except OSError as e:                       # (a full disk: the next update writes it anew, or says so)
            log.warning("stick %s: what its last trial was to see isn't forgotten: %s", stick, e)

    async def _try_out(self, conn: Conn) -> None:
        """A stick's new program, on trial: kept once it has held a connection of its own to Puck for a while, and sees
        whatever was plugged into the stick before it. Otherwise it is sent back, or goes by itself."""
        await asyncio.sleep(KEEP_AFTER_S)
        had, until = expected(conn.stick), time.monotonic() + LOOK_FOR_S
        while (missing := had - found(conn)) and time.monotonic() < until:
            await asyncio.sleep(min(2.0, LOOK_FOR_S / 10))
        if missing:
            self.sent_back[conn.stick] = f"it didn't see what was plugged into the stick ({', '.join(sorted(missing))})"
            log.warning("stick %s: its new program is sent back: %s", conn.stick, self.sent_back[conn.stick])
        while True:
            try:
                reply = await conn.request("back" if missing else "keep", KEEP_ANSWER_S, kind="update")
            except Timeout:      # (in the middle of a long transfer, say. It may have done it: asked twice, it says yes twice)
                log.warning("stick %s: no answer yet about its new program: asking again", conn.stick)
                continue
            except Gone as e:
                log.warning("stick %s: its new program is still on trial: %s", conn.stick, e)
                return
            if reply.get("error") != "busy":
                break
            await asyncio.sleep(2.0)
        if reply.get("ok") is not True:
            log.warning("stick %s: its new program is still on trial: %s", conn.stick, str(reply.get("why") or "")[:200])
        elif not missing:
            conn.about["trial"] = False
            self.sent_back.pop(conn.stick, None)   # (it was to go back once, and never heard of that)
            self._trial_over(conn.stick)
            log.info("stick %s keeps its new program, %s", conn.stick, conn.about["fw"])
            self._tell_the_net("heard", conn)

    def live(self, stick: str) -> Conn | None:
        """The stick's connection, while it still holds the key it proved: one forgotten since (stick-remove), or given
        a new key (stick-key) -- from another process, which can't reach this one's connections -- is let go at once.
        It went on serving Puck its devices for as long as its connection lasted (the review, 2026-12-21). From any
        thread."""
        conn = self.conns.get(stick)
        if conn is None or stick_keys().get(stick) == conn.key_hex:
            return conn
        log.warning("stick %s: its key was taken back since it connected: letting it go", stick)
        loop = self.loop
        if loop is not None and not loop.is_closed():
            def let_go() -> None:
                if self.conns.get(stick) is conn:
                    del self.conns[stick]
                conn.fail_all()
                self._hold(conn.ws.close(code=4403, message=b"forgotten"))
            loop.call_soon_threadsafe(let_go)
        return None


HUB = Hub()


def _seconds(at) -> list[float]:
    return [t / 1e6 for t in at if type(t) is int] if isinstance(at, list) else []


def _asked(hub: Hub, conn: Conn | None, stick: str, kind: str, op: str, timeout_ms: int, **kw) -> dict:
    """What the stick answered. From a worker thread only: it waits on the event loop. A failure the stick tells of is
    raised as what it is."""
    if conn is None or hub.loop is None:
        raise Gone(f"the {stick} stick isn't connected")
    if threading.current_thread() is hub.loop_thread:
        raise RuntimeError("a stick asked for something on the event loop's own thread")
    from . import LOOKING
    if not LOOKING.get():
        conn.used = time.monotonic()
    wait = timeout_ms / 1000 + SLACK_S
    fut = asyncio.run_coroutine_threadsafe(conn.request(op, wait, kind=kind, timeout_ms=int(timeout_ms), **kw), hub.loop)
    try:
        reply = fut.result(wait + LOOP_S)
    except concurrent.futures.TimeoutError:
        fut.cancel()
        raise Unheard(f"the {stick} stick didn't answer in time") from None
    if reply.get("ok") is True:
        return reply
    error, why = str(reply.get("error") or kind), str(reply.get("why") or "")[:200]
    gone = "the device isn't plugged in" if kind == "usb" else "the connection to the machine ended"
    of, otherwise = {"timeout": (Timeout, "no answer in time"), "gone": (Gone, gone)}.get(error, (UsbError, error))
    failure = of(why or otherwise)
    failure.ran = Ran(at=_seconds(reply.get("at"))) if isinstance(reply.get("at"), list) else None
    raise failure


class StickUsb:
    """usb.Transport over a stick: one device on it, by vendor:product (and serial). Blocking, from a worker thread
    only: it waits on the event loop, which mustn't be the thread it is called from. lost: see "open" above."""
    guards_lamp = True    # a NanoDrop's lamp is the stick's own care, whatever Puck asks of it (stick/main/usb_dev.c)

    def __init__(self, stick: str, dev: str, serial: str = "", hub: Hub | None = None,
                 lost: dict | None = None) -> None:
        self.hub = hub or HUB
        self.stick, self.dev, self.serial, self.lost = stick, dev, serial, lost
        self.open()

    def open(self) -> None:
        if self.hub.live(self.stick) is None or self.hub.loop is None:
            raise Gone(f"the {self.stick} stick isn't connected")
        self._call("open", 3000, **({"lost": self.lost} if self.lost else {}))

    def _call(self, op: str, timeout_ms: int = 1000, **kw) -> dict:
        return _asked(self.hub, self.hub.conns.get(self.stick), self.stick, "usb", op, timeout_ms, dev=self.dev,
                      serial=self.serial, **kw)

    def write(self, ep: int, data: bytes, timeout_ms: int = 1000) -> int:
        reply = self._call("write", timeout_ms, ep=int(ep), data=base64.b64encode(bytes(data)).decode())
        return int(reply.get("n") or 0)

    def read(self, ep: int, size: int, timeout_ms: int = 1000) -> bytes:
        reply = self._call("read", timeout_ms, ep=int(ep), size=int(size))
        try:
            return base64.b64decode(str(reply.get("data") or ""), validate=True)
        except ValueError as e:
            raise UsbError("the stick sent bytes that weren't base64") from e

    def run(self, steps: list[tuple]) -> Ran:
        asked, most_ms = [], 0.0
        for what, *args in steps:
            if what == "write":
                asked.append(["write", int(args[0]), base64.b64encode(bytes(args[1])).decode()])
                most_ms += RUN_WRITE_MS
            elif what == "read":
                asked.append(["read", *(int(a) for a in args)])
                most_ms += args[2]
            else:
                asked.append(["wait", round(args[0] * 1e6)])
                most_ms += args[0] * 1000
        try:
            reply = self._call("run", int(most_ms) + 1000, steps=asked)
        except UsbError as e:
            if str(e) == "no such op":       # (one from before 1.3.0)
                raise UsbError(f"the {self.stick} stick's own program is too old for this: tools/puck-stick update "
                               f"{self.stick}") from None
            raise
        try:
            data, got = base64.b64decode(str(reply.get("data") or ""), validate=True), [int(n) for n in reply["got"]]
        except (ValueError, KeyError, TypeError) as e:
            raise UsbError("the stick sent a run's answer that made no sense") from e
        ends = [sum(got[:i + 1]) for i in range(len(got))]
        if len(got) != sum(s[0] == "read" for s in steps) or min(got, default=0) < 0 or (ends or [0])[-1] != len(data):
            raise UsbError("the stick sent a run's answer that made no sense")
        return Ran([data[end - n:end] for n, end in zip(got, ends)], _seconds(reply.get("at")))

    def clear_halt(self, ep: int) -> None:
        self._call("clear_halt", 1000, ep=int(ep))

    def reset(self) -> None:
        self._call("reset", 5000)

    def close(self) -> None:
        try:
            self._call("close", 1000)
        except UsbError:
            pass


def no_ethernet(conn: Conn) -> str:
    """Why nothing can be reached from this stick's Ethernet socket, or "". (A software stick says so when asked.)"""
    if conn.fw.startswith("softstick"):
        return ""
    if conn.about is None or not conn.about["ethernet"]:
        return (f"the {conn.stick} stick's own program is from before its Ethernet could be used: tools/puck-stick update "
                f"{conn.stick}")
    if conn.about["ethernet"] == "off":
        return f"the {conn.stick} stick's Ethernet socket is off: tools/puck-stick ethernet {conn.stick} on"
    return ""


class StickWire:
    """wire.Wire through a stick: a TCP connection from its Ethernet socket, to `host` ("": the only machine there).
    Blocking, as StickUsb is. last: see "open" above. It ends with the stick's connection to Puck: a stick that comes back
    has nothing open any more."""
    PART = 12_288

    def __init__(self, stick: str, host: str, port: int, timeout_s: float = 5.0, last: bytes = b"",
                 hub: Hub | None = None) -> None:
        self.hub, self.stick, self.peer, self.sock, self.over = hub or HUB, stick, host, 0, False
        self.conn = self.hub.live(stick)
        if self.conn is None and self.hub.loop is None:
            raise Gone(f"it is on the {stick} stick, and only the running Puck sees its sticks")
        if self.conn is not None and (why := no_ethernet(self.conn)):
            raise UsbError(why)
        reply = self._call("open", timeout_s, to=host, port=int(port),
                           **({"last": base64.b64encode(last).decode()} if last else {}))
        if type(reply.get("sock")) is not int:
            raise UsbError("the stick opened something, and didn't say what")
        self.sock, self.peer = reply["sock"], str(reply.get("at") or host)[:64]

    def _call(self, op: str, timeout_s: float, **kw) -> dict:
        now = self.hub.conns.get(self.stick)
        if now is not None and now is not self.conn:
            raise Gone(f"the {self.stick} stick was away, and its connection to the machine ended with that")
        if self.over:
            raise Gone("that connection has ended")
        try:
            return _asked(self.hub, now, self.stick, "net", op, min(max(1, round(timeout_s * 1000)), 60_000), **kw)
        except Unheard as e:
            if op not in ("send", "recv"):
                raise
            # What the machine was to be sent may have got there, or not. What it said comes too late and is lost, and the
            # next answer would be taken for this one's. So this ends here, and whoever drives it asks how it is, afresh
            self.over = True
            self.hub.loop.call_soon_threadsafe(self.hub.shut, now, self.sock)
            raise Gone(f"{e}: its connection to the machine was given up") from None

    def send(self, data: bytes, timeout_s: float = 5.0) -> None:
        for at in range(0, len(data), self.PART):
            self._call("send", timeout_s, sock=self.sock, data=base64.b64encode(bytes(data[at:at + self.PART])).decode())

    def recv(self, size: int = 4096, timeout_s: float = 1.0) -> bytes:
        reply = self._call("recv", timeout_s, sock=self.sock, size=min(size, 16_384))
        try:
            return base64.b64decode(str(reply.get("data") or ""), validate=True)
        except ValueError as e:
            raise UsbError("the stick sent bytes that weren't base64") from e

    def close(self) -> None:
        try:
            self._call("close", 1.0, sock=self.sock)
        except UsbError:
            pass


def status() -> list[dict]:
    """The sticks connected now, for "how are my machines" and the dashboard: no keys, no addresses' secrets."""
    return [{"stick": c.stick, "fw": c.fw, "since": c.since, "peer": c.peer, "devices": list(c.devices),
             "others": list(c.others), "about": dict(c.about) if c.about else None,
             "lamp": dict(c.lamp) if c.lamp else None, "wire": dict(c.wire) if c.wire else None}
            for c in list(HUB.conns.values()) if HUB.live(c.stick) is c]
