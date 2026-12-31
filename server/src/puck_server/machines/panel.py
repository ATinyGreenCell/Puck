"""A machine's panel: what the dashboard's tab for it can ask of it, and what the tab shows.

A kind of machine that has one (kinds.Kind.panel) gets a tab of its own on Puck's dashboard, and the same for agents
through the API (dash/panels.py). The page knows nothing about any machine: it draws what the panel says.

    class _Panel(panel.Panel):
        controls = (panel.Control("blank", "Blank", "The buffer against which everything is measured.",
                                  fields=(panel.Field("buffer", "Buffer", hint="TE, water"),), main=True), ...)
        def live(self, m) -> panel.Live: ...                           how it is now: asked every second or two, so cheap
        def do(self, m, secret, control, values, job) -> Reading: ...  does one; plain blocking code, in its own thread

What holds for every machine, whatever its panel says, is here and not left to each of them:

- nothing is done on a machine that you didn't let Puck act on, nor while Puck stands down;
- one thing at a time on each machine, whoever asked for it: by voice, on the page, or an agent (begin);
- what is asked is checked against the control's fields before the machine hears of it (settle);
- a control that says so asks twice (Control.sure);
- what is under way can be stopped, where its driver allows it: between two steps, where the machine can be left as it
  is (Job.go_on raises Stopped there). "Stand down" stops all of it so, a tap or a spoken "stop" what was asked for out
  loud, and Puck stops everything itself before it ends (let_go). A driver that is stopped, or fails, leaves its machine
  safe: its own care;
- a machine that has to be asked how it is, is asked now and then, by one at a time, and never while a job has it (Looks).

What came of an act is its Reading: `lines` are said out loud, `card` is what the watch shows, and `detail` what the page
does, any of

    {"title": "dsDNA, prep 3", "value": "612.4", "unit": "ng/µL", "lines": [...], "notes": [...],    lines: else the spoken ones
     "rows": [["260/280", "1.84"], ...],
     "curve": {"x0": 220, "dx": 1, "y": [...], "marks": [230, 260, 280], "x": "nm", "what": "counts of light"},
     "again": {"label": "Do it anyway", "with": {...}}}                           asked once more, with these settings too

and Job.so_far may have a "curve" while it goes on.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import secrets
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field

from . import Machine, Reading, frozen, secret, standing_down

log = logging.getLogger(__name__)

TEXT_MOST = 60          # a name, a buffer
NUMBERS_MOST = 8        # wavelengths typed into one box
CHOICES_SAID = 12       # of what there is to choose from, when what was given is none of it
LONGEST_S = 24 * 3600.0


# ---- what a panel is made of ----

@dataclass(frozen=True)
class Choice:
    id: str
    label: str
    about: str = ""


@dataclass(frozen=True)
class Field:
    """One setting of a control. type: text, number, numbers (several, "260, 280"), choice or switch."""
    id: str
    label: str
    type: str = "text"
    choices: tuple[Choice, ...] = ()
    value: object = ""                    # what it stands at before anybody touches it
    low: float | None = None
    high: float | None = None
    unit: str = ""
    hint: str = ""                        # in the empty box
    most: int = TEXT_MOST                 # letters of a text
    # Only while another field of the control stands at one of these: ("what", ("protein",))
    when: tuple[str, tuple[str, ...]] | None = None
    # A text that ends in a number goes on to the next one once it has been used: "prep 3", "prep 4"
    counts_up: bool = False
    hidden: bool = False                  # not on the page by itself: an act that wasn't done may offer it ("again")


@dataclass(frozen=True)
class Control:
    """Something that can be asked of a machine."""
    id: str
    label: str                            # on its button
    about: str                            # what it does, and what it costs: under the button
    fields: tuple[Field, ...] = ()
    main: bool = False                    # one of the few it is there for: a big button
    sure: str = ""                        # it asks twice: what the button says the second time
    press: str = ""                       # on its button, where that isn't its label: "Look", for "Look, lamp out"
    starts: bool = False                  # it starts a protocol run: needs the start scope, as by voice


@dataclass
class Live:
    """How a machine is now."""
    here: bool = True                     # it can be asked for something
    trouble: str = ""                     # what is wrong, in a sentence
    chips: list[tuple[str, str]] = field(default_factory=list)      # (words, "" | "warn" | "bad" | "off")
    # Cards with more about it: {"title", "rows": [[what, how much], ...], "lines": [...],
    #                            "dots": {"y": [...], "label": ..., "unit": ...}}: a small chart of one number over time
    facts: list[dict] = field(default_factory=list)
    why_not: dict[str, str] = field(default_factory=dict)           # {control: why it can't be done just now}
    readings: bool = False                # what it measures is kept with the readings (dash/readings.py)


class Panel:
    controls: tuple[Control, ...] = ()    # (one whose machines each have their own says so in asks and control: puckos.py)
    longest_s: float = 60.0               # one of its acts, at the most: an agent that waits for it waits this long

    def live(self, m: Machine) -> Live:
        raise NotImplementedError

    def do(self, m: Machine, key: dict, control: str, values: dict, job: "Job") -> Reading:
        raise NotImplementedError

    def asks(self, m: Machine) -> tuple[Control, ...]:
        """What can be asked of this one, for its tab. At once, never waiting for it: this is asked on the event loop."""
        return self.controls

    def control(self, m: Machine, cid: str) -> Control | None:
        return next((c for c in self.asks(m) if c.id == cid), None)


# ---- what is asked, checked ----

class Bad(ValueError):
    """What was asked for isn't something this control takes: said as it is."""


