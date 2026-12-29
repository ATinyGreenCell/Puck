"""The program on a Puck stick, replaced over its connection (sticks.py, "update"; on the stick, main/update.c), and
which machine it serves: what is on its USB, and whether its Ethernet socket is used.

Each stick by its own name: as many as there are, on one network, each with what it needs for the machine beside it. What
gives all of them their new program, without anyone naming them, is sticknet.py; it does so by update() here.

The new program goes into flash beside the one that runs, and the stick restarts into it, on trial. It stays once it has
connected to Puck by itself, held that for over a minute, and sees what was plugged into the stick before, and the machine on
its Ethernet (sticks.Hub._try_out). One that crashes, hangs or doesn't get that far makes way for the one before it. So a stick that
could be reached before an update can be reached after it, whatever program for one was sent. (One from before updates
would neither be kept nor go: it isn't sent.) Its boot loader and the layout of its flash are what only the cable
changes (tools/puck-stick flash), and none of this touches them.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import ipaddress
import logging
import re
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .sticks import FIRST_BOARD, HUB, Conn, Hub, enrolled_on, expect, found, stick_keys
from .usb import Gone, Timeout

log = logging.getLogger(__name__)

PROJECT = "puck_stick"
CHIPS = {0x0012: "esp32p4"}
UPDATES = b'"not_kept"'  # in every program that can be on trial, and be replaced: it says so to Puck (main/update.c)
BOARD = 0x64426B50       # in front of the type of board that a program is for
MAX_IMAGE = 3 << 20      # an app slot (stick/partitions.csv)
PART = 12_288
TRIES = 3
ANSWER_S = 30.0          # the stick may be in the middle of a transfer for the machine on it
IN_USE_S = 600.0         # for the machine on it to be free
ABOUT_S = 10.0           # a stick that can be updated says so at once
BACK_S = 120.0           # for a stick whose connection dropped
TRIAL_S = 420.0          # from its restart until it has kept the new program, or gone back (five minutes, there)
LOOK_S = 0.5
# What a stick starts again for by itself, whatever program it runs (stick/main/main.c, wifi.c)
ALONE = ("half an hour without Puck", "ten minutes off the network")


class NoUpdate(Exception):
    """Why a stick doesn't run the new program, to be read."""


class NotKept(NoUpdate):
    """It ran it, and went back to the one before. started: how it came to that, as the stick says it. boot: that start.
    hopeless: it crashed or hung, that program and no other, and will again."""

    def __init__(self, why: str, runs: str, started: str, boot: str, hopeless: bool) -> None:
        super().__init__(f"the new program wasn't kept: {why}. It runs {runs} again")
        self.why, self.started, self.boot, self.hopeless = why, started, boot, hopeless


class NotBack(NoUpdate):
    """It restarted into it, and hasn't been heard of since: what became of that isn't known yet."""

    def __init__(self) -> None:
        super().__init__("it hasn't come back. With power and Wi-Fi it goes back to the program it had, by itself")


@dataclass(frozen=True)
class Image:
    """A program for a stick, as ESP-IDF builds it: an ESP32 app image with its description (esp_app_desc_t) in front."""
    data: bytes = field(repr=False)     # (a megabyte: it has no place in a log)
    version: str
    build: str               # of its ELF file's SHA-256, what a stick calls its own program by
    chip: str
    revisions: tuple[int, int]
    board: str = FIRST_BOARD

    def fits(self, about: dict) -> bool:
        return about["board"] == self.board and about["chip"] == self.chip \
            and self.revisions[0] <= about["rev"] <= self.revisions[1]

    def chips(self) -> str:
        return f"{self.chip} {rev(self.revisions[0])} to {rev(self.revisions[1])}"


def rev(n: int) -> str:
    """A chip's revision, as it is written: 302 is v3.2."""
    return f"v{n // 100}.{n % 100}"


