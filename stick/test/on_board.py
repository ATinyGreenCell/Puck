"""A real stick, on this computer's cable: new programs over the Wi-Fi, one after another, while its power goes at any moment
of it, and some that crash or hang. Nobody helps it: after each it has to be back with the program it should have.

    server/.venv/bin/python stick/test/on_board.py PROGRAM [--rounds 12] [--seed 1] [--log FILE] [--yes]

PROGRAM is puck_stick.bin, where tools/puck-stick build says that it is. The others are made from it: another number, another
build, and for the bad ones, every second, one instruction that is another. Puck's own code gives them (machines/sticknet.py),
run here for this alone: the Puck on its own machine isn't asked, and doesn't hear of it. A quarter of an hour for twelve.

The board's program and settings are written over, before and by this: `tools/puck-stick new NAME` makes a stick of it again.

"Its power goes" is the reset line of its USB-C socket. The chip starts as it does when it is plugged in, whatever it was in
the middle of; only the flash beside it keeps its power, which a plug that is pulled wouldn't leave it.
"""

import argparse
import asyncio
import contextlib
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import random
import re
import socket
import struct
import sys
import tempfile
import termios
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server" / "src"))

from aiohttp import web  # noqa: E402

from puck_server.machines import sticknet, sticks, stickware  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("puck_stick", str(ROOT / "tools" / "puck-stick"))
sys.dont_write_bytecode = True
tool = importlib.util.module_from_spec(importlib.util.spec_from_loader("puck_stick", _loader))
_loader.exec_module(tool)

NAME, PORT = "trial", 8011
KEEP_S, LOOK_S = 8.0, 5.0   # connected this long, a program is kept; what was at the stick's cables is waited for this long
BACK_S = 420.0          # for a round, whatever happens in it: three tries, and a trial that runs out
AWFUL = re.compile(r"Guru Meditation|abort\(\) was called|assert failed|stack overflow|Stack canary|heap corrupt|CORRUPT", re.I)
UNFAIR = re.compile(r"left off for an hour|in a row: back to the one before")      # (a good one takes the blame for a bad one)
WRONG = {               # what the bad ones do: in which function, and the instruction that makes it so
    "dies at its first instruction": ("", b"\0\0"),                              # c.unimp
    "hangs at its first instruction": ("", b"\x01\xa0"),                         # c.j to itself
    "crashes once it is up": ("link_start", b"\0\0")}


def where_is(function: str, program: Path) -> int:
    """0: the program's own beginning."""
    if not function:
        return 0
    m = re.search(rf"^ +0x([0-9a-f]+) +{function}$", program.with_suffix(".map").read_text(errors="replace"), re.M)
    if not m:
        raise ValueError(f"{program.with_suffix('.map')} doesn't say where {function} is")
    return int(m[1], 16)


def another(data: bytes, version: str, does: bytes = b"", there: int = 0) -> bytes:
    """This program by another number and as another build. does: the instruction in place of its own at that address."""
    out, changed = bytearray(data[:-32]), 0

    def put(at: int, new: bytes) -> None:
        nonlocal changed
        for i, b in enumerate(new, at):
            changed ^= out[i] ^ b
            out[i] = b
    put(48, version.encode().ljust(32, b"\0"))
    put(176, hashlib.sha256(f"{version} {does.hex()} {there}".encode() + data[176:208]).digest())
    if does:
        there, at = there or struct.unpack_from("<I", out, 4)[0], 24
        for _ in range(out[1]):                             # (its segments: where each is loaded, and how long it is)
            load, size = struct.unpack_from("<II", out, at)
            if load <= there < load + size:
                put(at + 8 + there - load, does)
                break
            at += 8 + size
        else:
            raise ValueError(f"0x{there:x} isn't in it")
    out[-1] ^= changed                                      # (the checksum over the segments, which the boot loader looks at)
    return bytes(out) + hashlib.sha256(out).digest()