def _number(f: Field, given) -> float:
    if isinstance(given, bool) or not isinstance(given, (int, float, str)):
        raise Bad(f"{f.label}: a number")
    try:
        v = float(given.strip().replace(",", ".") if isinstance(given, str) else given)
    except ValueError:
        raise Bad(f"{f.label}: a number") from None
    if not math.isfinite(v):
        raise Bad(f"{f.label}: a number")
    if f.low is not None and v < f.low or f.high is not None and v > f.high:
        raise Bad(f"{f.label}: from {f.low:g} to {f.high:g}{' ' + f.unit if f.unit else ''}")
    return v


def settled(f: Field, given):
    """One value, checked against its field. Raises Bad."""
    if f.type == "choice":
        if given not in [c.id for c in f.choices]:
            some = ", ".join(c.id for c in f.choices[:CHOICES_SAID])
            raise Bad(f"{f.label}: one of {some}{f' and {len(f.choices) - CHOICES_SAID} more' if len(f.choices) > CHOICES_SAID else ''}")
        return given
    if f.type == "switch":
        if not isinstance(given, bool):
            raise Bad(f"{f.label}: true or false")
        return given
    if f.type == "number":
        return _number(f, given)
    if f.type == "numbers":
        if isinstance(given, str):   # ("260, 280", "260 280", "260;280"; a comma is never a decimal point here)
            given = [w for w in re.split(r"[\s,;]+", given) if w]
        if not isinstance(given, (list, tuple)) or len(given) > NUMBERS_MOST:
            raise Bad(f"{f.label}: up to {NUMBERS_MOST} numbers")
        return tuple(dict.fromkeys(_number(f, v) for v in given))
    if not isinstance(given, str):
        raise Bad(f"{f.label}: some words")
    # (one line of plain characters: it goes into the notebook, a file's name in a download, and onto a watch)
    words = " ".join("".join(c if c.isprintable() else " " for c in given).split())
    if len(words) > f.most:
        raise Bad(f"{f.label}: at most {f.most} letters")
    return words


def settle(control: Control, given: dict | None) -> dict:
    """What was asked for, checked: a value for each of the control's fields that applies, its own where none was given.
    Raises Bad."""
    given = dict(given or {})
    if unknown := [k for k in given if k not in {f.id for f in control.fields}]:
        raise Bad(f"{control.label} has no setting called {str(unknown[0])[:40]!r}")
    out: dict = {}
    for f in control.fields:
        value = given.get(f.id)
        if f.when is not None and out.get(f.when[0]) not in f.when[1]:
            if value not in (None, ""):   # (taken without a word, they would think it had counted)
                raise Bad(f"{f.label} goes with {' or '.join(f.when[1])} only")
            continue
        if value is None or value == "" and f.type not in ("text", "numbers"):
            if f.value is None:
                raise Bad(f"{f.label}: it needs one")
            value = f.value
        out[f.id] = settled(f, value)
    return out


