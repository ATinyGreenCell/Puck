"""What all the sticks of the Puck net are to run, and how each comes to run it without anybody seeing to that one.

The programs for all of them are put here in one go (tools/puck-stick update --all): one for each type of board and chip that
is on the net. From then on a stick is given its own by itself (stickware.update), as soon as it is connected and nobody needs
the machine on it: now, or when it is switched on again in a month. Nobody looks for a board, or goes to it with a cable.

- The whole set or none of it. Each program is on the disk, whole, before anything goes by it, and then one rename puts the set
  in the place of the one before. A power cut or half an upload leaves that one.
- One stick at a time, whoever began that, and one with nothing plugged into it before the others. Also when Puck itself is
  started again in the middle: that it is giving one its program is on the disk before that stick restarts. The others wait
  for one that doesn't come back, for a day at most, unless one of them has kept that program already.
- A program that crashed or hung on one stick is given to nobody else, unless another has kept it already. When it only didn't
  get through to Puck, or didn't see a machine that was there before, that may have been the Wi-Fi, or somebody who pulled a
  plug: that stick is given it again, up to three times, and after the second time nobody else is for as long as it is there.
- Only what the program itself did counts against it: not a power cut, nor what the one before it does once it is back.
- Forward only, by its number. A stick keeps a program that is newer than the set's, one it was given by name, and one it was
  sent back to by hand, until there is another set.
- Not to one whose machine was just used, or is in the middle of something; nor while anything is frozen, or Puck stands down.
  That is looked at before the program is sent, and again as the stick is to restart into it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable, Collection
from pathlib import Path

from . import sticks, stickware
from .sticks import Conn, Hub, found, keep_names, stick_keys, write_whole
from .stickware import Image, NotBack, NoUpdate, NotKept, read_image, rev
from .usb import Gone, Timeout

log = logging.getLogger(__name__)

ALL = "*"                # in the place of a stick's name
SETTLE_S = 60.0          # one that has just come is let be this long: somebody may have switched it on to use it
QUIET_S = 120.0          # and so is one whose machine was just used
LOOK_S = 5.0
FOLLOW_S = 240.0         # whoever put the programs here waits this long for a stick that isn't free yet, and no longer
AGAIN_S, AT_MOST_S = 300.0, 6 * 3600.0      # until it is tried again where it didn't come to anything: twice as long each time
TRIES = 3                # of a program on one stick, before it is taken for one that doesn't work there
AWAY_S = 600.0           # one that left counts as there for so long: its Wi-Fi comes and goes
NOT_BACK_S = 86400.0     # the others wait so long for one that restarted into its new program, and wasn't heard of since
SEEN = ("fw", "build", "chip", "rev", "board")


# ---- what is kept: the set, and how each stick stands to it ----

def _file() -> Path:
    return sticks.keys_file().with_name("stick-net.json")


def _folder() -> Path:
    return sticks.keys_file().with_name("stick-programs")


def read() -> dict:
    """"programs": the set. "not_kept": {build: {stick: {"why", "power": that was a dip in its power, "times", "boot": which of
    its starts told of the last}}}. "by_name": {stick: [the builds that were chosen for it by hand: the one it runs, and one
    that is on its way]}. "seen": {stick: what it ran when it was last there, and "at", when that was}. "giving": {"stick",
    "build", "at"} while one is given its program, and until it is known what came of that. Only the Puck that runs writes it.
    OSError when it can't be read just now: taken for empty, it would be written over."""
    try:
        was = json.loads(_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        was = {}
    except (ValueError, RecursionError) as e:
        log.warning("what the Puck net is to run can't be read, and is begun anew: %s", e)
        was = {}

    def part(what: str, of=dict):
        return was[what] if isinstance(was, dict) and isinstance(was.get(what), of) else of()

    def like(what, **kinds) -> bool:
        return isinstance(what, dict) and all(isinstance(what.get(k), kind) for k, kind in kinds.items())
    seen = dict(fw=str, build=str, chip=str, rev=int, board=str, at=(int, float))
    net = {"programs": part("programs", list),
           "not_kept": {build: {stick: {"boot": "", **how} for stick, how in those.items() if like(how, why=str, power=bool, times=int)}
                        for build, those in part("not_kept").items() if isinstance(those, dict)},
           "by_name": {stick: [b for b in builds if isinstance(b, str)] for stick, builds in part("by_name").items()
                       if isinstance(builds, list)},
           "seen": {stick: a for stick, a in part("seen").items() if like(a, **seen)},
           "giving": g if like(g := part("giving"), stick=str, build=str, at=(int, float)) else {}}
    try:
        programs(net)
    except (KeyError, TypeError):
        net["programs"] = []
    return net


def programs(net: dict) -> list[Image]:
    """The set, without the programs themselves."""
    return [Image(b"", p["version"], p["build"], p["chip"], tuple(p["revisions"]), p["board"]) for p in net["programs"]]


def _number(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in version.split(".")) if re.fullmatch(r"\d{1,5}(\.\d{1,5}){1,3}", version) else ()


def _its_own(net: dict, a: dict) -> Image | None:
    """The set's program for a stick that says this of itself, if that isn't the one it runs."""
    p = next((p for p in programs(net) if p.fits(a)), None)
    return p if p and p.build != a["build"] else None


def _stays(net: dict, stick: str, a: dict, p: Image) -> str:
    """Why this stick isn't given that program at all, or ""."""
    if not () < _number(a["fw"]) < _number(p.version):
        return f"it runs {a['fw']}, which is " + ("newer than the net's" if _number(p.version) < _number(a["fw"]) else
                                                  "another than the net's by that number" if a["fw"] == p.version else
                                                  "one of its own") + ", and keeps it"
    if a["build"] in net["by_name"].get(stick, []):
        return f"{a['fw']} was chosen for it by hand, and it keeps that until the next update of them all"
    mine = net["not_kept"].get(p.build, {}).get(stick)
    if mine and mine["times"] >= TRIES:
        return f"it didn't keep {p.version}: {mine['why']}"
    worst, how = _others_trouble(net, stick, p)
    return f"{p.version} is given to nobody else, because {worst} didn't keep it: {how['why']}" \
        if how and how["times"] >= TRIES else ""


def _others_trouble(net: dict, stick: str, p: Image) -> tuple[str, dict | None]:
    """The other stick that had the most trouble with that program, and what that was. None once another has kept it. (A dip in
    one's power is that stick's own trouble, and nothing against the program.)"""
    if _kept(net, p.build):
        return "", None
    bad = {n: how for n, how in net["not_kept"].get(p.build, {}).items() if n != stick and not how["power"]}
    worst = max(bad, key=lambda n: bad[n]["times"], default="")
    return worst, bad.get(worst)


def _kept(net: dict, build: str) -> bool:
    """Some stick has kept that program: it works."""
    return any(s["build"] == build for s in net["seen"].values())


def _on_its_way(net: dict) -> str:
    """The stick that is being given its program of this set, by this Puck or the one before it, or ""."""
    on = net["giving"]
    if not on or all(p["build"] != on["build"] for p in net["programs"]):
        return ""
    long = stickware.IN_USE_S + stickware.TRIAL_S if _kept(net, on["build"]) else NOT_BACK_S
    return on["stick"] if 0 <= time.time() - on["at"] < long else ""


def _waits(net: dict, stick: str, p: Image, here: Collection[str]) -> str:
    """Why it isn't given it yet, or "": another hasn't come back from its own, or those who didn't keep this one are there
    (here), and are given it again."""
    if (other := _on_its_way(net)) and other != stick and other not in here:
        return f"{other} hasn't come back from its new program, and until it does no other is given one, for a day at most"
    worst, how = _others_trouble(net, stick, p)
    those = net["not_kept"].get(p.build, {})
    tries = sum(how["times"] for n, how in those.items() if n != stick and not how["power"] and n in here)
    # (two that wait to be given it again aren't in each other's way)
    return f"{worst} didn't keep {p.version}, and is given it again before any other: {how['why']}" \
        if how and tries >= (TRIES if stick in those else 2) else ""


def wants(net: dict, stick: str, a: dict) -> Image | None:
    """The program that this stick is to be given."""
    p = _its_own(net, a)
    return p if p and not _stays(net, stick, a, p) else None


def _none_for(net: dict, a: dict) -> str:
    """That there is no program for such a stick, or ""."""
    if not net["programs"] or any(p.fits(a) for p in programs(net)):
        return ""
    return f"there is no program for a {a['board']} with an {a['chip']} {rev(a['rev'])} among the net's: tools/puck-stick update --all " \
        "makes one"


def said(net: dict, stick: str, there: dict | None, here: Collection[str] = ()) -> str:
    """What is coming to a stick, or why nothing is, for the command line. there: what it says of itself, None for one that
    isn't connected. here: the names of all that are."""
    a = there or net["seen"].get(stick)
    p = _its_own(net, a) if a else None
    if p is None:
        return _none_for(net, a) if a else ""
    if net["giving"].get("stick") == stick and there and net["giving"]["build"] == p.build:
        return f"it is being given {p.version}"
    if stays := _stays(net, stick, a, p) or _waits(net, stick, p, here):
        return stays
    once = net["not_kept"].get(p.build, {}).get(stick)
    return (f"it didn't keep {p.version}: {once['why']}. " if once and once["times"] else "") \
        + f"it gets {p.version} by itself, as soon as " + ("its machine isn't needed for a moment" if there else "it is there again")


# ---- who sees to it ----

class Net:
    """For one hub, and on its event loop only."""

    def __init__(self, hub: Hub) -> None:
        self.hub, self.net = hub, read()
        self.giving = ""                                   # the stick that this Puck is giving its program now
        self.later: dict[str, tuple[float, float]] = {}    # when it is tried again, and how long that was put off
        self.left: dict[str, float] = {}                   # when one was last there
        self.task: asyncio.Task | None = None
        self.tellers: set[Callable[[str], None]] = set()
        self.owed = False                                  # something that couldn't be written down: the disk is full, say

    def save(self, net: dict | None = None) -> None:
        """What is known, or this in its place, and then only once it is on the disk."""
        net, self.owed = net or self.net, True
        write_whole(_file(), net)
        self.net, self.owed = net, False

    # A set comes in: each program (stage), and then which of them it is (put)

    def stage(self, image: Image) -> None:
        """Whole, and on the disk by its build. Nothing goes by it yet."""
        path = _folder() / f"{image.build}.bin"
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, new = tempfile.mkstemp(".new", f"{image.build}.", path.parent)     # (each its own: two may be sending the same)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(image.data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(new, path)
        except OSError:
            Path(new).unlink(missing_ok=True)
            raise
        keep_names(path.parent)                            # (before the set speaks of it)

    def load(self, build: str) -> Image:
        """ValueError for one that isn't there whole."""
        if not re.fullmatch(r"[0-9a-f]{16}", build):
            raise ValueError(f"{build[:40]!r} isn't a program's build")
        try:
            image = read_image((_folder() / f"{build}.bin").read_bytes())
        except OSError as e:
            raise ValueError(f"the program {build} isn't here ({e.strerror})") from None
        if image.build != build:
            raise ValueError(f"what is here as {build} is another program")
        return image

    def put(self, builds: list[str]) -> list[Image]:
        """These are the set from now on, and what happened to the one before is forgotten with it."""
        images = [self.load(b) for b in builds]
        if not images:
            raise ValueError("no program at all")
        for i, one in enumerate(images):
            if any(one.board == o.board and one.chip == o.chip and one.revisions[0] <= o.revisions[1]
                   and o.revisions[0] <= one.revisions[1] for o in images[:i]):
                raise ValueError(f"two programs for the same boards ({one.board})")
        self.save({**self.net, "programs": [{"version": i.version, "build": i.build, "chip": i.chip, "board": i.board,
                                             "revisions": list(i.revisions)} for i in images], "by_name": {},
                   "giving": self.net["giving"] if self.giving else {},        # (nor is anybody waited for that isn't back)
                   # (given again, the same ones are tried again. That they weren't kept before is told of until the next start)
                   "not_kept": {b: {s: {**how, "times": 0} for s, how in those.items()}
                                for b, those in self.net["not_kept"].items() if b in builds}})
        self.later.clear()
        for path in _folder().iterdir():                   # (ours, by their names, and none of this set's)
            if re.fullmatch(r"[0-9a-f]{16}(\.\w+)?\.(bin|new)", path.name) and path.name.removesuffix(".bin") not in builds:
                path.unlink(missing_ok=True)
        log.info("the Puck net is to run %s", ", ".join(f"{i.version} ({i.build}) on a {i.board}, {i.chips()}" for i in images))
        self.wake()
        return images

    # What the sticks say, and what is known from that

    def look(self) -> None:
        """Somebody took a stick off the net, maybe, or asks how they are."""
        if self._forget_the_gone():
            self.save()
        self.wake()

    def _forget_the_gone(self) -> bool:
        """Of a stick that Puck doesn't know any more nothing is kept: it stood in the way of the others for good."""
        from . import Unreadable, to_change
        try:
            known = to_change(sticks.keys_file()).keys()
        except Unreadable:                                 # (just now, or by a slip of somebody's: that isn't "none")
            return False
        return self._forget(lambda stick: stick not in known)

    def _forget(self, which: Callable[[str], bool]) -> bool:
        net, forgot = self.net, False
        for part in (net["by_name"], net["seen"], *net["not_kept"].values()):
            for stick in [s for s in part if which(s)]:
                del part[stick]
                forgot = True
        if net["giving"] and which(net["giving"]["stick"]):
            net["giving"], forgot = {}, True
        return forgot

    def heard(self, conn: Conn) -> None:
        """What it runs: said as it connects, and so when it has kept a new program."""
        a, stick, key = conn.about, conn.stick, hashlib.sha256(conn.key_hex.encode()).hexdigest()[:16]
        if a["trial"]:
            return
        self.wake()                                        # (whatever becomes of the rest: a full disk is one that is empty later)
        changed = self._forget_the_gone() or self.owed
        if self.net["seen"].get(stick, {}).get("key", key) != key:             # (another board goes by that name now)
            changed = self._forget(lambda s: s == stick)
        was, runs = self.net["seen"].get(stick, {}), {k: a[k] for k in SEEN}
        changed = changed or {k: was.get(k) for k in SEEN} != runs
        if self.net["not_kept"].get(a["build"], {}).pop(stick, None):          # (it keeps it after all)
            changed = True
        if stick != self.giving:
            # (After it had kept it: it kept crashing, or was sent back by hand)
            tries = TRIES if was.get("build") == a["not_kept"] else self._tries(stick, a)
            if tries and any(p.build == a["not_kept"] for p in programs(self.net)):
                self.not_kept(stick, a["not_kept"], stickware.why(self.hub, stick, a), a["started"], a["boot"], tries)
            if self.net["giving"].get("stick") == stick:   # (that is all that will be known of it)
                self.net["giving"], changed = {}, True
        if changed and (none := _none_for(self.net, a)):
            log.warning("the %s stick: %s", stick, none)
        if changed or time.time() - was["at"] > 600:       # (not to the disk each time that its Wi-Fi comes and goes)
            self.net["seen"][stick] = {**runs, "at": time.time(), "key": key}
            self.save()

    def _tries(self, stick: str, a: dict) -> int:
        """How many tries it counts for that this one runs the program from before a["not_kept"] again, and nobody was watching.
        (That is told of at each start from then on, for weeks: each start counts once, and only where it tells something new.)"""
        last, its = self.net["not_kept"].get(a["not_kept"], {}).get(stick), stickware.blamed(a)
        if its is False or last and (last["boot"] == a["boot"] or its is None and self.net["giving"].get("stick") != stick):
            return 0
        return TRIES if stickware.hopeless(a) else 1

    def gone(self, conn: Conn) -> None:
        self.left[conn.stick] = time.monotonic()
        seen = self.net["seen"].get(conn.stick)
        if seen and time.time() - seen["at"] > 600:
            seen["at"] = time.time()
            self.save()

    def not_kept(self, stick: str, build: str, why: str, started: str, boot: str, tries: int) -> None:
        if all(p.build != build for p in programs(self.net)):                  # (there is another set by now)
            return
        those = self.net["not_kept"].setdefault(build, {})
        times = min(TRIES, those.get(stick, {"times": 0})["times"] + tries)
        those[stick] = {"why": why, "power": started == "low power", "times": times, "boot": boot}
        self.save()

    def by_name(self, stick: str, build: str) -> None:
        """This one is chosen for it by hand. (So was the one it runs, maybe, and that stays: should the new one not last, it is
        back.)"""
        chosen, runs = self.net["by_name"].get(stick, []), self.net["seen"].get(stick, {}).get("build")
        self.net["by_name"][stick] = [*{b for b in chosen if b == runs and b != build}, build]
        self.save()

    def sent_back(self, stick: str, left: str, to: str) -> None:
        """By hand, from one program to the one before. From one of the net's, that is known already: it didn't keep that."""
        if all(p.build != left for p in programs(self.net)):
            self.by_name(stick, to)

    # Giving them their own

    def waiting(self) -> list[Conn]:
        """The sticks that are there, and are to be given a program."""
        return [c for c in list(self.hub.conns.values()) if c.about and wants(self.net, c.stick, c.about)
                and self.hub.live(c.stick) is c]

    def here(self) -> set[str]:
        """The names of all that are there, or were a moment ago."""
        now = time.monotonic()
        return {c.stick for c in list(self.hub.conns.values())} | {n for n, at in self.left.items() if now - at < AWAY_S}

    def _put_off_now(self, conn: Conn) -> bool:
        """It isn't given one before some time has passed, or before others have been."""
        return self.later.get(conn.stick, (0.0, 0.0))[0] > time.monotonic() \
            or bool(_waits(self.net, conn.stick, wants(self.net, conn.stick, conn.about), self.here()))

    def _another_is_at_it(self) -> bool:
        """A stick is given a new program by hand, or tries one, maybe from the Puck before this one."""
        now = time.monotonic()
        return bool(_on_its_way(self.net)) or stickware.at_it(self.hub) \
            or any(c.about and c.about["trial"] and now - c.came < stickware.TRIAL_S for c in list(self.hub.conns.values()))

    @staticmethod
    def _not_now(conn: Conn) -> str:
        """Why a stick isn't to start again this minute, or ""."""
        from . import standing_down
        if frozen := stickware.frozen(conn):
            return frozen
        if standing_down():
            return "Puck is standing down"
        return "the machine on it was just used" if time.monotonic() - conn.used <= QUIET_S else ""

    def _free(self, conn: Conn) -> bool:
        return not conn.about["trial"] and time.monotonic() - conn.came > SETTLE_S and not self._put_off_now(conn) \
            and not self._not_now(conn) and not self._another_is_at_it()

    def wake(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        """For as long as there is one to be given a program."""
        while waiting := self.waiting():
            conn = min((c for c in waiting if self._free(c)), key=lambda c: len(found(c)), default=None)
            if conn is None:
                await asyncio.sleep(LOOK_S)
                continue
            try:
                await self._give(conn)
            except Exception:  # noqa: BLE001 -- (one stick's trouble, and the others are given theirs)
                log.exception("giving the %s stick its program", conn.stick)
                self._put_off(conn.stick, None)

    def _through(self) -> None:
        """None is on its way any more."""
        self.net["giving"] = {}
        try:
            self.save()
        except OSError as e:                               # (owed: with whatever is said next)
            log.warning("what the sticks run isn't kept for now: %s", e)

    def _put_off(self, stick: str, p: Image | None) -> None:
        if p and all(p.build != q.build for q in programs(self.net)):          # (there is another set by now: that is another try)
            return
        wait = min(2 * self.later.get(stick, (0.0, AGAIN_S / 2))[1], AT_MOST_S)
        self.later[stick] = time.monotonic() + wait, wait

    async def _give(self, conn: Conn) -> None:
        stick, p = conn.stick, wants(self.net, conn.stick, conn.about)

        def say(text: str) -> None:
            log.info("the %s stick's program: %s", stick, text)
            for tell in list(self.tellers):
                tell(f"{stick}: {text}")
        self.giving, self.net["giving"] = stick, {"stick": stick, "build": p.build, "at": time.time()}
        try:
            # (Known to the Puck after this one as well. On a disk that takes nothing any more, nothing is begun)
            self.save()
            if with_it := await stickware.in_a_run(stick):
                raise NoUpdate(f"{with_it} is in the middle of something")
            image = await asyncio.to_thread(self.load, p.build)
            done = await stickware.update(stick, image, say, self.hub, self._not_now)
            self.later.pop(stick, None)
            self.net["seen"][stick] = {**self.net["seen"].get(stick, {}), **{k: conn.about[k] for k in SEEN},
                                       "fw": p.version, "build": p.build, "at": time.time()}
            self._through()
            say(done)
        except NotKept as e:
            self.net["giving"] = {}
            self.not_kept(stick, p.build, e.why, e.started, e.boot, TRIES if e.hopeless else 1)
            self._put_off(stick, p)
            say(str(e))
        except NotBack as e:                               # (what came of it, it says itself once it is: heard)
            self._put_off(stick, p)
            say(str(e))
        except (NoUpdate, ValueError, Gone, Timeout, OSError) as e:
            self._through()
            self._put_off(stick, p)
            say(f"not now: {e}. It is tried again by itself")
        finally:
            self.giving = ""

    async def follow(self, say: Callable[[str], None]) -> str:
        """Told as it goes, until every stick that is there has its program or can't have it now. Then how each is. NoUpdate
        when one didn't keep it."""
        from . import frozen, standing_down
        self.tellers.add(say)
        idle = time.monotonic()
        try:
            while True:
                now = time.monotonic()
                if self.giving:
                    idle = now
                elif all(self._put_off_now(c) for c in self.waiting()) or now - idle > FOLLOW_S or frozen() or standing_down():
                    break
                await asyncio.sleep(min(LOOK_S, 0.5))
        finally:
            self.tellers.discard(say)
        how = []
        for stick in sorted(stick_keys()):
            conn = self.hub.live(stick)
            a = (conn.about if conn else None) or self.net["seen"].get(stick)
            text = said(self.net, stick, conn.about if conn else None, self.here())
            if text or a:
                how.append(f"{stick}: {text or 'it runs ' + a['fw']}")
        how = "; ".join(how) or "no stick has ever been there"
        if any(one["times"] for p in programs(self.net) for one in self.net["not_kept"].get(p.build, {}).values()):
            raise NoUpdate(how)
        return how


def of(hub: Hub) -> Net:
    if hub.net is None:
        hub.net = Net(hub)
    return hub.net


async def take(data: bytes, say: Callable[[str], None], hub: Hub) -> str:
    """What was sent for all of them: one program of a set, or, once those are here, {"builds": [...]}: that is the set, and
    it is given to them."""
    net = of(hub)
    if data[:1] != b"{":
        image = read_image(data)
        await asyncio.to_thread(net.stage, image)
        return f"{image.version} ({image.build}) is here, for a {image.board}, {image.chips()}"
    builds = json.loads(data).get("builds")
    if not isinstance(builds, list) or not all(isinstance(b, str) for b in builds):
        raise ValueError("which programs? Their builds")
    net.put(builds)
    return await net.follow(say)
