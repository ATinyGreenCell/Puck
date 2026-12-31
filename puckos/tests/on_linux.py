"""PuckOS as the Linux program that it is on an instrument, tried whole: on screens of every kind, with somebody who calls
it over the network, killed in the middle of a run, tried beside another program that has to be put back, and working
through the controller of a pretend SimpliAmp (the one that Puck's own driver is tried on).

    ./build.sh linux && python3 tests/on_linux.py
    RUN="qemu-arm -cpu cortex-a8" PROGRAM=build/arm/puckos python3 tests/on_linux.py          the one for an ARM

It needs nothing but Python, and a C compiler for the program that is set aside."""

import contextlib
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = Path(os.environ.get("PUCKOS_BUILD", HERE.parent / "build"))
RUN = shlex.split(os.environ.get("RUN", ""))
PROGRAM = os.environ.get("PROGRAM", str(BUILD / "puckos"))
SLOW = 3 if RUN else 1                                     # another processor is played here: all of it takes longer
W, H = 800, 600


def free_port() -> int:
    """One that nothing has, below those the system hands out by itself: let go of here, such a one could be somebody else's before
    PuckOS opens it."""
    while True:
        with contextlib.suppress(OSError), socket.create_server(("127.0.0.1", random.randrange(20000, 32000))) as s:
            return s.getsockname()[1]


def until(what, seconds: float = 10.0, every: float = 0.05):
    """what(), once it is true"""
    end = time.monotonic() + seconds * SLOW
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(every)
    raise AssertionError(f"not within {seconds * SLOW:.0f} s: {getattr(what, '__name__', what)}")


class Puckos:
    """One that runs, and a hand for it."""

    def __init__(self, folder: Path, **told) -> None:
        self.folder = folder
        folder.mkdir(exist_ok=True)
        (folder / "keep").mkdir(exist_ok=True)
        self.fifo = folder / "hand"
        if not self.fifo.exists():
            os.mkfifo(self.fifo)
        self.port = told.pop("port", None) or free_port()
        told = {"keep": folder / "keep", "hand": self.fifo, "port": self.port, "input": "none", "puck": "yes", **told}
        self.out, self.err = [], []
        self.p = subprocess.Popen([*RUN, PROGRAM, *(f"{k}={v}" for k, v in told.items())], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for pipe, into in ((self.p.stdout, self.out), (self.p.stderr, self.err)):
            threading.Thread(target=self._reads, args=(pipe, into), daemon=True).start()
        self.key = until(self._key)

    @staticmethod
    def _reads(pipe, into) -> None:
        for line in pipe:
            into.append(line.rstrip("\n"))

    def _key(self) -> str:
        if self.p.poll() is not None:
            raise AssertionError(f"it ended: {self.err}")
        return next((line[4:] for line in self.out if line.startswith("key ")), "")

    def hand(self, line: str) -> bool:
        before = len(self.out)
        with open(self.fifo, "w") as f:
            f.write(line + "\n")
        said = until(lambda: next((x for x in self.out[before:] if x[:3] in ("ok ", "no ")), ""), 8)
        assert said[3:].strip() == line.strip(), said
        return said.startswith("ok")

    def quit(self) -> int:
        with contextlib.suppress(OSError):
            self.hand("quit")
        return self.p.wait(10 * SLOW)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()


# ---- the line to Puck, from the other end (server/src/puck_server/machines/puckos.py is the real one) ----

class Line:
    def __init__(self, port: int, key: str) -> None:
        self.s = socket.create_connection(("127.0.0.1", port), 10)
        self.f = self.s.makefile("rb")
        k = key.replace("-", "").encode()
        mac = lambda what, a, b: hmac.new(k, f"puckos v1 {what}|{a}|{b}".encode(), hashlib.sha256)
        nonce, mine = json.loads(self.f.readline())["nonce"], secrets.token_hex(16)
        self._say({"type": "hello", "v": 1, "cnonce": mine, "mac": mac("hello", nonce, mine).hexdigest()})
        said = json.loads(self.f.readline())
        if said["type"] != "welcome" or said["mac"] != mac("welcome", mine, nonce).hexdigest():
            raise PermissionError(said.get("why"))
        self.session, self.seq = mac("session", nonce, mine).digest(), 0

    def _say(self, what: dict) -> None:
        self.s.sendall(json.dumps(what).encode() + b"\n")

    def ask(self, ask: str, **more) -> dict:
        self.seq += 1
        text = json.dumps({"seq": self.seq, "ask": ask, **more}, ensure_ascii=False).encode()
        self.s.sendall(hmac.new(self.session, b"P" + text, hashlib.sha256).hexdigest().encode() + b" " + text + b"\n")
        line = self.f.readline().rstrip(b"\n")
        assert line[:64].decode() == hmac.new(self.session, b"I" + line[65:], hashlib.sha256).hexdigest(), line[:100]
        got = json.loads(line[65:])
        assert got["re"] == got["seq"] == self.seq
        return got

    def do(self, what: str, **with_) -> dict:
        return self.ask("do", what=what, **{"with": with_})

    def close(self) -> None:
        self.f.close()
        self.s.close()


# ---- pictures ----

def png(path: Path) -> bytes:
    """Its pixels, three bytes each. (pk_png takes nothing off them)"""
    data, at, packed = path.read_bytes(), 8, b""
    while at < len(data):
        n, kind = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8]
        if kind == b"IHDR":
            assert (int.from_bytes(data[at + 8:at + 12], "big"), int.from_bytes(data[at + 12:at + 16], "big")) == (W, H)
        if kind == b"IDAT":
            packed += data[at + 8:at + 8 + n]
        at += n + 12
    rows = zlib.decompress(packed)
    assert len(rows) == (W * 3 + 1) * H and not any(rows[::W * 3 + 1])
    return b"".join(rows[i + 1:i + W * 3 + 1] for i in range(0, len(rows), W * 3 + 1))