# ---- one thing being done ----

# For what is asked for out loud, whether they have called it off since (machines.Act): each job begun for it asks that
CALLED_OFF: ContextVar[Callable[[], bool]] = ContextVar("called_off", default=lambda: False)
LOOKS_UP_S = 0.5        # one that waits (Job.rest) asks so often whether it is to go on


class Stopped(Exception):
    """They stopped it: raised by Job.go_on, between two steps."""


class Busy(Exception):
    def __init__(self, job: "Job") -> None:
        super().__init__(job.label)
        self.job = job

    def words(self, m: Machine) -> str:
        return f"{m.said} is busy: {self.job.label[:1].lower()}{self.job.label[1:]}, asked for by {self.job.by}."


class Job:
    """One thing being done on a machine, from the asking to what came of it. Its driver says how far it is (at) and
    asks between steps whether to go on (go_on); whoever looks on reads the rest (told)."""

    def __init__(self, machine: str, do: str, label: str = "", values: dict | None = None, by: str = "voice") -> None:
        self.id, self.machine, self.do, self.label = secrets.token_hex(6), machine, do, label or do
        self.values, self.by = dict(values or {}), by
        self.began, self._from = time.time(), time.monotonic()
        self.step, self.share = "", 0.0       # what it is doing now, and how much of it all is done (0 to 1)
        self.so_far: dict | None = None       # what can be shown already: a curve getting better as it is measured
        self.over, self.ok, self.stopped = False, False, False
        self.took_s, self.ended = 0.0, 0.0    # (ended: monotonic)
        self.reading: Reading | None = None
        self._stop, self._called_off = threading.Event(), CALLED_OFF.get()

    def at(self, step: str, share: float) -> None:
        """Now doing this, with so much of it all behind it. (It never goes back: a step done twice isn't progress
        undone.)"""
        self.step, self.share = step, min(1.0, max(self.share, share))

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()

    def go_on(self) -> None:
        """Raises Stopped if it isn't to: they have stopped it, called off what they had asked for out loud, or said
        "stand down". (Until the review of 2026-12-23 only the first counted, and a blank flashed on to its end after
        "I won't act on any machine".)"""
        if self._called_off() or standing_down() or frozen(self.machine):
            self.stop()
        if self.stopping:
            raise Stopped(self.label)

    def rest(self, seconds: float) -> None:
        """Waits this long, or until it isn't to go on."""
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > 0:
            self._stop.wait(min(left, LOOKS_UP_S))
            self.go_on()
        self.go_on()

    def told(self) -> dict:
        over, r = self.over, self.reading       # (in this order: once it is over, its reading is there)
        return {"id": self.id, "do": self.do, "label": self.label, "with": self.values, "by": self.by,
                "began": self.began, "took_s": round(self.took_s if over else time.monotonic() - self._from, 1),
                "step": self.step, "share": round(self.share, 3), "stopping": self.stopping and not over,
                "over": over, "ok": over and self.ok, "stopped": over and self.stopped,
                "so_far": None if over else self.so_far,
                "lines": list(r.lines) if r is not None else [], "detail": r.detail if r is not None else None}


_now: dict[str, Job] = {}      # what each machine is doing, or did last
_changed = threading.Condition()
_holds: dict[str, threading.Lock] = {}      # who speaks to a machine: a job, or a look at how it is


def _hold(mid: str) -> threading.Lock:
    return _holds.setdefault(mid, threading.Lock())


def current(mid: str) -> Job | None:
    """What this machine is doing now."""
    job = _now.get(mid)
    return job if job is not None and not job.over else None


def last(mid: str) -> Job | None:
    """What it is doing now, or did last (since Puck started)."""
    return _now.get(mid)


def going(by: str = "") -> list[Job]:
    """Everything that is being done, on any machine (by: only what was asked for so, "voice")."""
    return [job for job in list(_now.values()) if not job.over and by in ("", job.by)]


