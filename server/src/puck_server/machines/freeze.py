"""The emergency stop: Freeze, Resume, Kill.

**Freeze** has every machine Puck may act on stand still, now -- every one but a thermal cycler, which is off the red
button by choice (a run is hours of heat a dropped Wi-Fi mustn't abort): a cycler is never held, and is stopped with Stop on
its tab instead, or by its name where it runs PuckOS (holds). Nothing is announced and there is no moment to call it
off: it goes out to all of them at once, also while Puck stands down, and it can be taken back. **Resume** lets go on
what the freeze paused, and only that: a print that was paused before it stays paused, and so does a machine that wasn't
known to stand when they decided (`shown`). One that they were told to stop by hand may have a hand in it: that goes on
only when it is asked for by its name (_alone). **Kill** ends the jobs for good.

    freeze()  the red button on the watch and on the dashboard, "freeze", "stop everything", "stop Jacques"
    resume()  asked for on purpose: held down on a screen, or said and then answered with yes
    kill()    the same

From a freeze to its resume Puck starts nothing on a machine and changes nothing there (machines.frozen), a print on its
way to a printer is stopped, and so is what Puck is in the middle of (panel.Job).

How it is fast, and how it is sure:

- A machine is asked how it is and told in the same breath (halts.py). No answer for HEDGE_S, and a second go starts
  beside the first on a connection of its own: a lost packet costs a third of a second, not a second.
- It is held when the machine itself says that it stands, not when it has taken the request: until then it is asked and
  told again. One that can't be reached, or won't pause yet, is told on, and whoever pressed hears that they have to
  stop it by hand. (Not an arm that is being ended: it goes home by itself as soon as that gets there. _homes)
- One that is out of reach is tried on for an hour, and paused when it is back: whoever pressed may be far from home, with
  no hand to stop it with (a printer has been off the network for half an hour, in the middle of a print). Not
  what somebody has begun there since. A kill isn't: after two minutes it is a freeze like any other, for a job that ends
  for good long after somebody asked for it, by itself, is nobody's wish any more.
- Whatever was given up, the next press begins anew: also after a kill that never got there.
- Pressed again and again, as people do, it doesn't begin anew each time (AGAIN_S): what is on its way there gets there.
- Whatever starts again in the first seconds after it stood is paused again (CHECKS_S): a print that was just being
  loaded, a "go on" of Puck's own that was still under way. After that, somebody who starts a machine at its own screen
  has the say.

What it is not: a switch in the power line. It is a request over the Wi-Fi to the machine's own software. For a fire, or
a hand that is caught, there is the plug.

Nothing goes on by itself. A resume that doesn't get through in a few seconds is given up, and none is taken up again
after a restart of Puck: a machine that starts to move minutes after somebody asked for it is a danger of its own. A
freeze and a kill are taken up again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import secrets
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields
from pathlib import Path

from ..situation import listed
from . import CYCLERS, PRINTERS, Machine, _write_json, machines_file, read, secret
from .halts import BUSY, ENDING, NOTHING, PAUSING, RUNS, STILL, THEIRS, Line, Odd, Seen
from .kinds import halts_of

log = logging.getLogger(__name__)

HEDGE_S = 0.35            # no answer for this long: another go beside this one
MOST_GOES = 3             # ...and so many at once at the most: these are small computers
AGAIN_S = 3.0             # pressed once more this soon: what is on its way there isn't dropped for it
UNREACHED_S = 2.0         # no answer at all for this long, and it is said that the machine can't be reached
AWAY_FOR_S = 120.0        # ...and tried on, often, for this long
COMES_BACK_S = 3600.0     # ...and for so long, every SEEKS_EVERY_S, to pause it when it is back
SEEKS_EVERY_S = 3.0
ANSWERS_FOR_S = 600.0     # one that does answer, and isn't there yet, is told on for this long
GO_ON_WITHIN_S = 8.0      # a "go on" that hasn't been taken by now isn't sent any more
GO_ON_PAUSING_S = 60.0    # ...but for a machine that is still busy pausing, and says so
UNDOES_FOR_S = 10.0       # for so long after a Resume a pause of Puck's that gets there late is taken back by itself
MOVES_WITHIN_S = 20.0     # a machine that needn't heat up has gone on by now, or it won't
CHECKS_S = (1.0, 2.0, 3.0, 5.0)   # it stands: looked at again after each of these
LATE_S = 120.0            # ...and this long after a "go on" of Puck's own, every LATE_EVERY_S (a Prusa says PAUSED
LATE_EVERY_S = 2.0        # while it heats up to go on, and then goes on)
WARMING_S = 600.0         # going on may take this long: a nozzle and a bed that have gone cold
LOOSE_S = 15.0            # a pause that got no answer may still get there for so long, and after a "go on"
BEGAN_S = 30.0            # a job that has been on for less than since a kill, by more than this, was begun after it
ALERT_AFTER_S = 5.0       # not held by now: an alert, for whoever pressed and looked away
LOOK_IN_S = 1.0           # somebody has a screen open on it: the machines are looked at this often
LOOK_BESIDE_S = 3.0       # ...each by one look at a time. Beside one that hasn't been answered for so long goes a second one
SILENT_S = 3.0            # it stood, and hasn't answered for so long since: that is said with it
KNOWN_FOR_S = 60.0        # how it was when it last answered: that holds for so long
SHOWN_FOR_S = 120.0       # once it is over, what became of it is shown this long
LONG_AGO_S = 600.0        # a printer that isn't answering, and last did so long ago: that is said with it
NO_PRINT_S = 3 * 86400.0  # ...and no print takes this long: it was switched off in the middle of one
KEEP_PRESSES = 200


@dataclass
class Held:
    """One machine, from the press on."""
    id: str
    called: str
    kind: str
    may: bool = True             # Puck may act on it. One it may only look at is for them to stop
    # What Puck is after there: "hold", "go on" or "end" -- and whether the machine has said that it is so
    want: str = ""               # (or nothing: it is left as it is, and nothing is sent there)
    done: bool = False
    # ...and how far that is, as a word: see SHORT
    how: str = "asking"
    job: str = ""                # its job there, as the machine names it
    name: str = ""               # ...and as it is called
    percent: int | None = None
    asked: str = ""              # the job a pause was sent for, whatever became of the answer
    mark: float | None = None    # ...and how far that had got (Seen.mark): further, and it has run since
    rests: bool = False          # ...as it stood, and no longer as it was told to
    ready: bool = False          # it was let go on, and hasn't been seen to move since: it will, whatever it says now
    ours: bool = False           # it stands because of that: Resume lets it go on
    calm: bool = False           # ...or because somebody wanted this one print paused, and no emergency (paused())
    sent_there: bool = False     # they were told to stop it by hand, and may be at it since
    ending: str = ""             # the job a stop was sent for: no other one is ended for it
    hold_at: float = 0.0         # ...and a freeze was pressed after that, then (time.time()): what isn't ended is to stand
    latched: bool = True         # Puck does nothing on it
    levels: bool = False         # it may have been levelling its bed as it was told, and stands only after that
    note: str = ""               # what it answered instead ("turned my password away")
    took_s: float | None = None  # from the press until it said so
    answered: bool = False       # it has said anything at all, since
    last_at: float = 0.0         # one that isn't answering: when it last did, before this (time.time()), if that is known
    at: float = 0.0              # the press, time.time()
    # Not kept across a restart:
    since: float = field(default=0.0, repr=False)      # ...and time.monotonic()
    heard: float = field(default=-math.inf, repr=False)     # its last answer
    tried: float = field(default=-math.inf, repr=False)     # ...and when it was last asked
    missed: float = field(default=math.inf, repr=False)     # ...and the first one since that didn't come
    silent: bool = field(default=False, repr=False)         # it stood, and nobody can say whether it still does
    out: dict = field(default_factory=dict, repr=False)     # pauses that nobody has answered: when each was sent
    named: str = field(default="", repr=False)      # the job whose name it was asked for: once is enough
    taken: bool = field(default=False, repr=False)     # it has taken what it was told
    taken_at: float = field(default=-math.inf, repr=False)
    era: int = field(default=0, repr=False)            # counts what was wanted of it: a go of an earlier one is void
    goes: int = field(default=0, repr=False)
    # Kept as times of day (time.monotonic() begins anew with the computer):
    played: float = -math.inf    # a "go on" was sent
    warm_at: float = -math.inf   # it was last seen heating up to go on, while it says that it is paused
    moves_till: float = -math.inf    # it says that it stands, and may be ending a move until then

    @property
    def said(self) -> str:
        return self.called[:1].upper() + self.called[1:]

    @property
    def loose(self) -> bool:
        """May a pause of Puck's get there yet?"""
        return time.monotonic() - max(self.out.values(), default=-math.inf) < LOOSE_S