def read_image(data: bytes) -> Image:
    """ValueError, in words, for anything but a whole program for a stick."""
    if len(data) < 32 + 256 + 32 + 32 or data[0] != 0xE9 or struct.unpack_from("<I", data, 32)[0] != 0xABCD5432:
        raise ValueError("that isn't a program for an ESP32")

    def text(at: int) -> str:
        return data[at:at + 32].split(b"\0")[0].decode("ascii", "replace")
    if text(80) != PROJECT:
        raise ValueError(f"that program is {text(80) or 'nameless'}, not a stick's")
    if len(data) > MAX_IMAGE:
        raise ValueError(f"that program is too big for a stick: {len(data) >> 10} KB")
    if data[23] != 1 or hashlib.sha256(data[:-32]).digest() != data[-32:]:
        raise ValueError("that program isn't whole")
    if UPDATES not in data:
        raise ValueError(f"that program ({text(48)}) is from before updates over Wi-Fi: a stick that ran it could only be "
                         "changed by its cable")
    chip, _, least, most = struct.unpack_from("<HBHH", data, 12)
    # (behind ESP-IDF's description comes ours, main/update.c. One without it is from before there was another board)
    board = text(292)[:28] if struct.unpack_from("<I", data, 288)[0] == BOARD else FIRST_BOARD
    return Image(data, text(48), data[176:184].hex(), CHIPS.get(chip, f"chip {chip:#x}"), (least, most), board)


async def _ask(conn: Conn, op: str, **kw) -> None:
    reply = await conn.request(op, ANSWER_S, kind="update", **kw)
    if reply.get("ok") is not True:
        raise NoUpdate(str(reply.get("why") or "it refused, and didn't say why")[:200])


async def _ready(hub: Hub, stick: str, wait_s: float, say: Callable[[str], None], over: Conn | None = None) -> Conn:
    """The stick's connection, once it has said what it runs, and that isn't on trial itself. over: one that has ended. (It
    can still be there for a moment, and three tries were used up on it at once: a test on a busy computer, 2026-12-23.)"""
    until, told, waiting = time.monotonic() + wait_s, False, False
    while True:
        conn = hub.live(stick)
        if conn is None or conn is over:
            if stick not in stick_keys():
                raise NoUpdate("Puck knows no stick by that name")
            if time.monotonic() >= until:
                raise NoUpdate("it isn't connected to Puck")
            if not waiting:
                say("it isn't connected: waiting for it")
                waiting = True
        elif conn.about is None:
            if conn.fw.startswith("softstick"):
                raise NoUpdate("that stick is a program on a computer, and is updated there")
            if time.monotonic() - conn.came > ABOUT_S:
                raise NoUpdate("its program is from before updates over Wi-Fi. It needs the cable once: "
                               "tools/puck-stick flash")
        elif not conn.about["trial"]:
            return conn
        elif not told:
            say(f"what it runs ({conn.about['fw']}) is on trial itself: waiting for the end of that")
            told, until = True, time.monotonic() + TRIAL_S
        elif time.monotonic() >= until:
            raise NoUpdate("what it runs is still on trial")
        await asyncio.sleep(LOOK_S)


async def in_a_run(stick: str) -> str:
    """Which machine on it is in the middle of something it was started on, a run of hours say, or "". (One that can't be
    reached isn't: it is off, or unplugged. A driver that has lost sight of a run says that it is still on: PUCKIFY.md.)"""
    from . import read, status
    for m in enrolled_on(stick, read()):
        if (await status(m, quiet=True)).busy:
            return m.called
    return ""


def frozen(_: Conn) -> str:
    """Why a stick isn't started again now, whoever asks for that, or "": while anything is frozen (freeze.py), Puck does
    nothing beside any machine that nobody has a hand in."""
    from . import frozen
    return "something is frozen" if frozen() else ""


async def _when_free(conn: Conn, say: Callable[[str], None], op: str, first: Callable[[], None] = lambda: None,
                     held: Callable[[Conn], str] = frozen, **kw) -> None:
    """An op that ends in the stick's restart, once the machine on it isn't in use, and nothing else is against it (held: that
    in words, or ""). first: just before each try. Gone or Timeout: it is restarting already, maybe."""
    until, waiting = time.monotonic() + IN_USE_S, False
    while True:
        why = held(conn)
        if not why and (with_it := await in_a_run(conn.stick)):
            why = f"{with_it} is in use"
        if not (why := why or held(conn)):                 # (once more: a machine can take seconds to say how it is)
            first()
            reply = await conn.request(op, ANSWER_S, kind="update", **kw)
            if reply.get("ok") is True:
                return
            if reply.get("error") != "busy":
                raise NoUpdate(str(reply.get("why") or "it refused, and didn't say why")[:200])
            why = "the machine on it is in use"
        if time.monotonic() >= until:
            raise NoUpdate(f"{why}, and was all this time: try again when that is over")
        if not waiting:
            say(f"{why}: it restarts when that is over")
            waiting = True
        await asyncio.sleep(2 * LOOK_S)