class Cable:
    """The board's serial line: what it says, and the line that resets it."""

    def __init__(self, dev: str, log) -> None:
        self.log, self.awful, self.unfair, self.starts, self.least = log, [], [], 0, ""
        self.open(dev)

    def open(self, dev: str) -> None:
        self.fd, self.rest = os.open(dev, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK), b""
        raw = termios.tcgetattr(self.fd)
        raw[0], raw[1], raw[2], raw[3] = 0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0
        raw[4] = raw[5] = termios.B115200
        termios.tcsetattr(self.fd, termios.TCSANOW, raw)
        self._line(termios.TIOCM_RTS, False)                # (in this order: the other way round it is reset)
        self._line(termios.TIOCM_DTR, False)
        asyncio.get_running_loop().add_reader(self.fd, self._heard)

    def _line(self, which: int, on: bool) -> None:
        fcntl.ioctl(self.fd, termios.TIOCMBIS if on else termios.TIOCMBIC, struct.pack("I", which))

    async def power_goes(self, seconds: float = 0.2) -> None:
        self.say("---- its power goes")
        self._line(termios.TIOCM_RTS, True)
        await asyncio.sleep(seconds)
        self._line(termios.TIOCM_RTS, False)

    def say(self, line: str) -> None:
        self.log.write(f"{time.strftime('%H:%M:%S')} {line}\n")
        self.log.flush()

    def _heard(self) -> None:
        with contextlib.suppress(BlockingIOError):
            self.rest += os.read(self.fd, 65536)
        *lines, self.rest = self.rest.split(b"\n")
        for line in lines:
            line = re.sub(r"\x1b\[[0-9;]*m", "", line.decode("utf-8", "replace")).strip()
            line = re.sub(r"[^\x20-\x7e]", "?", line)
            if AWFUL.search(line):
                self.awful.append(line)
            if UNFAIR.search(line):
                self.unfair.append(line)
            if "ESP-IDF" in line and "2nd stage bootloader" in line:
                self.starts += 1
            if m := re.search(r"least left.*", line):       # (main.c says it now and then: heap, and each task's stack)
                self.least = m[0]
            self.say(line)

    def close(self) -> None:
        asyncio.get_running_loop().remove_reader(self.fd)
        os.close(self.fd)


