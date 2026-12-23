"""A software Puck stick: serves USB devices plugged into this computer to Puck, the way a hardware stick will.

    python -m puck_server.machines.softstick add NAME
        a new stick called NAME: its key here (~/.config/puck/sticks/NAME.key, yours only) and on the box (through
        tools/puck, over ssh, on stdin: never on a command line)
    python -m puck_server.machines.softstick run NAME --allow 2457:1002 [--allow ...] [--box ws://HOST:8000/puck/stick/v1]
        serve those devices, and only those, until stopped; it reconnects by itself

Opening a device needs permission to it: a udev rule, as for the NanoDrop
    SUBSYSTEM=="usb", ATTR{idVendor}=="2457", ATTR{idProduct}=="1002", MODE="0660", GROUP="plugdev", TAG+="uaccess"
in /etc/udev/rules.d/70-nanodrop.rules. The protocol is in sticks.py.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hmac
import json
import logging
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

from .sticks import HEX64, MAX_MSG, STICK_ID, Broken, mac, seal, session_key, unseal
from .usb import Gone, LocalUsb, Timeout, UsbError, device_id, plugged_in

log = logging.getLogger("puck-stick")

FW = "softstick 1"
LOOK_S = 5.0          # how often what is plugged in is looked at again
KEYS = Path(os.environ.get("PUCK_CONFIG") or Path.home() / ".config" / "puck") / "sticks"


class Served:
    """The allowed devices, opened when asked for. Its methods block: they run in a worker thread, one at a time."""

    def __init__(self, allowed: list[tuple[int, int]]) -> None:
        self.allowed = allowed
        self.open: dict[tuple[str, str], LocalUsb] = {}
        self.lost: dict[tuple[str, str], tuple[list[tuple[int, bytes]], bool]] = {}   # (sticks.py, "open")

    def _drop(self, key: tuple[str, str]) -> None:
        self.lost.pop(key, None)
        d = self.open.pop(key, None)
        if d is not None:
            d.close()

    def do(self, req: dict) -> dict:
        op, dev, serial = req.get("op"), str(req.get("dev") or ""), str(req.get("serial") or "")
        try:
            vid, pid = device_id(dev)
        except ValueError:
            return {"ok": False, "error": "refused", "why": "not a vendor:product pair"}
        if (vid, pid) not in self.allowed:
            return {"ok": False, "error": "refused", "why": "not a device this stick serves"}
        key = (f"{vid:04x}:{pid:04x}", serial)
        try:
            timeout = min(max(int(req.get("timeout_ms") or 1000), 1), 60_000)
            if op == "close":
                self._drop(key)
                return {"ok": True}
            d = self.open.get(key)
            if d is None:
                d = self.open[key] = LocalUsb(vid, pid, serial)
            if op == "open":
                if lost := req.get("lost"):
                    self.lost[key] = ([(int(ep), base64.b64decode(data, validate=True)) for ep, data in lost["write"]],
                                      lost.get("reset") is True)
                return {"ok": True}
            if op == "write":
                data = base64.b64decode(str(req.get("data") or ""), validate=True)
                return {"ok": True, "n": d.write(int(req["ep"]), data, timeout)}
            if op == "read":
                size = min(max(int(req.get("size") or 64), 1), 65_536)
                return {"ok": True, "data": base64.b64encode(d.read(int(req["ep"]), size, timeout)).decode()}
            if op == "clear_halt":
                d.clear_halt(int(req["ep"]))
                return {"ok": True}
            if op == "reset":
                try:
                    d.reset()
                finally:
                    self._drop(key)   # (after a reset the handle is stale: the next op opens it again)
                return {"ok": True}
            return {"ok": False, "error": "refused", "why": f"no such op: {str(op)[:20]}"}
        except Timeout as e:
            return {"ok": False, "error": "timeout", "why": str(e)}
        except Gone as e:
            self._drop(key)
            return {"ok": False, "error": "gone", "why": str(e)}
        except UsbError as e:
            return {"ok": False, "error": "usb", "why": str(e)}
        except (KeyError, ValueError, TypeError):
            return {"ok": False, "error": "refused", "why": "a request it couldn't read"}

    def close(self) -> None:
        """The connection has ended. What is still open was in the middle of something, and Puck can't end it any more:
        a NanoDrop's lamp burned on, its arm held down, until somebody measured again (a review, 2026-12-22)."""
        for key, d in list(self.open.items()):
            writes, reset = self.lost.get(key, ([], False))
            for call, *args in [(d.write, ep, data) for ep, data in writes] + [(d.reset,)] * reset:
                try:
                    call(*args)
                except UsbError as e:
                    log.warning("%s was in use as the connection ended, and wouldn't be switched off: %s", key[0], e)
            self._drop(key)


