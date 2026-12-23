"""Puck sticks: small computers beside machines that only speak USB, passing the machine's USB to Puck.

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
                                                     what to do with it if this connection ends while it is open
        write       "ep": 2, "data": BASE64, "timeout_ms"
        read        "ep": 130, "size": 4096, "timeout_ms"
        clear_halt  "ep"
        reset                                         a USB reset (it comes back on its own)
        close                                         release it
    stick -> Puck   {"type": "usb", "seq", "id": K, "ok": true, "data": BASE64 (read), "n": BYTES (write)}
                    {"type": "usb", "seq", "id": K, "ok": false, "error": "timeout"|"gone"|"usb"|"refused", "why": ".."}
    stick -> Puck   {"type": "devices", "seq", "devices": [{"dev": "2457:1002", "serial": "...", "product": "..."}]}

A stick serves only the vendor:product pairs it was set up with, whatever it is asked: a laptop running the software
stick (softstick.py) never hands Puck its own keyboard or camera.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path

from .usb import Gone, Timeout, UsbError

log = logging.getLogger(__name__)

PATH = "/puck/stick/v1"
HELLO_S = 10.0          # from the challenge to a hello, at most
SLACK_S = 3.0           # a reply's time on the network, beyond the transfer's own timeout
MAX_MSG = 1 << 20
STICK_ID = re.compile(r"[a-z][a-z0-9_-]{0,30}")
HEX64 = re.compile(r"[0-9a-f]{64}")


def mac(key: bytes, text: str) -> str:
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def session_key(key: bytes, nonce: str, cnonce: str) -> bytes:
    return hmac.new(key, f"puck-stick v1 session|{nonce}|{cnonce}".encode(), hashlib.sha256).digest()


def seal(skey: bytes, direction: bytes, obj: dict) -> str:
    text = json.dumps(obj, separators=(",", ":"))
    return hmac.new(skey, direction + text.encode(), hashlib.sha256).hexdigest() + " " + text


class Broken(Exception):
    """A frame that doesn't check out: the session ends."""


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
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(keys, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# ---- Puck's end ----

class Conn:
    """One stick, connected."""

    def __init__(self, ws, stick: str, skey: bytes, devices: list, fw: str, peer: str, key_hex: str = "") -> None:
        self.ws, self.stick, self.skey, self.fw, self.peer = ws, stick, skey, fw, peer
        self.key_hex = key_hex   # the key it proved it holds (Hub.live: still the stick's?)
        self.devices = _devices(devices)
        self.seq_out = self.seq_in = 0
        self.pending: dict[int, asyncio.Future] = {}
        self.next_id = 0
        self.since = time.time()
        self._send_lock = asyncio.Lock()

    async def send(self, obj: dict) -> None:
        async with self._send_lock:
            self.seq_out += 1
            await self.ws.send_str(seal(self.skey, b"B", {**obj, "seq": self.seq_out}))

    async def request(self, op: str, wait_s: float, **kw) -> dict:
        self.next_id += 1
        k = self.next_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[k] = fut
        try:
            await self.send({"type": "usb", "id": k, "op": op, **kw})
            return await asyncio.wait_for(fut, wait_s)
        except asyncio.TimeoutError:
            raise Timeout(f"the {self.stick} stick didn't answer in time") from None
        finally:
            self.pending.pop(k, None)

    def fail_all(self) -> None:
        for fut in self.pending.values():
            if not fut.done():
                fut.set_exception(Gone(f"the {self.stick} stick went away"))


def _devices(devices) -> list[dict]:
    out = []
    for d in devices if isinstance(devices, list) else []:
        if isinstance(d, dict) and isinstance(d.get("dev"), str) and re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", d["dev"]):
            out.append({"dev": d["dev"], "serial": str(d.get("serial") or "")[:64],
                        "product": str(d.get("product") or "")[:64]})
    return out[:16]


class Hub:
    def __init__(self) -> None:
        self.conns: dict[str, Conn] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.loop_thread: threading.Thread | None = None
        self._tries: dict[str, list[float]] = {}
        self._closing: set[asyncio.Task] = set()   # held: a task nobody holds can be collected mid-way

    def _too_often(self, peer: str) -> bool:
        now = time.monotonic()
        recent = [t for t in self._tries.get(peer, []) if now - t < 60]
        recent.append(now)
        self._tries[peer] = recent[-20:]
        return len(recent) > 12

    async def handle(self, request):
        from aiohttp import WSMsgType, web
        self.loop, self.loop_thread = asyncio.get_running_loop(), threading.current_thread()
        peer = request.remote or "?"
        if self._too_often(peer):
            return web.Response(status=429, text="too many tries\n")
        ws = web.WebSocketResponse(heartbeat=15.0, max_msg_size=MAX_MSG)
        await ws.prepare(request)
        nonce = secrets.token_hex(32)
        await ws.send_json({"type": "challenge", "v": 1, "nonce": nonce})
        try:
            msg = await ws.receive(timeout=HELLO_S)
            hello = json.loads(msg.data) if msg.type == WSMsgType.TEXT else None
        # (RecursionError: anyone on the network could send "[[[[..." -- it went up as an error in the log, and the
        # connection dropped, where a stick that proves nothing is turned away: the review, 2026-12-21)
        except (asyncio.TimeoutError, ValueError, TypeError, RecursionError):
            hello = None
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
        key = bytes.fromhex(key_hex)
        await ws.send_json({"type": "welcome", "mac": mac(key, f"puck-stick v1 welcome|{cnonce}|{nonce}")})
        conn = Conn(ws, stick, session_key(key, nonce, cnonce), hello.get("devices"),
                    str(hello.get("fw") or "")[:40], peer, key_hex)
        old = self.conns.get(stick)
        self.conns[stick] = conn
        if old is not None:
            old.fail_all()
            await old.ws.close(code=4409, message=b"replaced")
        log.info("stick %s connected from %s (%s; %s)", stick, peer, conn.fw or "?",
                 ", ".join(d["dev"] for d in conn.devices) or "nothing plugged in")
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                obj = unseal(conn.skey, b"S", msg.data, conn.seq_in)
                conn.seq_in = obj["seq"]
                if obj.get("type") == "usb":
                    fut = conn.pending.get(obj.get("id"))
                    if fut is not None and not fut.done():
                        fut.set_result(obj)
                elif obj.get("type") == "devices":
                    conn.devices = _devices(obj.get("devices"))
                    log.info("stick %s: %s", stick, ", ".join(d["dev"] for d in conn.devices) or "nothing plugged in")
        except Broken as e:
            log.warning("stick %s: %s; closing it", stick, e)
        finally:
            conn.fail_all()
            if self.conns.get(stick) is conn:
                del self.conns[stick]
            if not ws.closed:
                await ws.close()
            log.info("stick %s disconnected", stick)
        return ws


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
                closing = asyncio.ensure_future(conn.ws.close(code=4403, message=b"forgotten"))
                self._closing.add(closing)
                closing.add_done_callback(self._closing.discard)
            loop.call_soon_threadsafe(let_go)
        return None


HUB = Hub()


class StickUsb:
    """usb.Transport over a stick: one device on it, by vendor:product (and serial). Blocking, from a worker thread
    only: it waits on the event loop, which mustn't be the thread it is called from. lost: see "open" above."""

    def __init__(self, stick: str, dev: str, serial: str = "", hub: Hub | None = None,
                 lost: dict | None = None) -> None:
        self.hub = hub or HUB
        self.stick, self.dev, self.serial = stick, dev, serial
        if self.hub.live(stick) is None or self.hub.loop is None:
            raise Gone(f"the {stick} stick isn't connected")
        self._call("open", 3000, **({"lost": lost} if lost else {}))

    def _call(self, op: str, timeout_ms: int = 1000, **kw) -> dict:
        conn = self.hub.conns.get(self.stick)
        if conn is None or self.hub.loop is None:
            raise Gone(f"the {self.stick} stick isn't connected")
        if threading.current_thread() is self.hub.loop_thread:
            raise RuntimeError("StickUsb called on the event loop's own thread")
        wait = timeout_ms / 1000 + SLACK_S
        fut = asyncio.run_coroutine_threadsafe(
            conn.request(op, wait, dev=self.dev, serial=self.serial, timeout_ms=int(timeout_ms), **kw), self.hub.loop)
        try:
            reply = fut.result(wait + 1.0)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            raise Timeout(f"the {self.stick} stick didn't answer in time") from None
        if reply.get("ok") is True:
            return reply
        error, why = str(reply.get("error") or "usb"), str(reply.get("why") or "")[:200]
        if error == "timeout":
            raise Timeout(why or "no answer in time")
        if error == "gone":
            raise Gone(why or "the device isn't plugged in")
        raise UsbError(why or error)

    def write(self, ep: int, data: bytes, timeout_ms: int = 1000) -> int:
        reply = self._call("write", timeout_ms, ep=int(ep), data=base64.b64encode(bytes(data)).decode())
        return int(reply.get("n") or 0)

    def read(self, ep: int, size: int, timeout_ms: int = 1000) -> bytes:
        reply = self._call("read", timeout_ms, ep=int(ep), size=int(size))
        try:
            return base64.b64decode(str(reply.get("data") or ""), validate=True)
        except ValueError as e:
            raise UsbError("the stick sent bytes that weren't base64") from e

    def clear_halt(self, ep: int) -> None:
        self._call("clear_halt", 1000, ep=int(ep))

    def reset(self) -> None:
        self._call("reset", 5000)

    def close(self) -> None:
        try:
            self._call("close", 1000)
        except UsbError:
            pass


def status() -> list[dict]:
    """The sticks connected now, for "how are my machines" and the dashboard: no keys, no addresses' secrets."""
    return [{"stick": c.stick, "fw": c.fw, "since": c.since, "peer": c.peer, "devices": list(c.devices)}
            for c in list(HUB.conns.values()) if HUB.live(c.stick) is c]