def begin(job: Job, wait_s: float = 0.0) -> Job:
    """The machine is this job's until end(). Raises Busy while another has it (after wait_s of waiting for it)."""
    until = time.monotonic() + wait_s
    with _changed:
        while (was := _now.get(job.machine)) is not None and not was.over:
            if (left := until - time.monotonic()) <= 0:
                raise Busy(was)
            _changed.wait(left)
        _now[job.machine] = job
    return job


def end(job: Job, reading: Reading, stopped: bool = False) -> Reading:
    with _changed:
        job.reading, job.ok, job.stopped = reading, reading.ok and not stopped, stopped
        job.ended, job.share = time.monotonic(), 1.0
        job.took_s = job.ended - job._from
        job.over = True
        _changed.notify_all()
    return reading


def done(m: Machine, job: Job, do: Callable[[Job], Reading]) -> Reading:
    """Does it, in this thread, and ends the job, which has begun. Whatever happens in there, it has an end: without one
    the machine would be taken for ever."""
    reading, stopped = None, False
    try:
        with _hold(m.id):
            job.go_on()   # (stopped while it waited for the machine, it isn't begun at all)
            reading = do(job)
        stopped = job.stopping and not reading.ok   # (a driver that said so itself: its lamp out, nothing kept)
    except Stopped:
        reading, stopped = Reading(["Stopped."], ok=False), True
    except Exception as e:  # noqa: BLE001
        log.exception("machine %s: %s went wrong", m.id, job.do)
        reading = Reading([f"Something went wrong, so I can't say whether it was done ({type(e).__name__}). Look at "
                           f"{m.called}."], ok=False, unsure=True)
    finally:
        end(job, reading or Reading([f"Puck was stopped in the middle of it. Look at {m.called}."], ok=False,
                                    unsure=True), stopped)
        log.info("machine %s: %s, from %s (%s, %.1f s)", m.id, job.do, job.by,
                 "stopped" if stopped else "done" if job.ok else "not done", job.took_s)
    return job.reading


def now(m: Machine, job: Job, do: Callable[[Job], Reading], wait_s: float = 1.0, instead: bool = False) -> Reading:
    """For a driver's act(), which is asked for out loud: the same job as one from the page, done in this thread.
    instead: what is under way is stopped for it, as "switch it off" means to, and has wait_s to end."""
    if instead and (was := current(m.id)) is not None:
        was.stop()
    try:
        begin(job, wait_s)
    except Busy as e:
        return Reading([e.words(m)], ok=False)
    return done(m, job, do)


class Looks:
    """How a machine is, where it has to be asked (ask(m), whatever that gives, never raising). The page wants to know
    every second or two, in as many tabs as are open; the machine is asked at most every `every_s`, by one at a time, and
    never while a job has it: most take one thing at a time, and some lose count of what they are doing. Whoever comes in
    between is given the last look, or None where there is none: none yet, or only one from before the machine was last
    worked, which says nothing of it any more."""

    def __init__(self, ask: Callable[[Machine], object], every_s: float = 5.0) -> None:
        self.ask, self.every_s = ask, every_s
        self._last: dict[str, tuple[float, str, object]] = {}

    def of(self, m: Machine, fresh: bool = False):
        """fresh: asked now, if nobody else has it for longer than that takes (someone asked out loud, and waits)."""
        at, where, had = self._last.get(m.id, (0.0, "", None))
        job = last(m.id)
        if where != m.address or job is not None and (not job.over or at < job.ended):
            had = None                              # (where: none yet, or it was enrolled again somewhere else)
        if had is not None and not fresh and time.monotonic() - at < self.every_s:
            return had
        hold = _hold(m.id)
        if not hold.acquire(timeout=self.every_s if fresh or had is None and current(m.id) is None else 0):
            return had
        try:
            got = self.ask(m)
            self._last[m.id] = (time.monotonic(), m.address, got)
            return got
        finally:
            hold.release()


# ---- asked for from the dashboard ----

