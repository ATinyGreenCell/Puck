"""Printer alerts: when a print stops for you -- the printer needs you at its screen, has an error, paused or stopped
by itself, can't be reached -- or finishes, Puck says so on your watch at once, over whatever it is doing.

(Without it, a print could sit paused at the printer's screen, waiting for someone, while Puck said nothing.)

How it gets to you:
- Puck looks at the printers it can reach every WATCH_BUSY_S while one has a print on (printing, paused, waiting),
  every WATCH_IDLE_S otherwise, and only at home (as machines.tend): a printer it can't see from elsewhere isn't
  "lost". What changed since the last look makes an alert (Watcher.look: the rules, kept apart from the looking).
- A conversation open on your own watch hears it at once: what Puck was saying stops, and the alert takes its place
  (session.alert).
- Otherwise your watch asks: its background check (the config check, with "alerts": true) gets the alerts it hasn't had,
  and when to ask again -- WATCH_BUSY_S while something prints, WATCH_WAITING_S while the only prints on are paused,
  waiting at the printer's screen (said already) or out of Puck's reach, WATCH_IDLE_S otherwise. It then buzzes like an
  alarm, comes up over whatever is on its screen, and opens a conversation in which Puck says the alert first (the
  "alert" of its "listen start"), so "pause the Prusa" can be the answer.

Never for a pause Puck made itself (expect), and not on Puck's first look (it doesn't know what came before), nor on the
first after a time without looking (alerts off, away from home: Watcher.forget). A restart isn't one, nor is a network
gone for a while: what was seen and told before it is kept (keep, take; watch_forever).
An alert is given to no device that hasn't had it once the print carries on, nor "I
can't reach it" once the printer answers again -- whichever other device heard it: it would only be news that is no
longer true. Nor twice for one stop, however often the printer asks and carries on while somebody sees to it (SAME_S).
Off with PUCK_PRINTER_ALERTS (the dashboard's settings): nothing is watched, and the watch is told to stop asking.

A device has had an alert when it says so -- its check names the ones that have reached it ("alerts_had") -- or when it
was said there to the end, or quieted with a tap, and the watch was there for it (Session.alert). Until then it is given
again: alerts were lost with an answer that never arrived, and in a conversation the watch had just walked out of reach
of (two reviews, 2026-12-22). The watch app from before names none, and buzzes anew for one it has: it is given each
alert once, as ever (the decision, 2026-12-21: no second buzz for one already heard).

An alert is kept for as long as it is so -- the printer still waits at its screen, stands still, can't be reached -- and
news of what is over (a print that finished) for NEWS_KEEP_S. Heard more than SAID_AS_NEWS_S after it was made, it says
how long ago ("Six minutes ago, the Prusa needed you: ...").

Reminders (reminders.py, 2026-12-24) go the same way to your watch, as alerts of kind "reminder", but for this: one is for
the first device that has it, and no other; it waits until it has been said aloud, on that watch and in the next
conversation (REMIND_KEEP_S); in a conversation it waits for a gap, and breaks into nothing (Session.remind); and its
words stay in the list it is on: none are written down here, nor in the journal.

A build of theirs that has ended (projects.py, 2026-12-31), kind "build", goes that way too (IN_A_GAP): news for an hour,
as a print's, and none of the printers' business: neither their switch nor being away from home has a say in it.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import math
import os
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from . import CYCLERS, PRINTERS, WATCHED, Machine, Reading, _write_json, machines_file, read, status
from . import runlog

log = logging.getLogger(__name__)

WATCH_BUSY_S = 20.0      # a look at the printers while a print is on, and the watch's asking then
WATCH_IDLE_S = 300.0     # ...and when nothing is printing (the watch: to find a print started at the printer)
# ...and while the only prints on are paused or waiting at the printer's screen: that was said already, and the
# watch asking every 20 s for as long as one waits -- a night, at the screen -- costs its battery (the decision,
# 2026-12-21). What comes next (resumed, stopped, lost) is heard within a minute.
WATCH_WAITING_S = 60.0
# ...and while a printer can't be reached with a print on, for this long: told to come back in five minutes, a watch
# sets no alarm to wake it (PuckService: only for a minute or less), and the printer, back twenty seconds later, then
# stopped with the watch asleep (a review, 2026-12-22). Not for longer: one may have been switched off at the wall, for
# the night.
LOST_PACE_S = 3 * 3600.0
SERVER_IDLE_S = 60.0     # Puck's own look when nothing prints (cheap, and a print started elsewhere is soon seen)
NEWS_KEEP_S = 3600.0     # what is over (a print that finished, or was stopped) is news this long to who hasn't had it
KEEP_S = 600.0           # an alert that is no longer so is said this long to a watch that asks for it by its id
SAID_AS_NEWS_S = 120.0   # ...and said as news this long after it was made; later, with how long ago (Alert.said)
MOST_GIVEN = 5           # alerts in one answer to a watch's check: all it keeps of one (Way.kt), the rest at the next
LOST_AFTER = 2           # looks in a row a printing printer didn't answer, before "I can't reach it"
SAME_S = 300.0           # the same stop again within this long isn't a new one (Watcher._begins)
TELL_TRIES = 2           # times one is said in a conversation where nobody hears it: then it is the watch's check's
EXPECT_S = 120.0         # a state Puck caused itself (its own pause) isn't news for this long
FRESH_S = 900.0          # after a restart, the printers are held against the last look before it, if it is no older
KEPT_EVERY_S = 60.0      # ...and is written down this often while a print is on
ON_KEY = "PUCK_PRINTER_ALERTS"
REMINDER, BUILD = "reminder", "build"
IN_A_GAP = (REMINDER, BUILD)   # can wait: for a gap in a conversation, and told once, to the first device that has it
REMIND_KEEP_S = 24 * 3600.0   # a reminder a watch has, and that nobody has heard said, waits there this long
REMIND_NEAR_S = 20 * 60.0     # this long before the next one, the watch asks once a minute: of its slower asking (no alarm
#                               of its own wakes it then: PuckService) one turn surely falls in here

# What a printer's state is called, across kinds (Reading.state): a print is on in these
ON = ("printing", "paused", "attention", "busy")
STANDS = ("attention", "paused", "error")   # the alerts that are so for as long as the printer is in that state,
LASTS = (*STANDS, "lost")                   # ...or can't be reached,
ENDED = ("done", "stopped", "ended")        # ...and those on what became of a print: old news once another one is on


def enabled() -> bool:
    return os.environ.get(ON_KEY, "1").strip().lower() not in ("0", "off", "false", "no")


@dataclass
class Alert:
    id: int
    at: float                  # time.time()
    machine: str
    kind: str                  # attention | error | paused | stopped | done | ended | lost | asked | test | reminder | freeze | build
    text: str
    given: set[str] = field(default_factory=set)   # the devices it went to: they may ask to hear it (by_ids)
    past: str = ""             # said later than SAID_AS_NEWS_S: with AGO where how long ago goes ("" adds it in front)
    over: bool = False         # no longer true (the print carried on): given to no device that hasn't had it (_drop)
    had: set[str] = field(default_factory=set)     # the devices that have it: not given to them again
    telling: set[str] = field(default_factory=set)    # ...it is being said on now (tell_open)
    tried: dict[str, int] = field(default_factory=dict)   # ...and where it was said to nobody: how often
    job: str = ""              # the print it is about; a reminder's key (reminders.Reminder.key); a build's id
    so: float = 0.0            # one that LASTS: when it was last seen to be so; 0 for what is over
    again: float = 0.0         # ...and when it came back, if it did (_begins)
    due: float = 0.0           # a reminder: when it was for; a build: when it ended
    asked: bool = False        # a build: they asked to be told of it, so it waits as long as a reminder does

    def holds(self, now: float) -> bool:
        """Is it still to be given to whoever hasn't had it? (A reminder, a build: still to be said?)"""
        if self.kind == REMINDER:
            return not self.over and bool(self.text) and (not self.had or now - self.at < REMIND_KEEP_S)
        if self.kind == BUILD:   # ("Tell me when it's done", of one that ended at midnight, was forgotten by one)
            return not self.over and bool(self.text) and now - self.at < (REMIND_KEEP_S if self.asked else NEWS_KEEP_S)
        return not self.over and (self.so > 0 or now - self.at < NEWS_KEEP_S)

    def public(self) -> dict:
        # (The watch app to date knows a reminder, and takes everything else for a printer that needs them: an alarm. "title"
        # is for one that asks what it is.)
        its = {"kind": REMINDER, "title": "Build"} if self.kind == BUILD else {"kind": self.kind}
        return {"id": self.id, "at": int(self.at), "machine": self.machine, "text": self.text, **its}

    def said(self, now: float | None = None) -> str:
        """As it is said now: as news when it is, and "Six minutes ago, the Prusa needed you: ..." once it isn't -- an
        alert heard minutes late (a watch off the wrist, a conversation opened later) was said as if it had just
        happened (the decision, 2026-12-21)."""
        age = (time.time() if now is None else now) - (self.due or self.at)
        if age <= SAID_AS_NEWS_S:
            return self.text
        ago = _ago(age)
        return self.past.replace(AGO, ago) if self.past else f"{ago}: {self.text}"


