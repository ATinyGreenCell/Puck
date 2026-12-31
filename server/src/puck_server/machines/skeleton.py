"""A driver to copy, for a machine that doesn't exist. PUCKIFY.md, at the top of the repository, says what to do with it.

The machine is a pretend heating block, which speaks lines of text over TCP, as many small instruments do:

    ID?          PRETEND BLOCK 2.1       what it is
    TEMP?        23.4                    how warm it is, °C
    SET?         42.0, or OFF            what it is holding
    SET 42.0     OK                      heat to that and hold it, until it is told otherwise
    OFF          OK                      (and to anything it won't do: ERR, and why)

It isn't one of kinds.DRIVERS, so nobody can enrol one by mistake. tests/test_skeleton.py puts it there, beside a few lines
of Python that behave like the machine (tests/fake_block.py), and has it enrolled, asked, worked from its tab and cut off in
the middle, over the network and on a stick: so what stands here works, and keeps working.

What has to be known before the first line of a driver, answered here for this one:

- **What must never be left on?** Its heater: it holds a temperature until it is told OFF. So whatever heats it ends with
  OFF, however that ends; and where Puck itself is gone, its stick sends the OFF (LAST). A machine that has to go on when
  Puck goes, a PCR cycler in the middle of a run, is the other case: there `last` stays empty, and an act only starts it.
- **What is never sent?** CAL, which writes over its calibration. No method here sends it, and none sends a line that it
  was given from outside.
- **Is it the right one?** It is asked what it is before anything else: another machine may be at that address by now.
- **What does nobody know when the connection drops?** Whether the last thing asked was done. That is said as it is
  (Reading.unsure), and never taken for a yes or a no. One that it never got, or that it refuses (Wont), is a plain no.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from . import Machine, Reading, panel
from .kinds import Kind
from .panel import Control, Field, Live
from .wire import Lines, Wire, WireError, connect

SAYS, PORT = "PRETEND BLOCK", 5025
COLDEST, HOTTEST, LONGEST_MIN = 4.0, 99.0, 120
LAST = b"OFF\r\n"                        # sent by its stick, if the stick loses Puck while something is heating
EVERY_S, MINUTE_S = 1.0, 60.0             # how often it is asked how warm it is while it heats (and a test's are shorter)


# ---- its language ----

class Wont(WireError):
    """It heard, and says no: what was asked wasn't done, and nothing got lost on the way."""


class Block:
    """What it understands: a method for each thing Puck asks of it, with every value checked here, before it is sent.
    Written against wire.Wire, so it doesn't matter how the machine is reached."""

    def __init__(self, wire: Wire) -> None:
        self.lines = Lines(wire)
        self.about = self._ask("ID?")
        if not self.about.startswith(SAYS):
            raise WireError(f"what answers there isn't a heating block: it says {self.about[:40]!r}")

    def _ask(self, line: str) -> str:
        reply = self.lines.ask(line)
        if reply.startswith("ERR"):
            why = reply[3:].strip()[:80]
            raise Wont(f"it says {why!r}" if why else "it says no, and not why")
        return reply

    @staticmethod
    def _number(reply: str) -> float:
        try:
            return float(reply)
        except ValueError:
            raise WireError(f"it said {reply[:40]!r} where a number belongs") from None

    def temperature(self) -> float:
        return self._number(self._ask("TEMP?"))

    def holds(self) -> float | None:
        reply = self._ask("SET?")
        return None if reply == "OFF" else self._number(reply)

    def heat(self, c: float) -> None:
        if not COLDEST <= c <= HOTTEST:
            raise ValueError(f"{c} °C is out of its range")
        self._ask(f"SET {c:.1f}")

    def off(self) -> None:
        self._ask("OFF")


# ---- what Puck does with it ----

@dataclass(frozen=True)
class Look:
    about: str = ""
    now: float = 0.0
    holds: float | None = None
    trouble: str = ""


@contextmanager
def _open(m: Machine, last: bytes = b"") -> Iterator[Block]:
    """Connected to it, and sure that it is what answers there."""
    wire = connect(m.address, PORT, last=last)
    try:
        yield Block(wire)
    finally:
        wire.close()


def _look(m: Machine) -> Look:
    try:
        with _open(m) as block:
            return Look(block.about, block.temperature(), block.holds())
    except WireError as e:
        return Look(trouble=f"I can't reach {m.called}: {e}.")


LOOKS = panel.Looks(_look)


def _span(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.0f} min"


def _not_off(m: Machine, e: WireError) -> Reading:
    """It was told to switch off, and didn't say that it has. One that refuses is on; one that got lost may be either."""
    if isinstance(e, Wont):
        return Reading([f"{m.said} won't switch off: {e}. Look at it."], ok=False)
    return Reading([f"I lost {m.called} before it said that it was off, so I can't say whether it is. Look at it. ({e})"],
                   ok=False, unsure=True)


def off(m: Machine, job: panel.Job) -> Reading:
    job.at("Switching it off", 0.2)
    reached = is_off = False
    try:
        with _open(m) as block:
            reached = True
            block.off()
            is_off = True
            now = block.temperature()
    except WireError as e:
        if not reached:
            return Reading([f"I can't reach {m.called} to switch it off: {e}. Look at it."], ok=False)
        return Reading([f"{m.said} is off. How warm it is I can't say: {e}."]) if is_off else _not_off(m, e)
    return Reading([f"{m.said} is off, at {now:.0f} degrees."], detail={"title": "Off", "value": f"{now:.1f}", "unit": "°C"})