async def _send(conn: Conn, image: Image, say: Callable[[str], None], seen: set[str], held: Callable[[Conn], str]) -> None:
    """All of it, up to the restart. Gone or Timeout: it isn't all there. seen: what was plugged in, at any time of this."""
    def look() -> None:
        seen.update(found(conn))

    def before_it_restarts() -> None:
        look()
        expect(conn.stick, seen)
    size, told = len(image.data), 0
    look()
    await _ask(conn, "begin", size=size, data=base64.b64encode(hashlib.sha256(image.data).digest()).decode())
    for at in range(0, size, PART):
        await _ask(conn, "part", at=at, data=base64.b64encode(image.data[at:at + PART]).decode())
        look()
        if (done := min(at + PART, size) * 4 // size) > told:
            told = done
            say(f"{25 * done}% of it is there")

    try:
        await _when_free(conn, say, "install", before_it_restarts, held)
    except (Gone, Timeout):       # (what it runs when it returns says)
        pass


def blamed(a: dict) -> bool | None:
    """A stick runs the program from before a["not_kept"] again, and this is how it came to its last start. Did that one end its
    trial itself? None: that can't be told. (Its power was off, or it is the old program that crashed, or gave up on a Puck
    whose disk was still locked after a power cut: held against the new one, no stick was given that any more. The review of
    2026-12-28.)"""
    if a["started"] == "power" or a["why"] in ALONE and a["ran"] != a["not_kept"]:
        return False
    if a["ran"]:
        return a["ran"] == a["not_kept"]
    # (one from before 1.5.0 doesn't say which it was, but a crash names its program)
    whose = re.search(r"build ([0-9a-f]{16})", a["crash"]) if a["ran"] is None else None
    return whose[1] == a["not_kept"] if whose else None


def hopeless(a: dict, seen: bool = False) -> bool:
    """Its trial ended in a crash or a hang of its own: there is no use in trying that again. (One from before 1.5.0 can't say
    whose that was. It tells of the program it didn't keep for weeks, and may hang itself just as it is given that again:
    then it counts like any other try. seen: the new one was there a moment ago, so that it was.)"""
    its = blamed(a)
    return a["started"] in ("crash", "hang") and (seen if its is None else its)


async def _outcome(hub: Hub, before: Conn, image: Image, say: Callable[[str], None]) -> bool:
    """After the restart: True, it runs the new program, for good. False: it never took it. NoUpdate: it went back."""
    stick, start, told = before.stick, time.monotonic(), False
    while time.monotonic() < start + TRIAL_S:
        conn = hub.live(stick)
        if conn is before and time.monotonic() > start + ANSWER_S:
            return False
        if conn is not None and conn is not before and (a := conn.about):
            if a["build"] == image.build:
                if not a["trial"]:
                    return True
                if not told:
                    say(f"it is back, running {a['fw']}, on trial for a minute or so")
                    told = True
            elif a["not_kept"] == image.build and blamed(a) is False and stick not in hub.sent_back:
                # (Whoever pulled its plug, that says nothing of the program. The stick goes back to the one it had whenever
                # it starts again on trial, and this one is sent once more)
                say("its power was off while the new program was on trial" if a["started"] == "power" else
                    "the new program's trial was cut short, and not by itself")
                return False
            elif a["not_kept"] == image.build or told:
                raise NotKept(why(hub, stick, a), a["fw"], a["started"], a["boot"], hopeless(a, told))
            else:
                return False
        await asyncio.sleep(LOOK_S)
    raise NotBack


def why(hub: Hub, stick: str, about: dict) -> str:
    """It went back to the program before, for this."""
    if stick in hub.sent_back:
        return hub.sent_back[stick]
    where = " (" + ", ".join(x for x in (about["why"], about["crash"]) if x) + ")" if about["why"] or about["crash"] else ""
    return {"crash": "it crashed" + where,
            "hang": "it hung" + where,
            "low power": "the stick's power dipped while it was on trial",
            "restart": about["why"] or "it gave up by itself"}.get(about["started"], "it didn't last")


_UPDATING: set[tuple[int, str]] = set()


def at_it(hub: Hub) -> bool:
    """Is one of these under way now, on any stick?"""
    return any(h == id(hub) for h, _ in _UPDATING)


@contextlib.contextmanager
def _alone(hub: Hub, stick: str):
    """One at a time for each stick: every one of these ends in its restart."""
    me = (id(hub), stick)
    if me in _UPDATING:
        raise NoUpdate("it is being updated already")
    _UPDATING.add(me)
    try:
        yield
    finally:
        _UPDATING.discard(me)


async def update(stick: str, image: Image, say: Callable[[str], None], hub: Hub | None = None,
                 held: Callable[[Conn], str] = frozen) -> str:
    """The stick runs this program when it returns, for good, and says so. NoUpdate: it runs the one it had. held: what else
    keeps it from being started again now, in words."""
    hub = hub or HUB
    with _alone(hub, stick):
        return await _update(hub, stick, image, say, held)


async def _update(hub: Hub, stick: str, image: Image, say: Callable[[str], None], held: Callable[[Conn], str]) -> str:
    # (Not only as it is installed: a machine is gone for a moment after each measurement, and when the stick has just
    # started. A program that can't see it was kept then, in a storm of tests, 2026-12-23.)
    seen: set[str] = set()
    over = None
    for n in range(TRIES):
        conn = await _ready(hub, stick, BACK_S if n else 0.0, say, over)
        a = conn.about
        if a["build"] == image.build:
            return f"it runs {image.version} ({image.build}) already"
        if not image.fits(a):
            raise NoUpdate(f"that program is for a {image.board}, {image.chips()}, and this is a {a['board']}, "
                           f"{a['chip']} {rev(a['rev'])}")
        say(f"{a['fw']} ({a['build']}) now, {image.version} ({image.build}) coming: {len(image.data) >> 10} KB"
            if not n else "starting again")
        hub.sent_back.pop(stick, None)
        try:
            await _send(conn, image, say, seen, held)
        except (Gone, Timeout) as e:
            say(f"that didn't get through: {e}")
            over = conn if isinstance(e, Gone) else None
            continue
        say("restarting into it")
        if await _outcome(hub, conn, image, say):
            return f"it works, and stays: {image.version} ({image.build})"
        say("it is back with the program it had")
    raise NoUpdate(f"it didn't get through, {TRIES} times, or its power went each time. The stick runs what it ran")


async def _restarted(hub: Hub, before: Conn, op: str, say: Callable[[str], None], what: str, **kw) -> dict:
    """An op after which the stick starts again: what it says of itself once it has."""
    try:
        await _when_free(before, say, op, **kw)
    except (Gone, Timeout):
        pass
    say(what)
    until = time.monotonic() + BACK_S
    while time.monotonic() < until:
        now = hub.live(before.stick)
        if now is not None and now is not before and now.about:
            return now.about
        await asyncio.sleep(LOOK_S)
    raise NoUpdate("it hasn't come back yet")


async def back(stick: str, say: Callable[[str], None], hub: Hub | None = None) -> str:
    """The stick runs the program it had before this one. (One that keeps crashing is there for seconds at a time:
    that is enough.)"""
    hub = hub or HUB
    with _alone(hub, stick):
        conn = await _ready(hub, stick, BACK_S, say)
        hub.sent_back[stick] = "it was sent back by hand"
        try:
            now = await _restarted(hub, conn, "back", say, "restarting into the one before")
        except NoUpdate:
            if hub.live(stick) is conn:       # (it never went, and this is no reason for what becomes of it later)
                hub.sent_back.pop(stick, None)
            raise
    if now["build"] == conn.about["build"]:
        raise NoUpdate("it came back with the same program")
    from . import sticknet
    sticknet.of(hub).sent_back(stick, conn.about["build"], now["build"])
    return f"it runs {now['fw']} ({now['build']}) again"


def allow_with(devices: list[str]):
    """allow(), as run() takes it, for these devices."""
    async def job(stick: str, say: Callable[[str], None], hub: Hub | None = None) -> str:
        return await allow(stick, devices, say, hub)
    return job


async def allow(stick: str, devices: list[str], say: Callable[[str], None], hub: Hub | None = None) -> str:
    """The stick serves these devices ("2457:1002") from now on, and no others."""
    hub, want = hub or HUB, ",".join(dict.fromkeys(d.lower() for d in devices))
    if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}(,[0-9a-f]{4}:[0-9a-f]{4}){0,7}", want):
        raise NoUpdate("which devices? Each as VID:PID, like 2457:1002, eight at most")
    with _alone(hub, stick):
        conn = await _ready(hub, stick, BACK_S, say)      # (one that is stuck on what is plugged in comes and goes)
        if not conn.about["allow"]:
            raise NoUpdate("its program is from before that could be changed over Wi-Fi: update it first")
        if conn.about["allow"] == want:
            return f"it serves {want} already"
        now = await _restarted(hub, conn, "allow", say, "restarting", devices=want)
    if now["allow"] != want:
        raise NoUpdate(f"it still serves {now['allow']}")
    return f"it serves {want} now"