_NOT_KEPT = ("since", "heard", "tried", "missed", "silent", "out", "named", "taken", "taken_at", "era", "goes")
_TIMES = ("played", "warm_at", "moves_till")
_GOING = ("asking", "pausing", "refusing", "by itself", "ending", "resuming")   # (something is still to come)
_BY_HAND = ("away", "odd", "refusing", "theirs", "only look")     # if it is to stand, they have to see to that themselves
_TROUBLE = (*_BY_HAND, "runs on", "stuck", "unsure")              # ...or there is something else for them to do
_STAND = ("paused", "paused before", "waits")                     # it stands, with a job on it
_IDLE = ("nothing", "over", "ended")                              # ...and without one
_NOT_OURS = (*_IDLE, "quiet", "paused before", "waits", "left", "went on")     # nothing there waits for a Resume


class Freezer:
    def __init__(self) -> None:
        self.id = ""                      # of this freeze: a yes to "End it for good?" is for the one it was asked of
        self.at = 0.0                     # time.time() of its first press
        self.by = ""
        self.press = ""                   # ...and that press, if it had a number
        self.all = False                  # everything is frozen, also a machine that has nothing to hold
        self.items: dict[str, Held] = {}
        self.changed = 0.0                # time.time() of the last thing worth a look
        self.n = 0                        # ...and how many of those there were
        self.orders = 0                   # how often it was frozen, let go or ended
        self._first = 0                   # ...and that, with the press that this freeze began with
        self.ctx = None                   # (for alerts: whose conversations to say one in)
        self.on_change: list[Callable[[], None]] = []
        self._tasks: dict[str, asyncio.Task] = {}
        self._others: set[asyncio.Task] = set()
        self._presses: deque[str] = deque(maxlen=KEEP_PRESSES)
        self._waiting: set[asyncio.Event] = set()
        self._saving: asyncio.Task | None = None
        self._looks: dict[asyncio.Task, tuple[str, float]] = {}   # the looks under way: at which machine, and since when
        self._looked_in = -math.inf

    # ---- how it stands ----

    @property
    def on(self) -> bool:
        return self.all or any(it.latched for it in self.items.values())

    @property
    def stamp(self) -> str:
        """Of what somebody was asked about, or was shown: another one since, and the yes to it doesn't count."""
        return f"{self.id}.{self.orders}"

    def holds(self, mid: str) -> bool:
        """Is Puck to do nothing on this machine because of a freeze? One that was frozen is held while it is latched; a
        freeze-all holds anything else too -- a NanoDrop measurement of Puck's stops as well. A thermal cycler is the one
        exception: it is off the red button by choice (so a wifi hiccup can't abort a long run), so a freeze never
        holds it, and Stop on its tab (or "Stop Seymour", with PuckOS) still stops it."""
        it = self.items.get(mid)
        if it is not None:
            return it.latched
        return self.all and not any(m.id == mid and m.kind in CYCLERS for m in read())

    def would_go(self, only: Iterable[str] = ()) -> list[Held]:
        """What a resume of these, or of everything, lets go on. Not with everything else: one that somebody may have a hand
        in (_alone). That goes on when it is asked for by its name -- and when it is the only one there is, for then its name
        is what stands on the button, and in the question."""
        only = tuple(only)
        could = [it for it in self.items.values() if self._goes_on(it)]
        if only:
            return [it for it in could if it.id in only]
        return [it for it in could if not self._alone(it)] or (could if len(could) == 1 else [])

    def only_by_name(self) -> list[str]:
        """...and the others that could go on."""
        with_all = self.would_go()
        return [it.id for it in self.items.values() if self._goes_on(it) and it not in with_all]

    def _alone(self, it: Held) -> bool:
        """A print that somebody had paused on purpose before the freeze; one that they were sent to, to stop it by hand; and
        one that heats up to go on because somebody at the printer had it do so."""
        return it.calm and self.on or it.sent_there or it.how == "warming" and not it.ours

    def can_resume(self, mid: str = "") -> bool:
        return bool(self.would_go((mid,) if mid else ()))

    def can_kill(self) -> bool:
        return any(self._ends(it) for it in self.items.values())

    def can_end(self) -> dict[str, str]:
        """The machines with a job that Puck may end, each with a word for that job: what a kill is for has to be what was
        on it when they decided (still_ends)."""
        return {it.id: _word_for(it.job) for it in self.items.values() if self._ends(it)}

    def still_ends(self, shown: dict[str, str], only: Iterable[str] = ()) -> list[str]:
        """Which of these can be ended: of what somebody was shown, or asked about, whatever is still at that job. (With
        "Kill Jacques" held down a print that began meanwhile was ended with it.)"""
        only, ends = tuple(only), self.can_end()
        return [mid for mid, job in ends.items() if (not only or mid in only) and mid in shown and shown[mid] in ("", job)]

    @staticmethod
    def _ends(it: Held) -> bool:
        """Is there a job on it, as far as is known, that Puck may end? (Not one that somebody has started there since: that
        one is to be frozen first.)"""
        return it.may and it.latched and it.how not in ("nothing", "over", "ended", "quiet", "theirs", "went on", "left") and \
            not (it.want == "end" and not it.done)

    @staticmethod
    def _goes_on(it: Held) -> bool:
        """Does it stand because of Puck (as far as Puck knows: a pause whose answer was lost counts), and wait to be let go
        on? Or does it heat up to go on, and Puck is about to pause it? Not one that has taken a "go on" already; nor one
        that they have just been told to stop by hand."""
        return it.want != "end" and it.how not in ("resuming", "runs on", *_BY_HAND) and \
            (it.ours or it.want == "hold" and (it.how == "warming" or not it.done and bool(it.asked)))

    def getting_ready(self, only: Iterable[str] = ()) -> list[Held]:
        """Those that have been let go on, and don't move yet: a printer heats up again first."""
        only = tuple(only)
        return [it for it in self.items.values() if (not only or it.id in only) and
                it.want == "go on" and it.how in ("asking", "resuming", "pausing")]

    def in_hand(self, only: Iterable[str] = ()) -> bool:
        """Does each of these stand, or is it being told to? Then nothing is to be sent before anybody is asked about it. One
        that hasn't been looked at for a while may have been let go on there since, or be at another job."""
        its = [self.items.get(mid) for mid in only] or list(self.items.values())
        return bool(its) and (bool(tuple(only)) or self.all) and all(
            it is not None and it.latched and it.want != "go on" and it.how not in ("went on", "runs on", "left") and
            (time.monotonic() - it.heard < KNOWN_FOR_S if it.done else it.id in self._tasks and not self._tasks[it.id].done())
            for it in its)

    @property
    def untouched(self) -> bool:
        """Has nobody frozen, let go or ended anything since the press that this freeze began with?"""
        return self.orders == self._first

    @property
    def live(self) -> bool:
        """Is any of it still so: something is frozen, could go on, is getting ready to, or is just being ended?"""
        return self.on or bool(self.getting_ready()) or any(self._goes_on(it) or it.want == "end" and not it.done
                                                            for it in self.items.values())

    # ---- the three of them ----

    def freeze(self, by: str, only: Iterable[str] = (), press: str = "") -> bool:
        """Has them stand still: all of them, or `only` these. Gives back at once, with everything on its way. press: of
        one press that comes by two roads (home and away), or late, only the first is taken: False for the others."""
        if press and self._seen_before(press):
            return False
        began, only = time.monotonic(), tuple(only)
        if only and not {m.id for m in read()}.issuperset(only):
            only = ()   # (a machine nobody knows, off a list that is out of date: in doubt, everything)
        self._opened(by, only, press)
        for it in self._chosen(only):
            under = self._being_told(it)
            want = "end" if under and it.want == "end" else "hold"   # (one that is being ended: that is the stronger of the two)
            if not (under and it.want == want and began - it.since < AGAIN_S):
                self._begin(it, want, began)
            if want == "end":
                it.hold_at = time.time()
        self.all = self.all and bool(self.items)   # (none that can be stopped: then nothing is frozen either)
        self._call_off(only)
        log.warning("FREEZE, from %s: %s", by, ", ".join(only) or "everything")
        self._change()
        return True

    def paused(self, mid: str, job: str, by: str) -> None:
        """Puck has paused this print because somebody asked for that and no more ("Pause the Prusa.": machines._act), and
        the printer says so. Nothing is frozen by it: Puck may act there, and whoever has it go on at its own screen has the
        say. But it is known as Puck's, so that "resume" lets it go on."""
        held = self.holds(mid)
        self._opened(by, (mid,))
        for it in self._chosen((mid,)):
            self._drop(it)
            it.want, it.how, it.done, it.note, it.took_s, it.latched = "hold", "paused", True, "", None, held
            it.job, it.asked, it.ours, it.calm, it.answered, it.at = job, job, True, True, True, time.time()
            it.sent_there = False
            it.mark, it.rests, it.ready = None, False, False
            it.since = it.heard = time.monotonic()
            it.missed, it.silent, it.moves_till = math.inf, False, it.since + halts_of(it.kind).ENDS_ITS_MOVE_S
            m = next(m for m in read() if m.id == mid)
            self._look_at(it, m)   # (how far it has got: _still_ours)
        self._change()

    def resume(self, by: str, only: Iterable[str] = (), shown: Iterable[str] | None = None) -> None:
        """Lets go on what the freeze paused, and Puck act again. What it doesn't hold is left as it is. With the last one that
        it was about the freeze is over: "resume Jacques", when only he had been running, left Puck refusing to start a print
        an hour later.

        shown: what whoever asks for it was told, or could see, would go on. Whatever else stands because of Puck by now
        stays frozen: one that has come to stand since, one that they were sent to, one that heats up and is paused as it
        moves. And one that hasn't been reached yet is told on: "Let Jacques go on?" said nothing of the printer that prints
        behind a Wi-Fi that is gone. Only with nobody else to go on is it that one they mean, and Puck gives it up. (Nothing
        shown: all of it, whatever has become of it so far, is taken back.)"""
        began, only = time.monotonic(), tuple(only)
        self.orders += 1
        going = [it for it in self.would_go(only) if shown is None or it.id in shown]
        stay = [it for it in self.items.values() if it not in going and not it.calm and
                (it.done and self._goes_on(it) or
                 shown is not None and bool(going) and it.want == "hold" and it.how != "quiet" and self._being_told(it))]
        if not only:
            self.all = False
        for it in list(self.items.values()):
            if it in stay or only and it.id not in only:
                continue
            it.latched, it.hold_at = False, 0.0
            if it in going:
                self._begin(it, "go on", began)
            elif it.want == "hold":
                self._let_be(it, look_on=not it.done and bool(it.asked))
        if only and all(it.how in _NOT_OURS for it in self.items.values() if it.latched):
            self._over([it for it in self.items.values() if it.latched])
        left = [it.id for it in stay if not only or it.id in only]
        log.warning("RESUME, from %s: %s%s", by, ", ".join(only) or "everything", f", but not {', '.join(left)}" if left else "")
        self._change()

    def kill(self, by: str, only: Iterable[str] = ()) -> None:
        """Ends the job on each, for good, those paused before included. With everything frozen Puck does nothing there
        until it is let go (release); one print that was ended by its name keeps nobody from starting the next."""
        began, only = time.monotonic(), tuple(only)
        self._opened(by, only)
        for it in self._chosen(only):
            self._begin(it, "end", began)
        self._call_off(only)
        log.warning("KILL, from %s: %s", by, ", ".join(only) or "everything")
        self._change()

    def release(self, by: str) -> None:
        """Puck may act again, and the machines stay as they are: theirs to see to from here on."""
        self.orders += 1
        self._over(self.items.values())
        log.warning("the freeze is over, says %s: the machines stay as they are", by)
        self._change()

    def _over(self, its: Iterable[Held]) -> None:
        self.all = False
        for it in its:
            it.latched, it.hold_at = False, 0.0
            if it.want == "hold" and it.how == "warming":
                continue   # ("I pause it as it moves": that is done yet, once. It would go on by itself, and it was to stay as it is)
            if not it.calm:
                it.ours, it.asked = False, ""
            if it.want == "hold":   # (also no second look at one that stands: whoever starts it now means it)
                self._let_be(it)

    def _seen_before(self, press: str) -> bool:
        if press in self._presses:
            return True
        self._presses.append(press)
        return False

    def _opened(self, by: str, only: tuple[str, ...], press: str = "") -> None:
        """A new freeze, or more of the one that is on. What was paused in the last one and hasn't gone on yet is still
        Puck's, and one that was only just told to go on may start any moment: neither is forgotten."""
        self.orders += 1
        if not self.on:
            self.id, self.at, self.by, self.press, self._first = secrets.token_hex(8), time.time(), by, press, self.orders
            now = time.monotonic()
            self.items = {mid: it for mid, it in self.items.items() if it.asked or now - it.played < LATE_S}
        self.all = self.all or not only

    def _chosen(self, only: tuple[str, ...]) -> list[Held]:
        """The machines this is for: a robot before a printer, which has nobody's hand in it as a rule."""
        out = []
        for m in sorted(read(), key=lambda m: m.kind in PRINTERS):
            if halts_of(m.kind) is None or only and m.id not in only:
                continue
            it = self.items.get(m.id)
            if it is None:
                it = self.items[m.id] = Held(m.id, m.called, m.kind, name=_print_on(m.id))
            it.called, it.kind, it.may, it.latched = m.called, m.kind, m.may("act"), True
            out.append(it)
        return out

    def _call_off(self, only: tuple[str, ...]) -> None:
        """What Puck itself has under way there: a print's file going up, a measurement."""
        from . import call_off, stop_jobs
        for mid in only or ("",):
            call_off(mid)
            stop_jobs(mid=mid)

    def _being_told(self, it: Held) -> bool:
        """Now, that is: not one that was given up."""
        task = self._tasks.get(it.id)
        return not it.done and task is not None and not task.done()

    def _begin(self, it: Held, want: str, began: float, at: float = 0.0) -> None:
        """at: the press, if that was before now (take_up)."""
        self._drop(it)
        if not (want == "end" == it.want and not it.done):   # (told once more to end: that job, and as of that press)
            if want == "end":
                # (that one, whatever is on it by the time it can be reached. Not what was on it an hour ago, and hasn't
                # been heard of since)
                it.ending = it.job if it.answered or time.monotonic() - it.heard < KNOWN_FOR_S else ""
            it.at, it.hold_at = at or time.time(), 0.0
        it.calm = it.calm and want == "hold"
        it.sent_there = it.sent_there and want != "go on"
        it.want, it.done, it.how, it.note, it.took_s = want, False, "asking", "", None
        it.since, it.answered, it.taken, it.goes = began, False, False, 0
        it.missed, it.silent = math.inf, False
        self._tasks[it.id] = asyncio.create_task(self._see_to(it, it.era))
        from . import alerts
        alerts.WATCHER.held(it.id)   # (what was said of the last press isn't said beside this one)

    def _drop(self, it: Held) -> None:
        """Whatever was being done about it isn't any more, now: a go that is under way sends nothing (era), and a look that
        hasn't been answered is hung up. (What it says doesn't count any more, and a small computer that hangs had eight of
        them in hand as the next freeze came.)"""
        it.era += 1
        if (task := self._tasks.pop(it.id, None)) is not None:
            task.cancel()
        for look, (mid, _) in self._looks.items():
            if mid == it.id:
                look.cancel()

    def _let_be(self, it: Held, look_on: bool = False) -> None:
        """Nothing is wanted of it any more, nothing is sent there, and nothing is said of how it is: it isn't looked at. But
        for a print that was paused on purpose, which still waits. look_on: a pause went out to it that nobody has answered.
        If that got there after all, it stands, while they think that it goes on."""
        self._drop(it)
        it.how = "paused" if it.calm and it.ours and it.done else "left"
        it.want, it.done = "", True
        if look_on:
            self._tasks[it.id] = asyncio.create_task(self._see_to(it, it.era))
        from . import alerts
        alerts.WATCHER.held(it.id)   # (nobody wants it stopped any more, by hand or otherwise)

    def _give_up(self, it: Held) -> None:
        """Nothing is sent there any more. What was to be ended isn't, by nobody's press, minutes later: it is one more that
        has to be frozen. (As a kill it stood in the way of every freeze after it, for good.)"""
        if it.want == "end":
            self._only_hold(it)
        if it.how in _GOING:
            self._show(it, "runs on" if it.answered else "away")
        it.sent_there = it.sent_there or it.how in _BY_HAND
        self._change()

    # ---- one machine ----

    async def _see_to(self, it: Held, era: int) -> None:
        """Until the machine says that it is so, and for a while longer."""
        try:
            m = next((m for m in read() if m.id == it.id), None)
            if m is None:   # (no longer one of theirs)
                self._show(it, "left", done=True)
                return
            stood = 0
            while it.era == era:
                if not it.done:
                    stood = 0
                    if not await self._until_done(it, m, era):
                        return
                    continue
                wait = self._next_check(it, stood)
                if wait is None:
                    if it.want == "go on" and it.how == "running":
                        it.asked = ""   # (it goes on: when it stands the next time, that isn't this pause any more)
                    elif it.how == "resuming":   # (whoever let it go on has long gone back to work)
                        self._show(it, "stuck")
                        self._alert(it)
                    elif not it.want and it.how == "paused" and not it.calm:   # (...and thinks that it does)
                        self._alert(it, f"{it.said} is paused after all: my pause got there late. Say resume when it's clear there.")
                    return
                stood += 1
                await asyncio.sleep(wait)
                await self._go(it, m, era, more=stood == 1, only_look=it.how in ("stuck", "unsure"))
                if it.era == era and it.how == "warming" and it.silent:
                    it.done = False   # (it isn't held yet, and goes on as soon as it is hot: they have to know)
        except Exception:  # noqa: BLE001 -- (whatever it was: they are told that it isn't held)
            log.exception("machine %s: the emergency stop went wrong", it.id)
            if it.era == era:
                it.how, it.note, it.done = "odd", "couldn't be told", False
                self._give_up(it)

    def _next_check(self, it: Held, stood: int) -> float | None:
        """It is so: when to look again whether it still is, in seconds, or None."""
        now = time.monotonic()
        ago = now - it.played
        if not it.want:   # (did a pause of Puck's get there, that nobody has answered?)
            return LATE_EVERY_S if it.how == "left" and it.asked and now - it.since < LATE_S else None
        if it.want == "hold":
            if it.how == "warming":   # (no pause is taken before it moves: so that is waited for)
                return 0.5 if now - it.since < WARMING_S else 10.0
            if not it.latched or it.how == "went on":   # (one that was to be paused as it moves, and is: _over. Or theirs)
                return None
            if ago < LATE_S or now - it.warm_at < LATE_S:
                return LATE_EVERY_S if stood else CHECKS_S[0]
            if it.ready and ago < WARMING_S:   # (let go on just before, and it hasn't been seen to move: it may yet)
                return 5.0
            return CHECKS_S[stood] if stood < len(CHECKS_S) else None
        if it.want == "go on" and it.how == "resuming":
            return min(5.0, 0.5 + 0.5 * stood) if ago < (WARMING_S if halts_of(it.kind).GETS_READY_S else MOVES_WITHIN_S) else None
        if it.want == "go on" and it.how in ("stuck", "unsure"):   # (given up, but what was sent may still get there)
            return LATE_EVERY_S if ago < LATE_S else None
        if it.want == "go on" and it.how == "running" and it.asked:
            # (A pause of Puck's that nobody has answered may get there yet, and that is let go on as well. Not any other
            # one: somebody paused it in the app two seconds after it went on, and it was sent on into their hand.)
            return CHECKS_S[stood] if stood < 3 and it.loose else None
        return 1.0 if it.want == "end" and stood == 0 else None

    async def _until_done(self, it: Held, m: Machine, era: int) -> bool:
        """Asks it and tells it until it is so. False once that is given up."""
        goes: set[asyncio.Task] = set()
        started, again, alerted = -math.inf, 0.0, False
        long_gone, told_from = False, it.since
        try:
            while it.era == era and not it.done:
                now = time.monotonic()
                since, silent = now - it.since, now - max(it.heard, it.since)
                # (an arm that has taken the stop is going home, and may be too busy with that to answer)
                missing = max(UNREACHED_S, _line(it).HOMES_S if it.want == "end" and it.taken else 0.0)
                if it.want == "go on":
                    if since > (GO_ON_PAUSING_S if it.how == "pausing" else GO_ON_WITHIN_S):
                        # (looked at for a while yet: _next_check. Sent, and not a word since? Then it may be moving)
                        self._show(it, "unsure" if it.played > max(it.heard, it.since) else "stuck", done=True)
                        return True
                elif silent >= missing and it.how not in ("away", "quiet"):
                    on, it.last_at = _last_heard(it.id)
                    self._show(it, "away" if on or it.ready or _homes(it) else "quiet")
                if it.want == "end" and min(_pressed_ago(it), now - it.heard) > AWAY_FOR_S:
                    # (not by itself, minutes later: it is one more that has to be frozen. By its own press: a Freeze after it
                    # began the two minutes anew, and it was ended three minutes after somebody had asked for that)
                    self._only_hold(it)
                    it.how = it.how if it.how == "quiet" else "away"
                    self._change()
                if silent > AWAY_FOR_S and it.want != "go on":
                    if not long_gone:
                        log.warning("machine %s: no answer for %.0f s. I keep trying to pause it", it.id, silent)
                    long_gone, told_from = True, now   # (it has its time once it answers)
                if silent > COMES_BACK_S or now - told_from > ANSWERS_FOR_S:
                    log.warning("machine %s: given up after %.0f s (%s)", it.id, since, it.how)
                    self._give_up(it)
                    if long_gone and it.how == "away":   # (they have been told that Puck keeps trying)
                        self._alert(it, f"I still can't reach {it.called}, and I've stopped trying. If it still runs when it's back, say freeze again.")
                    return False
                if since >= UNREACHED_S and it.want == "hold" and it.how in _BY_HAND:
                    it.sent_there = True   # (it stood on the screen long enough to be read)
                if since > ALERT_AFTER_S and not alerted and it.how in _TROUBLE and it.want != "go on":
                    alerted = True
                    self._alert(it)
                # (a "go on" is sent by one go at a time: a second one, late, could come after the next freeze)
                beside = it.want != "go on" and len(goes) < MOST_GOES and silent <= AWAY_FOR_S
                if not goes and now >= again or goes and beside and now - started >= HEDGE_S:
                    goes.add(asyncio.create_task(self._go(it, m, era)))
                    started, it.goes = now, it.goes + 1
                    continue
                if not goes:
                    await asyncio.sleep(again - now)
                    continue
                marks = [started + HEDGE_S] if beside else []   # (what is to be done though none of them has answered)
                if it.want == "go on":
                    marks.append(it.since + (GO_ON_PAUSING_S if it.how == "pausing" else GO_ON_WITHIN_S) + 0.001)
                else:
                    marks += [max(it.heard, it.since) + missing, it.since + ALERT_AFTER_S + 0.001]
                until = min((at for at in marks if at > now), default=None)
                over, goes = await asyncio.wait(goes, timeout=None if until is None else until - now,
                                                return_when=asyncio.FIRST_COMPLETED)
                if over and not goes:
                    again = time.monotonic() + self._pace(it, any(t.result() for t in over))
            if it.era == era and long_gone and it.how == "paused":   # (they were told that it can't be reached, and may be anywhere)
                self._alert(it, f"{it.said} answers again, and I've paused it. Say resume when it's clear there.")
            return it.era == era
        finally:
            for go in goes:
                go.cancel()

    def _pace(self, it: Held, heard: bool) -> float:
        """How soon it is asked again. Often until it has taken what it was told, and once more right after that, for
        whoever waits to hear that it is so; then in its own time: it is a small computer, and it is moving."""
        now = time.monotonic()
        since = now - it.since
        if not heard:
            return 0.15 if since < 5 else 0.5 if since < 30 else 1.0 if now - max(it.heard, it.since) < AWAY_FOR_S else SEEKS_EVERY_S
        if it.taken:
            return 0.1 if now - it.taken_at < 0.3 else 0.5 if since < 20 else 1.0
        return 0.1 if since < 1 else 0.3 if since < 10 else 1.0

    async def _go(self, it: Held, m: Machine, era: int, more: bool = False, only_look: bool = False) -> bool:
        """One go: how is it, and what it is to be told. Did it answer?"""
        began = it.tried = time.monotonic()
        try:
            async with halts_of(m.kind)(m, secret(m.id)) as line:
                seen = await line.look()
                news = it.done and _unheard(it)   # (it is known again how it is)
                it.heard, it.answered = time.monotonic(), True
                if it.era != era:
                    return True
                it.missed, it.silent = math.inf, False
                if news:
                    self._change()
                order = self._take_in(it, seen, only_look)
                if order:
                    self._expect(it, order)
                    if order == "pause":
                        it.asked, it.mark, it.rests = it.job, seen.mark, False
                        it.moves_till = time.monotonic() + max(line.ENDS_ITS_MOVE_S, seen.levels_s)
                    elif order == "go on":
                        it.played, it.ready = time.monotonic(), True
                    taken = await self._told(it, line, order, seen)
                    it.heard = time.monotonic()
                    self._took(it, order, seen, taken, era)
                elif (more or only_look) and it.job and not it.name and it.named != it.job:
                    it.named = it.job
                    if name := (await line.look(more=True)).name:
                        it.name = name
                        self._change()
                return True
        except Odd as e:
            it.heard = time.monotonic()
            if it.era == era and not it.done:
                it.note = e.words
                self._show(it, "odd")
            log.warning("machine %s %s", it.id, e.words)
            return True
        except Exception as e:  # noqa: BLE001 -- the network, mostly: tried again
            if it.tried - max(it.heard, it.since) < AWAY_FOR_S:   # (and not every three seconds for an hour)
                log.info("machine %s: no answer (%s: %s)", it.id, type(e).__name__, str(e)[:120])
            if it.era == era and it.done and began >= it.heard:   # (nor has it answered anybody else since)
                it.missed = min(it.missed, began)
                if not it.silent and time.monotonic() - it.missed >= SILENT_S:
                    it.silent = True
                    self._change()
            return False

    @staticmethod
    async def _told(it: Held, line, order: str, seen: Seen) -> bool:
        """Tells it. A pause that nobody has answered is remembered (Held.loose)."""
        sent = object()
        if order == "pause":
            it.out[sent] = time.monotonic()
        try:
            taken = await line.tell(order, seen)
        except Odd:   # (an answer too)
            it.out.pop(sent, None)
            raise
        it.out.pop(sent, None)
        return taken

    @staticmethod
    def _still_ours(it: Held, seen: Seen, job: str) -> bool:
        """It stands. Because Puck paused it? Not if its job has got further than it was then: somebody had it go on there,
        and whoever paused it after that may have a hand in it."""
        if job != it.asked:
            return False
        if seen.mark is None:
            return True
        coming, resting = halts_of(it.kind).SLACK
        if it.mark is not None and not it.loose and seen.mark - it.mark > (resting if it.rests else coming):
            return False
        if it.mark is None or it.loose:   # (one that nobody has answered may have got there only after a "go on")
            it.mark = seen.mark
        if not it.rests and time.monotonic() >= it.moves_till:
            it.mark, it.rests = seen.mark, True
        return True

    @staticmethod
    def _warms(it: Held, seen: Seen, job: str) -> bool:
        """Does it heat up to go on? A print that Puck told to pause in its first minutes ends its first heating, and stands
        then -- unless it has been let go on since."""
        return seen.warms and (it.ready or not (job == it.asked and seen.levels_s > 0))

    @staticmethod
    def _gets_ready(it: Held) -> bool:
        """It says that it stands. Has it been let go on, and will move in a moment?"""
        return it.ready and time.monotonic() - max(it.played, it.warm_at) < halts_of(it.kind).GETS_READY_S

    def _take_in(self, it: Held, seen: Seen, only_look: bool) -> str:
        """What it says of itself, and what it is to be told now: "pause", "go on", "stop", or "" for nothing."""
        job = seen.job or "?"
        works = seen.how in (RUNS, BUSY)
        warms = self._warms(it, seen, job)
        if seen.job and it.job not in ("", job):   # (another one is on: what it is called, and how far it is, isn't so of that)
            it.name, it.percent, it.sent_there = "", None, False
        it.name = seen.name or it.name
        if seen.percent is not None:
            it.percent = seen.percent
        if works:
            it.levels, it.ready = seen.levels_s > 0, False
        elif seen.how == NOTHING:
            it.ready = it.sent_there = False
        elif warms:
            it.warm_at, it.ready = time.monotonic(), True
        if only_look or not it.want:   # (a screen is open, or Puck has just started: what is so, and nothing is done about it)
            return self._just_so(it, seen, job, warms)
        if seen.how == THEIRS and it.want != "go on":
            self._show(it, "theirs", done=True)
        elif it.want == "hold":
            if works and not it.may:
                self._show(it, "only look", done=True)
            elif works and not it.done and _pressed_ago(it) > AWAY_FOR_S and (it.job not in ("", job) or _began_since(it, seen)):
                # (it was out of reach, and somebody has begun this one there since: that isn't what was to be stopped)
                it.job, it.ours, it.asked = job, False, ""
                self._show(it, "went on", done=True)
            elif works:
                if it.done:   # it stood, and has started again
                    it.done, it.since, it.how = False, time.monotonic(), "asking"
                    it.taken = it.ours = False
                it.calm = False   # (somebody had it go on at its own screen since)
                if job != it.job:
                    it.job, it.taken, it.ours = job, False, False
                self._show(it, self._meanwhile(it, "pausing"))
                return "pause"
            elif seen.how == PAUSING:
                it.job = job
                self._show(it, "pausing")
            elif seen.how == STILL:
                it.job, it.ours = job, self._still_ours(it, seen, job)
                if self._gets_ready(it):
                    self._show(it, "warming", done=True)
                else:
                    self._show(it, "paused" if it.ours and not it.calm else "waits" if seen.waits else "paused before", done=True)
            elif seen.how == ENDING:
                self._show(it, "by itself")
            elif _on_its_way(it.id):   # (a print whose file went up as this was pressed: it may start yet)
                self._show(it, "asking")
            else:
                it.ours = False
                self._show(it, "over" if it.job else "nothing", done=True)
        elif it.want == "go on":
            return self._going_on(it, seen, job, works, warms)
        elif it.want == "end":
            if seen.how in (NOTHING, ENDING):
                if seen.how == ENDING:
                    it.ending = it.ending or job
                    self._show(it, "ending")
                elif not _on_its_way(it.id):
                    it.ours, it.asked = False, ""
                    self._show(it, "ended" if it.ending or it.job else "nothing", done=True)
            elif not it.may:
                self._show(it, "only look", done=True)
            elif it.ending not in ("", job) or not it.ending and works and (it.done or _began_since(it, seen)):
                # (somebody has begun another one since, or the first, with nothing on it before: that isn't what was meant)
                it.job, it.ours, it.asked = job, False, ""
                if it.hold_at:   # (...by the stop. A freeze came after it: that is for whatever is on. It ran on, Freeze pressed last)
                    self._only_hold(it)
                    return self._take_in(it, seen, only_look)
                self._show(it, "went on" if works else "ended", done=True)
            else:
                it.job = it.ending = job
                it.done = False
                self._show(it, self._meanwhile(it, "ending"))
                return "stop"
        return ""

    @staticmethod
    def _only_hold(it: Held) -> None:
        """Nothing is ended there any more: it is to stand still, as of the freeze that came after the kill, if one did."""
        it.want, it.ending, it.taken = "hold", "", False
        it.at, it.hold_at = it.hold_at or it.at, 0.0

    @staticmethod
    def _meanwhile(it: Held, taken: str) -> str:
        return taken if it.taken else "refusing" if it.how == "refusing" else "asking"

    def _going_on(self, it: Held, seen: Seen, job: str, works: bool, warms: bool) -> str:
        if works:
            it.ours = False
            self._show(it, "running", done=True)
        elif seen.how in (NOTHING, ENDING, THEIRS):
            it.ours, it.asked = False, ""
            self._show(it, "over", done=True)
        elif it.how == "resuming" and not self._paused_again(it, seen):
            pass   # (it has taken it, and says that it stands until it moves: a Prusa heats up first)
        elif warms:    # (it does so already: Puck, or somebody at the printer, had it go on before the freeze)
            it.played = time.monotonic()
            self._show(it, "resuming", done=True)
        elif not self._still_ours(it, seen, job):   # (it stands for a reason of its own, or with another job)
            it.ours = False
            # (or it has been let go on a moment ago, and the freeze was declared over since: it moves all the same)
            self._show(it, "resuming" if self._gets_ready(it) else "paused before", done=True)
        elif seen.waits:
            self._show(it, "stuck", done=True)
        elif seen.how == PAUSING:
            it.done = False
            self._show(it, "pausing")
        else:
            it.done = False
            return "go on"
        return ""

    @staticmethod
    def _paused_again(it: Held, seen: Seen) -> bool:
        """It has taken the "go on", needn't heat up, and stands: is that another pause of Puck's, sent before and only there
        now? (Three go out in the first second, if none is answered: the first of them was taken back, and it stood there
        "going on" for ten minutes.) Only right after the Resume: later than that it may be somebody's own."""
        now = time.monotonic()
        return seen.how == STILL and it.loose and not halts_of(it.kind).GETS_READY_S and now - it.played > 2.0 and now - it.since < UNDOES_FOR_S

    def _just_so(self, it: Held, seen: Seen, job: str, warms: bool) -> str:
        if seen.how == PAUSING and it.asked == job and it.how == "left":
            pass   # (a pause of Puck's has just got there: the next look says whether it stands)
        elif seen.how == PAUSING and it.calm and it.asked == job:
            self._show(it, "pausing")
        elif seen.how in (RUNS, BUSY, PAUSING) and it.latched and not it.done and it.job in ("", job):
            it.job = job
            self._show(it, "runs on")   # (it couldn't be reached, and Puck has given up on it. Here it is again, and it never stood)
        elif seen.how in (RUNS, BUSY, PAUSING) or warms and it.how not in ("resuming", "warming", "stuck", "unsure"):
            it.job = job
            self._show(it, "went on" if it.latched else "running" if it.want == "go on" or it.ours else "runs", done=True)
            it.ours, it.calm, it.asked = False, False, ""
        elif seen.how == STILL and it.how in ("stuck", "unsure") and warms:   # (it has got there after all)
            self._show(it, "resuming")
        elif seen.how == STILL and it.how in ("warming", "unsure") and self._gets_ready(it):
            pass
        elif seen.how == STILL and it.how != "resuming":
            it.job, it.ours = job, self._still_ours(it, seen, job)
            self._show(it, "stuck" if it.how in ("stuck", "unsure") and it.ours else
                       "paused" if it.ours and not (it.calm and it.latched) else "waits" if seen.waits else "paused before",
                       done=it.want == "hold")   # (also one that couldn't be reached, and was stopped by hand)
        elif seen.how == ENDING:
            self._show(it, "ending" if it.want == "end" else "by itself")
        elif seen.how == NOTHING:
            it.ours = False
            self._show(it, "ended" if it.want == "end" and it.ending else "over" if it.job else "nothing", done=True)
        elif seen.how == THEIRS and it.want:
            self._show(it, "theirs")
        return ""

    def _took(self, it: Held, order: str, seen: Seen, taken: bool, era: int) -> None:
        """What was sent was taken, or refused."""
        if it.era != era:
            return
        log.info("machine %s: %s %s after %.0f ms", it.id, order, "taken" if taken else "refused",
                 1000 * (time.monotonic() - it.since))
        if order == "go on":
            if taken:
                self._show(it, "resuming", done=True)
            else:
                it.ready = False
            return
        if taken and not it.taken:   # (two at once: the second is refused because the first was taken)
            it.taken, it.taken_at = True, time.monotonic()
        if order == "pause" and not it.taken and not it.loose:   # (whoever pauses it now, it isn't Puck: they were sent there)
            it.asked, it.ours = "", False
        if it.done:   # (another go has heard since how it stands)
            if it.how == "paused" and not it.ours:
                self._show(it, "paused before")
            return
        refuses = not it.taken and (seen.how == BUSY or time.monotonic() - it.since > 1.0)
        self._show(it, "refusing" if refuses else self._meanwhile(it, "pausing" if order == "pause" else "ending"))

    def _show(self, it: Held, how: str, done: bool = False) -> None:
        was = it.how, it.done
        it.how, it.done = how, it.done or done
        it.sent_there = it.sent_there or how in ("theirs", "only look")
        if (it.how, it.done) == was:
            return
        if it.done and not was[1]:
            self._settled(it)
        self._change()

    def _settled(self, it: Held) -> None:
        it.took_s = round(time.monotonic() - it.since, 3)
        if it.want == "end" and not self.all:
            it.latched = False
        log.warning("machine %s: %s after %.0f ms, in %d goes", it.id, it.how, 1000 * it.took_s, it.goes)
        from . import alerts
        alerts.WATCHER.held(it.id)
        if it.how == "running":   # (its next stop is news again)
            alerts.WATCHER.expected.pop(it.id, None)

    def _expect(self, it: Held, order: str) -> None:
        """What Puck does to a printer itself is no alert (alerts.py). ("go on" too: until it moves it says that it is
        paused, and after a short freeze that would be the first look to see it so.)"""
        if it.kind in PRINTERS:
            from . import alerts
            alerts.WATCHER.expect(it.id, "stopped" if order == "stop" else "paused")

    def _alert(self, it: Held, text: str = "") -> None:
        from . import alerts
        a = alerts.WATCHER.add(it.id, "freeze", text or sentence(it) + (" I keep trying." if it.how == "away" and not _homes(it) else ""), job=it.name)
        log.warning("alert: %s", a.text)
        if self.ctx is not None:
            self._spawn(alerts.tell_open(self.ctx))

    # ---- for whoever looks on ----

    def look_in(self) -> list[asyncio.Task]:
        """A screen is open on it: how the machines are now, asked in the background and not more often than LOOK_IN_S.
        What is being seen to is asked by that. Gives back the looks that are under way."""
        now = time.monotonic()
        self._looks = {task: x for task, x in self._looks.items() if not task.done()}
        if now - self._looked_in >= LOOK_IN_S:
            self._looked_in = now
            known = {m.id: m for m in read()}
            for it in self.items.values():
                task, under = self._tasks.get(it.id), [at for mid, at in self._looks.values() if mid == it.id]
                waits = len(under) > 1 or bool(under) and now - under[0] < LOOK_BESIDE_S
                if not waits and (task is None or task.done()) and it.id in known and (it.latched or it.ours or it.want == "end"):
                    self._look_at(it, known[it.id])
        return list(self._looks)

    def _look_at(self, it: Held, m: Machine) -> None:
        self._looks[self._spawn(self._go(it, m, it.era, only_look=True))] = it.id, time.monotonic()

    async def looked(self, within_s: float) -> None:
        """The same, and waits for the answers this long."""
        if looks := self.look_in():
            await asyncio.wait(looks, timeout=within_s)

    def said(self, its: Iterable[Held]) -> None:
        """This has been told of out loud. Whoever was sent to one of them to stop it by hand may be at it from now on."""
        for it in its:
            if it.want == "hold" and (it.how in _BY_HAND or it.how == "asking" and not it.taken):
                it.sent_there = True

    async def settled(self, within_s: float) -> bool:
        """Waits until there is something to say of each: it is so, or it has taken what it was told, or they have to
        see to it. False if that takes longer."""
        until = time.monotonic() + within_s
        while any(not it.done and it.how in ("asking", "refusing", "by itself") for it in self.items.values()):
            if (left := until - time.monotonic()) <= 0:
                return False
            moved = asyncio.Event()
            self._waiting.add(moved)
            try:
                await asyncio.wait_for(moved.wait(), left)
            except asyncio.TimeoutError:
                pass
            finally:
                self._waiting.discard(moved)
        return True

    async def news(self, seen: int, within_s: float) -> None:
        """Waits until something has changed since `seen` (told()["n"]), and no longer than this."""
        if self.n != seen:
            return
        moved = asyncio.Event()
        self._waiting.add(moved)
        try:
            await asyncio.wait_for(moved.wait(), within_s)
        except asyncio.TimeoutError:
            pass
        finally:
            self._waiting.discard(moved)

    @property
    def shown(self) -> bool:
        """Is there anything to show of it: it is on, something could still go on, or it was only just over."""
        return self.live or bool(self.items) and time.time() - self.changed < SHOWN_FOR_S

    @property
    def none(self) -> bool:
        """Nothing of theirs can be stopped from here."""
        return not any(halts_of(m.kind) is not None for m in read())

    def told(self) -> dict:
        """All of it, for a screen."""
        its = sorted(self.items.values(), key=lambda it: (it.how not in _TROUBLE, it.how in ("nothing", "quiet")))
        going = self.would_go()
        return {"on": self.on, "shown": self.shown, "all": self.all, "id": self.id, "n": self.n, "at": int(self.at), "by": self.by,
                "none": self.none,
                "ago_s": round(max(0.0, time.time() - self.at), 1) if self.at else 0,
                "title": self.title(), "trouble": any(it.how in _TROUBLE for it in its),
                "going": any(_under_way(it) for it in its),
                "can": {"resume": bool(going), "kill": self.on and self.can_kill(),
                        "release": self.on},
                "before_kill": self.before_kill(), "hands": self.hands(),
                "machines": [{"id": it.id, "called": it.called, "how": "quiet" if it.how == "nothing" and _no_answer(it) else it.how,
                              "words": short(it), "name": it.name, "percent": it.percent, "ours": it.ours, "trouble": it.how in _TROUBLE,
                              "still": it.done and it.how in (*_STAND, *_IDLE) and not _ends_a_move(it) and not _unheard(it),
                              "took_s": it.took_s, "can": {"resume": self._goes_on(it), "with_all": it in going, "kill": self._ends(it)}} for it in its]}

    def title(self) -> str:
        """All of it in a word or three: at the top of a round watch there is room for no more than fifteen letters."""
        its = list(self.items.values())
        ends = [it for it in its if it.want == "end"]
        if any(it.how in _BY_HAND or it.how == "runs on" for it in its):   # (whatever else has been done: that one may be moving)
            return "Not all stopped"
        if any(it.how == "stuck" for it in its):
            return "Not all went on"
        if any(it.how == "unsure" for it in its):
            return "May be going on"
        if any(_stood(it) for it in its):
            return "No answer" if all(_stood(it) or it.how in (*_IDLE, "quiet", "left") for it in its) else "Not all answer"
        if any(not it.done for it in ends):
            return "Stopping"
        if any(it.want == "hold" and _under_way(it) and (it.latched or not it.calm) for it in its):
            return "Freezing"
        if not self.on and any(it.want == "go on" and it.how != "running" for it in its):
            return "Going on"
        if not self.on and any(self._goes_on(it) for it in its):
            return "Paused"
        if not self.on and (not ends or any(it.want == "go on" for it in its)):
            return "Going on" if any(it.want == "go on" for it in its) else ""
        if any(it.how == "went on" for it in its):
            return "Not all stopped" if ends else "Not all frozen"
        if any(it.want == "go on" or self.on and it.how in ("running", "runs", "left") for it in its):
            return "Partly frozen"
        # (one that has been ended for good, with others that only stand: those are what is still to be decided)
        return "Stopped" if ends and not any(it.latched and it.how in _STAND for it in its) else "Frozen"

    def before_kill(self) -> str:
        """What to know before a kill."""
        moves = [it.called for it in self.items.values() if _line(it).HOMES_S and self._ends(it)]
        return f"After a kill {moves[0]} homes itself: keep your hands out." if moves else ""

    def hands(self) -> str:
        """...and while it is so: an arm that moves by itself, right after somebody stopped it, or that may."""
        for it in self.items.values():
            if _homes(it):
                return (f"{it.said} homes itself now: keep your hands out." if it.how in ("asking", "ending") else
                        f"{it.said} may home itself any moment: keep your hands out.")
        for it in self.items.values():
            if it.how == "unsure" and it.kind not in PRINTERS:
                return f"{it.said} may be moving: keep your hands out."
        return ""

    # ---- kept, and taken up again ----

    def _change(self) -> None:
        self.changed = time.time()
        self.n += 1
        for moved in self._waiting:
            moved.set()
        for tell in list(self.on_change):
            try:
                tell()
            except Exception:  # noqa: BLE001 -- a screen that can't be told is no reason to stop
                log.exception("couldn't tell of the freeze")
        if self._saving is None or self._saving.done():
            self._saving = self._spawn(self._save())

    async def _save(self) -> None:
        """Written a moment later, in a thread: the machines come first."""
        kept = None
        while (now := self.kept()) != kept:
            await asyncio.sleep(0.1)
            kept = self.kept()
            try:
                await asyncio.to_thread(_write_json, _file(), kept, 0o600)
            except OSError as e:
                log.warning("couldn't write down the freeze, for a restart: %s", e)
                return

    def kept(self) -> dict:
        later = time.time() - time.monotonic()
        return {"id": self.id, "at": self.at, "by": self.by, "all": self.all,
                "machines": [{f.name: getattr(it, f.name) for f in fields(it) if f.name not in _NOT_KEPT and f.name not in _TIMES} |
                             {k: round(getattr(it, k) + later) for k in _TIMES if math.isfinite(getattr(it, k))}
                             for it in self.items.values()]}

    def take_up(self) -> None:
        """At Puck's start: what was frozen is. A machine that wasn't held yet, or not stopped yet, is told on if that
        was only just asked for; one that was to go on isn't told so again, only watched if it had taken that."""
        later = time.time() - time.monotonic()
        try:
            kept = json.loads(_file().read_text(encoding="utf-8"))
            names = {f.name for f in fields(Held)} - set(_NOT_KEPT)
            items = {d["id"]: Held(**{k: float(v) - later if k in _TIMES else v for k, v in d.items() if k in names})
                     for d in kept["machines"]}
            self.id, self.at, self.by, self.all = str(kept["id"]), float(kept["at"]), str(kept["by"]), bool(kept["all"])
            self.items = items
        except FileNotFoundError:
            return
        except Exception as e:  # noqa: BLE001
            log.error("couldn't read what was frozen before the restart (%s: %s)", type(e).__name__, e)
            return
        self.changed = self.at
        if not self.live:
            return
        log.warning("frozen since before the restart: %s", "everything" if self.all else ", ".join(self.items))
        for it in self.items.values():
            if it.want in ("hold", "end") and not it.done:
                if 0 <= time.time() - it.at < COMES_BACK_S:   # (a kill that is too old by now: _until_done)
                    self._begin(it, it.want, time.monotonic(), at=it.at)
                else:
                    self._give_up(it)
            elif it.want == "go on" and it.how == "resuming" or it.want == "hold" and it.done and self._may_go_on(it) and \
                    (it.latched or it.how == "warming"):
                it.since = time.monotonic()
                self._tasks[it.id] = asyncio.create_task(self._see_to(it, it.era))
            elif it.asked and it in self.getting_ready():
                it.want, it.done, it.how, it.ours = "hold", True, "paused", True
        self.look_in()

    @staticmethod
    def _may_go_on(it: Held) -> bool:
        """It stands, but may start to move by itself: because of a "go on" from before the freeze, or a pause taken back."""
        now = time.monotonic()
        return it.how == "warming" or now - max(it.played, it.warm_at) < LATE_S or time.time() - it.at < sum(CHECKS_S)

    async def let_go(self, longest_s: float = 1.5) -> None:
        """Puck is about to end: what is on its way to a machine has this long to get there."""
        if any(not it.done and it.want in ("hold", "end") for it in self.items.values()):
            await self.settled(longest_s)
        for it in self.items.values():
            self._drop(it)
        if self._saving is not None and not self._saving.done():   # (a freeze, and Puck stopped in the same breath: it knew of none after that)
            await asyncio.wait({self._saving}, timeout=longest_s)

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._others.add(task)
        task.add_done_callback(self._others.discard)
        return task


