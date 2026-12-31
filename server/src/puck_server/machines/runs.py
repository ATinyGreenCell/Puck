"""Starting a run by voice: one of the protocols that are kept on an instrument, after a question, as a print is (prints.py).

    "Run colony PCR on Seymour."
    "Colony PCR, on Seymour: 34 cycles, about 1 hour and 5 minutes, 25 microliters."
    "Is the plate in, and the lid closed? Say yes to start it."        "It's in."
    "Starting Colony PCR on Seymour."        "Seymour has begun Colony PCR, ..."

What it is and how long it takes is as the instrument has it; the question is the instrument's own; and what is started is what
was described: changed in between, it isn't. It takes the "start" scope, as a print does, and your own watch or puck
(session.PRINT_ONLY_YOURS). The yes is read, and kept until it comes, as the one to a print is (commands.A_START).

An adapter whose machine has runs of its own (puckos.py) has, both in a thread:

    runs(m, secret) -> Kept                        what is kept on it, why none can be started just now, and what to ask first
    begin(m, secret, run, called) -> Reading
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from .. import commands

log = logging.getLogger(__name__)

SAYS_MOST = 4           # protocols named in one breath


@dataclass(frozen=True)
class Run:
    """One that can be started."""
    name: str
    about: str = ""                                       # "34 cycles, about 1 hour": said as it is
    sha: str = ""                                         # what it is, as a key: another one once it is changed
    used: float = 0.0                                     # when it ran last

    @property
    def called(self) -> str:                              # (as a print has it: machines.said_yes_before)
        return self.name


@dataclass(frozen=True)
class Kept:
    """What an instrument keeps."""
    runs: list[Run] = field(default_factory=list)
    why_not: str = ""                                     # nothing can be started on it just now: a sentence, or more
    asks: str = "Is everything in place?"


# ---- what is asked for ----

_CALLED = r"(?:,? (?:and )?(?:called|call it|named|name it) (?P<called>.+?))?"
_IT = re.compile(r"(?:(?:a|the|my|another|1) )?(?:new )?(?:run|protocol|program|pcr|job|it|1|one)?")
# "Start a timer for ten minutes on the cycler", "start a lab entry on PCR", "run me through ... on Seymour": Puck's own
# to do, never a protocol -- a `what` that is one of these is no protocol name.
NOT_ONE = re.compile(r"(?:(?:an?|the|my|new|lab) )*(?:timer|alarm|reminder|note|entry|search)s?(?: (?:for|about|of|to|that|in|at)\b.*)?|me through .*")


def forms(name: str, own: bool = True) -> list[str]:
    """"Run colony PCR on Seymour", "start Seymour with colony PCR", "start a run on Seymour, called plate 3". own: the
    name said was the machine's own (not a kind-name it shares), so "Seymour run X" is an order -- "the PCR run failed"
    with a bare kind-name in front is not."""
    n = rf"(?:the |my )?{name}"
    go = r"(?:run|start(?: up)?|begin|launch|set off|kick off)"
    what = r"(?:the |my |a )?(?P<what>.+?)(?: protocol| program| run)?"
    return [rf"{go} {what} (?:on|in|with|using) {n}{_CALLED}",
            rf"{go} {n} (?:with|on) {what}{_CALLED}",
            *([rf"{n},? {go} {what}{_CALLED}"] if own else []),
            rf"(?:start|begin|set off) {n}"]


def list_forms(name: str) -> list[str]:
    """"What protocols are on Seymour?" "What can Seymour run?\""""
    n = rf"(?:the |my )?{name}"
    those = r"(?:protocols|programs|programmes)"
    return [rf"(?:what|which) {those} (?:are (?:there |kept |stored )?(?:on|in)|do you have (?:on|for)|can (?:you|i) (?:run|start) on) {n}",
            rf"(?:what|which) {those} (?:does|can) {n} (?:have|run|do)|what can {n} run|what (?:can|could) (?:you|i) run on {n}",
            rf"(?:list|read|tell me) (?:me )?(?:the |all )?(?:the )?{those} (?:on|in|of) {n}"]


def _words(name: str) -> list[str]:
    from . import _heard
    return re.sub(r"[^\w.]+", " ", _heard(name)).split()


def fits(said: str, kept: list[Run]) -> list[Run]:
    """The protocols these words could mean: the one called so, or else those whose name has all of these words in it, or
    that sound like it. (Never the first of several: machines are started with this.)"""
    from . import sounds
    want = _words(said)
    if not want:
        return []
    names = {r: _words(r.name) for r in kept}
    for good in (lambda w: w == want, lambda w: "".join(w) == "".join(want), lambda w: set(want) <= set(w),
                 lambda w: [sounds(x) for x in w] == [sounds(x) for x in want],
                 lambda w: {sounds(x) for x in want} <= {sounds(x) for x in w}):
        if those := [r for r, w in names.items() if w and good(w)]:
            return those
    return []


def _listed(names: list[str], last: str = "and") -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {last} {names[-1]}"


def _some(kept: list[Run]) -> list[Run]:
    """The ones to name, when there are too many: what ran last, then by name."""
    return sorted(kept, key=lambda r: -r.used)[:SAYS_MOST]


