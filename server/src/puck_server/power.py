"""How fast the puck's battery is going, from the battery line it logs once a minute.

The puck's power chip (AXP2101) has a fuel gauge but no current meter, so "what's your power
draw?" can't be answered in milliwatts. It can be answered honestly as what the gauge shows: so
many percent an hour, and so many hours left at that rate. The puck logs its level once a minute
while a battery is fitted:

    PuckBoard: Battery: 61%, discharging, USB power no, 3762 mV; screen off; wake word gated, ...

The rate is taken between the moments the level stepped down, not the readings in between: the
gauge only reports whole percents, so the first reading at each new level is when it got there.
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

# Bounded everywhere: anything on the LAN can send to the log port.
BATTERY_LINE = re.compile(
    r"PuckBoard: Battery: (?P<level>\d{1,3})%, (?P<state>charging|discharging|full or idle), "
    r"USB power (?P<usb>yes|no)"
    r"(?:, (?P<mv>-?\d{1,5}) mV; screen (?P<screen>on|dim|off)"
    r"(?:; charger (?P<phase>[a-z][a-z -]{0,22}?) at (?P<charge_ma>-?\d{1,5}) mA, "
    r"USB (?P<usb_mv>-?\d{1,6}) mV)?"
    r"(?:; wake word (?P<gate>gated|non-stop), recognizer ran (?P<duty>\d{1,3})%)?)?")

GAP_S = 200            # readings come a minute apart: a longer silence means it was off, or away
WINDOW_S = 60 * 60     # the rate is over the last hour at most: what it is doing now
MIN_SPAN_S = 8 * 60    # and over at least this long, with at least two whole steps down
MIN_STEPS = 2


@dataclass(frozen=True)
class Reading:
    at: float                 # time.monotonic()
    level: int                # percent
    on_battery: bool          # discharging, and no USB power
    millivolts: int | None
    screen: str | None        # on | dim | off (firmware from 2026-12-14 on)
    gated: bool | None        # the wake word recognizer runs only around speech
    duty: int | None          # percent of the minute's audio it ran on
    phase: str | None = None       # the charger's own phase, while the USB is in
    charge_ma: int | None = None   # what it is set to give in constant current
    usb_mv: int | None = None


@dataclass(frozen=True)
class Drain:
    percent_per_hour: float
    level: int
    minutes: float            # how long the measurement spans

    @property
    def hours_left(self) -> float:
        return self.level / self.percent_per_hour if self.percent_per_hour > 0 else float("inf")


class BatteryHistory:
    """The puck's recent battery readings, fed every line of its log."""

    def __init__(self, keep: int = 300) -> None:
        self.readings: deque[Reading] = deque(maxlen=keep)

    def saw(self, line: str, now: float | None = None) -> bool:
        """Take a battery reading from a log line; False if the line isn't one."""
        m = BATTERY_LINE.search(line)
        if m is None:
            return False
        level = int(m["level"])
        if not 0 <= level <= 100:
            return False
        mv = int(m["mv"]) if m["mv"] is not None else None
        self.readings.append(Reading(
            at=time.monotonic() if now is None else now,
            level=level,
            on_battery=m["state"] == "discharging" and m["usb"] == "no",
            millivolts=mv if mv is not None and 2000 < mv < 5000 else None,
            screen=m["screen"],
            gated=None if m["gate"] is None else m["gate"] == "gated",
            duty=int(m["duty"]) if m["duty"] is not None else None,
            phase=(m["phase"] or "").strip() or None,
            charge_ma=int(m["charge_ma"]) if m["charge_ma"] is not None else None,
            usb_mv=int(m["usb_mv"]) if m["usb_mv"] is not None else None,
        ))
        return True

    def load_tail(self, path: Path, now_wall: datetime | None = None, now: float | None = None,
                  max_bytes: int = 256 * 1024, accept=None) -> int:
        """Read the last readings back from the puck's log file at startup, so a server restart
        doesn't cost twenty minutes of not knowing. The file's lines carry a time of day but no
        date: a time later than now is from yesterday, and anything older than the window is of
        no use. accept: which addresses' lines count (each line has its sender's), as when they
        arrive. Returns how many readings it took."""
        now_wall = now_wall or datetime.now()
        now = time.monotonic() if now is None else now
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - max_bytes))
                text = f.read().decode("utf-8", "replace")
        except OSError:
            return 0
        lines = text.splitlines()[1:] if size > max_bytes else text.splitlines()
        taken = 0
        for line in lines:
            stamp = line[:12]
            if BATTERY_LINE.search(line) is None:
                continue
            if accept is not None and not accept(line[13:].split(" ", 1)[0]):
                continue
            try:
                clock = datetime.strptime(stamp, "%H:%M:%S.%f").time()
            except ValueError:
                continue
            when = datetime.combine(now_wall.date(), clock)
            if when > now_wall:
                when -= timedelta(days=1)
            age = (now_wall - when).total_seconds()
            if age > WINDOW_S + GAP_S:
                continue
            if self.saw(line, now=now - age):
                taken += 1
        return taken

    def latest(self) -> Reading | None:
        return self.readings[-1] if self.readings else None

    def stretch(self, now: float | None = None) -> list[Reading]:
        """The latest unbroken run of readings on battery, oldest first: no USB power, no gap
        longer than GAP_S, never going up. Empty if the last reading is too old to be now."""
        now = time.monotonic() if now is None else now
        run: list[Reading] = []
        for r in reversed(self.readings):
            if not r.on_battery:
                break
            if run:
                newer = run[-1]
                if newer.at - r.at > GAP_S or r.level < newer.level:
                    break   # off for a while, or charged in between: a different stretch
            elif now - r.at > GAP_S:
                break       # nothing heard lately: not a measurement of now
            run.append(r)
        run.reverse()
        return run

    def drain(self, now: float | None = None) -> Drain | None:
        """Percent per hour over the last hour of the current stretch on battery, or None while
        there isn't enough of it to say."""
        run = self.stretch(now)
        if len(run) < 2:
            return None
        newest = run[-1].at
        run = [r for r in run if newest - r.at <= WINDOW_S]
        # When it reached each level: the first reading showing it.
        reached: list[tuple[int, float]] = []
        for r in run:
            if not reached or r.level < reached[-1][0]:
                reached.append((r.level, r.at))
        # The first entry is where the window happened to start, part way through a level: the
        # measurement runs from the first step down to the last.
        steps = reached[1:]
        if len(steps) < MIN_STEPS + 1:
            return None
        (top, t0), (bottom, t1) = steps[0], steps[-1]
        span = t1 - t0
        if span < MIN_SPAN_S or top <= bottom:
            return None
        rate = (top - bottom) * 3600 / span
        return Drain(percent_per_hour=rate, level=run[-1].level, minutes=span / 60)