def _file() -> Path:
    return machines_file().with_name("freeze.json")


def _word_for(job: str) -> str:
    """A job in a few letters, for a ticket or a question to carry: the one that they meant, and no other."""
    return hashlib.sha256(job.encode("utf-8", "replace")).hexdigest()[:8] if job else ""


def _print_on(mid: str) -> str:
    """The print a printer had on at Puck's last look."""
    from . import alerts
    seen = alerts.WATCHER.last(mid)
    return seen.job if seen is not None else ""


def _last_heard(mid: str) -> tuple[bool, float]:
    """It isn't answering. Was it at work when it last did, and when was that (time.time(); 0: nobody knows)? A printer that
    had nothing on is switched off, as like as not. One that had may be moving, however long ago that is: three hours after
    its Wi-Fi had dropped out it was said of a Prusa that it "wasn't printing"."""
    from . import alerts
    on, at = alerts.WATCHER.known.get(mid, (True, 0.0))
    return on and not 0 < at < time.time() - NO_PRINT_S, at


def _began_since(it: Held, seen: Seen) -> bool:
    """Was what it is at begun after the press? (Pauses don't count for how long it has been at it: only for one that works.)"""
    return seen.at_it_s is not None and seen.at_it_s + BEGAN_S < _pressed_ago(it)