def my_address() -> str:
    """This computer's, on the network that Puck's machine is on (nothing is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((tool.box().partition(":")[0], 9))
        return s.getsockname()[0]


def put_on(dev: str, build: Path | None, key: str, host: str, called: str = "") -> None:
    """The program and settings for this, or only the settings. The password goes through memory, and into no command."""
    ssid, psk = tool.wifi_here()
    with tempfile.TemporaryDirectory(prefix="puck-stick-", dir=os.environ["XDG_RUNTIME_DIR"]) as folder:
        rows = [("name", "string", NAME), ("key", "hex2bin", key), ("host", "string", host), ("port", "u16", str(PORT)),
                ("ssid", "string", ssid), ("psk", "string", psk), ("allow", "string", "2457:1002"), ("ethernet", "string", "on")]
        image = tool.settings_image(rows + ([("called", "string", called)] if called else []), Path(folder))
        done = tool.idf('cd "$1" && dev=$2 && shift 2 && exec esptool --chip esp32p4 -p "$dev" -b 921600 --before default-reset '
                        '--after hard-reset write-flash "$@"', str(build or folder), dev,
                        *(["--erase-all", "@flash_args"] if build else []), hex(tool.NVS_AT), str(image),
                        capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"the board didn't take it\n{(done.stdout + done.stderr)[-600:]}")


class Trial:
    def __init__(self, dev: str, cable: Cable, first: stickware.Image, seed: int) -> None:
        self.dev, self.cable, self.runs, self.rng = dev, cable, first, random.Random(seed)
        self.hub, self.web, self.cuts, self.took = sticks.Hub(), None, 0, []

    async def serve(self) -> None:
        app = web.Application()
        app.router.add_get(sticks.PATH, self.hub.handle)
        self.web = web.AppRunner(app, shutdown_timeout=0.2)
        await self.web.setup()
        await web.TCPSite(self.web, "0.0.0.0", PORT, reuse_address=True).start()

    async def puck_goes(self) -> None:
        self.cable.say("---- Puck goes, and is back in a moment")
        await self.hub.let_go()
        await self.web.cleanup()
        await asyncio.sleep(self.rng.choice((0.5, 4.0)))
        self.hub = sticks.Hub()
        await self.serve()

    def there(self) -> dict:
        conn = self.hub.live(NAME)
        return conn.about if conn and conn.about else {}

    async def until(self, true, seconds: float, what: str) -> float:
        start = time.monotonic()
        while not true():
            if time.monotonic() - start > seconds:
                raise SystemExit(f"NOT IN {seconds:.0f} s: {what}. It says of itself: {self.there() or 'nothing, it is not there'}")
            await asyncio.sleep(0.1)
        return time.monotonic() - start

    async def round(self, n: int, program: Path, does: str) -> None:
        function, instead = WRONG[does] if does else ("", b"")
        new = stickware.read_image(another(program.read_bytes(), f"90.{n}.0", instead, where_is(function, program)))
        what = f"round {n}: {new.version}, {'which ' + does if does else 'a good one'}"
        self.cable.say(f"---- {what}")
        cuts = [self.rng.uniform(0, 60) for _ in range(self.rng.choice((0, 1, 1, 2, 3)))]
        start = time.monotonic()

        async def give() -> None:
            await sticknet.take(new.data, self.cable.say, self.hub)
            with contextlib.suppress(stickware.NoUpdate):
                await sticknet.take(json.dumps({"builds": [new.build]}).encode(), self.cable.say, self.hub)
        giving, went = asyncio.create_task(give()), []
        for at in sorted(cuts):
            await asyncio.sleep(max(0.0, start + at - time.monotonic()))
            who = self.rng.choice(("stick", "stick", "Puck"))
            went.append(f"{who} at {at:.0f} s")
            if who == "Puck":
                giving.cancel()                             # (whoever asked for it is gone with it, and it goes on without)
                await asyncio.gather(giving, return_exceptions=True)
                await self.puck_goes()
            else:
                await self.cable.power_goes(self.rng.choice((0.2, 3.0)))
        self.cuts += len(cuts)
        if does:
            def over() -> bool:
                not_kept = sticknet.read()["not_kept"].get(new.build, {}).get(NAME)
                return bool(not_kept) and self.there().get("build") == self.runs.build and not self.there()["trial"]
        else:
            self.runs = new

            def over() -> bool:
                return self.there().get("build") == new.build and not self.there()["trial"]
        await self.until(over, BACK_S, what)
        await asyncio.gather(giving, return_exceptions=True)
        self.took.append(time.monotonic() - start)
        why = sticknet.read()["not_kept"].get(new.build, {}).get(NAME, {}).get("why", "")
        print(f"{what}: {'it went back: ' + why if does else 'it runs it, and keeps it'}, after {self.took[-1]:.0f} s"
              + (f"; no power: {', '.join(went)}" if went else ""), flush=True)


async def trial(args, dev: str, program: Path, log) -> int:
    host, key, first = my_address(), os.urandom(32).hex(), stickware.read_image(program.read_bytes())
    plan = [list(WRONG)[(n // 2 - 1) % len(WRONG)] if n % 2 == 0 else "" for n in range(1, args.rounds + 1)]
    with tempfile.TemporaryDirectory() as folder:
        sticks.keys_file = lambda: Path(folder) / "stick-keys.json"
        sticks.MY_NAME = ""
        sticks.KEEP_AFTER_S, sticks.LOOK_FOR_S = KEEP_S, LOOK_S
        sticknet.SETTLE_S, sticknet.QUIET_S, sticknet.LOOK_S, sticknet.AGAIN_S, sticknet.FOLLOW_S = 2.0, 0.0, 0.5, 5.0, 20.0
        sticks.set_stick_key(NAME, key)
        print(f"{first.version} ({first.build}) and the settings for this go on the board...", flush=True)
        await asyncio.to_thread(put_on, dev, program.parent, key, host)
        cable = Cable(dev, log)
        t = Trial(dev, cable, first, args.seed)
        try:
            await t.serve()
            took = await t.until(lambda: t.there().get("build") == first.build, 90, "it never came to this computer")
            print(f"it is there after {took:.0f} s: chip v{t.there()['rev'] // 100}.{t.there()['rev'] % 100}", flush=True)
            for n, does in enumerate(plan, 1):
                await t.round(n, program, does)
            # Puck's machine has another address, and the stick knows only its name
            cable.say("---- where it was told that Puck is, there is nobody")
            cable.close()
            await asyncio.to_thread(put_on, dev, None, key, "192.0.2.1", socket.gethostname().split(".")[0].lower())
            cable.open(dev)
            was = t.hub.conns.get(NAME)
            took = await t.until(lambda: t.there() and t.hub.conns.get(NAME) is not was, 120, "it didn't find this computer by its name")
            print(f"with a wrong address for Puck it found it by its name, after {took:.0f} s", flush=True)
        finally:
            with contextlib.suppress(OSError, ValueError):
                cable.close()
            await t.hub.let_go()
            if t.web:
                await t.web.cleanup()
    good = not cable.unfair and len(cable.awful) <= 4 * sum(map(bool, plan))         # (4: each may be tried again)
    print(f"{args.rounds} rounds, {t.cuts} power cuts, {cable.starts} starts, the longest round {max(t.took, default=0):.0f} s; "
          f"{cable.least}")
    for line in dict.fromkeys(cable.awful + cable.unfair):
        print(f"  it said {(cable.awful + cable.unfair).count(line)} times: {line[:160]}")
    return 0 if good else 1


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("program")
    p.add_argument("--rounds", type=int, default=12)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--log", default=os.devnull)
    p.add_argument("--yes", action="store_true", help="whatever is on that board may go")
    args = p.parse_args()
    try:
        program, dev = Path(args.program).resolve(), tool.port()
        revision, mac = tool.chip(dev)
        name = tool.boards().get(mac)
        print(f"an ESP32-P4 v{revision // 100}.{revision % 100} on {dev}, {mac}: {f'the {name} stick' if name else 'no stick yet'}")
        if not stickware.read_image(program.read_bytes()).fits({"board": tool.type_of(mac), "chip": "esp32p4", "rev": revision}):
            raise tool.Trouble("that program isn't for this board")
        tool.sure("Its program and its settings are written over: go on?", args.yes)
        with open(args.log, "a", encoding="utf-8") as log:
            return asyncio.run(trial(args, dev, program, log))
    except (tool.Trouble, ValueError, OSError) as e:
        print(f"on_board: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