def pixel(raw: bytes, at: int, bits: int) -> tuple[int, int, int]:
    if bits == 16:
        v = raw[at] | raw[at + 1] << 8
        return (v >> 11) * 255 // 31, (v >> 5 & 63) * 255 // 63, (v & 31) * 255 // 31
    return raw[at + 2], raw[at + 1], raw[at]


def screens(folder: Path) -> None:
    kinds = [(800, 600, 32, 0), (800, 600, 16, 0), (800, 600, 24, 180), (600, 800, 16, 90), (600, 800, 32, 270), (1024, 600, 16, 0), (640, 480, 32, 0), (1280, 800, 24, 0), (480, 800, 16, 90)]

    def one(kind) -> None:
        w, h, bits, turn = kind
        name = f"{w}x{h}x{bits}"
        fb = folder / f"fb-{name}-{turn}"
        with Puckos(folder / f"{name}-{turn}", screen=f"file:{fb}:{name}", turn=turn, speed=20) as p:
            until(lambda: p.hand("find Protocols"))
            assert p.hand("tap Protocols") and p.hand("tap Colony PCR") and p.hand("tap Start")
            time.sleep(0.5)
            assert p.hand("tap Pause")                     # (it is drawn all the time: the two have to be of the same moment)
            assert p.hand("find Go on")
            shot, frame = folder / f"{name}-{turn}.png", b""
            for _ in range(20):
                p.p.send_signal(signal.SIGCONT)
                assert p.hand(f"shot {shot}")
                p.p.send_signal(signal.SIGSTOP)
                time.sleep(0.05)
                frame = fb.read_bytes()
                p.p.send_signal(signal.SIGCONT)
                if off_by(png(shot), frame, w, h, bits, turn)[0] < 0.01:
                    break
            many, most = off_by(png(shot), frame, w, h, bits, turn)
            assert many < 0.01, f"{name} turned by {turn}: {many:.1%} of its pixels are wrong, one by {most}"
            assert p.quit() == 0
            assert not any(fb.read_bytes())                # it leaves nothing on it
    with ThreadPoolExecutor(3 if RUN else 6) as pool:
        list(pool.map(one, kinds))