def _pressed_ago(it: Held) -> float:
    return max(time.time() - it.at, time.monotonic() - it.since)   # (the first, over a restart of Puck)


def _on_its_way(mid: str) -> bool:
    """Has Puck just sent this printer a print, or is it still sending it? Told to stop, it may have gone all the same."""
    from . import _STARTED, _STARTS
    return mid in _STARTS or any(act.m.id == mid and time.monotonic() - over < 30.0 and act.reading is not None and
                                 (act.reading.ok or act.reading.unsure) for act, over in _STARTED)


async def running(within_s: float = 0.6, kinds: frozenset[str] | None = None) -> list[str]:
    """Which of their machines (or of these kinds of them) are in the middle of a job, by name: each with a halts driver is
    asked how it is, and told nothing. A thermal cycler has no halts driver (it is off the red button), but it runs
    long jobs all the same: what Puck last saw it doing (the alert watcher, which watches it to tell of the finish) counts
    it too, so a bare "Stop." knows a run is on."""
    from . import CYCLERS
    from .alerts import WATCHER, LOST_AFTER

    async def runs(m: Machine) -> bool:
        async with halts_of(m.kind)(m, secret(m.id)) as line:
            return (await line.look()).how in (RUNS, BUSY)
    asked, cyclers = {}, []
    for m in read():
        if not (m.may("act") and (kinds is None or m.kind in kinds)):
            continue
        if halts_of(m.kind) is not None:
            asked[m.called] = asyncio.create_task(runs(m))
        elif m.kind in CYCLERS and (s := WATCHER.seen.get(m.id)) is not None and s.state in ("printing", "busy") \
                and s.misses < LOST_AFTER:
            cyclers.append(m.called)
    if asked:
        for late in (await asyncio.wait(asked.values(), timeout=within_s))[1]:
            late.cancel()
    return cyclers + [called for called, task in asked.items()
                      if task.done() and not task.cancelled() and task.exception() is None and task.result()]


