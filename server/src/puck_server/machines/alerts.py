"""Printer alerts: when a print stops for you -- the printer needs you at its screen, has an error, paused or stopped
by itself, can't be reached -- or finishes, Puck says so on your watch at once, over whatever it is doing.

(Without it, a print could sit paused at the printer's screen, waiting for someone, while Puck said nothing.)

How it gets to you:
- Puck looks at the printers it can reach every WATCH_BUSY_S while one has a print on (printing, paused, waiting),
  every WATCH_IDLE_S otherwise, and only at home (as machines.tend): a printer it can't see from elsewhere isn't
  "lost". What changed since the last look makes an alert (Watcher.look: the rules, kept apart from the looking).
- A conversation open on your own watch hears it at once: what Puck was saying stops, and the alert takes its place
  (session.alert).
- Otherwise your watch asks: its background check (the config check, with "alerts": true) gets the alerts not yet
  given to it, and when to ask again -- WATCH_BUSY_S while something prints, WATCH_WAITING_S while the only prints on
  are paused or waiting at the printer's screen (said already), WATCH_IDLE_S otherwise. It then buzzes
  like an alarm, comes up over whatever is on its screen, and opens a conversation in which Puck says the alert first
  (the "alert" of its "listen start"), so "pause the Prusa" can be the answer.

Never for a pause Puck made itself (expect), and not on Puck's first look (it doesn't know what came before), nor on
the first after a time without looking (alerts off, away from home: Watcher.forget). An alert is given to no device
that hasn't had it once the print carries on, nor "I can't reach it" once the printer answers again -- whichever other
device heard it: it would only be news that is no longer true. Off with PUCK_PRINTER_ALERTS (the dashboard's
settings): nothing is watched, and the watch is told to stop asking.

Each alert is given to each device at most once, and never acknowledged: a check whose answer is lost on the way loses
the alerts in it (the decision, 2026-12-21: no second buzz for one already heard). Heard more than SAID_AS_NEWS_S after
it was made, an alert says how long ago ("Six minutes ago, the Prusa needed you: ..."); after KEEP_S, not at all.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field

from . import PRINTERS, Machine, Reading, read, status

log = logging.getLogger(__name__)

WATCH_BUSY_S = 20.0      # a look at the printers while a print is on, and the watch's asking then
WATCH_IDLE_S = 300.0     # ...and when nothing is printing (the watch: to find a print started at the printer)
# ...and while the only prints on are paused or waiting at the printer's screen: that was said already, and the
# watch asking every 20 s for as long as one waits -- a night, at the screen -- costs its battery (the decision,
# 2026-12-21). What comes next (resumed, stopped, lost) is heard within a minute.
WATCH_WAITING_S = 60.0
SERVER_IDLE_S = 60.0     # Puck's own look when nothing prints (cheap, and a print started elsewhere is soon seen)
KEEP_S = 600.0           # an alert is offered to a watch that asks for this long, and said for this long
SAID_AS_NEWS_S = 120.0   # ...and said as news this long after it was made; later, with how long ago (Alert.said)
MOST_GIVEN = 5           # alerts in one answer to a watch's check: all it keeps of one (Way.kt), the rest at the next
LOST_AFTER = 2           # looks in a row a printing printer didn't answer, before "I can't reach it"
EXPECT_S = 120.0         # a state Puck caused itself (its own pause) isn't news for this long
ON_KEY = "PUCK_PRINTER_ALERTS"

# What a printer's state is called, across kinds (Reading.state): a print is on in these
ON = ("printing", "paused", "attention", "busy")


def enabled() -> bool:
    return os.environ.get(ON_KEY, "1").strip().lower() not in ("0", "off", "false", "no")


@dataclass
class Alert:
    id: int
    at: float                  # time.time()
    machine: str
    kind: str                  # attention | error | paused | stopped | done | ended | lost | test
    text: str
    given: set[str] = field(default_factory=set)   # the devices it was given to
    past: str = ""             # said later than SAID_AS_NEWS_S: with AGO where how long ago goes ("" adds it in front)
    over: bool = False         # no longer true (the print carried on): given to no device that hasn't had it (_drop)

    def public(self) -> dict:
        return {"id": self.id, "at": int(self.at), "machine": self.machine, "kind": self.kind, "text": self.text}

    def said(self, now: float | None = None) -> str:
        """As it is said now: as news when it is, and "Six minutes ago, the Prusa needed you: ..." once it isn't -- an
        alert heard minutes late (a watch off the wrist, a conversation opened later) was said as if it had just
        happened (the decision, 2026-12-21)."""
        age = (time.time() if now is None else now) - self.at
        if age <= SAID_AS_NEWS_S:
            return self.text
        minutes = max(2, round(age / 60))
        ago = f"{_NUMBER.get(minutes, str(minutes))} minutes ago"
        return self.past.replace(AGO, ago) if self.past else f"{ago}: {self.text}"


AGO = "\x00ago\x00"   # (where how long ago goes in Alert.past: replaced, never formatted -- a job's name may hold braces)
_NUMBER = {2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten"}


@dataclass
class _Seen:
    state: str
    job: str = ""
    percent: int | None = None
    misses: int = 0


class Watcher:
    def __init__(self) -> None:
        self.alerts: deque[Alert] = deque(maxlen=30)
        self.seen: dict[str, _Seen] = {}
        self.expected: dict[str, tuple[str, float]] = {}
        self.busy = False          # a print was on at the last look
        self.printing = False      # ...and going: printing, or busy (not paused, nor waiting at its screen)
        # Unique across restarts: the watch keeps alerts it hasn't said by id, so one made soon after a restart
        # mustn't take an earlier one's (the watch's second review, 2026-12-21). Seconds since 1970 fit an Int on the
        # watch until 2038.
        self._next = int(time.time())

    # ---- the rules ----

    def expect(self, machine: str, state: str, for_s: float = EXPECT_S) -> None:
        """Puck itself is about to put this printer in this state (its own pause): not news."""
        self.expected[machine] = (state, time.monotonic() + for_s)

    def started(self, machine: str, job: str) -> None:
        """Puck itself just started a print there: it is on from now. (A print that fails in its first minute, before a
        look has seen it printing, would otherwise go from "idle" to "needs you": no print of ours, no alert.)"""
        self.seen[machine] = _Seen("printing", job)
        self.busy = self.printing = True

    def _was_expected(self, machine: str, state: str) -> bool:
        """Puck caused it: its own pause, and what a paused printer asks of whoever is at it next (the filament
        changed while it waits), for EXPECT_S."""
        want, until = self.expected.get(machine, ("", 0.0))
        return time.monotonic() < until and (want == state or want == "paused" and state == "attention")

    def add(self, machine: str, kind: str, text: str, past: str = "") -> Alert:
        alert = Alert(self._next, time.time(), machine, kind, text, past=past)
        self._next += 1
        self.alerts.append(alert)
        return alert

    def look(self, readings: dict[str, tuple[Machine, Reading | None]]) -> list[Alert]:
        """What changed since the last look, as alerts. readings: machine id -> (machine, its reading, or None when it
        couldn't be read). Pure but for the time: the looking is done elsewhere (watch)."""
        new: list[Alert] = []
        for mid, (m, r) in readings.items():
            before = self.seen.get(mid)
            if r is None or not r.ok:
                if before is not None:
                    before.misses += 1
                    if before.state in ON and before.misses == LOST_AFTER:
                        doing = f"{_doing(before.state)}{_of(before.job)}"
                        new.append(self.add(mid, "lost", f"I can't reach {m.called} any more, and it was {doing}.",
                                            f"{AGO}, I couldn't reach {m.called} any more, and it was {doing}."))
                continue
            state = r.state or ("printing" if r.printing else "busy" if r.busy else "idle")
            job = r.job or (before.job if before is not None and state != "idle" else "")
            now = _Seen(state, job, r.percent if r.percent is not None else (before.percent if before else None))
            self.seen[mid] = now
            if before is not None and before.misses >= LOST_AFTER:
                # It answers again: "I can't reach it" isn't news any more for whoever hasn't heard it -- it was given
                # to the watch at its next check, buzzing over a print going on as before (the review, 2026-12-21).
                self._drop(mid, "lost")
            if before is None or before.state == state:
                continue
            if state in ("printing", "busy") and before.state in ("paused", "attention", "error"):
                self._drop(mid)   # carrying on: what wasn't said yet is no longer true
                want = self.expected.get(mid, ("", 0.0))[0]
                if want and (before.state == want or want == "paused" and before.state == "attention"):
                    # (Puck's own pause, seen and resumed: the next stop is news again. Expected for EXPECT_S whatever
                    # came after it, out of filament a minute after the resume was said nothing of -- the review)
                    self.expected.pop(mid, None)
                continue
            if before.state not in ON:
                continue          # (a printer wakes, or is used at its screen: no print of ours was on)
            text = _said(m, state, now, before)
            if text and not self._was_expected(mid, state):
                new.append(self.add(mid, _KIND.get(state, "ended"), text, _said(m, state, now, before, past=True)))
        # A printer no longer enrolled (taken out, or enrolled again under another name) isn't watched any more: what
        # was last seen of it, printing, kept the watch asking every 20 s for as long as Puck ran -- and enrolled
        # again, its first look was compared with that (the second review, 2026-12-21). `readings` is every printer
        # enrolled (look_once).
        for gone in [mid for mid in self.seen if mid not in readings]:
            del self.seen[gone]
        # (one that can't be reached isn't known to be printing: a Prusa switched off at the wall once its print was
        # done kept the watch asking every 20 s, all night -- the review, 2026-12-21. Back, it is looked at again.)
        self.busy = any(s.state in ON and s.misses < LOST_AFTER for s in self.seen.values())
        self.printing = any(s.state in ("printing", "busy") and s.misses < LOST_AFTER for s in self.seen.values())
        return new

    def forget(self) -> None:
        """Nothing is looked at for a while (alerts off, or Puck away from home): what was seen is no measure of what
        is news when looking starts again -- a print that ended meanwhile was an alert hours late (the review,
        2026-12-21) -- and what nobody heard yet was about then. The next look is a first look."""
        self.seen.clear()
        self.busy = self.printing = False
        for a in list(self.alerts):
            if not a.given:
                self.alerts.remove(a)

    def _drop(self, machine: str, kind: str = "") -> None:
        """What is no longer true is given to no device that hasn't had it: gone, if none had it; over, if one did. (The
        puck heard "the Prusa needs you", the print carried on -- and the watch was still given it at its next check,
        buzzing with news no longer true: the decision, 2026-12-21. A device that has it can still ask to hear it.)"""
        for a in list(self.alerts):
            if a.machine == machine and (not kind or a.kind == kind):
                if a.given:
                    a.over = True
                else:
                    self.alerts.remove(a)

    # ---- who has heard what ----

    def pending(self, device: str) -> list[Alert]:
        cutoff = time.time() - KEEP_S
        return [a for a in self.alerts if device not in a.given and not a.over and a.at >= cutoff]

    def give(self, device: str, most: int | None = None) -> list[Alert]:
        """The alerts this device hasn't had (the oldest `most` of them), now marked as had: at most once each."""
        got = self.pending(device)[:most]
        for a in got:
            a.given.add(device)
        return got

    def by_ids(self, device: str, ids) -> list[Alert]:
        """The alerts a watch asks to hear, by id: only ones given to it, and not older than KEEP_S (a watch's own
        notification, opened an hour later, isn't said as news -- the decision, 2026-12-21)."""
        want = {i for i in ids if isinstance(i, int)} if isinstance(ids, list) else set()
        cutoff = time.time() - KEEP_S
        return [a for a in self.alerts if a.id in want and device in a.given and a.at >= cutoff]

    def every(self, device: str = "") -> int:
        """When a watch should ask again, in seconds: 0 when alerts are off; soon while it has some still to get, or
        something prints; in a minute while the only prints on wait (paused, at the screen); else in five."""
        if not enabled():
            return 0
        if self.printing or (device and self.pending(device)):
            return int(WATCH_BUSY_S)
        return int(WATCH_WAITING_S if self.busy else WATCH_IDLE_S)


_KIND = {"attention": "attention", "error": "error", "paused": "paused", "stopped": "stopped", "finished": "done",
         "idle": "ended"}


def _doing(state: str) -> str:
    return {"paused": "paused", "attention": "waiting for you"}.get(state, "printing")


def _of(job: str) -> str:
    return f" {job}" if job else ""


def _at(seen: _Seen) -> str:
    return f" at {seen.percent} percent" if seen.percent is not None and 0 < seen.percent < 100 else ""


def _said(m: Machine, state: str, now: _Seen, before: _Seen, past: bool = False) -> str:
    """An alert, as news; past: as said later, "AGO, the Prusa needed you: ..." (Alert.said)."""
    job = now.job or before.job
    what = job or "its print"
    who = f"{AGO}, {m.called}" if past else m.said
    if state == "attention":
        return (f"{who} needed you: it stopped {what}{_at(now)} and was waiting at its screen." if past else
                f"{who} needs you: it stopped {what}{_at(now)} and is waiting at its screen.")
    if state == "error":
        return f"{who} {'had' if past else 'has'} an error: {what} stopped{_at(now)}."
    if state == "paused":
        return f"{who} paused {what}{_at(now)}."
    if state == "stopped":
        return f"{who}'s print{', ' + job + ',' if job else ''} was stopped{_at(before)}."
    if state == "finished":
        return f"{who} finished {what}." if job else f"{who} finished its print."
    if state == "idle":
        return f"{who} stopped printing{_of(job)}." if past else f"{who} isn't printing{_of(job)} any more."
    return ""


WATCHER = Watcher()


def spoken(job: str) -> str:
    """A print's name as said: what it was called in Puck's queue (prints.py), if it came from there."""
    if not job:
        return ""
    from . import prints
    return prints.called_for(job) or job.replace("_", " ")


# ---- looking, and telling ----

async def look_once(ctx=None) -> list[Alert]:
    """One look at the printers, the alerts it makes, and those told to the conversations open now."""
    printers = [m for m in read() if m.kind in PRINTERS]
    if not printers:
        WATCHER.look({})   # (none enrolled: none watched, nothing printing)
        return []
    readings = await asyncio.gather(*(status(m, quiet=True) for m in printers))
    looked = {}
    for m, r in zip(printers, readings):
        if r is not None and r.ok and r.job:
            r.job = spoken(r.job)
        looked[m.id] = (m, r if r is not None and r.ok else None)
    new = WATCHER.look(looked)
    for a in new:
        log.warning("printer alert: %s", a.text)
    if ctx is not None:
        await tell_open(ctx)
    return new


async def tell_open(ctx) -> None:
    """The alerts a conversation open on your own watch (or puck) hasn't heard: said there now."""
    for device, session in list((getattr(ctx, "live_sessions", None) or {}).items()):
        if not getattr(session, "own_key", False) or getattr(session, "closed", False):
            continue
        got = WATCHER.give(device)
        if not got:
            continue
        try:
            said = await session.alert([a.said() for a in got])
        except Exception:  # noqa: BLE001 -- the watch asks again, and is told what it missed
            log.exception("couldn't say a printer alert in the conversation open with %s", device)
            said = False
        if not said:   # (handed back: never marked as heard and left unsaid -- Session.alert)
            for a in got:
                a.given.discard(device)


async def watch_forever(ctx) -> None:
    """look_once, every WATCH_BUSY_S while a print is on and every SERVER_IDLE_S otherwise, from home only."""
    from .. import homenet
    home = None
    while True:
        try:
            if enabled():
                if not homenet.always():
                    home = home or homenet.Home()
                # (off the event loop: what network this is is read from the system)
                at_home = homenet.always() or await asyncio.to_thread(lambda: home.at_home(homenet.current()))
                if at_home:
                    await look_once(ctx)
                else:
                    WATCHER.forget()
            else:
                WATCHER.forget()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 -- never a reason to stop watching
            log.exception("couldn't look at the printers")
        await asyncio.sleep(WATCH_BUSY_S if WATCHER.busy else SERVER_IDLE_S)