def off_by(shot: bytes, frame: bytes, w: int, h: int, bits: int, turn: int) -> tuple[float, int]:
    """Which part of a few thousand places on the screen doesn't have what the picture has there; and the most it is off by."""
    lw, lh = (h, w) if turn % 180 else (w, h)
    k = min(lw / W, lh / H)
    k = 1 if 1 <= k < 1.2 else k
    left, top, line, wrong, most, seen = (lw - round(W * k)) // 2, (lh - round(H * k)) // 2, w * bits // 8, 0, 0, 0
    dice = random.Random(5)
    for _ in range(4000):
        x, y = dice.randrange(2, W - 2), dice.randrange(2, H - 2)
        i = (y * W + x) * 3
        want = shot[i:i + 3]
        if k != 1 and any(abs(shot[i + d + c] - want[c]) > 6 for d in (-6, -3, 3, 6, -W * 3, W * 3, -W * 6, W * 6) for c in range(3)):
            continue                                       # (an edge: what is there once it is larger or smaller is another matter)
        x2, y2 = int((x + 0.5) * k) + left, int((y + 0.5) * k) + top
        X, Y = {0: (x2, y2), 90: (w - 1 - y2, x2), 180: (w - 1 - x2, h - 1 - y2), 270: (y2, h - 1 - x2)}[turn]
        got = pixel(frame, Y * line + X * bits // 8, bits)
        off = max(abs(a - b) for a, b in zip(got, want))
        seen += 1
        wrong += off > (9 if bits == 16 else 0 if k == 1 else 6)
        most = max(most, off)
    assert seen > 1500
    if left:                                               # beside it there is nothing
        assert not any(pixel(frame, (h // 2) * line + 3 * bits // 8, bits)) or turn % 180
    return wrong / seen, most


# ---- what it does ----

def called_from_afar(folder: Path) -> None:
    with Puckos(folder, speed=400, name="Bench 2", screen="none") as p:
        try:
            Line(p.port, "0000-0000-0000-0000-0000")
            raise AssertionError("anybody gets in")
        except PermissionError as e:
            assert "key" in str(e)
        a = Line(p.port, p.key)
        about = a.ask("about")
        assert about["name"] == "Bench 2" and about["kind"] == "thermal cycler" and {c["id"] for c in about["controls"]} >= {"run", "hold", "stop"}
        assert until(lambda: a.ask("how")["state"] == "idle")
        assert not a.do("run", protocol="None such")["ok"]
        got = a.do("run", protocol="Colony PCR", called="plate ü 3", volume="25")
        assert got["ok"] and "plate ü 3" in got["said"], got
        how = until(lambda: (h := a.ask("how"))["state"] == "runs" and h.get("percent", 0) > 10 and h, 20)
        assert how["job"] == "plate ü 3" and "plate ü 3" in how["says"]
        b = Line(p.port, p.key)                            # two at once
        assert b.ask("how")["state"] == "runs" and b.do("pause")["ok"]
        assert until(lambda: a.ask("how")["state"] == "paused")
        assert p.hand("tap Go on") if p.hand("find Go on") else a.do("resume")["ok"]
        assert until(lambda: b.ask("how")["state"] == "runs")
        assert until(lambda: b.ask("how")["state"] == "ready", 60)
        assert a.do("seen")["ok"] or a.do("stop")["ok"]
        runs = a.ask("runs")["runs"]
        assert len(runs) == 1 and runs[0]["called"] == "plate ü 3" and runs[0]["end"] == "finished", runs
        text = a.ask("run", file=runs[0]["file"])["text"]
        assert "begun by Puck" in text and "paused by Puck" in text
        # something of everything, for a second: nobody gets in like that, and it goes on
        dice, end = random.Random(3), time.monotonic() + 1.5
        while time.monotonic() < end:
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", p.port), 5) as s:
                s.sendall(bytes(dice.randrange(256) for _ in range(dice.randrange(3000))))
                if dice.random() < 0.5:
                    s.settimeout(0.02)
                    s.recv(100)
        c = Line(p.port, p.key)
        assert c.ask("how")["ok"]
        for line in (a, b, c):
            line.close()
        kept = folder / "keep"
        assert (kept / "puck").stat().st_mode & 0o777 == 0o600 and p.key in (kept / "puck").read_text()
        assert p.quit() == 0
    with Puckos(folder, screen="none") as p:               # the same key, and the same name, the next time
        assert Line(p.port, p.key).ask("about")["name"] == "Bench 2"
        a_key = p.key
    assert a_key in (folder / "keep" / "puck").read_text()


def the_power_goes(folder: Path) -> None:
    with Puckos(folder, speed=300, screen="none") as p:
        a = Line(p.port, p.key)
        until(lambda: a.ask("how")["state"] == "idle")
        assert a.do("run", protocol="Colony PCR")["ok"]
        until(lambda: a.ask("how").get("percent", 0) > 20, 30)
        p.p.kill()                                         # (as it is with the power: nobody tells it)
        p.p.wait()
    with Puckos(folder, screen="none") as p:
        a = Line(p.port, p.key)
        how = until(lambda: (h := a.ask("how"))["state"] in ("runs", "cut") and h)
        assert how["job"] == "Colony PCR", how
        if how["state"] == "cut":
            assert a.do("carry_on")["ok"]
        how = until(lambda: (h := a.ask("how"))["state"] == "runs" and h)
        assert how["percent"] > 15, how
        assert a.do("stop")["ok"]
        until(lambda: a.ask("how")["state"] == "idle")
        assert p.quit() == 0


# ---- through the controller that the instrument came with ----

def beside_the_original(folder: Path) -> None:
    sys.path.insert(0, str(HERE.parents[1] / "server" / "tests"))
    from fake_simpliamp import FakeSimpliAmp
    folder.mkdir()
    secret = folder / "secret"
    secret.write_text("a pretend one\n")
    fake = FakeSimpliAmp(secret=b"a pretend one", grants="Controller", plain=True, rate=60)
    fake.step_s = 0.05
    try:
        with Puckos(folder / "it", block=f"scpi:127.0.0.1:{fake.port}", secret=secret, screen="none") as p:
            a = Line(p.port, p.key)
            how = until(lambda: (h := a.ask("how"))["heard"] and h, 20)
            assert how["state"] == "idle" and "23 degrees" in how["says"], how
            assert "its own controller" in a.ask("about")["runs_by"]
            # one that ends by keeping it cold
            assert a.do("run", protocol="Colony PCR", called="plate 3")["ok"]
            until(lambda: fake.run, 15)
            assert fake.run["title"].startswith("plate_3_") or "plate" in fake.run["title"], fake.run["title"]
            how = until(lambda: (h := a.ask("how"))["state"] == "runs" and "at cycle" in h["says"] and h, 20)
            assert how["job"] == "plate 3"
            how = until(lambda: (h := a.ask("how"))["state"] == "ready" and h, 60)
            assert "keeps it at" in how["says"], how
            assert a.do("stop")["ok"]
            until(lambda: a.ask("how")["state"] in ("ready", "idle") and not fake.run, 20)
            # a temperature
            until(lambda: a.ask("how")["state"] == "ready" and a.do("seen")["ok"] or a.ask("how")["state"] == "idle", 20)
            until(lambda: not a.ask("how")["settling"], 20)
            assert a.do("hold", temp=60, lid=0)["ok"]
            until(lambda: fake.block["on"] and abs(fake.block["t"] - 60) < 0.5, 30)
            until(lambda: a.ask("how")["state"] == "holds")
            # PuckOS goes away and comes back: it is still at it
            assert p.quit() == 0
        assert fake.run and fake.block["on"]
        with Puckos(folder / "it", block=f"scpi:127.0.0.1:{fake.port}", secret=secret, screen="none") as p:
            a = Line(p.port, p.key)
            until(lambda: a.ask("how")["state"] == "holds", 30)
            assert a.do("stop")["ok"]
            until(lambda: a.ask("how")["state"] == "idle" and not fake.run and not fake.block["on"], 30)
            assert p.quit() == 0
        # nothing was ever asked of it that isn't on the list, and nothing that changes the instrument
        assert not {"download", "write", "writ", "upgrade", "reboot", "delete", "settings", "setting", "password"} & set(fake.asked), set(fake.asked)
        # with the wrong secret it says so
        secret.write_text("not that one\n")
        with Puckos(folder / "out", block=f"scpi:127.0.0.1:{fake.port}", secret=secret, screen="none") as p:
            a = Line(p.port, p.key)
            how = until(lambda: "can't say" in (h := a.ask("how"))["says"] and len(h["says"]) > 60 and h, 20)
            assert not how["heard"] and not a.do("hold", temp=37)["ok"]
            assert "not that one" not in json.dumps(how) + "".join(p.err)
    finally:
        fake.close()


# ---- set aside, and put back ----

ORIG = r"""
#include <fcntl.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>
int main(int n, char **v) {                                // draws on the screen for ever, as an instrument's own program does
    int size = atoi(v[2]), f = open(v[1], O_RDWR);
    volatile unsigned char *at = mmap(0, size, PROT_READ | PROT_WRITE, MAP_SHARED, f, 0);
    for (unsigned char c = 1;; c = c % 250 + 1) { for (int i = 0; i < size; i += 997) at[i] = c; usleep(5000); }
    return n;
}
"""


def set_aside(folder: Path) -> None:
    folder.mkdir()
    (folder / "orig.c").write_text(ORIG)
    name = f"orig{os.getpid() % 100000}"                   # (one of its own: there may be another test at it)
    subprocess.run(["gcc", "-O1", "-o", folder / name, folder / "orig.c"], check=True)

    def state(pid: int) -> str:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]

    def children(pid: int) -> list[int]:
        return [int(x) for t in Path(f"/proc/{pid}/task").iterdir() for x in (t / "children").read_text().split()]

    def one(way: str) -> None:
        lights = folder / f"{way}-lights" / "panel"
        lights.mkdir(parents=True)
        (lights / "max_brightness").write_text("100\n")
        (lights / "brightness").write_text("77\n")
        fb = folder / f"fb-{way}"
        size = 320 * 240 * 2
        fb.write_bytes(bytes([7]) * size)
        its = f"{name}{way}"[:15]
        os.link(folder / name, folder / its)
        orig = subprocess.Popen([folder / its, fb, str(size)])
        port = free_port()
        try:
            until(lambda: fb.read_bytes()[0] != 7)
            (folder / f"{way}-keep").mkdir()
            told = {"keep": folder / f"{way}-keep", "screen": f"file:{fb}:320x240x16", "port": port, "input": "none", "puck": "yes", "aside": "nobody" if way == "none" else its,
                    "minutes": 0.05 if way == "time" else 5}
            p = subprocess.Popen([*RUN, PROGRAM, *(f"{k}={v}" for k, v in told.items())], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env={**os.environ, "PUCKOS_LIGHTS": str(lights.parent)})
            if way == "none":                              # there is nothing by that name: it does nothing at all
                assert p.wait(30 * SLOW) == 1 and "Nothing was changed" in p.stderr.read()
                assert state(orig.pid) != "T"
                return
            key = p.stdout.readline().split()[1]           # (it has begun)
            until(lambda: state(orig.pid) == "T")
            mine = until(lambda: (c := children(p.pid)) and c[0])
            until(lambda: (lights / "brightness").read_text().split() != ["77"])
            if way != "time":
                a = Line(port, key)
                until(lambda: a.ask("how")["state"] == "idle")
                for _ in range(8):                         # nobody else draws on it now
                    assert set(fb.read_bytes()[::997]) == {0} or len(set(fb.read_bytes()[::997])) > 1
                    time.sleep(0.02)
            if way == "leaves":
                p.send_signal(signal.SIGTERM)
            elif way == "breaks":
                os.kill(mine, signal.SIGSEGV)
            elif way == "killed":
                os.kill(mine, signal.SIGKILL)
            elif way == "hangs":
                os.kill(mine, signal.SIGSTOP)
            elif way == "alone":                           # the one that looks after it is gone: then it does so itself
                p.kill()
            until(lambda: state(orig.pid) != "T", 25)
            until(lambda: not Path(f"/proc/{mine}").exists() or state(mine) == "Z", 10)
            before = fb.read_bytes()[0]
            until(lambda: fb.read_bytes()[0] != before)    # it goes on where it was,
            assert set(fb.read_bytes()[1:997]) == {7}      # and what was on the screen beside it is there again
            assert (lights / "brightness").read_text().split() == ["77"]
            code = p.wait(10)
            assert code == {"leaves": 0, "time": 0, "breaks": 1, "killed": 1, "hangs": 1, "alone": -9}[way] or (way == "hangs" and code == 0), (way, code, p.stderr.read())
        finally:
            orig.kill()
            orig.wait()
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, ("none", "leaves", "breaks", "killed", "hangs", "time", "alone")))


def not_while_it_is_at_work(folder: Path) -> None:         # somebody else's run is on: then nothing is set aside
    sys.path.insert(0, str(HERE.parents[1] / "server" / "tests"))
    from fake_simpliamp import FakeSimpliAmp
    folder.mkdir()
    (folder / "keep").mkdir()
    (folder / "secret").write_text("x\n")
    fake = FakeSimpliAmp(secret=b"x", grants="Controller", plain=True)
    fake.fake_run("somebody", remaining=500)
    its = f"idler{os.getpid() % 100000}"                   # (a name that nothing else here has: whatever has it would be stopped)
    (folder / "idler.c").write_text("#include <unistd.h>\nint main(void) { return pause(); }\n")
    subprocess.run(["gcc", "-o", folder / its, folder / "idler.c"], check=True)
    sleeper = subprocess.Popen([folder / its])
    try:
        p = subprocess.run([*RUN, PROGRAM, f"keep={folder / 'keep'}", f"block=scpi:127.0.0.1:{fake.port}", f"secret={folder / 'secret'}", f"screen=file:{folder / 'fb'}:320x240x16", "port=0", "input=none", f"aside={its}"],
                           capture_output=True, text=True, timeout=60 * SLOW)
        assert p.returncode == 1 and "is at work" in p.stderr and "Nothing was changed" in p.stderr, p
        assert Path(f"/proc/{sleeper.pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "S"
    finally:
        sleeper.kill()
        sleeper.wait()
        fake.close()


def told_wrong(folder: Path) -> None:
    folder.mkdir()
    for args, words in (([], "keep=DIR"), (["keep=x", "nonsense"], "keep=DIR"), (["keep=x", "what=1"], "keep=DIR"), ([f"keep={folder}/a/b/c"], "No such file"), ([f"keep={folder}", "block=scpi:somewhere", "port=0"], "isn't an address"),
                        ([f"keep={folder}", "block=laser"], "it is sim, or scpi"), ([f"keep={folder}", "screen=/dev/null", "port=0"], "/dev/null"), ([f"keep={folder}", "screen=file:x", "port=0"], "file:PATH"),
                        ([f"keep={folder}", f"block=scpi:127.0.0.1:1", f"secret={folder}/none", "port=0"], "No such file"), (["keep=x", "speed=0"], "keep=DIR"), ([f"keep={folder}", "speed=5", "block=scpi:127.0.0.1:1"], "keep=DIR")):
        p = subprocess.run([*RUN, PROGRAM, *args], capture_output=True, text=True, timeout=20 * SLOW, cwd=folder)
        assert p.returncode in (1, 2) and words in p.stderr, (args, p)


def main() -> int:
    tests = [screens, called_from_afar, the_power_goes, beside_the_original, set_aside, not_while_it_is_at_work, told_wrong]
    wanted = [t for t in tests if not sys.argv[1:] or t.__name__ in sys.argv[1:]]
    failed = 0

    def one(test) -> str:
        began = time.monotonic()
        try:
            test(at / test.__name__) if test is not screens else ((at / "screens").mkdir(), test(at / "screens"))
        except Exception:  # noqa: BLE001 -- all of it is wanted, whatever it is
            return f"FAILED {test.__name__}:\n{re.sub(r'(?m)^', '    ', traceback.format_exc())}"
        return f"{test.__name__}: {time.monotonic() - began:.1f} s"
    with tempfile.TemporaryDirectory(prefix="puckos-") as d, ThreadPoolExecutor(4) as pool:
        at = Path(d)
        for said in pool.map(one, wanted):
            failed += said.startswith("FAILED")
            print(said, flush=True)
    print(f"{len(wanted)} tests, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