# ---- in words ----

def _in_its_hands(it: Held) -> str:
    return "the Opentrons app has it in hand" if it.kind == "opentrons" else "somebody is at its screen"


def _there(it: Held) -> str:
    return "in the Opentrons app" if it.kind == "opentrons" else "at its screen"


def _ends_a_move(it: Held) -> bool:
    return it.how == "paused" and time.monotonic() < it.moves_till


def _line(it: Held) -> type[Line]:
    """What is known of its kind (halts.py)."""
    return halts_of(it.kind) or Line


def _homes(it: Held) -> bool:
    """It is being ended, and of the kind that goes home by itself then: as soon as the stop gets there, whatever else is
    known of it by now. So nobody is sent there to stop it by hand."""
    return it.want == "end" and not it.done and _line(it).HOMES_S > 0


def _levels(it: Held) -> bool:
    """Can it still be levelling its bed? It says that it is paused meanwhile."""
    return it.levels and (it.how == "pausing" or _ends_a_move(it))


def _unheard(it: Held) -> bool:
    """Nobody knows whether it is still so: it doesn't answer any more, or hasn't been looked at for long."""
    return it.silent or time.monotonic() - it.heard > KNOWN_FOR_S


def _no_answer(it: Held) -> bool:
    return it.silent or _unheard(it) and it.tried > it.heard