class Refused(Exception):
    """It isn't begun, and why: said as it is. `again`: asked once more with sure=True, it is."""

    def __init__(self, words: str, again: bool = False, busy: bool = False) -> None:
        super().__init__(words)
        self.words, self.again, self.busy = words, again, busy


def why_not(m: Machine) -> str:
    """Why nothing is done on this machine just now, or ""."""
    if not m.may("act"):
        return (f"Puck may only look at {m.called}, not act on it. You can let it: tools/puck machines scopes {m.id} "
                "read,act")
    if frozen(m.id):
        return f"{m.said} is frozen: Puck does nothing there until you resume."
    if standing_down():
        return "Puck is standing down: it acts on none of your machines until it stands up again."
    return ""


_going: set[asyncio.Task] = set()   # (held here: Python may drop a task nobody holds, half way)


def start(m: Machine, panel: Panel, cid: str, given: dict | None, sure: bool = False, by: str = "the dashboard") -> Job:
    """Has it done, in a thread of its own, and gives the job at once. On the event loop. Raises Refused or Bad."""
    control = panel.control(m, cid)
    if control is None:
        raise Bad(f"there is no {str(cid)[:40]!r} on {m.called}: {', '.join(c.id for c in panel.asks(m)) or 'nothing can be asked of it now'}")
    values = settle(control, given)
    if control.starts and not m.may("start"):   # starting a run is held to the start scope here as by voice
        raise Refused(f"Puck may not start a run on {m.called} from here. You can let it: tools/puck machines scopes "
                      f"{m.id} read,act,start")
    if words := why_not(m):
        raise Refused(words)
    if control.sure and not sure:
        raise Refused(f"{control.label}: {control.sure}", again=True)
    try:
        job = begin(Job(m.id, control.id, control.label, values, by))
    except Busy as e:
        raise Refused(e.words(m), busy=True) from None
    task = asyncio.create_task(_run(m, panel, job))
    _going.add(task)
    task.add_done_callback(_going.discard)
    return job


async def _run(m: Machine, panel: Panel, job: Job) -> None:
    await asyncio.to_thread(done, m, job, lambda job: panel.do(m, secret(m.id), job.do, job.values, job))


async def over(job: Job, longest_s: float) -> bool:
    """Waits for its end, this long at most: is it over?"""
    until = time.monotonic() + min(longest_s, LONGEST_S)
    while not job.over and time.monotonic() < until:
        await asyncio.sleep(0.05)
    return job.over


async def let_go(longest_s: float = 5.0) -> None:
    """Puck is about to end: what it is doing on each machine is stopped, and has this long to leave the machine safe. (Its
    thread kept Puck from ending, until it was killed, and a heater stayed on: the review of 2026-12-23.)"""
    jobs, until = going(), time.monotonic() + longest_s
    for job in jobs:
        job.stop()
    for job in jobs:
        if not await over(job, until - time.monotonic()):
            log.warning("machine %s: %s didn't stop in time", job.machine, job.do)


# ---- told to the page ----

def described(m: Machine, panel: Panel) -> dict:
    """What can be asked of it, for the page to draw and an agent to read."""
    def one(f: Field) -> dict:
        out = {k: v for k, v in asdict(f).items() if v not in (None, "", ()) and k not in ("value", "when")}
        out["value"] = f.value if f.type != "numbers" else ", ".join(f"{v:g}" for v in f.value or ())
        if f.when is not None:
            out["when"] = {"field": f.when[0], "is": list(f.when[1])}
        if f.type != "text":
            out.pop("most", None)
        for flag in ("counts_up", "hidden"):
            if not getattr(f, flag):
                out.pop(flag)
        return out
    return {"controls": [{"id": c.id, "label": c.label, "about": c.about, "main": c.main, "sure": c.sure, "press": c.press,
                          "fields": [one(f) for f in c.fields]} for c in panel.asks(m)],
            "longest_s": panel.longest_s}


def shown(live: Live) -> dict:
    return {"here": live.here, "trouble": live.trouble, "chips": [{"words": w, "how": h} for w, h in live.chips],
            "facts": live.facts, "why_not": live.why_not, "readings": live.readings}