def heat(m: Machine, to: float, minutes: float, job: panel.Job) -> Reading:
    """Holds it at `to` for so long, then switches it off, and switches it off as well if anything goes wrong or they
    stop it."""
    curve = {"x0": 0, "dx": EVERY_S, "y": [], "x": "s", "what": "°C"}
    for_s = minutes * MINUTE_S
    reached = is_off = False
    try:
        with _open(m, LAST) as block:
            reached = True
            try:
                block.heat(to)
                until = time.monotonic() + for_s
                while (left := until - time.monotonic()) > 0:
                    now = block.temperature()
                    curve["y"].append(now)
                    job.so_far = {"curve": {**curve, "y": list(curve["y"])}}
                    job.at(f"{now:.1f} °C, {_span(left)} to go", 1 - left / for_s)
                    job.rest(min(EVERY_S, left))   # (it can be stopped here, and nowhere else)
            finally:
                block.off()
                is_off = True
    except WireError as e:   # (never reached, refused, lost: three different things to somebody who stands beside it)
        if not reached:
            return Reading([f"I can't reach {m.called}: {e}."], ok=False)
        return Reading([f"{m.said} didn't hold {to:g} degrees: {e}. It is off."], ok=False) if is_off else _not_off(m, e)
    return Reading([f"{m.said} held {to:g} degrees for {minutes:g} min, and it is off now."],
                   detail={"title": "Held", "value": f"{to:g}", "unit": "°C", "curve": curve,
                           "rows": [["for", f"{minutes:g} min"], ["at the end", f"{curve['y'][-1]:.1f} °C"]]})


class _Skeleton:
    """What machines/__init__.py asks of every kind: how it is, and the acts that can be asked for out loud."""
    ACTS = {"off"}
    ACT_S = 15.0

    async def status(self, m: Machine, secret: dict) -> Reading:
        return await asyncio.to_thread(self._status, m)

    def _status(self, m: Machine) -> Reading:
        if (job := panel.current(m.id)) is not None:   # (never asked in the middle of something: it says how that goes)
            return Reading([f"{m.said} is busy. {job.label}: {job.step or 'it has just begun'}."], busy=True)
        look = LOOKS.of(m, fresh=True)
        if look is None or look.trouble:
            return Reading([look.trouble if look else f"{m.said} didn't get round to answering."], ok=False)
        return Reading([f"{m.said} is at {look.now:.0f} degrees, " +
                        ("and off." if look.holds is None else f"holding {look.holds:g}.")], busy=look.holds is not None)

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        def switch_off() -> Reading:   # (whatever it is doing is stopped for it: "off" is never told that it is busy)
            return panel.now(m, panel.Job(m.id, action, "Switching it off"), lambda job: off(m, job), wait_s=5.0,
                             instead=True)
        return await asyncio.to_thread(switch_off)


SKELETON = _Skeleton()


# ---- its tab on the dashboard ----

class _Panel(panel.Panel):
    controls = (
        Control("heat", "Heat", "Holds a temperature for a while, then switches itself off.",
                (Field("to", "To", "number", value=37, low=COLDEST, high=HOTTEST, unit="°C"),
                 Field("minutes", "For", "number", value=10, low=1, high=LONGEST_MIN, unit="min")), main=True),
        Control("off", "Switch it off", "Whatever it is holding, and whoever told it to.", press="Off"),
    )
    longest_s = LONGEST_MIN * 60 + 30

    def live(self, m: Machine) -> Live:
        look = LOOKS.of(m)
        if look is None:   # (it isn't asked while it is doing something: that says how it is)
            job = panel.current(m.id)
            return Live(chips=[(job.step or job.label, "warn") if job is not None else ("asking it", "off")])
        if look.trouble:
            return Live(here=False, trouble=look.trouble, chips=[("not reached", "bad")])
        return Live(chips=[(f"{look.now:.1f} °C", ""),
                           ("off", "off") if look.holds is None else (f"holding {look.holds:g} °C", "warn")],
                    facts=[{"title": "The block", "rows": [["it is", look.about], ["at", m.address]], "lines": []}])

    def do(self, m: Machine, key: dict, control: str, values: dict, job: panel.Job) -> Reading:
        return heat(m, values["to"], values["minutes"], job) if control == "heat" else off(m, job)


PANEL = _Panel()


# ---- what the rest of Puck knows of it ----

def _forms(name: str) -> list[tuple[str, str]]:
    n = rf"(?:the |my )?{name}"
    return [(rf"(?:turn|switch|shut) (?:off {n}|{n} off)|{n} off", "off")]


KINDS = (Kind(
    "pretend-block", "your pretend heating block", SKELETON, what="a heating block", names=("heating block", "heat block"),
    reads="check how warm it is", acts="switch it off", never="I don't heat it unless you ask on its tab.",
    forms=_forms, its_words=r"\boff\b", says={"off": ("Switching {} off.", "switch {} off")},
    address=f"HOST on the home network, or stick:NAME where its Ethernet cable goes into a stick (port {PORT} is assumed)",
    port=PORT, panel="skeleton:PANEL"),)