def _stood(it: Held) -> bool:
    """It did, when it was last heard of, with a job on it. It has been asked since, and doesn't answer."""
    return it.how in _STAND and _no_answer(it)


def stands(it: Held) -> bool:
    """May it be called frozen? It stands, or has nothing on; or it has taken the pause, and ends the move it is in."""
    return it.how in (*_STAND, *_IDLE, "quiet", "pausing") and not _stood(it)


def _under_way(it: Held) -> bool:
    """Is something still to come: it hasn't said so yet, or has, and ends its move?"""
    return not it.done and it.how in _GOING or _ends_a_move(it) or it.how == "warming"


def short(it: Held) -> str:
    """How it stands, behind its name on a small screen."""
    at = f" at {it.percent}%" if it.percent else ""
    if _stood(it):
        return f"no answer, was paused{at}"
    if _levels(it):
        return "may still be levelling its bed"
    if _ends_a_move(it):
        return f"pausing{at}: ends its move"
    if it.how in _STAND and _unheard(it):   # (nobody has asked it for a while)
        return f"was paused{at}"
    if it.how == "paused" and it.sent_there:
        return f"paused{at}: is anybody at it?"
    if it.how in _IDLE and _no_answer(it):
        return "no answer, was idle"
    if _homes(it) and it.how in ("away", "odd"):
        return f"{'no answer' if it.how == 'away' else it.note or 'answers with an error'}: keep your hands out"
    verb = {"end": "stop", "go on": "go on"}.get(it.want, "pause")
    return {"asking": f"asking it to {verb}", "pausing": "pausing: ends its move", "paused": f"paused{at}",
            "paused before": f"was paused already{at}", "waits": f"waits for you {'in its app' if it.kind == 'opentrons' else _there(it)}",
            "nothing": "nothing running", "over": "its job is over", "refusing": f"won't {verb} yet: still asking",
            "by itself": "coming to an end by itself", "away": "no answer: stop it by hand",
            "quiet": f"no answer: idle{_heard_ago(it, short=True)}", "warming": "heats up: I pause it as it moves", "odd": f"{it.note or 'answers with an error'}: stop it by hand",
            "theirs": f"{_in_its_hands(it)}: stop it there", "only look": "I may only look: stop it by hand",
            "left": "left as it is", "resuming": "going on" if it.kind == "opentrons" else "getting ready to go on",
            "running": "running again", "runs": "running", "went on": "running again: started there", "ending": "stopping",
            "runs on": "still running: freeze it again",
            "ended": "stopped for good", "stuck": f"didn't go on: resume it {_there(it)}",
            "unsure": "may be going on: keep clear"}.get(it.how, it.how)