async def serve_once(name: str, key: bytes, url: str, served: Served) -> None:
    import aiohttp
    async with aiohttp.ClientSession() as http, http.ws_connect(url, heartbeat=15.0, max_msg_size=MAX_MSG) as ws:
        first = await ws.receive(timeout=10)
        challenge = json.loads(first.data) if first.type == aiohttp.WSMsgType.TEXT else {}
        nonce = str(challenge.get("nonce") or "")
        if challenge.get("type") != "challenge" or not HEX64.fullmatch(nonce):
            raise Broken("the box didn't send a challenge")
        cnonce = secrets.token_hex(32)
        devices = await asyncio.to_thread(plugged_in, served.allowed)
        await ws.send_json({"type": "hello", "v": 1, "stick": name, "cnonce": cnonce, "fw": FW, "devices": devices,
                            "mac": mac(key, f"puck-stick v1 hello|{nonce}|{cnonce}|{name}")})
        second = await ws.receive(timeout=10)
        welcome = json.loads(second.data) if second.type == aiohttp.WSMsgType.TEXT else {}
        if not hmac.compare_digest(str(welcome.get("mac") or ""), mac(key, f"puck-stick v1 welcome|{cnonce}|{nonce}")):
            raise Broken("whatever answered isn't Puck (or it doesn't know this stick's key)")
        skey = session_key(key, nonce, cnonce)
        seq = {"out": 0, "in": 0}
        lock = asyncio.Lock()

        async def send(obj: dict) -> None:
            async with lock:
                seq["out"] += 1
                await ws.send_str(seal(skey, b"S", {**obj, "seq": seq["out"]}))

        async def watch(seen: list) -> None:
            while True:
                await asyncio.sleep(LOOK_S)
                now = await asyncio.to_thread(plugged_in, served.allowed)
                if [d["dev"] + d["serial"] for d in now] != [d["dev"] + d["serial"] for d in seen]:
                    log.info("now plugged in: %s", ", ".join(d["dev"] for d in now) or "nothing")
                    seen = now
                    await send({"type": "devices", "devices": now})

        log.info("connected to Puck at %s, serving %s", url, ", ".join(d["dev"] for d in devices) or "nothing yet")
        watcher = asyncio.create_task(watch(devices))
        try:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                req = unseal(skey, b"B", msg.data, seq["in"])
                seq["in"] = req["seq"]
                if req.get("type") == "usb":
                    reply = await asyncio.to_thread(served.do, req)
                    await send({"type": "usb", "id": req.get("id"), **reply})
        finally:
            watcher.cancel()
            await asyncio.to_thread(served.close)


async def run(name: str, key: bytes, url: str, served: Served) -> None:
    wait = 1.0
    while True:
        try:
            await serve_once(name, key, url, served)
            wait = 1.0
            log.info("Puck closed the connection")
        except Broken as e:
            log.warning("%s", e)
            wait = 30.0
        except (OSError, asyncio.TimeoutError, ValueError) as e:
            log.info("can't reach Puck at %s (%s)", url, type(e).__name__)
        except Exception as e:  # noqa: BLE001 -- the stick keeps trying; what went wrong is in the log
            log.warning("connection failed: %s: %s", type(e).__name__, e)
        await asyncio.sleep(wait)
        wait = min(30.0, wait * 2)


def _box_url() -> str:
    """ws://BOXHOST:8000/puck/stick/v1, from ~/.config/puck/box (BOX=user@host), as tools/puck finds the box."""
    conf = KEYS.parent / "box"
    try:
        m = re.search(r"(?m)^\s*BOX=[\"']?(?:[^@\s\"']+@)?([^\s\"':]+)", conf.read_text(encoding="utf-8"))
    except OSError:
        m = None
    if not m:
        raise SystemExit("no --box given and no BOX= in ~/.config/puck/box")
    return f"ws://{m[1]}:8000/puck/stick/v1"


def _key(name: str) -> bytes:
    path = KEYS / f"{name}.key"
    try:
        if path.stat().st_mode & 0o077:
            raise SystemExit(f"{path} can be read by others: chmod 600 it")
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise SystemExit(f"no key for a stick called {name}: python -m puck_server.machines.softstick add {name}")
    if not HEX64.fullmatch(text):
        raise SystemExit(f"{path} isn't a stick key")
    return bytes.fromhex(text)


def add(name: str) -> int:
    path = KEYS / f"{name}.key"
    if path.exists():
        print(f"there is already a key for {name} ({path}): remove it first to make a new one", file=sys.stderr)
        return 2
    key = secrets.token_hex(32)
    tool = Path(__file__).resolve().parents[4] / "tools" / "puck"
    done = subprocess.run([str(tool), "machines", "stick-key", name], input=key + "\n", text=True)
    if done.returncode:
        print("the box didn't take the key: nothing was kept here", file=sys.stderr)
        return done.returncode
    KEYS.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(key + "\n")
    print(f"stick {name}: key kept in {path} and on the box")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="puck-stick", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="what", required=True)
    a = sub.add_parser("add")
    a.add_argument("name")
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("--allow", action="append", required=True, help="VID:PID of a device to serve (repeatable)")
    r.add_argument("--box", help="ws://HOST:8000/puck/stick/v1 (default: the box in ~/.config/puck/box)")
    args = p.parse_args(argv)
    if not STICK_ID.fullmatch(args.name):
        print(f"{args.name!r} isn't a stick name: lower-case letters, digits, - and _", file=sys.stderr)
        return 2
    if args.what == "add":
        return add(args.name)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s puck-stick %(levelname)s: %(message)s",
                        datefmt="%H:%M:%S")
    try:
        allowed = [device_id(x) for x in args.allow]
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    served = Served(allowed)
    try:
        asyncio.run(run(args.name, _key(args.name), args.box or _box_url(), served))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