@dataclass(frozen=True)
class Charge:
    """A charge, as the lines the puck logged describe it."""
    started: float
    ended: float
    from_level: int
    to_level: int
    cc_minutes: float          # in constant current, whose current the charger is set to
    cv_minutes: float          # in constant voltage, where it tapers away to nothing
    charge_ma: int             # what it was set to give
    from_mv: int | None
    to_mv: int | None
    phase: str | None
    finished: bool

    @property
    def minutes(self) -> float:
        return (self.ended - self.started) / 60

    @property
    def capacity_mah(self) -> float | None:
        """What the cell holds, worked out from the constant-current phase: there the charger
        gives a known current, so the charge it put in is current times time, and the gauge only
        has to say what fraction of the cell that filled. None until there is enough to divide
        by. An estimate: the gauge's percent is itself approximate.
        """
        gained = self.to_level - self.from_level
        if self.cc_minutes < 10 or gained < 15 or self.charge_ma <= 0:
            return None
        return (self.charge_ma * (self.cc_minutes / 60)) / (gained / 100)

    def current_ma(self, percent_per_hour: float) -> float | None:
        """A drain in percent an hour, as milliamps - which this chip cannot measure directly."""
        capacity = self.capacity_mah
        return capacity * percent_per_hour / 100 if capacity else None


def charge(history: BatteryHistory, now: float | None = None) -> Charge | None:
    """The charge going on now, or the one that just finished. None when it hasn't been on USB."""
    now = time.monotonic() if now is None else now
    run: list[Reading] = []
    for r in reversed(history.readings):
        if now - r.at > 12 * 3600:
            break
        if r.on_battery:
            break                     # back on the battery: that charge is over
        if run and run[0].at - r.at > GAP_S:
            break                     # a gap: an earlier charge, not this one
        run.insert(0, r)
    if len(run) < 3:
        return None
    phases = {r.phase for r in run if r.phase}
    if not phases & {"trickle", "pre-charge", "constant current", "constant voltage", "done"}:
        return None

    def minutes_in(name: str) -> float:
        when = [r.at for r in run if r.phase == name]
        return (max(when) - min(when)) / 60 if len(when) >= 2 else 0.0

    currents = [r.charge_ma for r in run if isinstance(r.charge_ma, int) and r.charge_ma > 0]
    return Charge(
        started=run[0].at,
        ended=run[-1].at,
        from_level=run[0].level,
        to_level=run[-1].level,
        cc_minutes=minutes_in("constant current"),
        cv_minutes=minutes_in("constant voltage"),
        charge_ma=max(currents) if currents else 0,
        from_mv=run[0].millivolts,
        to_mv=run[-1].millivolts,
        phase=run[-1].phase,
        finished=run[-1].phase == "done",
    )


def say_charge(run: Charge) -> str:
    """What Puck says about a charge. Honest about which numbers are estimates."""
    if not run.finished:
        said = f"Charging: {run.to_level} percent"
        if run.to_mv:
            said += f", {run.to_mv / 1000:.2f} volts"
        if run.phase and run.phase not in ("not charging", "unknown"):
            said += f", {run.phase}"
        return said + "."
    said = f"Charged from {run.from_level} to {run.to_level} percent in {say_hours(run.minutes / 60)}"
    capacity = run.capacity_mah
    if capacity:
        said += f". That puts the usable capacity at roughly {capacity:.0f} milliamp hours"
    return said + "."


def say_hours(hours: float) -> str:
    """4.4 -> "about 4 and a half hours"; 0.6 -> "about 35 minutes"."""
    if hours < 1:
        minutes = max(5, int(round(hours * 60 / 5)) * 5)
        return f"about {minutes} minutes"
    halves = int(round(hours * 2))
    whole, half = divmod(halves, 2)
    if whole == 1 and not half:
        return "about an hour"
    if whole == 1:
        return "about an hour and a half"
    return f"about {whole} and a half hours" if half else f"about {whole} hours"


# An update is a minute of radio and flash writes (1-1.5% of the battery) and a reboot; a cell
# near empty can brown out mid-write. On battery below this, an update waits for the charger.
UPDATE_MIN_BATTERY_PCT = 50
READING_FRESH_S = 180.0


def update_waits_for_power(level: int | None, on_battery: bool | None) -> bool:
    """Whether to hold an update back: on battery and below UPDATE_MIN_BATTERY_PCT. Unknown
    stays allowed (a puck without a battery reading, or firmware too old to give one)."""
    return bool(on_battery) and isinstance(level, int) and level < UPDATE_MIN_BATTERY_PCT