def sentence(it: Held) -> str:
    """The same, out loud."""
    who, verb = it.said, {"end": "stop", "go on": "go on"}.get(it.want, "pause")
    if _stood(it):
        return f"{who} was paused when I last heard from it, but it isn't answering now."
    if _homes(it) and it.how != "ending":
        off = "Keep your hands out! If it can't wait, switch it off."
        return {"asking": f"{who} hasn't answered yet, and homes itself as soon as it stops. {off}",
                "away": f"I can't reach {it.called}! It homes itself as soon as my stop gets there, and I'm still trying. {off}",
                "odd": f"{who} {it.note or 'answers with an error'}, so I can't tell whether it stops. {off}"}.get(
                    it.how, f"{who} won't stop yet. I'm still asking. {off}")
    return {"asking": f"{who} hasn't answered yet" + ("." if it.want == "go on" else "! If it still moves, stop it by hand."),
            "pausing": f"{who} finishes the move it's in, then it stands.",
            "paused": f"{who} is paused.", "paused before": f"{who} was paused already.",
            "waits": f"{who} was waiting for you {_there(it)} already.", "nothing": f"{who} isn't running anything.",
            "over": f"{who}'s job is over.",
            "refusing": f"{who} won't {verb} yet! Stop it by hand if it can't wait. I'm still asking.",
            "by itself": f"{who} is coming to an end by itself.",
            "away": f"I can't reach {it.called}! " + (f"It was printing{_heard_ago(it)}: if it still is, stop it by hand."
                                                       if _heard_ago(it) else "Stop it by hand."),
            "quiet": f"{who} isn't answering, but it wasn't printing{_heard_ago(it)}.",
            "warming": f"{who} is heating up to go on, and takes no pause before it moves. I pause it then! If that can't wait, end its print.",
            "odd": f"{who} {it.note or 'answers with an error'}, so I can't stop it. Stop it by hand!",
            "theirs": f"I can't stop {it.called}: {_in_its_hands(it)}. Stop it there, or at its switch.",
            "only look": f"I may only look at {it.called}, and it's running. Stop it by hand!",
            "left": f"{who} stays as it is.", "resuming": f"{who} is going on.", "running": f"{who} is running again.", "runs": f"{who} is running.",
            "went on": f"{who} is running again: somebody started it there.", "ending": f"{who} is stopping.",
            "runs on": f"{who} is still running! I had given up on it: say freeze again.",
            "ended": f"{who} has stopped for good.",
            "stuck": f"{who} didn't go on. Resume it {_there(it)}.",
            "unsure": f"I can't tell whether {it.called} goes on! Keep clear of it."}.get(it.how, f"{who}: {it.how}.")