AGO = "\x00ago\x00"   # (where how long ago goes in Alert.past: replaced, never formatted -- a job's name may hold braces)
_NUMBER = {2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten"}


def _ago(seconds: float) -> str:
    n, unit = max(2, round(seconds / 60)), "minute"
    for size, bigger in ((60, "hour"), (24, "day")):
        if n < size:
            break
        n, unit = round(n / size), bigger
    return f"A{'n' if unit == 'hour' else ''} {unit} ago" if n == 1 else f"{_NUMBER.get(n, str(n))} {unit}s ago"


@dataclass
class _Seen:
    state: str
    job: str = ""
    percent: int | None = None
    misses: int = 0
    lost: float = 0.0          # time.time() when it couldn't be reached any more
    started: float = 0.0       # time.monotonic() when Puck started the print on it (Watcher.started)
    hot: str = ""              # a cycler that can't switch its heating off: the "pull its plug" sentence


class Watcher:
    def __init__(self) -> None:
        self.alerts: deque[Alert] = deque(maxlen=30)
        self.seen: dict[str, _Seen] = {}
        self.known: dict[str, tuple[bool, float]] = {}     # was a print on when it last answered, and when was that (time.time())?
        self.expected: dict[str, tuple[str, float]] = {}
        self.busy = False          # a print was on at the last look
        self.printing = False      # ...and going: printing, or busy (not paused, nor waiting at its screen)
        self.starting = False      # Puck has just started, and hasn't looked yet: is it still so? (take_up)
        self.building = False      # something runs that they are to be told of once it has ended (projects.tend)
        self.looked = 0.0          # time.time() of the last look
        self._written = ("[[], {}, []]", 0.0)   # what was last kept for a restart, and when (keep): nothing yet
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
        self.seen[machine] = _Seen("printing", job, started=time.monotonic())
        self.known[machine] = (True, time.time())   # (out of reach a moment later, it "wasn't printing": freeze.py)
        self.busy = self.printing = True

    def held(self, machine: str) -> None:
        """The emergency stop has it after all (freeze.py): "stop it by hand!" isn't so any more."""
        self._drop(machine, "freeze")

    def _was_expected(self, machine: str, state: str) -> bool:
        """Puck caused it: its own pause, and what a paused printer asks of whoever is at it next (the filament
        changed while it waits), for EXPECT_S."""
        want, until = self.expected.get(machine, ("", 0.0))
        return time.monotonic() < until and (want == state or want == "paused" and state == "attention")

    def add(self, machine: str, kind: str, text: str, past: str = "", job: str = "") -> Alert:
        now = time.time()
        alert = Alert(self._next, now, machine, kind, text, past=past, job=job, so=now if kind in LASTS else 0.0)
        self._next += 1
        self.alerts.append(alert)
        return alert

    def look(self, readings: dict[str, tuple[Machine, Reading | None]], asked: float | None = None) -> list[Alert]:
        """What changed since the last look, as alerts. readings: machine id -> (machine, its reading, or None when it
        couldn't be read). asked: when they were asked (time.monotonic()). Pure but for the time: the looking is done
        elsewhere (look_once)."""
        new: list[Alert] = []
        self.starting, self.looked = False, time.time()
        for mid, (m, r) in readings.items():
            if r is not None and r.acting:
                # An act of Puck's holds it (a cycler being diagnosed while its run goes on): its run state can't be
                # read without a second connection, so keep what was last seen -- no miss, no false finish.
                continue
            before = self.seen.get(mid)
            if before is not None and asked is not None and asked < before.started:
                # It answered before Puck started the print that is on it now. (All of them are judged when the slowest
                # has answered: a resin printer that hung for ten seconds, a print started on the Prusa meanwhile, and
                # "the Prusa isn't printing the P4 case any more" as it began: a review, 2026-12-22.)
                continue
            if r is None or not r.ok:
                if before is not None:
                    before.misses += 1
                    if before.state in ON and before.misses == LOST_AFTER:
                        before.lost = time.time()
                        was = doing(before, m.kind)
                        new += self._begins(mid, "lost", f"I can't reach {m.called} any more, and it was {was}.",
                                            f"{AGO}, I couldn't reach {m.called} any more, and it was {was}.",
                                            before.job)
                    elif before.misses > LOST_AFTER:
                        new += self._lasts(mid, "lost")
                continue
            state = r.state or ("printing" if r.printing else "busy" if r.busy else "idle")
            if state in ("busy", "attention") and not (r.busy or r.job) and (before is None or before.state not in ON):
                # No print is on: somebody is at its screen, changing the filament after the last one. (Each question it
                # asked them was an alarm, "it stopped its print": a review, 2026-12-22.) One Puck has just sent there
                # is on, with or without its name (started).
                state = "idle"
            job = r.job or (before.job if before is not None and state != "idle" else "")
            hot = r.trouble if m.kind == "puckos" else ""   # a cycler that can't switch its heating off (puckos._reading)
            now = _Seen(state, job, r.percent if r.percent is not None else (before.percent if before else None), hot=hot)
            self.seen[mid] = now
            self.known[mid] = state in ON, time.time()
            # It answers again: "I can't reach it" isn't news any more for whoever hasn't heard it -- it was given
            # to the watch at its next check, buzzing over a print going on as before (the review, 2026-12-21).
            self._drop(mid, "lost")
            if hot:   # it can't switch its heating off: the real "pull its plug" sentence, whatever its state (not
                # "plate 3 stopped at 40 percent" or silence), kept alive and said until it says so no longer.
                new += self._lasts(mid, "error") if before is not None and before.hot else \
                    self._begins(mid, "error", hot, f"{AGO}: {hot}", job)
                continue
            if before is not None and before.hot:   # it can switch off again now: "pull its plug" is no longer true
                self._drop(mid, "error")
            if state in ("printing", "busy"):   # carrying on: what wasn't said yet is no longer true
                self._drop(mid, *STANDS)
                if job:   # (one Puck wasn't sure had started, did)
                    self._drop(mid, "asked", job=job)
            if state == "printing":   # (nor is what became of the one before)
                self._drop(mid, *ENDED)
            for a in self.alerts:   # (an error put away at the printer: from now on it is over, and news)
                if a.machine == mid and a.kind in STANDS and a.kind != state and not a.over:
                    a.so = 0.0
            if before is None or before.state == state:
                new += self._lasts(mid, state)
                continue
            if state in ("printing", "busy") and before.state in ("paused", "attention", "error"):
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
                new += self._begins(mid, _KIND.get(state, "ended"), text, _said(m, state, now, before, past=True), job)
        # A printer no longer enrolled (taken out, or enrolled again under another name) isn't watched any more: what
        # was last seen of it, printing, kept the watch asking every 20 s for as long as Puck ran -- and enrolled
        # again, its first look was compared with that (the second review, 2026-12-21). `readings` is every printer
        # enrolled (look_once).
        for gone in {*self.seen, *self.known, *(a.machine for a in self.alerts if a.kind in LASTS)} - readings.keys():
            self.seen.pop(gone, None)
            self.known.pop(gone, None)
            self._drop(gone, *LASTS)
        # (one that can't be reached isn't known to be printing: a Prusa switched off at the wall once its print was
        # done kept the watch asking every 20 s, all night -- the review, 2026-12-21. Back, it is looked at again.)
        self.busy = any(s.state in ON and s.misses < LOST_AFTER for s in self.seen.values())
        self.printing = any(s.state in ("printing", "busy") and s.misses < LOST_AFTER for s in self.seen.values())
        # A health record of each cycler run, written as the run goes (runlog.py). Additive: it reads the same readings
        # the alerts do and changes no alert, no watcher state and not the cadence. A reading Puck couldn't get (None or
        # not ok) or one an act of Puck's holds (acting) is skipped, as it is above -- a run is never finished on a look
        # that couldn't see it. Off with PUCK_RUN_LOG=0.
        if runlog.on():
            for mid, (m, r) in readings.items():
                if m.kind in CYCLERS and r is not None and r.ok and not r.acting:
                    runlog.RUNS.observe(mid, m.said, bool(r.printing), r.job or "",
                                        (r.detail or {}).get("telemetry"))
        return new

    def _begins(self, machine: str, kind: str, text: str, past: str, job: str) -> list[Alert]:
        """The alert for what a printer does from this look on -- none for the same stop over again. (Seen to at the
        printer, one runout is "needs you", "busy", "needs you", "busy", "needs you": three alarms on the wrist of
        whoever stood there, and one more each time a bad Wi-Fi dropped out: a review, 2026-12-22.) The one from before
        is so again then, for a device that hasn't had it; and if it stays so for SAME_S, it is a new one after all
        (_lasts)."""
        now = time.time()
        if kind != "lost":   # (what it did until now isn't so any more; out of reach, nobody knows)
            self._drop(machine, *STANDS)
        for a in reversed(self.alerts):
            if kind in LASTS and (a.machine, a.kind, a.job) == (machine, kind, job) and now - a.so < SAME_S:
                a.over, a.so, a.again, a.text, a.past = False, now, now, text, past
                return []
        return [self.add(machine, kind, text, past, job)]

    def _lasts(self, machine: str, kind: str) -> list[Alert]:
        """A printer is as it was at the last look: and so is what was told of it."""
        now = time.time()
        for a in self.alerts:
            if a.machine == machine and a.kind == kind and kind in LASTS and not a.over:
                a.so = now
                if a.again and now - a.again >= SAME_S:
                    a.over = True
                    return [self.add(machine, kind, a.text, a.past, a.job)]
                break
        return []

    def last(self, machine: str) -> _Seen | None:
        """The print that was on at a printer at the last look, and for all anybody knows still is. None if there was
        none, or the printer has been out of reach for LOST_PACE_S: switched off, as like as not."""
        s = self.seen.get(machine)
        if s is None or s.state not in ON or s.misses >= LOST_AFTER and time.time() - s.lost >= LOST_PACE_S:
            return None
        return s

    def forget(self) -> None:
        """Nothing is looked at for a while (alerts off, or Puck away from home): what was seen is no measure of what
        is news when looking starts again -- a print that ended meanwhile was an alert hours late (the review,
        2026-12-21) -- and what nobody heard yet was about then. The next look is a first look."""
        self.seen.clear()
        self.busy = self.printing = self.starting = False
        for a in list(self.alerts):
            if a.kind not in IN_A_GAP:
                self._over(a)

    def _drop(self, machine: str, *kinds: str, job: str | None = None) -> None:
        """What is no longer true of a printer (these kinds of alert; of this print only, with `job`)."""
        for a in list(self.alerts):
            if a.machine == machine and a.kind in kinds and (job is None or a.job == job):
                self._over(a)

    def _over(self, a: Alert) -> None:
        """What is no longer true is given to no device that hasn't had it: gone, if it went to none; over, if it did.
        (The puck heard "the Prusa needs you", the print carried on -- and the watch was still given it at its next
        check, buzzing with news no longer true: the decision, 2026-12-21. A device that has it can still ask to hear
        it.)"""
        if a.given or a.telling:
            a.over = True
        else:
            self.alerts.remove(a)

    # ---- reminders ----

    def remind(self, due, lately=()) -> None:
        """The reminders whose time has come and that no device has yet, and those told of within the last day, as their
        list has them now. Each is an alert, made once. Its words are the list's: an alert taken up after a restart has
        none until this gives it them, and a line that is gone (cancelled, moved, deleted) takes its alert with it."""
        from .. import reminders
        listed = {r.key: r for r in (*due, *lately)}
        there = [a for a in self.alerts if a.kind == REMINDER]
        for r in due:
            if all(a.job != r.key for a in there):
                there.append(self.add("", REMINDER, "", job=r.key))
        for a in there:
            if (r := listed.get(a.job)) is None:
                if a in self.alerts:
                    self.alerts.remove(a)
            elif not a.text:
                a.text, a.due = reminders.said(r), r.at.timestamp()
                a.past = f"{AGO}, you wanted a reminder: {reminders.to_them(r.text)}."

    def reminded(self) -> set[str]:
        """The keys of those that some device has."""
        return {a.job for a in self.alerts if a.kind == REMINDER and a.had}

    def unheard(self) -> list[Alert]:
        """The reminders, and what has ended of their builds, that nobody has heard said, nor hears now."""
        now = time.time()
        return [a for a in self.alerts if a.kind in IN_A_GAP and a.holds(now) and not a.telling]

    def heard(self, kind: str) -> set[str]:
        """What some device has had of this kind, by what it is about (job)."""
        return {a.job for a in self.alerts if a.kind == kind and a.had}

    def take_back(self, a: Alert) -> None:
        """They know already: it is given to nobody any more."""
        self._over(a)

    def _pace_of_reminders(self) -> int:
        """When a watch should ask again for the sake of the reminders and the builds alone, in seconds: 0 when none waits."""
        from .. import reminders
        now = time.time()
        if any(a.kind in IN_A_GAP and not a.had and a.holds(now) for a in self.alerts):
            return int(WATCH_BUSY_S)
        if (ahead := reminders.next_due()) is None:
            return int(WATCH_WAITING_S) if self.building else 0
        if ahead <= WATCH_WAITING_S:   # (at its very minute, then: a watch keeps to a pace like that)
            return max(10, math.ceil(ahead) + 2)
        return int(WATCH_WAITING_S if ahead <= REMIND_NEAR_S or self.building else WATCH_IDLE_S)

    # ---- who has heard what ----

    def _due(self, device: str) -> list[Alert]:
        """What this device hasn't had. (After a start of Puck, nothing before its first look says what is still so -- of
        the printers. A reminder that any device has is that one's.)"""
        now = time.time()
        return [a for a in self.alerts if device not in a.had and a.holds(now) and
                (not a.had if a.kind in IN_A_GAP else not self.starting)]

    def pending(self, device: str) -> list[Alert]:
        """...and isn't being told at this moment."""
        return [a for a in self._due(device) if device not in a.telling]

    def give(self, device: str, most: int | None = None, names: bool = False, talking: bool = False,
             printers: bool = True) -> list[Alert]:
        """The alerts this device hasn't had (the oldest `most` of them), for the answer to its check. names: its app
        says which ones have reached it (has), and is given them until it does. One that doesn't has each of them now,
        whether this answer reaches it or not: it buzzes for whatever it gets. talking: a conversation is open with it,
        where a reminder is said when there is a gap (tell_open): the watch would break into it. printers: False with
        the printers' alerts off (enabled)."""
        got = [a for a in self.pending(device) if (not talking if a.kind in IN_A_GAP else printers)][:most]
        for a in got:
            a.given.add(device)
            if not names:
                a.had.add(device)
        return got

    def has(self, device: str, ids) -> list[int]:
        """These have reached this device, it says, by id: not given to it again. Those of them that are still so."""
        now, named = time.time(), self.by_ids(device, ids, any_age=True)
        for a in named:
            a.had.add(device)
        return [a.id for a in named if a.holds(now)]

    def told(self, device: str, alerts: list[Alert], had: bool) -> None:
        """What was being said in a conversation has ended: with somebody there to hear it, or not."""
        for a in alerts:
            a.telling.discard(device)
            if had:
                a.given.add(device)
                a.had.add(device)
                a.over = a.over or a.kind in IN_A_GAP   # (said: it waits nowhere any more)

    def by_ids(self, device: str, ids, any_age: bool = False) -> list[Alert]:
        """The alerts a watch asks to hear, by id: only ones given to it, and still so, or not older than KEEP_S (a
        watch's own notification, opened an hour later, isn't said as news -- the decision, 2026-12-21)."""
        want = {i for i in ids if isinstance(i, int)} if isinstance(ids, list) else set()
        now = time.time()
        return [a for a in self.alerts if a.id in want and device in a.given and a.text
                and (any_age or a.holds(now) or now - a.at <= KEEP_S)]

    def every(self, device: str = "") -> int:
        """When a watch should ask again, in seconds: 0 when alerts are off; soon while it has some still to get, or
        something prints, or Puck has just started and doesn't know; in a minute while the only prints on wait (paused,
        at the screen), or can't be reached; else in five. And as the next reminder needs it."""
        remind = self._pace_of_reminders()
        if not enabled():
            return remind
        return min(self._pace_of_printers(device), remind or math.inf)

    def _pace_of_printers(self, device: str) -> int:
        if self.starting or self.printing or (device and self._due(device)):
            return int(WATCH_BUSY_S)
        return int(WATCH_WAITING_S if any(self.last(mid) for mid in self.seen) else WATCH_IDLE_S)

    # ---- across a restart ----

    def kept(self) -> dict:
        """What a restart mustn't lose: what the printers did at the last look, and who has had which alert. (The
        filament ran out as Puck restarted for a deploy: its first look, which had nothing to hold that against, made no
        alert, and nobody was told: a review, 2026-12-22.)"""
        to_wall_clock = time.time() - time.monotonic()
        return {"looked": self.looked, "known": self.known,
                "seen": {mid: {"state": s.state, "job": s.job, "percent": s.percent, "misses": s.misses, "lost": s.lost}
                         for mid, s in self.seen.items()},
                # (Paused by Puck, which was restarted before it looked again: its own pause was an alarm.)
                "expected": {mid: [state, int(until + to_wall_clock)] for mid, (state, until) in self.expected.items()
                             if until > time.monotonic()},
                # (a reminder without its words: they are in its list, and remind takes them from there. Nor those of a build:
                # projects.tend)
                "alerts": [{"id": a.id, "at": a.at, "machine": a.machine, "kind": a.kind,
                            "text": "" if a.kind in IN_A_GAP else a.text, "past": "" if a.kind in IN_A_GAP else a.past,
                            "job": a.job, "over": a.over, "so": a.so, "again": a.again,
                            "given": sorted(a.given), "had": sorted(a.had)} for a in self.alerts]}

    def take(self, kept: dict) -> None:
        """...taken up again by the next start. Nothing is given before its first look has said what is still so."""
        alerts = [Alert(**{**a, "given": set(a["given"]), "had": set(a["had"])}) for a in kept["alerts"]]
        seen = {mid: _Seen(**s) for mid, s in kept["seen"].items()}
        self.alerts.extend(alerts)
        self._next = max([self._next, *(a.id + 1 for a in alerts)])
        if abs(time.time() - kept["looked"]) < FRESH_S:   # (a clock not yet set right may still be behind)
            # (with when that was: started again before its first look, Puck kept a last look of no time at all, too old
            # for the next start, and a print that had stopped meanwhile was never told of -- a review, 2026-12-22)
            self.seen, self.looked = seen, kept["looked"]
        self.known = {str(mid): (bool(on), float(at)) for mid, (on, at) in kept.get("known", {}).items()}   # (however long ago)
        for mid, (state, until) in kept.get("expected", {}).items():
            if 0 < (left := until - time.time()) <= EXPECT_S:
                self.expect(mid, state, left)


_KIND = {"attention": "attention", "error": "error", "paused": "paused", "stopped": "stopped", "finished": "done",
         "idle": "ended"}


@dataclass(frozen=True)
class _Vocab:
    noun: str       # a job of its kind, as a thing: "print" / "run"
    doing: str      # ...and as what the machine is doing with it: "printing" / "running"
    finishes: bool  # its job ends by finishing (a cycler's run, hours on) rather than merely stopping (a print, which
    #                 going idle may mean was cancelled: a cycler says "finished", a printer "isn't printing any more")


def _say(kind: str | None) -> _Vocab:
    return _Vocab("run", "running", True) if kind in CYCLERS else _Vocab("print", "printing", False)


def doing(seen: _Seen, kind: str | None = None) -> str:
    """A job that is on, as said after "it was"."""
    v = _say(kind)
    return {"paused": "paused", "attention": "waiting for you at its screen"}.get(
        seen.state, f"{v.doing}{_of(seen.job)}")


def _of(job: str) -> str:
    return f" {job}" if job else ""


def _at(seen: _Seen) -> str:
    return f" at {seen.percent} percent" if seen.percent is not None and 0 < seen.percent < 100 else ""


def _said(m: Machine, state: str, now: _Seen, before: _Seen, past: bool = False) -> str:
    """An alert, as news; past: as said later, "AGO, the Prusa needed you: ..." (Alert.said)."""
    v = _say(m.kind)
    job = now.job or before.job
    what = job or f"its {v.noun}"
    who = f"{AGO}, {m.called}" if past else m.said
    if state == "attention":
        return (f"{who} needed you: it stopped {what}{_at(now)} and was waiting at its screen." if past else
                f"{who} needs you: it stopped {what}{_at(now)} and is waiting at its screen.")
    if state == "error":
        return f"{who} {'had' if past else 'has'} an error: {what} stopped{_at(now)}."
    if state == "paused":
        return f"{who} paused {what}{_at(now)}."
    if state == "stopped":
        return f"{who}'s {v.noun}{', ' + job + ',' if job else ''} was stopped{_at(before)}."
    if state == "finished":
        return f"{who} finished {what}." if job else f"{who} finished its {v.noun}."
    if state == "idle" and m.kind == "puckos":   # (it says itself how a run ended; it said nothing, so Puck doesn't guess
        return f"{who} isn't running {what} any more, and I can't say how it ended."   # a finish it can't vouch for)
    if state == "idle" and v.finishes:   # a cycler's run ends by finishing (the whole point of watching it)
        return f"{who} finished the {v.noun}{_of(job)}." if job else f"{who} finished its {v.noun}."
    if state == "idle":
        return f"{who} stopped printing{_of(job)}." if past else f"{who} isn't printing{_of(job)} any more."
    return ""


WATCHER = Watcher()
_LOOP: "asyncio.AbstractEventLoop | None" = None   # the loop watch_forever runs on (set there), for a driver to post


def on_loop(fn, *args) -> None:
    """Apply a WATCHER change from anywhere -- a driver acting in its own thread (a run started or aborted on a tab) --
    on the loop that does the looking, so it never races look_once. Best effort: before Puck's watch loop is up, or as
    it stops, the change is made in place (a dict write or two: expect, started)."""
    loop = _LOOP
    if loop is None:
        fn(*args)
        return
    try:
        loop.call_soon_threadsafe(fn, *args)
    except RuntimeError:   # (the loop is closing)
        fn(*args)


def spoken(job: str) -> str:
    """A print's name as said: what it was called in Puck's queue (prints.py), if it came from there."""
    if not job:
        return ""
    from . import prints
    return prints.called_for(job) or job.replace("_", " ")


# ---- looking, and telling ----

async def look_once(ctx=None) -> list[Alert]:
    """One look at the machines watched (printers, and cyclers for a run that finishes), the alerts it makes, and those
    told to the conversations open now."""
    from . import prints
    watched = [m for m in read() if m.kind in WATCHED]
    if not watched:
        WATCHER.look({})   # (none enrolled: none watched, nothing on)
        if ctx is not None:   # (an alert of another kind -- a NanoDrop's lamp -- is still to be said)
            await tell_open(ctx)
        await keep()
        return []
    asked = time.monotonic()
    readings = await asyncio.gather(*(status(m, quiet=True) for m in watched))
    looked = {}
    for m, r in zip(watched, readings):
        if r is not None and r.ok and r.job and m.kind in PRINTERS:   # (a cycler's job is its run title, not a queued
            if r.busy:   # (not the last one of that name, which it still shows as finished)   # print to take out)
                try:
                    await asyncio.to_thread(prints.seen_on_a_printer, r.job)
                except OSError as e:   # (a full disk, or a queue Puck may not write in, is no reason not to look: no
                    # printer's alert came for as long as that print was on -- a review, 2026-12-22)
                    log.warning("couldn't take %s out of the print queue: %s", r.job, e)
            r.job = spoken(r.job)
        looked[m.id] = (m, r if r is not None and r.ok else None)
    new = WATCHER.look(looked, asked)
    for a in new:
        log.warning("printer alert: %s", a.text)
    if ctx is not None:
        await tell_open(ctx)
    await keep()
    return new


async def tell_open(ctx, reminders: bool = False) -> None:
    """The alerts a conversation open on your own watch (or puck) hasn't heard: said there now. Heard, they are had
    (Watcher.told); if not, they are given again: here at the next look -- but TELL_TRIES times at most, in case a watch
    never says that it is there -- and to its next check. reminders: those instead, said where there is a gap for them."""
    for device, session in list((getattr(ctx, "live_sessions", None) or {}).items()):
        if not getattr(session, "own_key", False) or getattr(session, "closed", False):
            continue
        waiting = WATCHER.unheard() if reminders else [a for a in WATCHER.pending(device) if a.kind not in IN_A_GAP]
        got = [a for a in waiting if a.tried.get(device, 0) < TELL_TRIES]
        if not got:
            continue
        for a in got:
            a.telling.add(device)
        try:
            say = session.remind if reminders else session.alert
            said = await say([a.said() for a in got], functools.partial(WATCHER.told, device, got))
        except Exception:  # noqa: BLE001 -- the watch asks again, and is told what it missed
            log.exception("couldn't say %s in the conversation open with %s", "a reminder or a build" if reminders else "a printer alert", device)
            said = False
        if said and (of := [a.job for a in got if a.kind == BUILD]) and hasattr(session, "told_of_a_build"):
            session.told_of_a_build(of[-1])   # ("Why?", they may say to it)
        for a in got:   # (not said: handed back, and no try -- Session.alert)
            if said:
                a.tried[device] = a.tried.get(device, 0) + 1
            else:
                a.telling.discard(device)


def _kept_file() -> Path:
    return machines_file().with_name("printer-alerts.json")


async def keep() -> None:
    """What a restart mustn't lose, written down (Watcher.kept): when it has changed, and every KEPT_EVERY_S while a
    print is on. A full disk costs only that."""
    w, now, kept = WATCHER, time.time(), WATCHER.kept()
    what = json.dumps([[(mid, s.state, s.job, s.misses >= LOST_AFTER) for mid, s in w.seen.items()], kept["expected"],
                       [[a[k] for k in ("id", "over", "again", "given", "had")] for a in kept["alerts"]]])
    a_print_is_on = any(s.state in ON for s in w.seen.values())
    if what == w._written[0] and not (a_print_is_on and now - w._written[1] >= KEPT_EVERY_S):
        return
    w._written = (what, now)
    try:
        await asyncio.to_thread(_write_json, _kept_file(), kept, 0o600)
    except OSError as e:
        log.warning("couldn't write down the printer alerts, for a restart: %s", e)


async def take_up() -> None:
    """At Puck's start: what the last one kept, and any print whose file was going up as it ended (prints.cut_short)."""
    from . import prints
    WATCHER.starting = True   # (until its first look)
    try:
        WATCHER.take(json.loads(await asyncio.to_thread(_kept_file().read_text, "utf-8")))
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001 -- whatever is in that file, it never keeps Puck from watching the printers
        log.warning("couldn't read the printer alerts from before the restart: %s", e)
    try:
        for job in await asyncio.to_thread(prints.cut_short):
            for m in (m for m in read() if m.id == job.going_to):
                came = (f"ou asked me to print {job.called} on {m.called}. I was restarted while its file went up, so "
                        "I can't say whether it started. Look at its screen.")
                WATCHER.add(m.id, "asked", f"Y{came}", f"{AGO}, y{came}", job.called)
    except OSError as e:
        log.warning("couldn't see to a print whose file was going up: %s", e)


async def watch_forever(ctx) -> None:
    """look_once, every WATCH_BUSY_S while a print is on and every SERVER_IDLE_S otherwise, from home only.

    While nobody can tell which network this is (the router restarts, as many do every night; the computer is up before
    its Wi-Fi) no printer is asked either, but what was seen and not yet heard is kept, as over a restart of Puck's own.
    Forgotten, a printer that went on waiting at its screen was never told of again (a review, 2026-12-22)."""
    from .. import homenet
    global _LOOP
    _LOOP = asyncio.get_running_loop()   # (a driver posts WATCHER changes here from its own thread: on_loop)
    home, told = None, time.monotonic()   # (told: when it could last be told)
    try:
        while True:
            try:
                if enabled():
                    if not homenet.always():
                        home = home or homenet.Home()
                    # (off the event loop: what network this is is read from the system)
                    at_home = homenet.always() or await asyncio.to_thread(lambda: home.at_home(homenet.current()))
                    if at_home or home.told:
                        told = time.monotonic()
                    if at_home:
                        await look_once(ctx)
                    elif home.told or time.monotonic() - told >= LOST_PACE_S:
                        WATCHER.forget()
                        await keep()
                else:
                    WATCHER.forget()
                    await keep()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 -- never a reason to stop watching
                log.exception("couldn't look at the printers")
            await asyncio.sleep(WATCH_BUSY_S if WATCHER.busy else SERVER_IDLE_S)
    finally:
        # The loop is stopping (Puck is shutting down): write a summary for any cycler run still being recorded. Its CSV
        # is whole regardless -- every row was flushed as it went -- so this only adds the digest it would otherwise lack.
        try:
            runlog.RUNS.finalize_all()
        except Exception:  # noqa: BLE001 -- shutting down is never the moment to raise
            log.exception("couldn't finish the cycler run logs at shutdown")