def ethernet_to(to: str):
    """ethernet(), as run() takes it."""
    async def job(stick: str, say: Callable[[str], None], hub: Hub | None = None) -> str:
        return await ethernet(stick, to, say, hub)
    return job


# What a stick may be told to go by, and the stick looks again (cable.c). Python's is_private is wider: 0.254.255.9 is, too
AT_HOME = [ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")]


def _ethernet(to: str) -> str:
    """As a stick keeps it: "on", "off" or "192.168.0.1/24". NoUpdate for anything else."""
    want = to.strip().lower()
    if want in ("on", "off"):
        return want
    try:
        at = ipaddress.IPv4Interface(want)
    except ValueError:
        at = None
    if at is None or "/" not in want or not 8 <= at.network.prefixlen <= 30:
        raise NoUpdate("its Ethernet is on, off, or an address for the stick beside a machine's own, like 192.168.0.1/24")
    if at.ip in (at.network.network_address, at.network.broadcast_address) or not any(at.ip in net for net in AT_HOME):
        raise NoUpdate(f"{at.ip} can't be the stick's address on a cable like that")
    return str(at)


async def ethernet(stick: str, to: str, say: Callable[[str], None], hub: Hub | None = None) -> str:
    """The stick's Ethernet socket is used from now on, or isn't. "on" finds out by itself what the cable leads to: a
    network that gives it an address, or a machine alone, which it gives one. A machine with a fixed address of its own
    needs the stick to have one beside it: "192.168.0.1/24"."""
    hub, want = hub or HUB, _ethernet(to)
    with _alone(hub, stick):
        conn = await _ready(hub, stick, BACK_S, say)
        if not conn.about["ethernet"]:
            raise NoUpdate("its program is from before its Ethernet could be used: update it first")
        if conn.about["ethernet"] == want:
            return f"its Ethernet is {want} already"
        now = await _restarted(hub, conn, "ethernet", say, "restarting", to=want)
    if now["ethernet"] != want:
        raise NoUpdate(f"its Ethernet is still {now['ethernet']}")
    return f"its Ethernet is {want} now"


def update_with(data: bytes):
    """update(), as run() takes it, with this program. For the stick "*", all of them: sticknet.take()."""
    async def job(stick: str, say: Callable[[str], None], hub: Hub | None = None) -> str:
        from . import sticknet
        hub = hub or HUB
        if stick == sticknet.ALL:
            return await sticknet.take(data, say, hub)
        image = read_image(data)
        # (Before it is sent. Noted afterwards, the net's own program could get in between: 39 times in 96, on a busy
        # computer, 2026-12-28)
        sticknet.of(hub).by_name(stick, image.build)
        return await update(stick, image, say, hub)
    return job


async def run(stick: str, job, tell: Callable[[dict], None], hub: Hub | None = None) -> None:
    """job (update_with(), back, allow_with(), ethernet_to()), told as it goes: {"say": ...} for each step, then
    {"ok": true or false, "say"}, and "begun": false where nothing was asked of any stick."""
    def say(text: str) -> None:
        log.info("the %s stick's program: %s", stick, text)
        tell({"say": text})
    try:
        done = await job(stick, say, hub)
        log.info("the %s stick's program: %s", stick, done)
        tell({"ok": True, "say": done})
    except ValueError as e:                    # (what was sent makes no sense)
        log.warning("the %s stick's program: %s", stick, e)
        tell({"ok": False, "say": str(e), "begun": False})
    except (NoUpdate, Gone, Timeout) as e:
        log.warning("the %s stick's program: %s", stick, e)
        tell({"ok": False, "say": str(e)})
    except Exception:
        log.exception("updating the %s stick", stick)
        tell({"ok": False, "say": "something went wrong in Puck itself: its log says what"})
