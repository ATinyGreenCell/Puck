"""Any instrument that runs PuckOS (puckos/, at the top of the repository): a thermal cycler first.

There is one driver for all of them, for each says itself what it is, how it is, and what can be asked of it, in words
(puckos/src/tells.h). Nothing in here knows what a temperature is: a new instrument, or a new button on this one, is on the
dashboard and in what Puck says by itself, once its PuckOS has it.

Puck calls it, at TCP port 7825, over the home network or through the Ethernet socket of a stick (wire.py). Both prove that they
hold the key which the instrument shows on its page about Puck, and from then on every line carries a seal made with it
(puckos/src/link.h): nobody in between can change an order, or make one up. What is said isn't hidden from them.

- What it says of itself is said as it is, behind its name: it was written to be said aloud. It is data all the same, and may
  come from an older or a newer PuckOS: only plain words of it are taken, no more than fit, and what Puck can't draw is left out.
- A run that somebody stopped at its screen hasn't finished, and Puck doesn't say that it has (Reading.state, for alerts.py).
- A protocol is started by voice as a print is, after a question, and only while it is still what Puck described (runs.py).
"""

from __future__ import annotations

import asyncio
import calendar
import contextlib
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from . import Machine, Reading, panel, runs
from .kinds import Kind
from .panel import Choice, Control, Field, Live
from .wire import Gone, Lines, Wire, WireError, connect

log = logging.getLogger(__name__)

PORT = 7825
CONNECT_S, ANSWER_S = 4.0, 5.0
LINE_MOST = 1 << 16
ABOUT_S = 600.0         # what it is, and all that can be asked of it: asked again after so long
KEPT_MOST = 300         # protocols
RAN_MOST = 6            # of the runs on it, the latest: on its tab

_NONCE = re.compile(r"[0-9a-f]{32}")
_ID = re.compile(r"[a-z][a-z0-9_]{0,30}")


class Refused(WireError):
    """It is there, and something is wrong between the two of us: what, to go on behind its name."""


# ---- the line ----

def key_of(typed: str) -> str:
    """The key as its 20 letters, read as leniently as the instrument reads one ("k7qf-2m9t ...", O for 0, l for 1). "" if
    it can't be one."""
    letters = re.sub(r"[\s-]", "", typed).upper().translate(str.maketrans("OIL", "011"))
    return letters if re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{20}", letters) else ""