def _heard_ago(it: Held, short: bool = False) -> str:
    """How long ago it last answered, if that is long: " when I last heard from it, three hours ago"."""
    if not it.last_at or (ago := time.time() - it.last_at) < LONG_AGO_S:
        return " just now" if short else ""
    from .alerts import _ago
    if not short:
        words = _ago(ago)
        return f" when I last heard from it, {words[:1].lower() + words[1:]}"
    for size, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if ago >= size:
            break
    return f" {ago // size:.0f} {unit} ago"


def spoken(items: Iterable[Held]) -> list[str]:
    """All of them, out loud: what they have to do something about first, and those that are alike in one sentence."""
    items = list(items)
    items = [it for it in items if it.how != "left"] or items   # (what Puck has let go of is news to nobody)
    out = [sentence(it) for it in items if it.how in _TROUBLE or it.how in ("asking", "warming") or _stood(it)]
    items = [it for it in items if not _stood(it)]
    alike = (("pausing", "finishes the move it's in, then it stands", "finish the move they're in, then they stand"),
             ("paused", "is paused", "are paused"), ("paused before", "was paused already", "were paused already"),
             ("resuming", "is going on", "are going on"), ("running", "is running again", "are running again"),
             ("ending", "is stopping", "are stopping"), ("ended", "has stopped for good", "have stopped for good"))
    for how, one, more in alike:
        those = [it for it in items if ("pausing" if _ends_a_move(it) else it.how) == how]
        if those:
            who = listed([it.called for it in those])
            out.append(f"{who[:1].upper() + who[1:]} {one if len(those) == 1 else more}.")
    out += [f"{it.said} homes itself now: keep your hands out." for it in items if _homes(it) and it.how == "ending"]
    out += [f"If {it.called} is still levelling its bed, it finishes that first, and that can take minutes: if it can't wait, "
            "switch it off." for it in items if _levels(it)]
    out += [sentence(it) for it in items if it.how in ("waits", "by itself", "went on", "left", "runs")]
    if out:   # (nobody knows what it has begun since)
        out += [sentence(it) for it in items if it.how == "quiet" and _heard_ago(it)]
    else:     # (nothing on any of them)
        away = [it.called for it in items if it.how == "quiet" or it.how in _IDLE and _no_answer(it)]
        out = ["Nothing was running." if not away else
               f"Nothing was running, as far as I know: {listed(away)} {'doesn' if len(away) == 1 else 'don'}'t answer."]
    return out


FREEZER = Freezer()