# ---- said ----

def may_start(m) -> str:
    """Why Puck starts nothing on this machine by voice, or "" if it may."""
    from . import why_not_now
    if not m.may("start"):
        return (f"I may not start anything on {m.called}. You can let me, with tools/puck machines scopes {m.id} "
                "read,act,start.")
    return why_not_now(m)


async def _asked(m, adapter) -> Kept:
    from . import ASK_S, secret
    try:
        return await asyncio.wait_for(asyncio.to_thread(adapter.runs, m, secret(m.id)), ASK_S)
    except asyncio.TimeoutError:
        return Kept(why_not=f"{m.said} didn't answer in time, so I won't start anything on it.")
    except Exception as e:  # noqa: BLE001 -- a machine in trouble costs one sentence
        log.warning("couldn't ask %s what is kept on it: %s: %s", m.id, type(e).__name__, str(e)[:200])
        return Kept(why_not=f"I couldn't reach {m.called}, so I won't start anything on it.")


async def tell(m, adapter) -> AsyncIterator[str]:
    """What is kept on it."""
    kept = await _asked(m, adapter)
    if not kept.runs:
        yield kept.why_not or f"No protocol is kept on {m.called} yet."
        return
    some = _some(kept.runs)
    more = len(kept.runs) - len(some)
    yield f"{len(kept.runs)} protocol{'s are' if len(kept.runs) != 1 else ' is'} kept on {m.called}: {_listed([r.name for r in some])}" + (
        f", and {more} more." if more else ".")


async def offer(cmd: commands.Command, m, adapter, offering, ask_which=None) -> AsyncIterator[str]:
    """Said back, and offered: what it is, how long it takes, and the instrument's own question. Started only by the yes that
    follows (machine_run_go, which carries what it was then)."""
    from . import _which
    if why := may_start(m):
        yield why
        return
    kept = await _asked(m, adapter)
    if kept.why_not:
        yield kept.why_not
        return
    if not kept.runs:
        yield f"No protocol is kept on {m.called} yet. Make one on its screen first."
        return
    said = "" if _IT.fullmatch(cmd.text) else cmd.text
    those = fits(said, kept.runs) if said else kept.runs
    if len(those) != 1:
        some = _some(those or kept.runs)
        if those:   # named back in the order they are spoken (what ran last first), not the list's
            _which(ask_which, cmd, {r.name: r.name for r in sorted(those, key=lambda r: -r.used)})
        more = f", or {len(those or kept.runs) - len(some)} more" if len(those or kept.runs) > len(some) else ""
        names = f"{_listed([r.name for r in some], 'or')}{more}" if not more else f"{', '.join(r.name for r in some)}{more}"
        yield (f"Which one? {names}." if not said else f"More than one could be that: {names}. Which one?" if those else
               f"Nothing called {said} is kept on {m.called}. There is {names}.")
        return
    run = those[0]
    if offering is None:   # (no conversation to keep the question in: nothing is started without its yes)
        yield f"Ask me on your watch, and I'll start {run.name} on {m.called} once you say that all is in place."
        return
    yield f"{run.name}, on {m.called}{': ' + run.about if run.about else ''}."
    yield f"{kept.asks} Say yes to start it."
    # (only now, once the question is asked, as with a print: machines._offer_print)
    offering(commands.Command("machine_run_go", label=m.id, text=f"{run.name}@{run.sha}", called=cmd.called, place=kept.asks),
             f"start {run.name} on {m.called}")
    log.info("machine %s: offered to run %s (%s)", m.id, run.name, run.sha)


async def start(cmd: commands.Command, m, adapter, doing=None, heard=None) -> AsyncIterator[str]:
    """The yes: the protocol that was described, unchanged, on an instrument that can still take it."""
    from . import _STARTED, Act, Reading, _announcing, secret
    if why := may_start(m):
        yield why
        return
    name, _, sha = cmd.text.rpartition("@")
    run = Run(name, sha=sha)

    async def do() -> Reading:
        started = time.monotonic()
        try:
            reading = await asyncio.to_thread(adapter.begin, m, secret(m.id), run, cmd.called)
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't start %s on %s: %s: %s", name, m.id, type(e).__name__, str(e)[:200])
            reading = Reading([f"Something went wrong, so I can't say whether it started. Look at {m.called}."], ok=False, unsure=True)
        log.info("machine %s: run %s (%s, %s, %.1f s)", m.id, name, sha, "started" if reading.ok else "not started", time.monotonic() - started)
        return reading
    act = Act(m, f"start {name} on {m.called}", do)
    with _announcing(act, doing):   # (said before it is done, with a moment to say stop: Act)
        yield f"Starting {name} on {m.called}."
        if heard is not None:
            await heard()
        act.announced.set()
        await act.begun.wait()
    await asyncio.wait({act.task})
    act.job = run
    _STARTED.append((act, time.monotonic()))   # (a second yes to it, from whoever never heard the answer: said_yes_before)
    for line in act.reading.lines[:3]:
        yield line