class Line:
    """The line to one: who is on it, and then questions and answers, one after the other. Plain blocking code."""

    def __init__(self, wire: Wire, key: str) -> None:
        self._lines, self._key = Lines(wire, b"\n", LINE_MOST), key.encode()
        try:
            first = self._told(self._lines.hear(ANSWER_S))
        except Gone:
            raise Refused("hung up on me. Its page about Puck says whether it lets me in") from None
        theirs, mine = str(first.get("nonce")), secrets.token_hex(16)
        if first.get("type") != "challenge" or not _NONCE.fullmatch(theirs):
            raise Refused("doesn't answer as PuckOS does")
        if first.get("v") != 1:
            raise Refused("speaks a newer PuckOS than I know: Puck has to be updated first")
        self._lines.say(json.dumps({"type": "hello", "v": 1, "cnonce": mine, "mac": self._mac("hello", theirs, mine).hexdigest()}))
        said = self._told(self._lines.hear(ANSWER_S))
        if said.get("type") != "welcome":
            raise Refused(f"didn't let me in: {words(said.get('why'), 120) or 'it didn’t say why'}")
        if not _same(said.get("mac"), self._mac("welcome", mine, theirs).hexdigest()):
            raise Refused("couldn't show that it has my key, so I asked it nothing")
        self._session, self._seq = self._mac("session", theirs, mine).digest(), 0

    def _mac(self, what: str, a: str, b: str):
        return hmac.new(self._key, f"puckos v1 {what}|{a}|{b}".encode(), hashlib.sha256)

    def _seal(self, way: bytes, text: str) -> str:
        return hmac.new(self._session, way + text.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _told(line: str) -> dict:
        try:
            got = json.loads(line)
        except (ValueError, RecursionError):
            got = None
        if not isinstance(got, dict):
            raise Refused("doesn't answer as PuckOS does")
        return got

    def ask(self, ask: str, /, **more) -> dict:
        """What it answers to this (tells.h). "ok" is false where it wouldn't, with "why"."""
        self._seq += 1
        # (the clock on the wall here, for an instrument that lost the time while it was off)
        wall = calendar.timegm(time.localtime())
        text = json.dumps({"seq": self._seq, "ask": ask, "clock": wall, **more}, ensure_ascii=False)
        self._lines.say(f"{self._seal(b'P', text)} {text}")
        seal, _, said = self._lines.hear(ANSWER_S).partition(" ")
        if not _same(seal, self._seal(b"I", said)):
            raise Refused("sent an answer that isn't its own, so I didn't take it. Is somebody in between?")
        got = self._told(said)
        if got.get("re") != self._seq or got.get("seq") != self._seq:
            raise Refused("answered something else than I had asked")
        return got

    def all(self, what: str, most: int) -> list[dict]:
        """A list that comes some at a time."""
        out, at = [], 0
        while len(out) < most:
            got = self.ask(what, **{"from": at})
            some = got.get(what)
            out += [x for x in some if isinstance(x, dict)] if isinstance(some, list) else []
            onward = got.get("next")
            if not some or not isinstance(onward, int) or onward <= at:
                break
            at = onward
        return out[:most]


def _same(given, wanted: str) -> bool:
    return isinstance(given, str) and hmac.compare_digest(given.encode(), wanted.encode())


@contextlib.contextmanager
def _open(m: Machine, key: dict) -> Iterator[Line]:
    its = key_of(str(key.get("token") or ""))
    if not its:
        raise Refused("has no key from me that could be one. Its page about Puck shows it: twenty letters and digits")
    wire = connect(m.address, PORT, timeout_s=CONNECT_S)
    try:
        yield Line(wire, its)
    finally:
        wire.close()


# ---- what it says, as far as it can be used ----

def words(v, most: int = 200) -> str:
    """One line of plain words, of whatever came."""
    said = " ".join("".join(c if c.isprintable() else " " for c in v).split()) if isinstance(v, str) else ""
    return said if len(said) <= most else said[:most - 1].rstrip() + "…"


def _number(v, usual: float | None = None) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e12 else usual


def _those(v) -> list:
    return v if isinstance(v, list) else []


def _things(v) -> dict:
    return v if isinstance(v, dict) else {}


@dataclass
class Look:
    """How one is, and what it has said of itself."""
    trouble: str = ""                                     # it couldn't be asked, and why: a sentence
    how: dict = field(default_factory=dict)
    about: dict = field(default_factory=dict)
    kept: list[dict] = field(default_factory=list)        # its protocols, by name
    ran: list[dict] = field(default_factory=list)         # what ran on it, the latest first
    address: str = ""
    about_at: float = 0.0

    @property
    def state(self) -> str:
        return words(self.how.get("state"), 20)

    @property
    def can(self) -> set[str]:
        return {c for c in _those(self.how.get("can")) if isinstance(c, str)}

    @property
    def job(self) -> str:
        return words(self.how.get("job"), 60)

    @property
    def says(self) -> str:
        return words(self.how.get("says"), 300).rstrip(".")


_KNOWN: dict[str, Look] = {}      # the last time it answered: what can be asked of it is asked of this, never waiting


def _look(m: Machine, key: dict) -> Look:
    """How it is now, and what it said before of what hasn't changed. Never raising (panel.Looks)."""
    was = _KNOWN.get(m.id)
    if was is None or was.address != m.address:
        was = Look()
    now = Look(address=m.address, about=was.about, about_at=was.about_at, kept=was.kept, ran=was.ran)
    try:
        with _open(m, key) as line:
            now.how = line.ask("how")
            if not now.about or time.monotonic() - was.about_at > ABOUT_S:
                now.about, now.about_at = line.ask("about"), time.monotonic()
            changed = now.how.get("kept") != was.how.get("kept")
            if changed or not was.how:
                now.kept = line.all("protocols", KEPT_MOST)
            # (another one is through once its state is another one)
            if changed or not was.how or (now.state, now.job) != (was.state, was.job):
                now.ran = line.all("runs", RAN_MOST)
    except Refused as e:
        return Look(trouble=f"{m.said} {e}.")
    except (WireError, ValueError) as e:
        return Look(trouble=f"I can't reach {m.called}: {e}.")
    _KNOWN[m.id] = now
    return now


LOOKS = panel.Looks(lambda m: _look(m, panel.secret(m.id)), every_s=3.0)

# What each of its states is to whoever watches over it (alerts.py). It "waits", or was "cut" off by a power cut: it stands
# there until somebody says something. While it "looks" what became of a run, nobody can say anything (acting).
_STATE = {"runs": "printing", "paused": "paused", "waits": "attention", "cut": "attention", "fault": "error", "ready": "finished",
          "stopped": "stopped", "busy": "busy"}


def _state_of(look: Look) -> str:
    if look.state == "holds":          # (one with an end is something that finishes. One without is just on)
        return "printing" if look.job else "idle"
    if look.state == "idle" and (last := _last(look)):
        return "finished" if last.get("well") is True else "stopped"
    # (a state Puck doesn't know, with a job on it, is still something going -- not idle, so no false "finished" alert)
    return _STATE.get(look.state, "busy" if look.job else "idle")


def _last(look: Look) -> dict:
    """The run that was its last one: as it says now ("last"), or else the latest it wrote down -- it was switched off
    since, so it says nothing of itself, but its record still tells how that run ended (a false "finished" otherwise)."""
    if last := _things(look.how.get("last")):
        return last
    return {**look.ran[0], "well": str(look.ran[0].get("end")).startswith("finished")} if look.ran else {}


def _reading(look: Look, m: Machine) -> Reading:
    lines = [f"{m.said} {look.says or 'answers, and doesn’t say how it is'}."]
    lines += [words(s, 200) for s in _those(look.how.get("also")) if words(s, 200)]
    trouble = f"{m.said} can't switch its heating off. Pull its plug." if look.how.get("not_off") is True else ""
    state, percent = _state_of(look), _number(look.how.get("percent"))
    on = look.state in ("runs", "paused", "waits", "cut", "holds", "busy", "looks")
    last = _last(look)
    return Reading(lines + ([trouble] if trouble else []), busy=on, trouble=trouble, state=state, acting=look.state == "looks",
                   job=look.job or (words(last.get("called"), 60) if last else ""),
                   printing=state == "printing", percent=None if percent is None else round(min(100, max(0, percent))))


# ---- asking for something ----

def _go_on(can: set[str], carry: bool = True) -> str:
    """What "go on" is at this moment: after a pause (resume), in the middle of a protocol that waits (proceed), or --
    only behind a yes to its question (carry) -- on after a power cut (carry_on). A plain "go on" never carries on
    unasked, even if the state slips to a power cut between the question and the doing."""
    return next((c for c in ("resume", "proceed", *(("carry_on",) if carry else ())) if c in can), "")


def _do(m: Machine, key: dict, what: str, given: dict, job: panel.Job) -> Reading:
    """One order. It says itself what came of it."""
    from . import alerts
    asked = False
    job.at("Asking it", 0.2)
    try:
        with _open(m, key) as line:
            job.go_on()
            if what in ("go_on", "go_on_now") and not (what := _go_on(Look(how=(how := line.ask("how"))).can, carry=what == "go_on_now")):
                return Reading([f"{m.said} isn't waiting for me: it {Look(how=how).says}."], ok=False)
            if what == "stop" and "stop" not in (can := Look(how=line.ask("how")).can) and "end" in can:
                what = "end"   # (after a power cut the waiting run takes `end`, not `stop`: its own `can` says which)
            asked = True
            got = line.ask("do", what=what, **{"with": given})
    except Refused as e:
        return Reading([f"{m.said} {e}." + (f" Look at {m.called}: I can't say whether it did that." if asked else "")], ok=False,
                       unsure=asked)
    except (WireError, ValueError) as e:
        return Reading([f"I lost {m.called} as I asked, so I can't say whether it did it: {e}. Look at it." if asked else
                        f"I can't reach {m.called}: {e}."], ok=False, unsure=asked)
    if got.get("ok") is not True:
        return Reading([words(got.get("why"), 200) or f"{m.said} wouldn't."], ok=False)
    # Puck's own doing is no news of the machine's (alerts.py), and a run that it began is watched from now on
    if what in ("run", "carry_on"):
        its = _KNOWN[m.id].job if what == "carry_on" and m.id in _KNOWN else ""
        alerts.on_loop(alerts.WATCHER.started, m.id, its or words(given.get("called"), 60) or words(given.get("protocol"), 60))
    elif what == "pause":
        alerts.on_loop(alerts.WATCHER.expect, m.id, "paused")
    elif what in ("stop", "end"):
        alerts.on_loop(alerts.WATCHER.expect, m.id, "stopped")
    said = f"{m.said} {words(got.get('said'), 300).rstrip('.') or 'did that'}."
    return Reading([said, *(["I'll tell you when it's done."] if what == "run" else [])], detail={"title": job.label, "lines": [said]})


@dataclass(frozen=True)
class Asked:
    """What has to be answered with a yes before an act is done: the question, what the act is, as in "Did you mean: ...?",
    and the act that the yes is for (machines._act)."""
    question: str
    what: str
    act: str


class _PuckOS:
    # Out loud. "stop" and "skip" ask first where something would be lost for good; the yes is for the ones ending in _now
    ACTS = {"pause": ("Pausing it", "pause"), "go_on": ("Letting it go on", "go_on"), "stop": ("Stopping it", "stop"),
            "skip": ("Skipping a step", "skip"), "stop_now": ("Stopping it", "stop"), "skip_now": ("Skipping a step", "skip"),
            "go_on_now": ("Letting it go on", "go_on_now")}   # (behind a yes: may carry on after a power cut)
    ACT_S = 20.0

    async def status(self, m: Machine, secret: dict) -> Reading:
        look = await asyncio.to_thread(LOOKS.of, m, True)
        if look is None:      # (an act of Puck's has it)
            job = panel.current(m.id)
            return Reading([f"{m.said} is busy with what you asked: {job.label.lower()}." if job is not None else
                            f"{m.said} didn't get round to answering."], ok=job is not None, busy=True, acting=True)
        return Reading([look.trouble], ok=False) if look.trouble else _reading(look, m)

    async def asks(self, m: Machine, secret: dict, action: str) -> Asked | Reading | None:
        """Whether this has to be asked about first: the question, None if not, or why it can't be done anyway."""
        if action not in ("stop", "skip", "go_on"):
            return None
        look = await asyncio.to_thread(LOOKS.of, m, True)
        if look is None or look.trouble:
            return Reading([look.trouble if look is not None else f"{m.said} is busy just now. Ask me again."], ok=False)
        now = f"{m.said} {look.says}."
        if action == "go_on" and _go_on(look.can) == "carry_on":
            return Asked(f"{now} Whether what is in there is still good, only you can say. Shall I let it go on? Say yes, and I will.",
                         f"let {m.called} go on", "go_on_now")
        if action == "skip":
            if "skip" not in look.can:
                return Reading([f"There's no step to skip: {m.called} {look.says}."], ok=False)
            return Asked(f"{now} Skip the step it is at? That can't be undone. Say yes, and I will.",
                         f"skip that step on {m.called}", "skip_now")
        if action == "stop":
            if "stop" not in look.can and "end" not in look.can:
                return Reading([f"There's nothing to stop: {m.called} {look.says}."], ok=False)
            if look.state != "ready":   # (anything but idle-and-ready is asked about -- a power cut's `cut`/`looks`, a hold)
                return Asked(f"{now} Stop it for good? It can't go on after that. Say yes, and I will.", f"stop {m.called}", "stop_now")
        return None

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        label, what = self.ACTS[action]
        return await asyncio.to_thread(lambda: panel.now(m, panel.Job(m.id, action, label), lambda job: _do(m, secret, what, {}, job),
                                                         wait_s=5.0))

    # What is kept on it, to be started by voice (runs.py). In a thread
    def runs(self, m: Machine, secret: dict) -> runs.Kept:
        look = LOOKS.of(m, True)
        if look is None or look.trouble:
            return runs.Kept(why_not=look.trouble if look is not None else f"{m.said} is busy just now. Ask me again.")
        ask = next((c for c in _those(look.about.get("controls")) if isinstance(c, dict) and c.get("id") == "run"), {})
        why = "" if "run" in look.can else words(_things(look.how.get("cannot")).get("run"), 200) or "That isn't something it can do now."
        return runs.Kept([runs.Run(words(p.get("name"), 60), _how_long(p), words(p.get("is"), 20), _number(p.get("used"), 0.0) or 0.0)
                          for p in look.kept if words(p.get("name"), 60) and not p.get("bad")],
                         f"I can't start anything on {m.called} now. {why}" if why else "",
                         words(ask.get("asks"), 120) or "Is everything in place?")

    def begin(self, m: Machine, secret: dict, run: runs.Run, called: str) -> Reading:
        given = {"protocol": run.name, "is": run.sha, **({"called": called} if called else {})}
        return panel.now(m, panel.Job(m.id, "run", f"Starting {run.name}", given), lambda job: _do(m, secret, "run", given, job), wait_s=5.0)


PUCKOS = _PuckOS()


def _how_long(p: dict) -> str:
    """"35 cycles, about 1 hour 40 minutes": a protocol, in a few words that can be said."""
    from .instruments import _left
    cycles, seconds, volume = (_number(p.get(k)) for k in ("cycles", "seconds", "volume"))
    parts = [f"{cycles:.0f} cycles" if cycles and cycles > 1 else "", f"about {_left(seconds)}" if seconds else "",
             f"{volume:.0f} microliters" if volume else ""]
    return ", ".join(p for p in parts if p)


# ---- its tab on the dashboard ----

def _span(seconds: float) -> str:
    m = round(seconds / 60)
    return f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"


def _field(f: dict, look: Look) -> Field | None:
    """One setting, as Puck's tab has them; None for one that it can't draw."""
    fid, label, kind = words(f.get("id"), 31), words(f.get("label"), 60), f.get("type")
    if not _ID.fullmatch(fid) or not label or kind not in ("text", "number", "choice", "switch"):
        return None
    if kind == "text":
        return Field(fid, label, "text", value=words(f.get("value"), 200), hint=words(f.get("hint"), 60),
                     most=int(min(200, max(1, _number(f.get("most"), 60)))), counts_up=f.get("counts_up") is True)
    if kind == "number":
        return Field(fid, label, "number", value=_number(f.get("value")), low=_number(f.get("low")), high=_number(f.get("high")),
                     unit=words(f.get("unit"), 12), hint=words(f.get("hint"), 60))
    if kind == "switch":
        return Field(fid, label, "switch", value=f.get("value") is True)
    if f.get("of") == "protocols":
        # (the ones that ran last come first: with a hundred of them, it is one of these)
        kept = [p for p in look.kept if words(p.get("name"), 60) and not p.get("bad")]
        latest = sorted((p for p in kept if _number(p.get("used"))), key=lambda p: -_number(p["used"]))[:3]
        choices = tuple(Choice(words(p["name"], 60), words(p["name"], 60), " · ".join(x for x in (
            f"{_number(p.get('cycles'), 0):.0f} cycles" if (_number(p.get("cycles")) or 0) > 1 else "",
            _span(_number(p.get("seconds"))) if _number(p.get("seconds")) else "",
            f"{_number(p.get('volume')):.0f} µL" if _number(p.get("volume")) else "", words(p.get("folder"), 60)) if x))
            for p in latest + [p for p in kept if p not in latest])
    else:
        choices = tuple(Choice(words(c.get("id"), 60), words(c.get("label"), 60) or words(c.get("id"), 60), words(c.get("about"), 200))
                        for c in _those(f.get("choices"))[:60] if isinstance(c, dict) and words(c.get("id"), 60))
    value = f.get("value")
    return Field(fid, label, "choice", choices, value=value if value in [c.id for c in choices] else None)


def _controls(look: Look) -> tuple[Control, ...]:
    """All that can ever be asked of it. (With a setting Puck can't draw it is left out, for what it does then nobody knows.)"""
    out: list[Control] = []
    for c in _those(look.about.get("controls"))[:40]:
        c = _things(c)
        cid, label = words(c.get("id"), 31), words(c.get("label"), 60)
        fields = [_field(_things(f), look) for f in _those(c.get("fields"))[:20]]
        if _ID.fullmatch(cid) and label and None not in fields and cid not in [o.id for o in out]:
            out.append(Control(cid, label, words(c.get("about"), 300), tuple(fields), main=c.get("main") is True,
                               sure=words(c.get("sure"), 120), starts=cid == "run"))   # (a protocol run: start scope)
    return tuple(out)


class _Panel(panel.Panel):
    longest_s = 20.0

    def asks(self, m: Machine) -> tuple[Control, ...]:
        """What it would do at this moment, and what it says why it can't: the rest isn't worth a button. Once it is at work
        that is to pause it and to stop it, in the place of what it is there for: "Run a protocol" stood there, big and grey,
        and Stop at the end of the page."""
        look = _KNOWN.get(m.id)
        if look is None:
            return ()
        every = _controls(look)
        can, cannot = [c for c in every if c.id in look.can], [c for c in every if c.id in _things(look.how.get("cannot")) and c.id not in look.can]
        if can and not any(c.main for c in can):
            return tuple(replace(c, main=True) for c in can)
        return tuple(c for c in every if c in can or c in cannot)

    def control(self, m: Machine, cid: str) -> Control | None:
        """...but whatever it has can be asked for: it began a second ago, and Puck hasn't looked since. It says itself if not."""
        look = _KNOWN.get(m.id)
        return next((c for c in _controls(look) if c.id == cid), None) if look is not None else None

    def live(self, m: Machine) -> Live:
        look = LOOKS.of(m)
        if look is None:
            job = panel.current(m.id)
            return Live(chips=[(job.step or job.label, "warn") if job is not None else ("asking it", "off")])
        if look.trouble:
            return Live(here=False, trouble=look.trouble, chips=[("not reached", "bad")])
        pairs = lambda v, n: [(words(x[0], 60), words(x[1], 120)) for x in _those(v)[:n]   # noqa: E731
                              if isinstance(x, list) and len(x) == 2 and words(x[0], 60)]
        chips = [(a, how if how in ("warn", "bad", "off") else "") for a, how in pairs(look.how.get("chips"), 8)]
        facts = [{"title": words(_things(f).get("title"), 60), "rows": [list(r) for r in pairs(_things(f).get("rows"), 20)], "lines": []}
                 for f in _those(look.how.get("facts"))[:6]]
        if ran := [[words(r.get("called"), 60), ", ".join(x for x in (_when(r.get("ended") or r.get("began")), words(r.get("end"), 100)) if x)]
                   for r in look.ran if words(r.get("called"), 60)]:
            facts.append({"title": "What ran on it last", "rows": ran, "lines": []})
        cannot = {str(c): words(why, 200) for c, why in _things(look.how.get("cannot")).items()}
        also = [words(s, 200) for s in _those(look.how.get("also"))]
        trouble = " ".join([*([_reading(look, m).trouble] if look.how.get("not_off") is True else []), words(look.how.get("trouble"), 200), *also]).strip()
        if trouble:
            facts.insert(0, {"title": "Look at this", "rows": [], "lines": [trouble]})
        return Live(chips=chips, facts=facts, why_not=cannot)

    def do(self, m: Machine, key: dict, control: str, values: dict, job: panel.Job) -> Reading:
        given = {k: v for k, v in values.items() if v not in ("", None)}
        if control == "run" and (look := _KNOWN.get(m.id)) is not None:    # (what the page showed is what is started)
            # The page sends the protocol by the choice id it drew (words(name), so a no-break space or a joined emoji
            # comes back collapsed): find it by that, and send the instrument its name exactly as it has it.
            for p in look.kept:
                if words(p.get("name"), 60) and words(p.get("name"), 60) == given.get("protocol"):
                    given["protocol"] = p["name"]
                    if isinstance(p.get("is"), str):
                        given["is"] = p["is"]
                    break
        return _do(m, key, control, given, job)


def _when(iso) -> str:
    """"14:03" for today, "29 Dec 14:03" before that. Its own clock's, as it wrote it."""
    try:
        t = time.strptime(str(iso), "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return ""
    return time.strftime("%H:%M" if t[:3] == time.localtime()[:3] else "%-d %b %H:%M", t)


PANEL = _Panel()


# ---- out loud ----

def _forms(name: str) -> list[tuple[str, str]]:
    n = rf"(?:the |my )?{name}"
    run = r"(?:the |my |this |that )?(?:run|protocol|program|cycling|pcr|hold)"
    return [(rf"pause {n}|{n},? pause|pause {run} (?:on|in) {n}|(?:tell|have) {n} (?:to )?pause", "pause"),
            (rf"(?:resume|continue|unpause) {n}|{n},? (?:go on|carry on|continue|resume|proceed)|"
             rf"(?:resume|continue|unpause|carry on with|go on with) {run} (?:on|in) {n}|"
             rf"(?:let|tell|have) {n} (?:to )?(?:go on|carry on|continue|resume|proceed)|(?:go on|carry on|continue|proceed) (?:on|with) {n}", "go_on"),
            (rf"skip (?:this|that|the|the current|a) step (?:on|in|of) {n}|{n},? skip (?:this|that|the|a) step", "skip"),
            (rf"(?:turn|switch|shut) (?:off {n}|{n} off)|{n} off", "stop")]


KINDS = (Kind(
    "puckos", "an instrument of yours that runs PuckOS", PUCKOS, what="a PCR machine, a thermal cycler",
    names=("puckos", "puck os", "cycler", "thermal cycler", "thermocycler", "pcr machine", "pcr"), parts=("block", "lid"),
    reads="check what it is doing, how far a run is, and how warm it is",
    acts="pause what runs on it, let it go on, stop it once you say yes, and the rest from its tab on the dashboard",
    starts="start one of the protocols kept on it, once you say that all is in place",
    forms=_forms,
    says={"pause": ("Pausing {}.", "pause {}"), "go_on": ("Letting {} go on.", "let {} go on"), "go_on_now": ("Letting {} go on.", "let {} go on"),
          "stop": ("Stopping {}.", "stop {}"), "stop_now": ("Stopping {}.", "stop {}"), "skip": ("Skipping that step on {}.", "skip that step on {}"),
          "skip_now": ("Skipping that step on {}.", "skip that step on {}")},
    its_words=r"\bpcr\b|\bcycler\b|\bthermo ?cycler\b|\bprotocols?\b|\brun\b|\bpause|\bstop\b|\bskip\b|\bgo on\b|\bdegrees?\b|\bhold\b",
    address=f"HOST on the home network (port {PORT} is assumed), or stick:NAME where its Ethernet cable goes into a Puck stick",
    port=PORT, secret="the key on its page about Puck (twenty letters and digits)",
    panel="puckos:PANEL"),)

