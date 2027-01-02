"""Deleting what was said to Puck, for good, and showing that it is gone.

    python -m puck_server.forget --last                 the last exchange (what was said to Puck, and its answer)
    python -m puck_server.forget --words "the gel"      every exchange with these words in it, heard or said
    python -m puck_server.forget --day 2026-12-20       a whole day
    python -m puck_server.forget --verify RECEIPT       check again, at any time, that what a receipt covers is gone
    python -m puck_server.forget --reset brain          everything Puck heard and learned (your notebook stays)
    python -m puck_server.forget --reset factory        everything: as it was the day it was installed

(tools/puck-forget runs these with Puck's settings, ~/.config/puck/puck.env; run by hand, read that file into the
environment first, or this looks in the wrong data folder.) By voice: "forget what I just said" / "delete that for
good": the exchange before it, of the device that asks.

**Where an exchange is kept**, and so where it is deleted from: Puck's own log (privlog), the rich log (trace) --
its own line, and what later exchanges' model calls were shown of it --, the day's record, the recording and its line
in the recordings' index, the conversation (in the running server's memory too), the meaning index (memory/
meaning.db, numbers worked out from the words, under every form the words were kept in), what the nightly memory
learned from it (memory.md, memory-map.md, memory/log.jsonl and links.json), and the nightly report. It is
tombstoned first, so that a night that read it before it went never writes it down again.

**How it is shown to be gone.** After deleting, every file Puck keeps -- the data folder and the notebook, every
byte, databases included, through any link inside them -- is read again for anything left of it: its id, its
recording (by its fingerprint, so a copy under another name is found too), and its words, as every run of five words
in a row (the whole of a shorter thing, down to three words; anything shorter can't be told from ordinary talk, and
the receipt and the answer say so). The journal is read too, where it can be. A match counts as left behind unless it
is in your own notebook, was written before the exchange happened (the same words said earlier), or is another
exchange's own words, heard or said (the same thing said again): those are listed as kept, with where and when.
(A file that hasn't changed since the day before the exchange can't hold any of it, and isn't read again.)

**The receipt** (data/receipts/<when>.json) says what was deleted (when, from which device: never the words), from
where, how much was read to check, and what was found. It keeps the words only as hashes keyed with data/forget.key
(readable by Puck's user only, never written into a receipt), of runs of five words that don't overlap -- no word
alone, so that even with the key a guessed start doesn't lead on to the rest. The receipt alone gives nothing back;
with the key and a dictionary, a guess can be confirmed. `--verify` checks again later by the same rules (a copy is
found when it holds one of those runs whole). A factory reset makes a new key: its own receipt can be checked again,
none made before it can.

What it can't promise: the disk itself may keep a deleted file's old blocks until they are written over (an SSD
decides that alone); on the Tiiny box the data partition is encrypted. Copies on other machines -- backups, an old
install -- are theirs to delete, and so is what the model server keeps of the prompts it was sent.
"""

import argparse
import bisect
import hashlib
import hmac
import itertools
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import audio_archive, cultures, notebook, privlog, record, recipes, trace, training, usual, which
from .config import DATA_DIR

log = logging.getLogger(__name__)

RECEIPTS_DIR = DATA_DIR / "receipts"
TOMBSTONES = DATA_DIR / "forgotten.jsonl"   # what the nightly jobs must never write down again (keyed hashes)
SECRET_FILE = DATA_DIR / "forget.key"       # the key of those hashes and of the receipts'; a factory reset deletes it
WINDOW = 5            # words in a row, looked for
SHORTEST = 3          # a shorter thing can't be told from ordinary talk by its words
NEAR_S = 20           # seconds: the same exchange in two places, written at slightly different moments (no id)
SPAN_S = 120          # an exchange whose end isn't known: this long after it began
LOG_BEFORE_S, LOG_AFTER_S = 120, 600   # lines of Puck's own log with its words in them and no id, around it
UNCHANGED_S = 24 * 3600   # a file not changed since this long before the exchange can't hold any of it (clocks drift)
DELETED = "[deleted]"
ENTRY = "My lab entry:"   # how the conversation keeps a dictated entry: session.ENTRY_REMEMBERED (a test holds the two
# together; loading the session to know it takes the command line a second and a half)
_busy = threading.Lock()
# Called once exchanges have been deleted for good, or Puck reset: whatever holds some of them in memory lets go (the
# dashboard's conversations, dash/exchanges.py, kept the deleted day's words until the day was read again).
AFTER_DELETING: list[Callable[[], None]] = []


def _let_go() -> None:
    for hook in list(AFTER_DELETING):
        try:
            hook()
        except Exception:  # noqa: BLE001 -- one that can't let go keeps nothing else from it
            log.exception("couldn't let go of what was deleted")


# ── what was said ──

@dataclass
class Part:
    """One thing heard in a turn: when, the words, and what Puck answered to it."""
    at: datetime
    text: str
    # "asked": what a turn answers, and the conversation keeps as a message. "half": a sentence said with a pause in it,
    # as far as the pause (all of it is heard once more after). "piece": of a lab entry being dictated.
    kind: str = "asked"
    said: list[str] = field(default_factory=list)
    taken: str = ""   # as the session took it, where a log says: without a greeting of Puck's leaked in front of it
    _words: set[str] | None = field(default=None, repr=False, compare=False)

    def forms(self) -> list[str]:
        """The words as they were heard, as the session took them, and each without the call in front of it: as the
        parsers, the model and the conversation were given them (session._asked)."""
        return _as_asked(self.text, self.taken)

    def words(self) -> set[str]:
        """Its forms, normalised (once: a day's deleting asks for them thousands of times)."""
        if self._words is None:
            self._words = {_norm(t) for t in self.forms()}
        return self._words


@dataclass
class Exchange:
    day: date
    at: datetime                  # when its turn began (or, where that isn't known, when it was heard)
    heard: str
    said: list[str] = field(default_factory=list)
    device: str = ""
    turn: str = ""                # its id in Puck's own log, the rich log and the record
    audio: str = ""               # its recording, in data/audio/<day>/
    searched: list[str] = field(default_factory=list)
    until: datetime | None = None   # when the last of it was written, where that is known
    pairs: list[tuple[str, str]] = field(default_factory=list)   # (question, answer) as the conversation kept them
    learned: list[str] = field(default_factory=list)   # facts the memory learned from it (deleted with it: delete())
    # Everything its turn heard, and every recording of it: mostly one of each. But a sentence said with a pause in it
    # is heard twice, and a lab entry piece by piece, and only the first of them was taken for the exchange: the whole
    # sentence and its recording, and all that was dictated, stayed, couldn't be found by their words, and were said
    # to be gone (2026-12-22). `heard` is all of it in one.
    parts: list[Part] = field(default_factory=list)
    recordings: list[str] = field(default_factory=list)
    did: set[str] = field(default_factory=set)   # what Puck took it for, as the logs name it: "note", "todo_add"
    echo: bool = False   # Puck's own greeting, heard back through the microphone: nobody said it
    only_sound: bool = False   # no log has it: its recording, and the words in the recordings' index, are all there is
    # What every exchange of its day heard: the words -> when, and by which (exchanges())
    that_day: dict[str, list[tuple[datetime, "Exchange"]]] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.parts = self.parts or [Part(self.at, self.heard, said=list(self.said))]
        self.recordings = self.recordings or [self.audio] * bool(self.audio)

    def take_in(self, e: "Exchange") -> None:
        """The same exchange as another of the logs has it: what either of them has of it."""
        self.turn, self.audio, self.device = self.turn or e.turn, self.audio or e.audio, self.device or e.device
        self.said += [s for s in e.said if s not in self.said]
        self.searched = sorted({*self.searched, *e.searched})
        self.recordings += [name for name in e.recordings if name not in self.recordings]
        self.at, self.echo, self.did = min(self.at, e.at), self.echo or e.echo, self.did | e.did
        ends = [x for x in (self.until, e.until) if x is not None]
        self.until = max(ends) if ends else None
        known: set[int] = set()
        for p in e.parts:
            self.part(p, known)

    def part(self, p: Part, known: set[int]) -> Part:
        """A part of it that one of the logs has: the same as one that another log had, or one more. `known`: the ones
        this log has had already (the same word heard twice in one turn is two)."""
        near = [q for q in self.parts if id(q) not in known and q.text.strip() == p.text.strip()
                and abs(q.at - p.at) <= timedelta(seconds=1)]   # (some keep whole seconds: up to one early)
        if near:
            q = min(near, key=lambda q: abs(q.at - p.at))
            q.at, q.said, q.taken, q._words = max(q.at, p.at), q.said or p.said, q.taken or p.taken, None
        else:
            self.parts.append(q := p)
        known.add(id(q))
        return q

    def in_one(self) -> str:
        """All of it that was heard, in order, each thing once: not a first half as well as the whole, nor what one of
        the logs has without the greeting that leaked in front of it."""
        self.parts.sort(key=lambda p: p.at)
        kept = [p for p in self.parts if p.kind != "half" and p.text.strip()]
        return " ".join(p.text.strip() for p in kept if not any(
            q is not p and len(q.text) > len(p.text) and abs(q.at - p.at) <= timedelta(seconds=1)
            and f" {_norm(p.text)} " in f" {_norm(q.text)} " for q in kept)) or self.heard

    def dictated(self) -> str:
        """What it dictated of a lab entry, as the entry has it: without the "end entry" at the end."""
        from . import commands
        said = [p.text.strip() for p in self.parts if p.kind == "piece" and p.text.strip()]
        if said:
            said[-1] = "" if commands.is_dictation_end(said[-1]) else commands.split_dictation_end(said[-1])[0]
        return " ".join(said).strip()

    def begun_with(self) -> str:
        """The first words of a lab entry, where they were said as it was begun ("Start a lab entry. We moved ...") or
        gone on with ("Yes, and then we moved ...", to "Shall we pick up where we left off?")."""
        from . import commands
        took = [c for t in self.asked() if commands._ENTRY_SAID.match(t)   # (quick to see: the rest begin none)
                for c in commands.taken_as(t) if c.kind == "note_start"]
        if "note_go_on" in self.did:   # (the same words without that question are anything)
            took += [c for t in self.asked() for c in commands.parts(commands.answer_to_go_on(t)) if c.kind == "note_go_on"]
        return next((c.text for c in took if c.text), "")   # (not the gloves of "Yes, and add gloves to my list.")

    def asked(self) -> list[str]:
        """What was heard, all of it and each part, in every form it has (Part.forms)."""
        return _as_asked(self.heard, *(t for p in self.parts if p.kind != "half" for t in (p.text, p.taken)))

    def messages(self) -> set[str]:
        """What the conversation has of it as whole messages of the user's, normalised. Not the first half of a
        sentence, nor a piece of an entry: those are never messages, and another exchange's message can be the same
        word ("Yes", said for itself a minute before "Yes ... and note that")."""
        entry = self.dictated()
        return {_norm(t) for t in (*(t for p in self.parts if p.kind == "asked" for t in p.forms()),
                                   *(q for q, _ in self.pairs), f"{ENTRY} {entry}" if entry else "")} - {""}

    def texts(self) -> list[str]:
        whole = f" {_norm(self.heard)} "
        # (a first half in the words of the whole is found with the whole: by itself, "so I was wondering" is anyone's)
        halves = [p.text for p in self.parts if p.kind == "half" and f" {_norm(p.text)} " not in whole]
        return [t for t in dict.fromkeys([*self.asked(), *halves, self.dictated(), *self.said, " ".join(self.said),
                                          *self.searched, *(x.removeprefix(ENTRY) for pair in self.pairs for x in pair),
                                          *self.learned]) if t.strip()]

    def has_words(self, want: str) -> bool:
        """Whether these words (normalised) are in what was heard in it, or said."""
        return any(f" {want} " in f" {_norm(t)} " for t in (*self.asked(), *(p.text for p in self.parts), *self.said))

    def heard_then(self, text: str, when: datetime, within: float = NEAR_S,
                   kinds: tuple[str, ...] = ("asked", "half", "piece")) -> bool:
        """Something with these words, written down at this time with no id in it, is this exchange's: it heard them,
        at most so many seconds before, and no other exchange has heard the same since. ("Yes" twice in a minute:
        deleting one took the recordings and the messages of both, and that night wrote down neither: 2026-12-22.)"""
        words, early = _norm(text), timedelta(seconds=1)   # (a time kept in whole seconds is up to one early)
        since = [at for at, o in self.that_day.get(words, ()) if o is not self and at <= when + early]
        return any(p.kind in kinds and p.at - early <= when <= p.at + timedelta(seconds=within)
                   and words in p.words() and not any(at > p.at for at in since) for p in self.parts)

    def woken(self, at: datetime) -> bool:
        """What was kept at this time of a call to Puck was the call this exchange began with: no other began since."""
        return self.during(at) and self.last_begun(at)

    def last_begun(self, at: datetime, on_its_device: bool = False) -> bool:
        begun = (o for heard in self.that_day.values() for _, o in heard if self.at < o.at <= at)
        return all(on_its_device and o.device and self.device and o.device != self.device for o in begun)

    def near(self, at: datetime, s: float = NEAR_S) -> bool:
        return abs((at - self.at).total_seconds()) <= s

    def heard_at(self) -> datetime:
        """When the first of it was heard: its words are nowhere before that. Its turn began as Puck listened again, and
        that is the moment it had answered what was said before it."""
        return min((p.at for p in self.parts), default=self.at)

    def end(self) -> datetime:
        return max(self.until, self.at) if self.until is not None else self.at + timedelta(seconds=SPAN_S)

    def during(self, at: datetime, slack: float = 2) -> bool:
        return self.at - timedelta(seconds=slack) <= at <= self.end() + timedelta(seconds=slack)

    def label(self) -> str:
        return f"{self.at:%Y-%m-%d %H:%M:%S}" + (f", {self.device}" if self.device else "") + \
            (", of which only the recording and its words are left" if self.only_sound else "")


def _as_asked(*heard: str) -> list[str]:
    """Each as it was heard, and without the call in front of it."""
    from . import commands
    out = [*heard]
    for text in heard:
        for without in (commands.strip_wake, commands.without_the_call):
            try:
                out.append(without(text))
            except Exception:  # noqa: BLE001 -- the words as heard are still there
                continue
    return [t for t in dict.fromkeys(out) if t]


def _parse_at(day: date, text: str) -> datetime | None:
    text = str(text)
    try:
        if "T" in text:
            return datetime.fromisoformat(text[:19])
        return datetime.combine(day, datetime.strptime(text[:8], "%H:%M:%S").time())
    except (TypeError, ValueError):
        return None


def _rich_end(r: dict, at: datetime) -> datetime:
    ts = [ev.get("t") for ev in r.get("events", []) if isinstance(ev, dict) and isinstance(ev.get("t"), (int, float))]
    return at + timedelta(seconds=max(ts, default=0))


def exchanges(day: date) -> list[Exchange]:
    """Everything said to Puck that day, from what is kept of it: the rich log, the record (written each night) and
    Puck's own log (for today, which the record doesn't have yet). One exchange found in several is one: the same id,
    or -- where one of them has none -- the same words at nearly the same time."""
    out: list[Exchange] = []
    unsure: list[Exchange] = []
    by_turn: dict[str, Exchange] = {}

    def put(found: Iterable[Exchange]) -> None:
        """What one of the logs has of the day, with what the ones before it had. (Two in one log are never one for
        being the same words: "next", twice in ten seconds.)"""
        before, taken = list(out), set()
        for e in found:
            o = by_turn.get(e.turn) if e.turn else None
            if o is None:
                near = [o for o in before if id(o) not in taken and not (o.turn and e.turn)
                        and any(p.text.strip() == e.heard.strip() for p in o.parts)
                        and (o.near(e.at) or (o.until is not None and o.during(e.at))
                             or (e.until is not None and e.during(o.at)))]
                o = min(near, key=lambda o: abs(o.at - e.at), default=None)
            if o is None:
                out.append(o := e)
            else:
                taken.add(id(o))
                o.take_in(e)
            if o.turn:
                by_turn[o.turn] = o

    # (a device only where it is known: the rich log's, Puck's own log's since 1.15 -- never the review's guess, the
    # device that connected last)
    put(filter(None, (_of_rich(day, r) for r in _rich_records(day))))
    put(Exchange(day, at, e["heard"], [str(s) for s in e.get("said") or []],
                 str(e.get("device", "")) if e.get("device_known") else "",
                 turn=str(e.get("turn", "")), audio=str(e.get("audio", "")),
                 searched=[str(s) for s in e.get("searches") or []], did={str(e.get("did"))},
                 parts=[Part(at, e["heard"], _part_kind(e.get("did")), [str(s) for s in e.get("said") or []])])
        for e in record.read(day) if (at := _parse_at(day, e.get("at", ""))) is not None)
    try:
        from . import review
        lines = review.read_journal(day)
        if any(line.turn > f"{day:%Y%m%d}-23" for line in lines):   # (one that went on past midnight, perhaps)
            lines += [line for entry in privlog.read_lines(day + timedelta(days=1))
                      if (line := review.parse_entry(entry)) is not None and line.turn.startswith(f"{day:%Y%m%d}-")]
        put(Exchange(day, t.at, t.heard, list(t.said), t.device if t.device_known else "", t.turn,
                     Path(t.audio).name if t.audio else "", list(t.searches), until=t.ended, did={t.command},
                     parts=[Part(t.at, t.heard, _part_kind(t.command), list(t.said))])
            for t in review.assemble(lines, day).turns)
        unsure = _whatever_else_was_heard(day, lines, by_turn, out)
    except Exception as e:  # noqa: BLE001 -- the log is only one of the places it is found
        log.info("couldn't read the day's log for exchanges (%s): the record and the rich log are", type(e).__name__)
    over: list[Exchange] = []   # (begun before midnight: the day before has all of it)
    if any(e.turn and e.turn < f"{day:%Y%m%d}" for e in out):
        over = [e for e in exchanges(day - timedelta(days=1)) if any(p.at.date() == day for p in e.parts)]
        out = [e for e in out if e.turn not in {x.turn for x in over}]
    that_day: dict[str, list[tuple[datetime, Exchange]]] = {}

    def heard(e: Exchange) -> None:
        for p in e.parts:
            for words in p.words():
                that_day.setdefault(words, []).append((p.at, e))
    for e in (*over, *out):
        heard(e)
    for e in _only_recorded(day, over + out, unsure, that_day):
        out.append(e)
        heard(e)
    for e in out:
        e.heard, e.that_day = e.in_one(), that_day
    return sorted(out, key=lambda e: e.at)


def _index_row(day: date, line: str) -> tuple[datetime, str, float, str, str] | None:
    """A line of a day's index of recordings: when, the file, how many seconds, the words, which body heard it ("" in
    one from before that was written down). None for the heading, and a line cut short."""
    cells = line.rstrip("\r\n").split("\t")
    at = _parse_at(day, cells[0])
    if at is None or len(cells) < 6:
        return None
    try:
        seconds = float(cells[2])
    except ValueError:   # (its words and its file are what matters)
        seconds = 0.0
    return at, cells[1], seconds, cells[5], cells[6].strip() if len(cells) > 6 else ""


def _only_recorded(day: date, known: list[Exchange], unsure: list[Exchange], that_day: dict) -> list[Exchange]:
    """What was heard that day and no log knows of, by its line in the index of the recordings: said before Puck kept a
    log of its own, or left out of the record and its log pruned since. There can be hundreds (2026-12-22): their
    words were there, and the sound of them, no search for them found anything, and only the archive's cap ever
    deleted one. `unsure`: heard, by a log that doesn't say on which device (perhaps the simulator's, whose lines here
    say so, and are nobody's)."""
    try:
        lines = (audio_archive.ARCHIVE_DIR / f"{day:%Y-%m-%d}" / "index.tsv").read_text("utf-8", "replace").splitlines()
    except OSError:
        return []
    names = {name for e in known for name in e.recordings}
    asked = sorted((p.at, n) for n, e in enumerate(known) for p in e.parts if p.kind == "asked")
    out: list[Exchange] = []
    lengths: dict[str, float] = {}
    for at, name, seconds, words, device in filter(None, (_index_row(day, line) for line in lines)):
        said = _norm(words)
        if not said or device.startswith("sim") or name in names or \
                any(e.heard_then(words, at, 30) for _, e in that_day.get(said, ())):
            continue
        after = itertools.takewhile(lambda x: x[0] - at <= timedelta(seconds=HALF_S),
                                    itertools.islice(asked, bisect.bisect(asked, (at, len(known))), None))
        if any(_its_recording(known[n], words, at) for _, n in after):   # (a first half)
            continue
        lengths[name] = seconds
        if (e := next((x for x in unsure if x.heard_then(words, at, 30)), None)) is not None:
            unsure.remove(e)
            e.audio, e.recordings = name, [name]
        else:
            e = Exchange(day, at, words, audio=name, until=at, only_sound=True)
        # (heard once more after a pause: the one that begins as the last did, in a recording that had it all in it)
        last = out[-1] if out else None
        if last is not None and last.only_sound and e.only_sound and said.startswith(f"{_norm(last.heard)} ") and \
                abs((at - last.until).total_seconds() - (seconds - lengths[last.audio])) <= 2.5:
            for p in last.parts:
                p.kind = "half"
            e.at, e.parts, e.recordings = last.at, last.parts + e.parts, last.recordings + e.recordings
            out.pop()
        out.append(e)
    return out


def _part_kind(command: str | None) -> str:
    return "piece" if command in ("dictate", "note_end") else "asked"


def _of_rich(day: date, r: dict) -> Exchange | None:
    """An exchange as its line in the rich log has it, with everything it heard and each recording; None for one with no
    words in it."""
    at = _parse_at(day, str(r.get("at", "")))
    if at is None:
        return None
    parts: list[Part] = []
    recordings, searched, did = [], [], set()
    for ev in r.get("events", []):
        if not isinstance(ev, dict):
            continue
        kind, text = ev.get("kind"), ev.get("text")
        if kind in ("heard", "dictated", "typed") and isinstance(text, str) and text:
            t = ev.get("t") if isinstance(ev.get("t"), (int, float)) else 0
            # (dictated: the "end entry" of an entry, or a timer asked for in the middle of one)
            parts.append(Part(at + timedelta(seconds=t), text, "asked" if kind != "dictated" or str(
                ev.get("command", "")).startswith("timer_") else "piece"))
        elif kind == "understood" and parts and isinstance(ev.get("asked"), str):
            parts[-1].taken = ev["asked"]
            did.add(str(c.get("kind") if isinstance(c := ev.get("command"), dict) else c))   # (typed: its name only)
        elif kind == "say" and text:
            if parts:
                parts[-1].said.append(str(text))
        elif kind == "audio" and ev.get("file"):
            recordings.append(Path(str(ev["file"])).name)
        elif kind in ("search", "notes") and ev.get("query"):
            searched.append(ev["query"])
    for p, after in zip(parts, parts[1:]):
        if p.kind == after.kind == "asked" and not p.said:
            p.kind = "half"   # (heard, and heard again with more behind it: they went on after a pause)
    if not parts:
        return None
    return Exchange(day, at, parts[0].text, [s for p in parts for s in p.said], str(r.get("device", "")),
                    str(r.get("id", "")), recordings[0] if recordings else "", searched, until=_rich_end(r, at),
                    did=did, parts=parts, recordings=recordings)


def _whatever_else_was_heard(day: date, lines: list, by_turn: dict[str, Exchange],
                             out: list[Exchange]) -> list[Exchange]:
    """Every "heard" line of Puck's own log, to the exchange with its id. The night's review leaves out what is no
    question of its own -- the first half of a sentence said with a pause in it, a greeting of Puck's heard back
    through the microphone -- and with the rich log off nothing else says that it was heard, and recorded. Returns the
    ones whose device it doesn't say: they may be a simulator's."""
    from . import review
    unsure: list[Exchange] = []
    latest: dict[str, Part] = {}
    known: set[int] = set()
    for line in lines:
        if not line.turn or line.logger != "puck_server.session" or line.device.startswith("sim:"):
            continue
        if m := review._HEARD.match(line.text):
            p = Part(line.at, review._literal(m[3]))
            if (o := by_turn.get(line.turn)) is not None:
                latest[line.turn] = o.part(p, known)
            elif p.text.strip():
                by_turn[line.turn] = e = Exchange(day, line.at, p.text, [], line.device, line.turn, parts=[p])
                (out if line.device else unsure).append(e)
                latest[line.turn] = p
                known.add(id(p))
        elif line.turn in latest and line.text.startswith("they kept talking after a pause"):
            latest[line.turn].kind = "half"
        elif line.turn in latest and line.text.startswith("that was our own greeting leaking"):
            by_turn[line.turn].echo = True
        elif line.turn in by_turn and "of the lab entry couldn't be" in line.text:
            by_turn[line.turn].parts.append(Part(line.at, "", "piece"))   # (its recording is kept, without any words)
    return unsure


def _rich_records(day: date, folder: Path | None = None) -> list[dict]:
    out = []
    try:
        lines = ((folder or trace.RICH_DIR) / f"{day:%Y-%m-%d}.jsonl").read_bytes().splitlines()
    except OSError:
        return out
    for line in lines:
        if isinstance(r := _json_line(line), dict):
            out.append(r)
    return out


def days_kept() -> list[date]:
    """Every day anything of an exchange is kept for, newest first."""
    found = set()
    for folder, pattern in ((record.RECORD_DIR, "*.jsonl"), (trace.RICH_DIR, "*.jsonl"), (privlog.LOG_DIR, "*.jsonl"),
                            (audio_archive.ARCHIVE_DIR, "*")):
        for p in folder.glob(pattern):
            if (d := _day_of(p)) is not None:
                found.add(d)
    return sorted(found, reverse=True)


def _is_forget_request(text: str) -> bool:
    """Every way of asking to forget what was just said that Puck understands (one list: commands.py's)."""
    from . import commands
    return commands.parse_forget_last(commands.without_the_call(text), maybe=True) is not None


class Unsure(Exception):
    """The last exchange can't be told to be the asking device's: nothing is deleted on a guess."""


def newest_first(device: str, asking: str = "") -> Iterator[Exchange]:
    """Every exchange of this device's that is kept, the newest first, without the one that asks (`asking`: its id)."""
    return _newest_first(device, None, None, asking)


def last(n: int = 1, device: str = "", today: date | None = None, before: datetime | None = None,
         asking: str = "") -> list[Exchange]:
    """The last n exchanges (of one device, if given), not counting the request to forget them: `asking`, the turn
    id of that request (by voice: whatever words it was said in), or -- without one -- the newest exchange if it is
    a way of asking that. Of one device: only an exchange known to be that device's; one whose device isn't known
    (Puck's log before 1.15, a record that doesn't say) raises Unsure rather than be taken, or passed over."""
    return list(itertools.islice(_newest_first(device, today, before, asking), n))


def _newest_first(device: str, today: date | None, before: datetime | None, asking: str) -> Iterator[Exchange]:
    first = True
    skipped = False
    for day in [d for d in days_kept() if d <= (today or date.today())]:
        for e in reversed(exchanges(day)):
            if before is not None and e.at >= before or e.echo:   # (Puck's own greeting, heard back: nobody said it)
                continue
            if device and e.only_sound:   # (from before the logs there are: all heard since is in those)
                continue
            if asking and e.turn == asking:
                skipped = True   # the request itself
                continue
            if device and e.device and e.device != device:
                continue   # another device's, as is known
            if first and not skipped and not (asking and e.turn) and _is_forget_request(e.heard):
                skipped = True   # (asked from a computer: the request said just before, not what it meant)
                continue
            if device and not e.device:
                if device.startswith("shortcut:"):   # (typed: that always says by whom, so this was said to a body)
                    continue
                raise Unsure(e.label())
            first = False
            yield e


def says_something(e: Exchange) -> bool:
    """Whether "what I just said" could mean this one: not only asking to forget, "Thanks.", "Stop." or the call."""
    from . import commands

    def only(text: str) -> bool:
        said = commands.without_the_call(text)
        cmd = commands.parse(said)
        return commands.is_backchannel(said) or said in (commands.CALLED, commands.OKAYED) or \
            (cmd is not None and cmd.kind in ("forget_last", "forget", "stop", "repeat"))
    return any(p.text.strip() and not only(p.text) for p in e.parts)


def meant_before(gone: list[Exchange], device: str) -> Exchange | None:
    """What asking to forget "what I just said" more likely means, when the last thing said was itself only that, or
    "Thanks.": the last thing of the day before it that says something, to be asked about. Deleted without a word
    about which, the first request went for the second, and Puck said that nothing of it was left, of the wrong one
    (2026-12-22). None: it says something itself, or nothing does."""
    if not gone or says_something(gone[0]):
        return None
    try:
        for e in _newest_first(device, None, gone[0].at, ""):
            if gone[0].at - e.at > timedelta(days=1):
                return None
            if says_something(e):
                return e
    except Unsure:
        pass
    return None


def begun_at(when: str, device: str) -> list[Exchange]:
    """The exchange of this device that began then (to the second): the one Puck asked about, and they said yes."""
    at = datetime.fromisoformat(when)
    return [e for e in exchanges(at.date()) if e.device == device and e.at.replace(microsecond=0) == at][:1]


def when_said(e: Exchange, here=None) -> str:
    """When it was, as Puck says it: "at 2:01 PM", "yesterday at 11:58 PM". `here`: the zone they are in, when it isn't
    this machine's."""
    at = next((p.at for p in e.parts if p.text.strip()), e.at).astimezone(here)
    ago = (datetime.now().astimezone(here).date() - at.date()).days
    day = "" if ago == 0 else "yesterday " if ago == 1 else f"on {at:%B} {at.day} "
    return f"{day}at {at.hour % 12 or 12}:{at:%M} {'AM' if at.hour < 12 else 'PM'}"


def with_words(words: str, days: Iterable[date] | None = None) -> list[Exchange]:
    want = _norm(words)
    if not want:
        return []
    return [e for day in (days or days_kept()) for e in exchanges(day) if e.has_words(want)]


# ── words, as they are looked for ──

_NONWORD = re.compile(r"[^\w]+")
_WORD = re.compile(r"\w+")


_ASCII_GAPS = str.maketrans({c: " " for c in map(chr, range(128)) if not (c.isalnum() or c == "_")})


def _norm(text: str) -> str:
    """Words only, in lower case, one space between them: "Don't -- RUN it!" is "don t run it"."""
    low = text.lower()
    if low.isascii():   # (the same as the pattern below, for text that is all ASCII: four times as fast)
        return " ".join(low.translate(_ASCII_GAPS).split())
    return " ".join(_NONWORD.sub(" ", low).split())


_ESCAPED = re.compile(r"\\u([0-9a-fA-F]{4})|\\([nrt\"\\/'bf])")


def _unescape(text: str) -> str:
    """What a JSON or Python file says, as words: \\u00e9 is é, \\n a line break."""
    def one(m: re.Match) -> str:
        if m[1]:
            try:
                return chr(int(m[1], 16))
            except ValueError:
                return m[0]
        return {"n": "\n", "r": "\r", "t": "\t", "b": " ", "f": " "}.get(m[2], m[2])
    return _ESCAPED.sub(one, text) if "\\" in text else text


def windows(text: str) -> set[str]:
    words = _norm(text).split()
    if len(words) < SHORTEST:
        return set()
    if len(words) < WINDOW:
        return {" ".join(words)}
    return {" ".join(words[i:i + WINDOW]) for i in range(len(words) - WINDOW + 1)}


def _all_windows(words: list[str]) -> set[str]:
    """Every run in a text's words that a deleted thing could be looked for as: the runs of five, and shorter."""
    out = set()
    for size in range(SHORTEST, WINDOW + 1):
        out.update(" ".join(words[i:i + size]) for i in range(len(words) - size + 1))
    return out


class _Grams(dict):
    """Runs of words to take out, by their length -- and the same as text, for a quick look before going word by
    word (which only a text that has one of them needs)."""

    @property
    def flat(self) -> list[str]:
        if "_flat" not in self.__dict__:
            self._flat = [f" {' '.join(g)} " for gs in self.values() for g in gs]
        return self._flat


def _grams(runs: Iterable[str]) -> dict[int, set[tuple[str, ...]]]:
    out = _Grams()
    for run in runs:
        words = tuple(run.split())
        out.setdefault(len(words), set()).add(words)
    return out


def _redact(text: str, grams: dict[int, set[tuple[str, ...]]]) -> tuple[str, int]:
    """The text with every run of these words in it -- whatever its case, punctuation or line breaks -- replaced by
    [deleted]; and how many places that was."""
    if not grams or not isinstance(text, str):
        return text, 0
    if isinstance(grams, _Grams):
        flat = f" {_norm(text)} "
        if not any(run in flat for run in grams.flat):
            return text, 0
    toks = list(_WORD.finditer(text))
    words = [m.group().lower() for m in toks]
    hit = [False] * len(words)
    for size, wanted in grams.items():
        for i in range(len(words) - size + 1):
            if tuple(words[i:i + size]) in wanted:
                hit[i:i + size] = [True] * size
    if not any(hit):
        return text, 0
    out, n, i, last_end = [], 0, 0, 0
    while i < len(toks):
        if not hit[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(toks) and hit[j + 1]:
            j += 1
        out += [text[last_end:toks[i].start()], DELETED]
        last_end, n, i = toks[j].end(), n + 1, j + 1
    out.append(text[last_end:])
    return "".join(out), n


# ── the keys ──

def _secret(create: bool = True) -> bytes | None:
    """The key the tombstones and the receipts are hashed with: on this machine only, readable by Puck's user only,
    never written into anything it keys (a factory reset makes a new one). None if there is none and none is to be
    made. One that is there but damaged (shorter than a key: a crash, a full disk) is replaced, in one step, and said
    so -- never a key used once and thrown away, which would match nothing it hashed."""
    def read() -> bytes | None:
        try:
            key = SECRET_FILE.read_bytes()
        except OSError:
            return None
        return key if len(key) >= 32 else b""
    key = read()
    if key or not create:
        return key or None
    SECRET_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with privlog.Locked(SECRET_FILE.parent):   # (two processes never make two keys)
        if key := read():
            return key
        if key is not None:
            log.warning("%s was damaged: a new key replaces it. Receipts and tombstones made with the old one "
                        "can no longer be matched", SECRET_FILE.name)
        key = secrets.token_bytes(32)
        _write_key(key)
        return key


def _write_key(key: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{SECRET_FILE.name}.", dir=SECRET_FILE.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(key)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, SECRET_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _h(key: bytes, text: str) -> str:
    return hmac.new(key, text.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()[:24]


def _hb(key: bytes, data: bytes) -> str:
    return hmac.new(key, data, hashlib.sha256).hexdigest()[:32]


def _key_id(key: bytes) -> str:
    """Which key a receipt was made with (not the key: a hash of it), so that one made with a key since deleted says
    so instead of seeming to find nothing."""
    return _h(key, "puck-forget key id")[:12]


# ── what is looked for: in plain words while deleting, as keyed hashes in a receipt ──

def _is_its(x: str, text: str, day: date | None, days: set[date]) -> bool:
    """Whether an id found in a text is that of an exchange of these days (none: they aren't known). A turn's is like no
    other. But a recording is named by the second of the day and its length, and other days have one of the same name
    now and then. It is told by the day in front of it ("2026-12-19/100001-001.5s.wav"), or by the file's own `day`:
    without one in front only its own recordings are named there. Of a whole day deleted, other days' were called left
    behind, and another exchange's entry in a nightly report lost where its recording is (2026-12-22)."""
    if not days or not x.endswith(".wav"):
        return True
    on = [m[1] or day for m in re.finditer(rf"(?:(\d{{4}}-\d\d-\d\d)/)?{re.escape(x)}", text)]
    return any(d is None or str(d) in map(str, days) for d in on)


class Plain:
    """While deleting: each exchange's words, ids and recordings as they are -- searched for as text, fast. Never
    written down."""

    def __init__(self, gone: list[Exchange], recordings: dict[str, int] | None = None) -> None:
        self.texts = [e.texts() for e in gone]
        self.wins = [{w for t in texts for w in windows(t)} for texts in self.texts]
        self.ids = [{i for i in (e.turn, *e.recordings) if i and len(i) >= 12} for e in gone]
        self.days = [{e.day, *(t.date() for t in (e.at, e.end(), *(p.at for p in e.parts)))} for e in gone]
        self.recordings = recordings or {}     # sha256 of a recording's bytes -> which exchange
        # A run can only be in a text whose lower case holds its longest word: most files are passed over on that.
        self.anchors = {max(w.split(), key=len) for ws in self.wins for w in ws} | \
            {i.lower() for ids in self.ids for i in ids}

    def maybe(self, low: str) -> bool:
        return any(a in low for a in self.anchors)

    def hits(self, text: str) -> set[int]:
        flat = f" {_norm(text)} "
        return {i for i, ws in enumerate(self.wins) if any(f" {w} " in flat for w in ws)}

    def runs(self, text: str) -> set[str]:
        """Which of the runs of words looked for are in a text."""
        flat = f" {_norm(text)} "
        return {w for ws in self.wins for w in ws if f" {w} " in flat}

    def id_hits(self, text: str, day: date | None = None) -> set[int]:
        return {i for i, ids in enumerate(self.ids)
                if any(x in text and _is_its(x, text, day, self.days[i]) for x in ids)}

    def recording(self, raw: bytes) -> set[int]:
        if not self.recordings:
            return set()
        digest = hashlib.sha256(raw).hexdigest()
        return {self.recordings[digest]} if digest in self.recordings else set()

    def grams(self) -> dict[int, set[tuple[str, ...]]]:
        return _grams(w for ws in self.wins for w in ws)

    def keyed(self, key: bytes, recordings: dict[str, int] | None = None) -> dict:
        """For the receipt: hashes keyed with forget.key (which is never written into it) -- of its words only in runs
        of five that don't overlap, so that even with the key a guessed start doesn't lead on to the rest one word
        at a time; and no single word."""
        out = []
        for texts, ids in zip(self.texts, self.ids):
            runs = {w for t in texts for w in _strided(t)}
            out.append({"windows": sorted(_h(key, w) for w in runs), "sizes": sorted({len(w.split()) for w in runs}),
                        "ids": sorted(_h(key, i) for i in ids)})
        return {"key_id": _key_id(key), "exchanges": out, "recordings": {h: i for h, i in (recordings or {}).items()}}


def _strided(text: str) -> set[str]:
    """A text's words in runs of five that don't overlap (the whole of one of three or four words): what a receipt
    keeps of them. A copy of it anywhere holds each run whole, at whatever place it starts."""
    words = _norm(text).split()
    if len(words) < SHORTEST:
        return set()
    if len(words) < WINDOW:
        return {" ".join(words)}
    return {" ".join(words[i:i + WINDOW]) for i in range(0, len(words) - WINDOW + 1, WINDOW)}


class Keyed:
    """A receipt's fingerprints, with forget.key: every run of words in a text hashed and looked up (slower: only
    --verify does it)."""

    def __init__(self, fp: dict, key: bytes, days: list[set[date]]) -> None:
        self.key = key
        ex = fp.get("exchanges") or []
        self.days = days + [set()] * (len(ex) - len(days))
        self.wins = [set(e.get("windows", [])) for e in ex]
        self.ids = [set(e.get("ids", [])) for e in ex]
        self.sizes = {n for e in ex for n in e.get("sizes", ()) if isinstance(n, int) and SHORTEST <= n <= WINDOW}
        self.recordings = {h: int(i) for h, i in (fp.get("recordings") or {}).items()}

    def maybe(self, low: str) -> bool:
        return True   # (no word of it is kept to tell by: every file is read through)

    def _hashed(self, text: str) -> set[str]:
        words = _norm(text).split()
        return {_h(self.key, " ".join(words[i:i + n])) for n in self.sizes for i in range(len(words) - n + 1)}

    def hits(self, text: str) -> set[int]:
        hashed = self._hashed(text)
        return {i for i, ws in enumerate(self.wins) if ws & hashed}

    def runs(self, text: str) -> set[str]:
        """Which of the runs of words looked for are in a text (each by its hash)."""
        return self._hashed(text) & set().union(*self.wins)

    def id_hits(self, text: str, day: date | None = None) -> set[int]:
        hashed = {_h(self.key, t): t for t in re.findall(r"[\w.\-]{12,}", text)}
        return {i for i, ids in enumerate(self.ids)
                if any(_is_its(hashed[h], text, day, self.days[i]) for h in ids & hashed.keys())}

    def recording(self, raw: bytes) -> set[int]:
        if not self.recordings:
            return set()
        digest = _hb(self.key, raw)
        return {self.recordings[digest]} if digest in self.recordings else set()


# ── when a copy is one by right ──

_OWN_LINE = re.compile(r"(?:heard [\d.]+s of speech at -?[\d.]+ dBFS: |typed by .+?: |say: )", re.S)
_LOG_TEXT = re.compile(r"\d\d:\d\d:\d\d \w+ +[\w.]+: (.*)", re.S)
# An exchange in a nightly report (review.render). One flagged on a later day than its own has its day in front; a slow
# one how long it took, and one in a voice it didn't know how near that was.
_REPORT_ENTRY = re.compile(r"\s*[-*]\s+\*\*(?:(?P<day>\d{4}-\d\d-\d\d) )?(?P<time>\d\d:\d\d:\d\d)\*\*\s+"
                           r"(?:(?:[\d.]+ s,|scored) [^\"]*)?\"(?P<heard>.*?)\"")
_FACT = re.compile(r"^\s*[-*]\s+(?:\((?P<on>\d{4}-\d{2}-\d{2})\)\s*)?\S")


@dataclass
class Rules:
    """What is left behind, and what is there by right: in your own notebook; written before the exchange happened (so
    the same words said earlier, never a copy); or another exchange's own words, heard or said (said again)."""
    spans: list[tuple[datetime, datetime]]
    gone_turn: Callable[[str], bool]
    _told: set[str] = field(default_factory=set, repr=False)   # the runs looked for that prompts from before it have
    _older: Iterator[Path] | None = field(default=None, repr=False)   # ...and those not read for them yet

    def in_the_instructions(self, runs: set[str], finder, folder: Path) -> bool:
        """Whether each of these runs, found in a system prompt, stands in one from before the exchange too. A prompt
        is Puck's instructions, the day, what it runs on, your bench file: nothing that was said. It is kept as a file
        of its own, never changed after, and a new one each day, as the day is in it: "to my to-do list" in the new
        one was called left behind of every to-do that was taken back (2026-12-22)."""
        if self._older is None:
            begun, before = min(start for start, _ in self.spans).timestamp(), []
            for p in folder.glob("*.txt"):
                try:
                    if _unchanged(p, st := p.stat(), begun):
                        before.append((st.st_mtime, p))
                except OSError:
                    continue
            self._older = iter([p for _, p in sorted(before, reverse=True)])
        while not runs <= self._told and (p := next(self._older, None)) is not None:
            self._told |= finder.runs("\n".join(_lines_of(p)))
        return runs <= self._told

    def kept(self, hit: set[int], at: datetime | None, own: bool = False, turn: str = "") -> str:
        if not hit:
            return ""
        if at is not None and at < min(self.spans[i][0] for i in hit) - timedelta(seconds=2):
            return f"said before it, at {at:%Y-%m-%d %H:%M:%S}"
        if own:
            if turn:
                if not self.gone_turn(turn):
                    return f"another exchange's own words{f', at {at:%Y-%m-%d %H:%M:%S}' if at else ''}"
            elif at is not None and not any(self.spans[i][0] - timedelta(seconds=2) <= at <= self.spans[i][1]
                                            + timedelta(seconds=2) for i in hit):
                return f"another exchange's own words, at {at:%Y-%m-%d %H:%M:%S}"
        return ""

    def learned_before(self, hit: set[int], on: str) -> str:
        """A fact in Puck's memory, by the day it says it was learned on: read out as an answer, and the answer deleted,
        the old fact itself was called left behind (2026-12-22). The big read runs into the morning, and dates what it
        learns the day before, that morning's talk in it or not: only a fact dated two days before the exchange, or
        earlier, is surely no copy of it."""
        try:
            learned = date.fromisoformat(on)
        except ValueError:
            return ""
        first = min((self.spans[i][0].date() for i in hit), default=date.min)
        return f"in a fact learned before it, on {on}" if first - learned > timedelta(days=1) else ""

    @classmethod
    def of(cls, gone: list[Exchange]) -> "Rules":
        turns = {e.turn for e in gone if e.turn}
        # (from when it was heard: of two to-dos in a row the first one's "to my to-do list" was called left behind of
        # the second, and so was "I'll remember that." of what they had just told it, 2026-12-22)
        return cls([(e.heard_at(), e.end()) for e in gone], lambda t: t in turns)


def _own_event(kind: str, key: str) -> bool:
    """A rich log line's fields that are its own exchange's words: what was heard, how it was understood, what was
    said (and what the model wrote, which is what was said). The rest -- what the model was shown of the
    conversation, pages, searches, warnings -- is context, where a deleted exchange's words are not by right."""
    return (kind in ("heard", "dictated", "typed") and key == "text") or kind in ("understood", "end") \
        or (kind == "say" and key == "text") or (kind == "model" and key == "output")


def _strings(value, path: tuple = ()) -> Iterator[tuple[tuple, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and len(k) > 20:
                yield (*path, "<key>"), k    # (a fact's text can be a key: links.json)
            yield from _strings(v, (*path, k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, (*path, i))


def _log_time(d: dict) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(d["__REALTIME_TIMESTAMP"]) / 1e6)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def _own_log_message(msg: str) -> bool:
    m = _LOG_TEXT.match(msg)
    return bool(_OWN_LINE.match(m[1] if m else msg))


# ── deleting ──

@dataclass
class Removed:
    counts: dict[str, int] = field(default_factory=dict)
    recordings: dict[str, int] = field(default_factory=dict)   # sha256 of each recording deleted -> which exchange
    keyed_recordings: dict[str, int] = field(default_factory=dict)
    facts: list[str] = field(default_factory=list)              # what the memory had learned from them (not kept)
    in_code: list[str] = field(default_factory=list)            # fixes you approved that hold them: Puck's own
    # code, or the repository's history (one pulled, then undone)

    def add(self, where: str, n: int) -> None:
        if n:
            self.counts[where] = self.counts.get(where, 0) + n


def _rewrite_lines(path: Path, change: Callable[[bytes], bytes | None], lock_folder: Path | None = None,
                   worth: Callable[[bytes], bool] = lambda raw: True) -> tuple[int, int]:
    """The file with each line as `change` makes it (None: the line goes); atomically, and untouched when nothing
    changes. `worth`: whether the file could have anything of it at all (most days' files can't: not even parsed).
    Returns (lines gone, lines changed)."""
    def run() -> tuple[int, int]:
        try:
            raw = path.read_bytes()
        except OSError:
            return 0, 0
        if not worth(raw):
            return 0, 0
        lines = raw.splitlines(keepends=True)
        out, gone, changed = [], 0, 0
        for line in lines:
            new = change(line)
            if new is None:
                gone += 1
                continue
            if new != line:
                changed += 1
                new = new.rstrip(b"\n") + b"\n"
            out.append(new)
        if gone or changed:
            _replace(path, b"".join(out))
        return gone, changed
    if lock_folder is not None:
        with privlog.Locked(lock_folder):
            return run()
    return run()


def _replace(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _json_line(line: bytes | str) -> dict | None:
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _dump(d) -> bytes:
    return json.dumps(d, ensure_ascii=False).encode("utf-8") + b"\n"


def _mentions(text: str, e: Exchange) -> bool:
    """A line with this exchange's words in it as said, or quoted as Python quotes them (for one too short to be
    looked for by its runs of words)."""
    for t in e.texts():
        if len(t) >= 8 and (t in text or repr(t) in text or repr(t)[1:-1] in text):
            return True
    return False


def _scrub(value, grams: dict, skip: Callable[[tuple], bool] = lambda path: False, path: tuple = ()) -> tuple[object, int]:
    """Every string in a JSON value with the runs of words in it replaced, except where `skip` says (own words)."""
    if isinstance(value, str):
        return (value, 0) if skip(path) else _redact(value, grams)
    if isinstance(value, dict):
        n = 0
        for k in list(value):
            value[k], m = _scrub(value[k], grams, skip, (*path, k))
            n += m
        return value, n
    if isinstance(value, list):
        n = 0
        for i in range(len(value)):
            value[i], m = _scrub(value[i], grams, skip, (*path, i))
            n += m
        return value, n
    return value, 0


def _drop_messages(msgs: list, forms: set[str]) -> int:
    """Out of what a model call was shown: the deleted exchange's question (its words as a whole message, whatever
    their length) and the answers after it. Never the call's own question, the last."""
    n, i = 0, 0
    while i < len(msgs) - 1:
        m = msgs[i]
        if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str) \
                and _norm(m["content"]) in forms:
            j = i + 1
            while j < len(msgs) - 1 and not (isinstance(msgs[j], dict) and msgs[j].get("role") == "user"):
                j += 1
            n += j - i
            del msgs[i:j]
            continue
        i += 1
    return n


def _rich_own(path: tuple, d: dict) -> bool:
    """Whether a string at this place in another exchange's rich log line is that exchange's own words."""
    if len(path) >= 3 and path[0] == "events" and isinstance(path[1], int):
        evs = d.get("events") or []
        ev = evs[path[1]] if path[1] < len(evs) and isinstance(evs[path[1]], dict) else {}
        kind = str(ev.get("kind", ""))
        if _own_event(kind, str(path[2])):
            return True
        # The model's own question, the last thing it was shown -- as the question only, word for word what that
        # exchange heard or was understood to ask: what was added to it ("added", trace.asked: what was said just
        # before, its thoughts), or a question kept with that still in it (before 1.15), is not its own.
        msgs = ev.get("messages") if kind == "model" else None
        if isinstance(msgs, list) and path[2] == "messages" and len(path) == 5 and path[3] == len(msgs) - 1 \
                and path[4] == "content" and isinstance(m := msgs[-1], dict) and isinstance(m.get("content"), str):
            return _norm(m["content"]) in _own_words(d)
    return path[:1] in (("id",), ("at",), ("device",), ("session",), ("via",))


def _own_words(d: dict) -> set[str]:
    """A rich log line's own exchange's words, as heard and as understood (normalised)."""
    out = set()
    for ev in d.get("events") or []:
        if isinstance(ev, dict) and ev.get("kind") in ("heard", "dictated", "typed") and isinstance(ev.get("text"), str):
            out.add(_norm(ev["text"]))
        if isinstance(ev, dict) and ev.get("kind") == "understood" and isinstance(ev.get("asked"), str):
            out.add(_norm(ev["asked"]))
    return out


def _record_own(path: tuple) -> bool:
    return bool(path) and path[0] in ("heard", "said", "at", "turn", "device", "audio", "did")


def delete(gone: list[Exchange], stripped: int = 0) -> tuple[Removed, Plain]:
    """Every copy of these exchanges, from everywhere Puck keeps one, on disk. A running server first takes them out
    of its own memory of the conversation, on its own thread (strip_conversations): `stripped` is how many went."""
    removed = Removed()
    removed.add("the conversation (messages)", stripped)
    with _busy:
        # First of all: a night that reads the log now, before it has gone, must not write it down again.
        _tombstone(gone)
        # Then what was learned from it (memory.py): its facts are then looked for -- and taken out of Puck's own
        # logs, where the night that learned them wrote them down -- with its own words.
        facts, n_memory = _from_memory(gone)
        removed.facts = facts
        removed.add("what was learned from it (facts and the words they came from)", n_memory)
        finder = Plain(gone)
        grams = finder.grams()
        forms = set().union(*(e.messages() for e in gone))
        turns = {e.turn for e in gone if e.turn}
        # (from the day before: a turn begun just before midnight has its first lines in that day's files)
        first = min(min(e.day, e.at.date()) for e in gone) - timedelta(days=1)
        key, names = _secret(), set()
        for day in sorted({d for e in gone for d in (e.day, *(p.at.date() for p in e.parts))}):
            names |= {f"{day:%Y-%m-%d}/{name}" for name in _delete_recordings(day, gone, removed, key)}
        removed.add("the voiceprint's lists of recordings (names)", _from_voiceprint(names))
        _from_training(gone, removed, key)
        _from_the_screen(gone, removed, key)
        removed.add("the lab entry kept to go on with", _from_left_off(gone, finder))
        for p in sorted(record.RECORD_DIR.glob("*.jsonl")) if record.RECORD_DIR.exists() else []:
            if (d := _day_of(p)) is not None and d >= first:
                _from_record(p, d, gone, turns, finder, grams, removed)
        for p in sorted(trace.RICH_DIR.glob("*.jsonl")) if trace.RICH_DIR.exists() else []:
            if (d := _day_of(p)) is not None and d >= first:
                _from_rich(p, d, gone, turns, finder, grams, forms, removed)
        for p in sorted(privlog.LOG_DIR.glob("*.jsonl")) if privlog.LOG_DIR.exists() else []:
            if (d := _day_of(p)) is not None and d >= first:
                _from_log(p, gone, turns, finder, grams, removed)
        reports = notebook.NOTEBOOK_DIR / "puck-review"
        for p in sorted(reports.glob("*.md")) if reports.exists() else []:
            if (d := _day_of(p)) is not None and d >= first:
                removed.add("the nightly report (lines)", _redact_report(p, gone, finder, Rules.of(gone)))
        removed.add("the conversation (messages)", _from_conversations_file(gone, grams))
        removed.add("Puck's other notes (lines)", _from_pucks_notes(gone, finder, grams))
        removed.add("the meaning index (entries)", _from_meaning(gone, facts))
        removed.add("flags on the dashboard (entries)", _from_flags(turns, grams))
        from . import bugs
        removed.add("bug reports that pointed at it (entries)", bugs.forgotten(turns))
        heard = {_norm(t) for e in gone for t in e.asked()} - {""}
        removed.add("what Puck drafted from it and nobody approved (declined)",
                    _from_drafts(gone, finder, heard, removed))
        from .fixes import clear_work
        removed.add("copies of Puck the night tried its fixes in (folders)",
                    clear_work(_fixes_dir(), lambda text: _holds([text], finder, heard)))
    _let_go()
    finder.recordings = dict(removed.recordings)
    return removed, finder


# Fixes in Puck's own code now (fixes.ship), or on their way in or out: what they taught is Puck's code, kept with
# their copies for undoing them. The rest never were, or are no longer: drafted, declined, stale -- and failed (put
# back, or never put in) and undone (taken out), which the receipt had called "in its own code" (2026-12-21).
_IN_CODE = ("shipping", "shipped", "undoing")


def _fixes_dir() -> Path:
    """fixes.folder(), from this module's own data folder (what a test points at a folder of its own)."""
    return Path(os.environ.get("PUCK_FIXES") or DATA_DIR / "fixes").expanduser()


def _skills_dirs() -> tuple[Path, Path]:
    """skills.yours_dir() and skills.approved_file(), the same way."""
    return (Path(os.environ.get("PUCK_SKILLS_DIR") or DATA_DIR / "skills").expanduser(),
            Path(os.environ.get("PUCK_SKILLS_APPROVED") or DATA_DIR / "skills-approved.json").expanduser())


DRAFTED_FROM_DELETED = "drafted from words you deleted"


def _holds(texts: list[str], finder: Plain, forms: set[str]) -> bool:
    return any(_norm(t) in forms or finder.hits(_unescape(t)) or finder.id_hits(t) for t in texts if t)


DRAFTED_NEAR = timedelta(seconds=120)   # a fix says the minute its sentence was said in (its review's): about then


def _case_at(d: dict) -> datetime | None:
    """When the sentence a fix was drafted from was said, as its fix.json says: the day, and the minute the night's
    review gave it (fixes._night.Case). None when it doesn't say (a fix tried by hand)."""
    try:
        return datetime.strptime(f"{d['day']} {d['at']}", "%Y-%m-%d %H:%M")
    except (KeyError, TypeError, ValueError):
        return None


def _near(when: datetime, spans: list[tuple[datetime, datetime]]) -> bool:
    return any(start - DRAFTED_NEAR <= when <= end + DRAFTED_NEAR for start, end in spans)


def _from_drafts(gone: list[Exchange], finder: Plain, forms: set[str], removed: Removed) -> int:
    """What Puck drafted from the words being deleted that nobody has approved: a fix waiting on the watch (fixes/), a
    skill waiting in your skills folder (skills/_draft.py). Each is declined -- "drafted from words you deleted" -- and
    its copies of the words go: never put in, it is nothing of Puck's, only words kept (the check had found a waiting
    fix's sentence in data/fixes and said NOT all gone). A fix you approved is Puck's own code: it stays, its copies
    with it (undoing it needs them), and the receipt names it (Removed.in_code).

    Only what was drafted from these: a fix drafted from the same sentence said another time (a misheard sentence is
    misheard again), and a draft written before any of it was said, held the same words but came from elsewhere --
    and were declined with them, the wish of the draft said "Declined" in your list (the second review, 2026-12-21).
    Those words are that other time's, and the check keeps them so (_why_yours).

    A fix that failed, or was undone, is in Puck's code no more: its copies of the words go as a declined one's do,
    and it keeps its state and why it came to it (a pulled one's words are still in the repository's history: the
    receipt says so)."""
    from . import wishes
    from .skills import drafted_file, file_hash, read_approved
    from .skills._draft import forget_drafted, is_draft
    n = out_of_code = 0
    spans = [(e.at, e.end()) for e in gone]
    first = min(start for start, _ in spans)
    folder = _fixes_dir()
    for base in sorted(folder.iterdir()) if folder.is_dir() else []:
        # (one change to a fix at a time, as fixes.one_at_a_time makes every other -- a yes on the watch, the night's
        # drafting: read before this declined it, and written back after, a fix had its words again)
        with privlog.Locked(folder):
            try:
                d = json.loads((base / "fix.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            # (drafted from them: its sentence, or its wording. Its copies of Puck's code -- before/, after/ -- hold
            # what earlier fixes taught as the code does, and say nothing of where this one came from)
            if not isinstance(d, dict) or d.get("id") != base.name or \
                    not _holds([str(d.get("heard", "")), str(d.get("alternative", ""))], finder, forms):
                continue
            if d.get("state") in _IN_CODE:
                removed.in_code.append(f"fix {base.name}, which you approved ({d['state']}), taught Puck these words: "
                                       "they are in its own code (tests/test_learned.py, and the repository once "
                                       "pulled), and in the copies kept for undoing it -- code, which deleting doesn't "
                                       "change")
                continue
            if (case := _case_at(d)) is not None and not _near(case, spans):
                continue   # (drafted from the same sentence said another time)
            why = str(d.get("why") or "")
            if d.get("state") == "drafted":
                d["state"], d["decided"], why = "declined", datetime.now().isoformat(timespec="seconds"), ""
            if d.get("pulled"):
                removed.in_code.append(f"fix {base.name} was taken into the repository before it was "
                                       f"{d.get('state')}: the repository's history still holds these words, which "
                                       "deleting here doesn't change")
            if DRAFTED_FROM_DELETED not in why:   # (why it came to its state is kept, and this said after it)
                why = f"{why}; {DRAFTED_FROM_DELETED}" if why else DRAFTED_FROM_DELETED
            d["why"] = why
            _without_its_words(base, d)
            log.info("fix %s (%s): drafted from words deleted for good, and its copies of them gone", base.name,
                     d["state"])
            if d["state"] in ("failed", "undone"):
                out_of_code += 1
            else:
                n += 1
    removed.add("fixes that failed or were undone (their copies)", out_of_code)
    skills_dir, approvals = _skills_dirs()
    approved = read_approved(approvals)

    def is_approved(p: Path) -> bool:
        return p.stem in approved and approved[p.stem]["sha256"] == file_hash(p.read_bytes())
    for p in sorted(skills_dir.glob("*.py")) if skills_dir.is_dir() else []:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # (approved: this very file, as in _draft.waiting_drafts)
        if is_approved(p) or not is_draft(text) or not _holds([text], finder, forms):
            continue
        try:   # (written before any of it was said: it can't hold a copy of it)
            if datetime.fromtimestamp(p.stat().st_mtime) < first - DRAFTED_NEAR:
                continue
        except OSError:
            pass
        wish = wishes.draft_of(p.stem)
        try:
            p.unlink()
        except OSError as e:
            log.error("couldn't delete the draft %s: %s", p.stem, e)
            continue
        forget_drafted(p.stem, drafted_file(approvals))   # (its name is made of its words)
        if wish is not None:
            wishes.note(wish.key, "Declined", DRAFTED_FROM_DELETED, draft=p.stem)
        log.info("the draft %s: drafted from words deleted for good, so declined and deleted", p.stem)
        n += 1
    return n


def _without_its_words(base: Path, d: dict) -> None:
    """A fix that isn't in Puck's code: what became of it stays, its copies of what was said go."""
    d.update(heard=DELETED, alternative="")
    _replace(base / "fix.json", json.dumps(d, indent=1, ensure_ascii=False).encode("utf-8"))
    for p in (base / "before", base / "after"):
        shutil.rmtree(p, ignore_errors=True)
    for p in (base / "patch.diff", base / "notes.txt"):
        p.unlink(missing_ok=True)


def _from_flags(turns: set[str], grams: dict | None = None) -> int:
    """An exchange's flags on the dashboard (review.FLAGS_DIR): its id, and a note in the user's own words that may
    quote it. Each day's file is written again without them -- and with its words taken out of the notes of other
    exchanges' flags, as out of any other line that mentions it ("same as when I asked ..." had kept them whole)."""
    from .review import FLAGS_DIR
    n = 0
    for p in sorted(FLAGS_DIR.glob("*.jsonl")) if (turns or grams) and FLAGS_DIR.exists() else []:
        with privlog.Locked(FLAGS_DIR):   # (review.set_flag appends under it: a flag set meanwhile stays)
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            keep = []
            for line in lines:
                if any(t in line for t in turns):
                    continue
                d = _json_line(line)
                if grams and d is not None and isinstance(d.get("note"), str):
                    d["note"], m = _redact(d["note"], grams)
                    if m:
                        line = json.dumps(d, ensure_ascii=False)
                        n += 1
                keep.append(line)
            if keep != lines:
                n += len(lines) - len(keep)
                _replace(p, "".join(line + "\n" for line in keep).encode("utf-8"))
    return n


def _could_hold(gone: list[Exchange], turns: set[str], finder: Plain) -> Callable[[bytes], bool]:
    """Whether a file's bytes could hold anything of these exchanges: an id, a word run's longest word, or the whole of
    a short one (as Python would quote it too). Cheap: a file that can't is passed over unparsed."""
    short = {x for e in gone for t in e.texts() if len(t) >= 4 for x in (t.lower(), repr(t)[1:-1].lower())}

    def could(raw: bytes) -> bool:
        if any(t.encode() in raw for t in turns):
            return True
        low = _unescape(raw.decode("utf-8", "replace")).lower()
        return finder.maybe(low) or any(x in low for x in short)
    return could


def _from_log(p: Path, gone: list[Exchange], turns: set[str], finder: Plain, grams: dict, removed: Removed) -> None:
    """Puck's own log, the server's and the nightly jobs': its lines go (by its id; a line without an id by its words,
    around it); another line's mention of it, outside what that exchange itself heard and said, is taken out."""
    def change(line: bytes) -> bytes | None:
        d = _json_line(line)
        if d is None:   # a damaged line (cut short, or two glued together): it goes if anything of it is in it
            text = line.decode("utf-8", "replace")
            return None if (any(t in text for t in turns) or finder.hits(_unescape(text)) or finder.id_hits(text)) \
                else line
        msg = str(d.get("MESSAGE", ""))
        if d.get("turn") in turns:
            return None
        at = _log_time(d)
        hit = finder.hits(msg) | finder.id_hits(msg)
        # (what was heard or said a while before or after it, in the same words, is another exchange's)
        before, after = (2, 2) if _own_log_message(msg) else (LOG_BEFORE_S, LOG_AFTER_S)
        if not d.get("turn") and at is not None and any(
                e.at - timedelta(seconds=before) <= at <= e.end() + timedelta(seconds=after)
                and (i in hit or _mentions(msg, e)) for i, e in enumerate(gone)):
            return None
        if not hit or (at is not None and at < min(gone[i].at for i in hit) - timedelta(seconds=2)) \
                or _own_log_message(msg):
            return line
        d["MESSAGE"], n = _redact(msg, grams)
        for e in gone:   # (an id or a recording's name, mentioned)
            for i in (e.turn, *e.recordings):
                if i and len(i) >= 12 and i in d["MESSAGE"]:
                    d["MESSAGE"], n = d["MESSAGE"].replace(i, DELETED), n + 1
        return _dump(d) if n else line
    gone_n, changed = _rewrite_lines(p, change, privlog.LOG_DIR, _could_hold(gone, turns, finder))
    removed.add("Puck's own log (lines)", gone_n)
    removed.add("Puck's own log (other lines that mentioned it)", changed)


def _from_rich(p: Path, day: date, gone: list[Exchange], turns: set[str], finder: Plain, grams: dict, forms: set[str],
               removed: Removed) -> None:
    """The rich log: its own line goes; in the lines of the exchanges after it, what their model calls were shown of
    it (the conversation, and any earlier talk read back to the model) is taken out."""
    def change(line: bytes) -> bytes | None:
        d = _json_line(line)
        if d is None:
            text = line.decode("utf-8", "replace")
            return None if (any(t in text for t in turns) or finder.hits(_unescape(text))) else line
        at = _parse_at(day, str(d.get("at", "")))
        if d.get("id") in turns:
            return None
        without = [e for e in gone if not e.turn or not d.get("id")]
        if without and (own := _of_rich(day, d)) is not None and any(
                e.heard_then(p.text, p.at) for e in without for p in own.parts):
            return None
        if at is None or _rich_end(d, at) < min(e.at for e in gone) - timedelta(seconds=2):
            return line   # (written before any of it happened: it can't hold a copy)
        text = _unescape(line.decode("utf-8", "replace"))
        if not finder.maybe(text.lower()) and not any(_norm(m) in forms for m in _model_questions(d)):
            return line
        n = sum(_drop_messages(ev["messages"], forms) for ev in d.get("events", [])
                if isinstance(ev, dict) and ev.get("kind") == "model" and isinstance(ev.get("messages"), list))
        _, m = _scrub(d, grams, lambda path: _rich_own(path, d))
        return _dump(d) if n or m else line
    gone_n, changed = _rewrite_lines(p, change, trace.RICH_DIR, _could_hold(gone, turns, finder))
    removed.add("the rich log (exchanges)", gone_n)
    removed.add("the rich log (what later exchanges were shown of it)", changed)


def _model_questions(d: dict) -> Iterator[str]:
    for ev in d.get("events", []):
        if isinstance(ev, dict) and ev.get("kind") == "model" and isinstance(ev.get("messages"), list):
            for m in ev["messages"][:-1]:
                if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str):
                    yield m["content"]


def _from_record(p: Path, day: date, gone: list[Exchange], turns: set[str], finder: Plain, grams: dict,
                 removed: Removed) -> None:
    def change(line: bytes) -> bytes | None:
        d = _json_line(line)
        if d is None:
            return line
        at = _parse_at(day, str(d.get("at", "")))
        if d.get("turn") in turns or (at is not None and any(
                (not e.turn or not d.get("turn")) and e.heard_then(str(d.get("heard", "")), at) for e in gone)):
            return None
        if at is None or at < min(e.at for e in gone) - timedelta(seconds=2) or not finder.hits(line.decode("utf-8", "replace")):
            return line
        _, n = _scrub(d, grams, _record_own)
        return _dump(d) if n else line
    gone_n, changed = _rewrite_lines(p, change, worth=_could_hold(gone, turns, finder))
    removed.add("the record (exchanges)", gone_n)
    removed.add("the record (later exchanges that mentioned it)", changed)


def _delete_recordings(day: date, gone: list[Exchange], removed: Removed, key: bytes) -> Iterable[str]:
    """The day's recordings of these exchanges, and their lines in the day's index. Their names."""
    folder = audio_archive.ARCHIVE_DIR / f"{day:%Y-%m-%d}"
    index = folder / "index.tsv"
    with audio_archive._lock:
        try:
            rows = index.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        except OSError:
            rows = []
        names = {name: i for i, e in enumerate(gone) for name in e.recordings if _saved_on(e, name) == day}
        for at, name, _, words, _ in filter(None, (_index_row(day, row) for row in rows)):
            whose = next((i for i, e in enumerate(gone) if _its_recording(e, words, at)), None)
            if whose is not None:
                names.setdefault(name, whose)
            elif name in names and any(
                    timedelta(seconds=-1) <= at - heard <= timedelta(seconds=30) and not any(o is e for e in gone)
                    for heard, o in gone[names[name]].that_day.get(_norm(words), ())):
                del names[name]   # (another's: a turn with no recording has the one nearest to it in the record)
        for name, i in names.items():
            removed.add("recordings", _delete_recording(folder / Path(name).name, i, removed, key))
        if rows and names:
            # (a row that isn't one -- empty, or cut short -- stays as it was)
            kept = [rows[0]] + [r for r in rows[1:] if not (len(r.split("\t")) > 1 and r.split("\t")[1] in names)]
            if len(kept) < len(rows):
                _replace(index, "".join(kept).encode("utf-8"))
                removed.add("the recordings' index (lines)", len(rows) - len(kept))
    return names


def _from_voiceprint(names: set[str]) -> int:
    """Which recordings the voiceprint was made from and tested on, and which have someone else in them, is kept by name
    ("day/file"). The check found the deleted ones there: of nearly any long sentence, once a night had gone over it, it
    said that some was left (2026-12-22). The print itself is numbers of a voice, without words, and stays."""
    import fcntl

    from .voiceprint import NOT_THEM_NAME
    if not names:
        return 0
    n, _ = _rewrite_lines(DATA_DIR / "voices" / "others" / NOT_THEM_NAME,   # (by hand: with a path, or a remark)
                          lambda line: None if any(all(part.encode() in line for part in name.split("/"))
                                                   for name in names) else line)
    prints = sorted(DATA_DIR.glob("voiceprint*.json"))
    if not prints:
        return n
    with open(DATA_DIR / "voiceprint.json.lock", "a", opener=lambda p, how: os.open(p, how, 0o600)) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)   # (as VoicePrint._save does, in the server or at night)
        for p in prints:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                lists = {k: [x for x in d[k] if x not in names] for k in ("from", "tested") if d.get(k)}
            except (OSError, ValueError, AttributeError, TypeError):   # (damaged: what is in it, the check says)
                continue
            if less := sum(len(d[k]) - len(kept) for k, kept in lists.items()):
                _replace(p, json.dumps(d | lists).encode("utf-8"))
                n += less
    return n


def _delete_recording(p: Path, whose: int, removed: Removed, key: bytes) -> bool:
    try:
        raw = p.read_bytes()
        removed.recordings[hashlib.sha256(raw).hexdigest()] = whose   # (first: if it can't go, the check finds it)
        removed.keyed_recordings[_hb(key, raw)] = whose
        p.unlink()
    except OSError:
        return False
    return True


def _from_training(gone: list[Exchange], removed: Removed, key: bytes) -> None:
    """The recordings kept for training Puck (training.py) that are of these exchanges: what was said while it recorded
    lab words, and the clip of what woke Puck for one, kept when its first words came. They stayed, words and all, and
    nothing but a reset could delete them (2026-12-22)."""
    folder = DATA_DIR / "training"
    with training._lock:
        try:
            rows = (folder / "manifest.tsv").read_bytes().splitlines(keepends=True)
        except OSError:
            return
        kept = []
        for row in rows:
            cells = row.decode("utf-8", "replace").rstrip("\r\n").split("\t")
            try:
                at = datetime.fromisoformat(cells[0])
                whose = next((i for i, e in enumerate(gone) if e.heard_then(cells[6], at, 30)
                              or (cells[5] == "said to wake Puck" and e.woken(at))), None)
            except (IndexError, ValueError):   # (the line with the columns' names, or one cut short)
                whose = None
            if whose is None:
                kept.append(row)
            else:
                _delete_recording(folder / Path(cells[2]).parent.name / Path(cells[2]).name, whose, removed, key)
        if len(kept) < len(rows):
            _replace(folder / "manifest.tsv", b"".join(kept))
            removed.add("recordings kept for training", len(rows) - len(kept))


def _from_the_screen(gone: list[Exchange], removed: Removed, key: bytes) -> None:
    """The pictures of the bench puck's screen (app.snapshot_upload) taken as one of these was answered: their words can
    be on it, and no check can read them there."""
    for p in sorted((DATA_DIR / "snapshots").glob("snap-*.jpg")):
        try:
            at = datetime.strptime(p.stem, "snap-%Y%m%d-%H%M%S")
        except ValueError:
            continue
        # (taken as the answer ends, and there some seconds later. The name doesn't say on which device: another one's
        # exchange, begun since, is no sign that it shows that one. Where it can't be told, it goes)
        whose = next((i for i, e in enumerate(gone)
                      if e.at <= at <= e.end() + timedelta(seconds=SPAN_S) and e.last_begun(at, on_its_device=True)),
                     None)
        if whose is not None:
            removed.add("pictures of the screen", _delete_recording(p, whose, removed, key))


def _from_left_off(gone: list[Exchange], finder: Plain) -> int:
    """The lab entry they were in the middle of, kept beside the notebook to go on with (dictation.Left). The entry
    itself is in the notebook, and stays."""
    p = DATA_DIR / "lab-entry.json"
    try:
        text = str(json.loads(p.read_text(encoding="utf-8"))["text"])
        hit = finder.hits(text)
        if not any(t and (i in hit or f" {_norm(t)} " in f" {_norm(text)} ")
                   for i, e in enumerate(gone) for t in (e.dictated(), e.begun_with())):
            return 0
        p.unlink()
    except (OSError, ValueError, LookupError, TypeError):   # (there is none; one that can't be read, the check finds)
        return 0
    return 1


def _saved_on(e: Exchange, name: str) -> date:
    """The day whose folder a recording of this exchange is in: the next one's, where its turn went on past midnight."""
    try:
        at = datetime.combine(e.day, datetime.strptime(name[:6], "%H%M%S").time())
    except ValueError:
        return e.day
    return e.day + timedelta(days=1) if at < e.at - timedelta(seconds=5) else e.day


HALF_S = 60   # the first half of a sentence said with a pause in it was heard at most this long before all of it


def _its_recording(e: Exchange, words: str, at: datetime) -> bool:
    """Whether a line of a recordings' index is one of this exchange's: its words, when it heard them. A first half,
    which only the logs since 1.13 know of (and Puck's own is kept 30 days), is known by its words too: how the whole
    begins, shortly before it, and nothing that any exchange heard for itself or began with in between."""
    said = _norm(words)
    if not said:   # (nothing made out in it: a cough, or a piece of an entry that couldn't be written down)
        return any(not p.text.strip() and timedelta(seconds=-1) <= at - p.at <= timedelta(seconds=5) for p in e.parts)
    if e.heard_then(words, at, 30):
        return True
    return any(p.kind == "asked" and timedelta(0) < p.at - at <= timedelta(seconds=HALF_S)
               and any(_norm(t).startswith(f"{said} ") for t in _as_asked(p.text))
               and not any(abs(t - at) <= timedelta(seconds=2) if heard == said else o is not e and at < t < p.at
                           for heard, times in e.that_day.items() if heard == said or heard.startswith(f"{said} ")
                           for t, o in times)
               for p in e.parts)


def _in_report(lines: list[str], day: date | None) -> Iterator[tuple[datetime | None, bool]]:
    """Of each line of a nightly report: when what it quotes was said, and whether those are the words of the very
    exchange it is about. So are an entry's first line and Puck's answer under it; not "Said again ...", which quotes
    another one, nor what was searched for, or a note of theirs."""
    at = None
    for line in lines:
        if m := _REPORT_ENTRY.match(line):
            at = _parse_at(date.min, f"{m['day'] or day}T{m['time']}")
            yield at, True
        elif line.startswith(("  → ", "  Said: ")):
            yield at, True
        else:
            at = at if line.startswith("  ") else None
            yield None, False


def _redact_report(p: Path, gone: list[Exchange], finder: Plain, rules: Rules) -> int:
    """The night's report quotes what was heard: its entry goes, with the lines that belong to it, and any other line
    with its words in it -- but another exchange's entry, quoting what that one heard or was told, stays. (Whatever line
    went, all below it went too, up to the next entry: of the cases for the night to draft fixes from, every one behind
    it. And an entry with a day in front was nobody's: another exchange's flag, with the note to it, went for the same
    words said days later. 2026-12-22.)"""
    try:   # (saved in another encoding by an editor: its other lines go back byte for byte)
        lines = p.read_bytes().decode("utf-8", "surrogateescape").splitlines(keepends=True)
    except OSError:
        return 0
    out, entry_goes = [], False
    for line, (at, own) in zip(lines, _in_report(lines, _day_of(p)), strict=True):
        hit, entry = finder.hits(line), _REPORT_ENTRY.match(line)
        goes = bool(finder.id_hits(line)) or bool(hit) and not rules.kept(hit, at, own=own) or \
            entry is not None and at is not None and any(e.heard_then(entry["heard"], at, 60) for e in gone)
        if entry is not None:
            entry_goes = goes
        elif not line.startswith("  "):
            entry_goes = False
        elif line.strip() and not line.startswith("    "):   # (four spaces: a case to draft a fix from, each by itself)
            goes = goes or entry_goes
        if not goes:
            out.append(line)
    if len(out) < len(lines):
        _replace(p, "".join(out).encode("utf-8", "surrogateescape"))
    return len(lines) - len(out)


_TEXT_FILES = (".md", ".txt", ".json", ".jsonl", ".tsv", ".csv")


def _from_pucks_notes(gone: list[Exchange], finder: Plain, grams: dict) -> int:
    """The other notes Puck writes into the notebook itself (_PUCKS_NOTEBOOK, but for the memory and the reports): a
    paper asked for in its words leaves the reading list, entry and all; any other run of its words in the room's and
    the hearing checks' reports, and in the registers of cultures and recipes, is taken out. Never a word of a paper,
    nor of an entry another exchange asked for: the sentence a question was answered with was cut out of the paper
    itself, there for weeks (2026-12-22).

    The registers are built from their lab entries, which stay; what is taken out here is the run of words a deleted
    exchange also holds. A register with a hole in it is the right answer: deleting comes before tidiness."""
    n = _from_reading_list(gone)
    with cultures.writing(), recipes.writing():
        n += _from_registers(grams)
    for folder in ("puck-room", "puck-hearing"):
        root = notebook.NOTEBOOK_DIR / folder
        files = sorted(root.rglob("*")) if root.is_dir() else []
        n += _redact_files(files, grams)
    return n


def _from_registers(grams: dict) -> int:
    """The registers of cultures and of recipes. Held under each module's own lock: they are read, changed and
    written back there, so a lab entry filling one at this moment would write the file it read before the deletion
    and bring every deleted word in it back, after the receipt had been given (2026-12-25)."""
    return _redact_files([notebook.NOTEBOOK_DIR / name for name in (cultures.FILE_NAME, recipes.FILE_NAME)], grams)


def _redact_files(files: list[Path], grams: dict) -> int:
    n = 0
    for p in files:
        if not p.is_file() or p.suffix.lower() not in _TEXT_FILES:
            continue
        try:
            text = p.read_bytes().decode("utf-8", "surrogateescape")
        except OSError:
            continue
        k = 0
        lines = []
        for line in text.splitlines(keepends=True):
            line, m = _redact(line, grams)
            k += m
            lines.append(line)
        if k:
            _replace(p, "".join(lines).encode("utf-8", "surrogateescape"))
            n += k
    return n


_ASKED_FOR = re.compile(r'^- Asked for: "(.*)"\s*$', re.M)
_FOUND_ON = re.compile(r"^- Found: (\d{4}-\d{2}-\d{2})\s*$", re.M)


def _from_reading_list(gone: list[Exchange]) -> int:
    """The papers these exchanges had Puck look for, off the reading list: for each exchange the entry of its day that
    was asked for in its words, or that it said it was looking for ("Send me that paper")."""
    p = notebook.NOTEBOOK_DIR / "papers" / "reading-list.md"
    try:
        entries = re.split(r"(?m)^(?=## )", p.read_bytes().decode("utf-8", "surrogateescape"))
    except OSError:
        return 0
    n = 0
    for e in gone:
        own, days = _own_texts(e), {f"{e.at:%Y-%m-%d}", f"{e.end():%Y-%m-%d}"}
        for i, entry in enumerate(entries[1:], 1):
            asked, on = _ASKED_FOR.search(entry), _FOUND_ON.search(entry)
            if asked is None or on is not None and on[1] not in days:
                continue
            whole = _norm(asked[1])
            if any(t in (whole, f"looking for {whole}") or len(asked[1]) == 200 and   # (cut there: papers.note)
                   t.removeprefix("looking for ").startswith(whole) for t in own):
                del entries[i]
                n += 1
                break
    if n:
        _replace(p, "".join(entries).encode("utf-8", "surrogateescape"))
    return n


def _strip(messages: list[dict], gone: list[Exchange], grams: dict | None = None) -> int:
    """The user's message and Puck's answers after it, out of one conversation's messages: a message that is the
    whole of what was heard (or of what was asked, the "Hey Puck" taken off), at its time where that is known -- never
    a message that only has those letters inside it, nor one another exchange heard since. A dictated entry is one
    message, whichever turns it was dictated in: what these dictated of it goes (_out_of_entry). What went is kept on
    the exchange (its meaning-index keys)."""
    n, i, begun = 0, 0, set()
    while i < len(messages):
        m = messages[i]
        content = m.get("content") if isinstance(m.get("content"), str) else ""
        at = m.get("at")
        when = datetime.fromtimestamp(at) if isinstance(at, (int, float)) else None
        match = left = None
        if m.get("role") == "user" and _norm(content):
            match = next((e for e in gone if (
                _norm(content) in e.messages() if when is None else
                e.heard_then(content, when, (e.end() - e.at).total_seconds() + 120, ("asked",)))), None)
            if match is None and content.startswith(ENTRY):
                match, left = _out_of_entry(content, when, gone, begun)
        if match is not None:
            j = i + 1
            while j < len(messages) and messages[j].get("role") != "user":
                j += 1
            answer = " ".join(str(x.get("content")) for x in messages[i + 1:j] if isinstance(x.get("content"), str))
            match.pairs.append((content, answer))
            if left:
                m["content"] = left
                n, i = n + 1, j
                continue
            n += j - i
            del messages[i:j]
            continue
        if grams and isinstance(m.get("query"), str):
            m["query"], _ = _redact(m["query"], grams)
        i += 1
    for m in messages if n else ():
        for kept in ("weighed", "asked_as", "about"):   # (a question kept for "And for a liter?": it may be one of those)
            m.pop(kept, None)
    return n


# What stands in an entry that nobody said: where a piece couldn't be written down (dictation.Dictation.gap), and where
# the conversation's copy of a long one stops, in the middle of a word (session.save_dictation)
_NOT_SAID = re.compile(r"\[\d+ s here could not be written down: [^\]]*\]|"
                       r"(?<!\S)\S*\.\.\. \(the rest is in the notebook\)$")


def _out_of_entry(content: str, when: datetime | None, gone: list[Exchange],
                  begun: set[int]) -> tuple[Exchange | None, str]:
    """A dictated entry as the conversation keeps it, without what one of these exchanges dictated of it: which one,
    and what is left of the entry ("": nothing that anybody said). (None, "") when none of them did. An entry is kept
    when it is over: at the end of the exchange its pieces were in; and where its first words were said with "start a
    lab entry", some time after that -- the first entry since (`begun`: the exchanges that have had theirs)."""
    body = content.removeprefix(ENTRY)
    for i, e in enumerate(gone):
        since = (when - e.at).total_seconds() if when is not None else 0
        its = [e.dictated(), *(p.text for p in e.parts if p.kind == "piece")] \
            if -1 <= since <= (e.end() - e.at).total_seconds() + 120 else []
        if i not in begun and 0 <= since <= 3 * 3600 and (first := e.begun_with()):
            begun.add(i)
            its += [first] * _norm(body).startswith(_norm(first))
        left, k = _redact(body, _grams({w for t in its for w in (_norm(t), *windows(t))} - {""}))
        if k:
            return e, f"{ENTRY}{left}" if _norm(_NOT_SAID.sub("", left).replace(DELETED, "")) else ""
    return None, ""


def strip_conversations(gone: list[Exchange], live) -> int:
    """For the running server, on its own thread: out of its conversations in memory, which it writes down at once
    (live.write_conversations_now), so the file never has them again; and out of what the turns going on now will
    write down as shown to the model."""
    if gone:
        trace.only_own_words()
        from . import ask   # (only the running server has any)
        ask.forget_answers(live)
        for convo in getattr(live, "_conversations", {}).values():
            convo.entry_left = []   # (of a lab entry read back, what is left: it may be out of what goes)
    n = sum(_strip(convo.messages, gone) for convo in getattr(live, "_conversations", {}).values())
    if n and hasattr(live, "write_conversations_now"):
        live.write_conversations_now()
    return n


def _conversations_file() -> Path:
    """app.CONVERSATIONS_FILE, without loading all of the server to know it (a second and a half, from the command
    line)."""
    app = sys.modules.get(f"{__package__}.app")
    return app.CONVERSATIONS_FILE if app is not None else DATA_DIR / "conversations.json"


def _from_conversations_file(gone: list[Exchange], grams: dict) -> int:
    n = 0
    CONVERSATIONS_FILE = _conversations_file()
    try:
        raw = CONVERSATIONS_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return 0
    for c in data.values() if isinstance(data, dict) else []:
        if isinstance(c, dict) and isinstance(c.get("messages"), list):
            n += _strip(c["messages"], gone, grams)
    new = json.dumps(data)
    if new != json.dumps(json.loads(raw)):
        _replace(CONVERSATIONS_FILE, new.encode("utf-8"))
    return n


def _meaning_keys(gone: list[Exchange], facts: list[str]) -> set[str]:
    """Every key an exchange's numbers can be kept under: as it was heard, as it was asked (the conversation's and
    memory.take_in_later's), with its answer as said or as the conversation joined it; and the facts learned from it."""
    from . import meaning, memory
    keys = {meaning._key(f) for f in facts}
    for e in gone:
        for heard, said in ((t, s) for texts, said in ((e.asked(), e.said), *((p.forms(), p.said) for p in e.parts))
                            for t in texts for s in (said, [" ".join(said)], [])):
            keys |= {meaning._key(heard), meaning._key(memory.as_searched({"heard": heard, "said": said}))}
        for q, a in e.pairs:
            keys.add(meaning._key(memory.as_searched({"heard": q, "said": [a]})))
            keys.add(meaning._key(q))
    return keys


def _from_meaning(gone: list[Exchange], facts: list[str]) -> int:
    """The numbers worked out from each exchange (as memory.as_searched has it, in every form), and the database
    compacted with its freed pages wiped, so not even a deleted row's bytes stay in the file."""
    from . import meaning
    keys = _meaning_keys(gone, facts)
    meaning.forbid(keys)   # (this process: one still waiting to be worked out is never kept)
    if not meaning.FILE.exists():
        return 0
    with meaning._lock:
        try:
            db = sqlite3.connect(meaning.FILE, timeout=10)
            db.execute("PRAGMA secure_delete=ON")
            n = db.executemany("DELETE FROM meaning WHERE text = ?", [(k,) for k in keys]).rowcount
            db.commit()
            db.execute("VACUUM")
            db.close()
        except sqlite3.Error as e:
            log.warning("couldn't take exchanges out of the meaning index: %s", type(e).__name__)
            return 0
    return max(n, 0)


def norm(text: str) -> str:
    """Words only, lower case, one space between them: how forget.py matches words (for the dashboard)."""
    return _norm(text)


def _as_source(text: str) -> set[str]:
    """A text as a fact learned from it names its source, normalised: whole, or as far as the big read keeps one. (The
    first 400 characters of a long note stayed in the memory when it was deleted, and nothing could find them any more
    to delete them: 2026-12-22.)"""
    from . import bigread
    return {_norm(text), _norm(text[:bigread.HEARD_CHARS]), _norm(text[:bigread.NOTE_CHARS])}


def users_own_texts(e: Exchange) -> set[str]:
    """What the user said in an exchange, normalised, as a fact learned from it names its source: as heard, as asked,
    as a command took it. Never what Puck said back: the dashboard's "delete for good" matched those too, and a fact
    whose source was "yes" took every exchange Puck had answered "Yes." in (the review, 2026-12-21)."""
    from . import commands
    out = _as_source(e.dictated())
    for t in e.asked():
        out |= _as_source(t)
        try:
            cmds = commands.taken_as(t)
        except Exception:  # noqa: BLE001 -- the words themselves are still theirs
            cmds = []
        for cmd in cmds:
            if isinstance(getattr(cmd, "text", ""), str) and cmd.text:
                out |= _as_source(cmd.text)
    out.discard("")
    return out


def _own_texts(e: Exchange) -> set[str]:
    """An exchange's own words, normalised, as a fact learned from it names its source: as heard, as asked, as a
    command took them ("remember that the tips are in drawer two": "the tips are in drawer two"), and what was said
    back (whole, and as a correction quotes it: its first 200 characters)."""
    out = users_own_texts(e)
    said = " ".join(e.said)
    out |= {_norm(said), _norm(said[:200]), *(_norm(x) for x in e.said)}
    for q, a in e.pairs:
        out |= {_norm(q), _norm(a), _norm(a[:200])}
    return {x for x in out if x}


def _then(when: str, start: datetime, end: datetime, near: float = 60) -> bool:
    """Whether words a fact is from, said `when` (memory.said_when: a time, or a day), can be of an exchange from
    `start` to `end`: up to so many seconds beside it, for the logs' times are not all of the same moment of it."""
    if len(when) == 10:
        return f"{start:%Y-%m-%d}" <= when <= f"{end:%Y-%m-%d}"
    at, near = _parse_at(start.date(), when), timedelta(seconds=near)
    return at is None or start - near <= at <= end + near


class Sources:
    """Whose words a fact is from: which of these exchanges said them (`texts`: each one's own, normalised), then."""

    def __init__(self, said: list[Exchange], texts: list[set[str]]):
        self.said, self.whose = said, {}
        for i, own in enumerate(texts):
            for t in own:
                self.whose.setdefault(t, []).append(i)
        self.dictated = [(i, f" {t} ") for i, e in enumerate(said) if len((t := _norm(e.dictated())).split()) >= WINDOW]
        # From when each was heard to its end (its times are in whole seconds: it may have ended up to one later)
        self.spans = [(e.heard_at().replace(microsecond=0), e.end() + timedelta(seconds=1)) for e in said]

    def told_then(self, when: str) -> set[int]:
        """The exchange that asked for something to be remembered at that very moment, whatever its words. "Remember
        that." says nothing of what "that" was, and what Puck answered isn't always what the memory has of it: of a long
        one it says that it keeps the first part, "5 µM" is said in words, and a timer asked for in the same breath is
        said with it. Such a fact stayed, and "nothing of it is left" was said of it (2026-12-22)."""
        at = _parse_at(date.min, when)
        return {i for i, (heard, end) in enumerate(self.spans) if at is not None and heard <= at <= end
                and (e := self.said[i]).last_begun(at, on_its_device=True)
                and not {"remember", "remember_that"}.isdisjoint(_asked_for(e))}

    def of(self, link: dict, by: datetime | None = None) -> set[int]:
        """`link`: what the memory has on a fact, in links.json or its log. The same words said at another time are
        another exchange's: a question asked again and deleted took what had been learned from it the first time
        (2026-12-22). Where the times weren't kept: any exchange up to `by`, when it had been learned."""
        from . import memory
        out = set()
        for words, when in memory.said_when(link):
            w = _norm(words)
            whose = set(self.whose.get(w, ()))
            if len(when) <= 10 and len(w.split()) >= WINDOW:   # a line of the notebook, of an entry they dictated?
                whose |= {i for i, t in self.dictated if f" {w} " in t or t in f" {w} "}
            out |= {i for i in whose if (_then(when, (e := self.said[i]).at, e.end()) if when else
                                         by is None or self.said[i].at <= by)}
            if len(when) > 10:
                out |= self.told_then(when)
        return out


def learned_by(on: str) -> datetime | None:
    """When a fact dated `on` had been learned at the latest: the morning after."""
    try:
        return datetime.combine(date.fromisoformat(on) + timedelta(days=1), datetime.max.time())
    except (ValueError, OverflowError):
        return None


def _memory_log() -> list[bytes]:
    from . import memory
    try:   # (as bytes: a line cut in the middle of a "µ" -- a full disk -- stopped every deletion: 2026-12-22)
        return (memory.STATE_DIR / "log.jsonl").read_bytes().splitlines(keepends=True)
    except OSError:
        return []


def _learned(sources: Sources, facts: list, known: dict, entries: list[bytes]) -> dict[str, set[int]]:
    """Each fact learned from one of these exchanges, and from which: those there are, and those the log has."""
    doomed: dict[str, set[int]] = {}
    for f in facts:
        if hit := sources.of(known.get(f.text, {}), learned_by(f.on)):
            doomed[f.text] = hit
    for line in entries:
        d = _json_line(line)
        if d and isinstance(d.get("added"), str) and (hit := sources.of(d, _parse_at(date.min, str(d.get("at"))))):
            fact = fact_text(d["added"])
            doomed[fact] = doomed.get(fact, set()) | hit
    return doomed


def fact_text(line: str) -> str:
    """A fact, without the dash and the day in front of it."""
    return re.sub(r"^\s*[-*]\s+(?:\(\d{4}-\d{2}-\d{2}\)\s*)?", "", line).strip()


def facts_from(gone: list[Exchange]) -> list[str]:
    """The facts in Puck's memory that go when these exchanges are deleted: each learned from one of them."""
    from . import memory
    facts = memory.read()
    doomed = _learned(Sources(gone, [_own_texts(e) for e in gone]), facts, memory.links(), _memory_log())
    return [f.text for f in facts if f.text in doomed]


def _from_memory(gone: list[Exchange]) -> tuple[list[str], int]:
    """What the nightly memory learned from it (memory.py): each fact whose source is exactly one of its own texts
    (never one that only has some of its words in it: that is another exchange's), out of memory.md and memory-map.md,
    links.json and the memory's log. A fact they said to forget stays forgotten (memory.learn won't learn it again):
    where it holds the words, as a keyed hash. Each fact is kept on the exchange it came from (Exchange.learned), so
    that it is looked for, and taken out of Puck's own logs, with its words. Returns the facts, and how many places."""
    from . import memory
    if not memory.STATE_DIR.exists() and not memory.file().exists():
        return [], 0
    sources, finder, n = Sources(gone, [_own_texts(e) for e in gone]), Plain(gone), 0
    with memory._locked():
        facts, known, entries = memory.read(), memory.links(), _memory_log()
        doomed = _learned(sources, facts, known, entries)
        if gone_facts := [f for f in facts if f.text in doomed]:
            facts = [f for f in facts if f.text not in doomed]
            memory._write(facts)
            memory._save_links({t: link for t, link in known.items() if t not in doomed}, facts)
            n += len(gone_facts)
        elif any(sources.of(link) for link in known.values()):
            memory._save_links({t: link for t, link in known.items() if not sources.of(link)}, facts)
            n += 1
        for fact, hit in doomed.items():
            for i in hit:
                gone[i].learned.append(fact)

        def about_it(d: dict) -> bool:
            texts = [str(v) for k, v in d.items() if k in ("added", "dropped", "forgotten", "instead_of")]
            return bool(sources.of(d, _parse_at(date.min, str(d.get("at"))))) or \
                any(t and t in s for t in doomed for s in texts)

        def has_it(line: bytes) -> bool:
            """A damaged line, by the words in it."""
            text = line.decode("utf-8", "replace")
            return bool(finder.hits(text)) or any(t and t in text for t in doomed)
        kept = [line for line in entries if not (about_it(d) if (d := _json_line(line)) else has_it(line))]
        if len(kept) < len(entries):
            _replace(memory.STATE_DIR / "log.jsonl", b"".join(kept))
            n += len(entries) - len(kept)
        # What they said to forget ("forget that ..."), never undone: kept, as a keyed hash where it holds the words
        state, key, changed = memory._state(), _secret(), 0
        for f in state["forgotten"]:
            text = f.get("text") if isinstance(f, dict) else None
            if isinstance(text, str) and text and (text in doomed or finder.hits(text)):
                f.pop("text")
                f["key"] = _h(key, _norm(text))
                changed += 1
        if changed:
            memory._save(state)
            n += changed
    return sorted(doomed), n


def _tombstone(gone: list[Exchange]) -> None:
    key = _secret()
    TOMBSTONES.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(TOMBSTONES, "ab+", opener=audio_archive.only_mine) as f:
        for e in gone:
            # (each thing it heard, when: a log with no ids in it is read a line at a time)
            heard = [(e.heard, e.at, e.end())] + [(p.text, p.at, p.at) for p in e.parts
                                                  if len(e.parts) > 1 and _norm(p.text) not in ("", _norm(e.heard))]
            for text, at, until in heard:
                line = json.dumps({"day": f"{e.day:%Y-%m-%d}", "at": at.isoformat(timespec="seconds"),
                                   "until": until.isoformat(timespec="seconds"),
                                   "key": _h(key, f"{e.day:%Y-%m-%d}|{_norm(text)}"),
                                   **({"turn": _h(key, e.turn)} if e.turn else {})}) + "\n"
                privlog.append_line(f.fileno(), line.encode())   # (never glued onto one a full disk cut short)


def forgotten(day: date, heard: str | None, at: datetime | None = None, turn: str = "") -> bool:
    """Was this exchange deleted? For the nightly jobs: a night that read the log before it went must not write it
    down again. By its id; where one of the two has none, by its words at its time -- or by its time alone, for one that
    knows no more (heard=None). (With an id of its own it is another exchange, however alike: "yes", a minute after a
    "yes" that was deleted, was never written down.)"""
    try:
        lines = TOMBSTONES.read_bytes().splitlines()   # (a damaged line hides none of the others)
    except OSError:
        return False
    key = _secret(create=False)
    if key is None:
        return False
    words = None if heard is None else _h(key, f"{day:%Y-%m-%d}|{_norm(heard)}")
    hturn = _h(key, turn) if turn else None
    for line in lines:
        t = _json_line(line)
        if not t:
            continue
        if hturn is not None and t.get("turn"):
            if t["turn"] == hturn:
                return True
            continue
        if words is not None and (t.get("day") != f"{day:%Y-%m-%d}" or t.get("key") != words):
            continue
        if at is None:
            return True
        start, end = _parse_at(day, str(t.get("at", ""))), _parse_at(day, str(t.get("until") or t.get("at", "")))
        if start is not None and start - timedelta(seconds=60) <= at <= (end or start) + timedelta(seconds=60):
            return True
    return False


# ── checking ──

@dataclass
class Found:
    where: str
    line: int
    what: str            # "words", "id", "recording"
    kept: str = ""       # why it is still there by right ("" = left behind)


def places() -> list[Path]:
    return [p for p in (DATA_DIR, notebook.NOTEBOOK_DIR) if p.exists()]


def _files(unreadable: list[str] | None = None) -> Iterable[Path]:
    """Every file in Puck's folders, through any link in them (each file once, whatever leads to it). A folder that
    can't be read is named in `unreadable`: os.walk passes over one in silence."""
    seen_dirs, seen = set(), set()
    receipts = RECEIPTS_DIR.resolve()

    def cant(e: OSError) -> None:
        if unreadable is not None and not isinstance(e, FileNotFoundError):   # (gone meanwhile: nothing in it)
            unreadable.append(_shown(Path(e.filename)) if e.filename else type(e).__name__)
    for root in places():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=True, onerror=cant):
            here = Path(dirpath).resolve()
            if here in seen_dirs or here == receipts or receipts in here.parents:
                dirnames[:] = []
                continue
            seen_dirs.add(here)
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for name in filenames:
                p = Path(dirpath) / name
                try:
                    key = p.resolve()
                    if key in seen or not key.is_file():
                        continue
                except (OSError, RuntimeError):
                    # (RuntimeError: a link that leads back to itself, as Python 3.12 says it. It leads to nothing that
                    # can hold a copy, as a dangling link doesn't -- and raised, it ended the check after the deleting:
                    # no receipt, and an error said in place of the answer, 2026-12-21)
                    continue
                seen.add(key)
                yield p


def _is_audio(head: bytes) -> bool:
    return head[:4] in (b"RIFF", b"OggS", b"fLaC") or head[:3] == b"ID3"


# What Puck writes into the notebook by itself -- what it learned, its reports, the room's and the hearing checks', the
# papers it found and the reading list with what each was asked for in -- as against what is yours: your day's notes
# (dictated or typed), the bench file (lab.md), the to-do list, the protocols.
_PUCKS_NOTEBOOK = ("memory.md", "memory-map.md", cultures.FILE_NAME, recipes.FILE_NAME, "puck-review", "puck-room",
                   "puck-hearing", "papers")


UNSAVED = "unsaved-notes.md"   # (session.UNSAVED_NOTES: a full disk, or a notebook that couldn't be written)


def _yours(p: Path) -> bool:
    """A file of your own notebook (not one Puck writes into it)."""
    try:
        rel = p.relative_to(notebook.NOTEBOOK_DIR)
    except ValueError:
        return False
    return not rel.parts or rel.parts[0] not in _PUCKS_NOTEBOOK


def _why_yours(p: Path, rules: "Rules | None" = None, finder=None) -> str:
    """Why a file is yours to keep, as the receipt says it, or '' for one of Puck's: your own notebook (your routines and
    your wish list among it), or your skills -- code you approved by its hash, which a deletion must never edit, and
    the drafts that quote a wish of yours in their heading (skills/_draft.py) -- or Puck's own code, as the fixes keep
    it (a fix you approved, and every fix's copies of the code), or a fix drafted from the same words said at another
    time than what was deleted (`rules`: its times), which are that time's own.

    Only the skills themselves, the NAME.py files of the folder: a skill's process runs in that folder, so what one
    writes down lands there too, and its store of what it was asked is nobody's code. Counted as yours, a store.json
    there that held a deleted sentence made the receipt say nothing was left (2026-12-21) -- where the README says a
    skill's own store of words is found, and left behind."""
    if _yours(p):
        return "in your notebook, which you keep"
    if p == DATA_DIR / UNSAVED:
        return "a note of yours, which couldn't be written into your notebook"
    try:   # (a fix: what one you approved taught is Puck's own code, and its copies are for undoing it; before/,
        # after/ and the patch between them are copies of Puck's code, which holds what earlier fixes taught -- unless
        # this fix came from the words, and they went with it: _from_drafts)
        rel = p.resolve().relative_to(_fixes_dir().resolve())
        if rel.parts[0].startswith(".work-"):   # (the night at work: all of Puck's code and tests, and a new case)
            from .fixes import new_cases
            tried = rel.name == "test_learned.py" and finder is not None and finder.hits(
                _unescape(new_cases(p.read_text(encoding="utf-8", errors="replace"))))
            return "" if tried else "in a copy of Puck's own code that a fix is being tried in"
        fix = json.loads((_fixes_dir() / rel.parts[0] / "fix.json").read_text(encoding="utf-8"))
        if fix.get("state") in _IN_CODE:
            return f"kept with fix {rel.parts[0]}, which you approved: Puck's own code holds the words it taught"
        code = (len(rel.parts) > 2 and rel.parts[1] in ("before", "after")) or rel.parts[1:] == ("patch.diff",)
        if code and DRAFTED_FROM_DELETED not in str(fix.get("why") or ""):
            return f"a copy of Puck's own code, kept with fix {rel.parts[0]}"
        if rules is not None and (case := _case_at(fix)) is not None and not _near(case, rules.spans):
            return f"kept with fix {rel.parts[0]}, drafted from the same words said at {case:%Y-%m-%d %H:%M}"
    except (ValueError, OSError, IndexError, AttributeError):
        pass
    from .skills import yours_dir   # (it reads the parser, which this module doesn't need)
    try:
        rel = p.resolve().relative_to(yours_dir().resolve())
    except (ValueError, OSError):
        return ""
    return "in your skills, which you keep" if len(rel.parts) == 1 and rel.suffix == ".py" else ""


def check(finder, rules: Rules, journal: bool = True, since: datetime | None = None) -> tuple[list[Found], dict]:
    """Every file Puck keeps, read for anything of what `finder` looks for. Returns what was found and how much was
    read. `since`: the first of it happened then -- a file unchanged since well before can't hold any of it."""
    found: list[Found] = []
    files, size, unchanged = 0, 0, 0
    unreadable: list[str] = []   # (named, and the verdict says so: a file passed over in silence made "I checked
    cutoff = since.timestamp() - UNCHANGED_S if since is not None else None   # every file" untrue, 2026-12-21)
    for p in _files(unreadable):
        try:
            st = p.stat()
            if cutoff is not None and _unchanged(p, st, cutoff):
                unchanged += 1
                continue
            raw = p.read_bytes()
        except FileNotFoundError:
            continue   # (gone since it was listed: nothing there to hold a copy)
        except OSError:
            unreadable.append(_shown(p))
            continue
        files += 1
        size += len(raw)
        rel = _shown(p)
        for _ in finder.recording(raw):
            found.append(Found(rel, 0, "recording", _why_yours(p)))
        if _is_audio(raw[:4]):
            continue
        text = raw.decode("utf-8", "replace")
        if finder.maybe(_unescape(text).lower()):
            found += _scan(p, rel, text, finder, rules)   # (the file as it is: each JSON line parsed first)
    lines = 0
    entries = _journal_entries(since) if journal else None
    if entries is not None:
        lines = len(entries)
        for i, (at, msg) in enumerate(entries, 1):
            for what, hit in (("id", finder.id_hits(msg)), ("words", finder.hits(msg))):
                if hit:
                    found.append(Found("the system journal", i, what,
                                       rules.kept(hit, at, own=_own_log_message(msg)) if what == "words" else ""))
                    break
    return found, {"files": files, "bytes": size, "unchanged_since_before_it": unchanged,
                   "journal_lines": lines if journal else None,
                   "journal": ("read" if entries is not None else "couldn't be read") if journal else "not asked",
                   "unreadable": unreadable}


UNREAD = "gone from every file that could be read; some couldn't be, and may still have it"   # (a verdict)
JOURNAL_LEFT = "the system journal still has it"
IN_JOURNAL = f"gone from Puck's files; {JOURNAL_LEFT}"   # (a verdict: nothing left in Puck's files but the journal)


def _unread_verdict(verdict: str, read: dict, gone: str = "gone") -> str:
    """The verdict, unless nothing was left in what was read and some of Puck's files couldn't be read at all -- the
    journal still holding it or not: "gone from Puck's files" was said with some of them unread (2026-12-21)."""
    if not read.get("unreadable"):
        return verdict
    if verdict == gone:
        return UNREAD if gone == "gone" else f"still {UNREAD}"
    if verdict == IN_JOURNAL:
        return f"{UNREAD}; {JOURNAL_LEFT}"
    return verdict


# Filesystems that keep a change time of their own, which no copy can set: on others (vfat, exFAT, FUSE, the network's)
# a file is never passed over by its times.
_TRUSTED_TIMES = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "tmpfs", "f2fs", "bcachefs", "jfs", "nilfs2",
                  "overlay", "apfs", "hfs"}
_times_by_device: dict[int, bool] = {}


def _unchanged(p: Path, st: os.stat_result, cutoff: float) -> bool:
    """A file neither changed nor written since well before the exchange -- on a filesystem whose change time can
    be trusted -- can't hold any of it."""
    if max(st.st_mtime, st.st_ctime) >= cutoff:
        return False
    if st.st_dev not in _times_by_device:
        _times_by_device[st.st_dev] = _fs_type(p) in _TRUSTED_TIMES
    return _times_by_device[st.st_dev]


def _fs_type(p: Path) -> str:
    """The kind of filesystem a file is on ("ext4", "vfat", "fuseblk", "apfs"...); "" if it can't be told."""
    try:
        real = str(p.resolve())
        if sys.platform.startswith("linux"):
            best, kind = "", ""
            with open("/proc/self/mounts", encoding="utf-8") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) < 3:
                        continue
                    mount = parts[1].replace("\\040", " ")
                    if (real == mount or real.startswith(mount.rstrip("/") + "/")) and len(mount) >= len(best):
                        best, kind = mount, parts[2]
            return kind
        if sys.platform == "darwin":
            out = subprocess.run(["stat", "-f", "%T", real], capture_output=True, text=True, timeout=5, check=False)
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _scan(p: Path, rel: str, text: str, finder, rules: Rules) -> list[Found]:
    """One file's matches, each told left behind or kept by what it is in that file. A JSON line is parsed as it is,
    and each of its strings looked at whole (escapes and line breaks inside it undone after parsing, never before:
    a quote or a line break in one would make the line unreadable, or split a run of words in two)."""
    out: list[Found] = []
    if p.name == "conversations.json":
        return _scan_conversations(rel, text, finder, rules)
    if rel == "data/memory/links.json":
        return _scan_links(rel, text, finder, rules)
    if rel.startswith("notebook/papers/") and (p.suffix.lower() == ".pdf" or _READ_OUT.search(text[:3000])):
        # (its own words: Puck adds the title and where it is from to what the PDF says, nothing that was said)
        return [Found(rel, 0, "words", "in a paper's own text")] if finder.hits(_unescape(text)) else []
    if rel.startswith("data/rich/prompts/") and not finder.id_hits(text):
        runs = finder.runs(text)
        return [Found(rel, 0, "words", "in Puck's own instructions, as they were before it"
                      if rules.in_the_instructions(runs, finder, p.parent) else "")] if runs else []
    covered: set[int] = set()
    yours = _why_yours(p, rules, finder)
    archive = (DATA_DIR / "archive") in p.parents   # (older installs' and benchmarks' material: Puck's, never kept by right)
    structured = p.suffix == ".jsonl" or p.suffix == ".tsv" or p.parent.name == "puck-review" or p.name == "memory.md"
    day = _day_of(p) or _day_of(p.parent)
    fact = None   # (in memory.md and its map: the fact on this line, or the one the words on it are given under)
    link, known = {}, _links() if p.name in ("memory.md", "memory-map.md") else {}   # (...and what it is from)
    listed = _listed_on(text) if rel == "notebook/papers/reading-list.md" else {}
    report = [*_in_report(text.splitlines(), day)] if p.parent.name == "puck-review" else []
    for n, line in enumerate(text.splitlines() or [text], 1):
        if p.name in ("memory.md", "memory-map.md") and not line.startswith("  > "):
            fact, on_it = _FACT.match(line), fact_text(line)
            link = known.get(on_it) or known.get(_KIND.sub("", on_it), {})
        d = _json_line(line) if p.suffix in (".jsonl", ".json") else None
        if d is not None:
            strings = [_unescape(s) for _, s in _strings(d)]
            ids = set().union(*(finder.id_hits(s, day) for s in strings))
            hit = set().union(*(finder.hits(s) for s in strings))
        else:
            plain = _unescape(line)
            ids, hit = finder.id_hits(plain, day), finder.hits(plain)
        if not ids and not hit:
            continue
        covered |= ids | hit
        if yours:
            kept = yours
        elif ids or archive:
            kept = ""
        elif d is not None:
            kept = _kept_in_json(d, day, finder, rules, hit)
        elif p.suffix == ".tsv":
            cells = line.split("\t")
            at = _parse_at(day, cells[0]) if day and cells else None
            own = len(cells) > 5 and bool(finder.hits(cells[5])) and not any(
                finder.hits(c) for i, c in enumerate(cells) if i != 5)
            kept = rules.kept(hit, at, own=own)
        elif report:
            kept = rules.kept(hit, report[n - 1][0], own=report[n - 1][1])
        elif n in listed:   # (the title and the rest are the paper's; an entry it was asked for with has gone)
            kept = rules.kept(hit, datetime.combine(listed[n], datetime.max.time())) \
                if line.startswith("- Asked for:") else "in a paper's own title"
        elif p.name in ("memory.md", "memory-map.md") and fact is not None:
            kept = _why_in_memory([plain], fact["on"], link, finder, rules, hit) if fact["on"] else \
                "written by you in memory.md" if p.name == "memory.md" or _is_their_line(line) else ""
        else:
            kept = ""
        out.append(Found(rel, n, "id" if ids else "words", kept))
    if not structured or p.suffix in (".md", ".txt"):
        # words that run on from one line to the next
        whole = finder.hits(_unescape(text)) - covered
        if whole:
            out.append(Found(rel, 0, "words", yours))
    return out


def _kept_in_json(d: dict, day: date | None, finder, rules: Rules, hit: set[int]) -> str:
    """A match in one JSON line: left behind unless every place it is in is there by right."""
    if "__REALTIME_TIMESTAMP" in d:                       # Puck's own log
        msg = _unescape(str(d.get("MESSAGE", "")))
        return rules.kept(finder.hits(msg) or hit, _log_time(d), own=_own_log_message(msg),
                          turn=str(d.get("turn") or ""))
    if isinstance(d.get("events"), list) and "id" in d:  # the rich log
        at = _parse_at(day, str(d.get("at", ""))) if day else None
        end = _rich_end(d, at) if at is not None else None
        reasons = [rules.kept(h, end, own=_rich_own(path, d), turn=str(d.get("id") or ""))
                   for path, s in _strings(d) if (h := finder.hits(_unescape(s)))]
        return reasons[0] if reasons and all(reasons) else ""
    if isinstance(d.get("heard"), str) and "at" in d and day is not None:   # the record
        at = _parse_at(day, str(d["at"]))
        reasons = [rules.kept(h, at, own=_record_own(path), turn=str(d.get("turn") or ""))
                   for path, s in _strings(d) if (h := finder.hits(_unescape(s)))]
        return reasons[0] if reasons and all(reasons) else ""
    if "at" in d and d.keys() & {"added", "dropped", "forgotten"}:   # the memory's own log
        at = _parse_at(day or date.min, str(d["at"]))
        # (an old fact taken out since: written now, and the fact is as old as it says)
        reasons = [rules.kept(h, at) or _why_in_memory([_unescape(s)], m["on"] or "" if (m := _FACT.match(s)) else "",
                                                       d, finder, rules, h)
                   for _, s in _strings(d) if (h := finder.hits(_unescape(s)))]
        return reasons[0] if reasons and all(reasons) else ""
    return ""


_READ_OUT = re.compile(r"^Read out of .{1,300} on \d{4}-\d{2}-\d{2}\.$", re.M)   # (a paper's text: papers.read_out)


def _listed_on(text: str) -> dict[int, date]:
    """The reading list: each line of an entry that says what it was asked for and when, by that day."""
    out, n = {}, 0
    for entry in re.split(r"(?m)^(?=## )", text):
        lines = len(entry.splitlines())
        if _ASKED_FOR.search(entry) and (m := _FOUND_ON.search(entry)):
            out |= dict.fromkeys(range(n + 1, n + lines + 1), _day_of(Path(m[1])) or date.max)
        n += lines
    return out


_KIND = re.compile(r"\s\[[a-z ]{1,20}\]$")   # (what the map says after a fact: "[looking into]")


def _is_their_line(line: str) -> bool:
    """A fact in the map that has no day in front of it: theirs if memory.md, which the map is made from, has it so."""
    from . import memory
    text = _KIND.sub("", line.strip()).lstrip("-* ")
    return any(f.text == text and not f.on for f in memory.read())


def _links() -> dict[str, dict]:
    from . import memory
    return memory.links()


def _why_in_memory(texts: list[str], on: str, link: dict, finder, rules: Rules, hit: set[int]) -> str:
    """Why some of its words may be in Puck's memory: in `texts`, of a fact dated `on` and learned from `link`. Either
    all that it was learned from was said at other times, which is known since 2026-12-22, and none of these words is
    in it from anywhere else; or it was learned long before."""
    from . import memory
    said = memory.said_when(link)
    # (a fact told half a minute before the question it was read out to isn't from that question)
    if said and not any(when == "" or _then(when, *rules.spans[i], near=2) for _, when in said for i in hit) and \
            set().union(*map(finder.runs, texts)) <= set().union(*(finder.runs(w) for w, _ in said)):
        return f"in a fact learned from what was said on {', '.join(sorted({when[:10] for _, when in said}))}"
    return rules.learned_before(hit, on)


def _scan_links(rel: str, text: str, finder, rules: Rules) -> list[Found]:
    """links.json: each fact with the words it came from."""
    from . import memory
    try:
        known = json.loads(text)
        items = list(known.items())
    except (ValueError, AttributeError):   # (not to be read: any of it in there is left behind)
        return [Found(rel, 0, "words", "")] if finder.hits(_unescape(text)) or finder.id_hits(text) else []
    on = {f.text: f.on for f in memory.read()}
    out = []
    for n, (fact, link) in enumerate(items, 1):
        strings = [_unescape(s) for s in (fact, *(s for _, s in _strings(link)))]
        ids = set().union(*(finder.id_hits(s) for s in strings))
        hit = set().union(*(finder.hits(s) for s in strings))
        if ids:
            out.append(Found(rel, n, "id"))
        elif hit:
            out.append(Found(rel, n, "words", _why_in_memory(strings, on.get(fact, ""), link, finder, rules, hit)))
    return out


def _scan_conversations(rel: str, text: str, finder, rules: Rules) -> list[Found]:
    """conversations.json: one line, many messages, each with its own time: each told apart."""
    out = []
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return [Found(rel, 1, "words", "")] if finder.hits(text) or finder.id_hits(text) else []
    k = 0
    for c in data.values():
        for m in (c.get("messages") if isinstance(c, dict) and isinstance(c.get("messages"), list) else []):
            k += 1
            if not isinstance(m, dict):
                continue
            at = datetime.fromtimestamp(m["at"]) if isinstance(m.get("at"), (int, float)) else None
            for name in ("content", "query"):
                if isinstance(m.get(name), str) and (h := finder.hits(m[name])):
                    out.append(Found(rel, k, "words", rules.kept(h, at, own=name == "content")))
    return out


def _shown(p: Path) -> str:
    for root, name in ((DATA_DIR, "data"), (notebook.NOTEBOOK_DIR, "notebook")):
        try:
            return f"{name}/{p.relative_to(root)}"
        except ValueError:
            continue
    return str(p)


def _day_of(p: Path) -> date | None:
    for part in (p.stem[-10:], p.name):
        try:
            return date.fromisoformat(part)
        except ValueError:
            continue
    return None


def _journal_entries(since: datetime | None = None) -> list[tuple[datetime | None, str]] | None:
    """Puck's lines in the system journal, each with its time (from `since` on: nothing before an exchange happened
    can be a copy of it). None where there is no journal to read."""
    if shutil.which("journalctl") is None:
        return None
    from . import review
    cmd = ["journalctl", *review.journal_scope(), "--unit", review.UNIT, "--no-pager", "-q", "-o", "json",
           "--output-fields", "MESSAGE"]
    if since is not None:
        cmd += ["--since", f"{since - timedelta(minutes=1):%Y-%m-%d %H:%M:%S}"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=300, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    entries = []
    for line in out.stdout.splitlines():
        if (d := _json_line(line)) is None:
            continue
        msg = d.get("MESSAGE")
        if isinstance(msg, list):
            msg = bytes(x for x in msg if isinstance(x, int) and 0 <= x < 256).decode("utf-8", "replace")
        if isinstance(msg, str):
            entries.append((_log_time(d), msg))
    return entries


# ── what stays, because it is yours ──

# What an exchange can have put on a list of yours: what Puck took it for, the list, and the word in front of the day on
# the line it wrote.
_ON_A_LIST = {"todo_add": ("to-do", "todo.md", "added"), "wish_add": ("wish", "wishes.md", "wished"),
              "routine_teach": ("routine", "routines.md", "taught"),
              "reminder_set": ("reminder", "reminders.md", "set"),
              "bug_add": ("bug", "bugs.md", "reported")}
# ...and how the answer names each, with the way to take it out that there is.
_STAYS = {
    "note": "It's still in your notebook, as the note you made. The dashboard's Notebook page can take it out.",
    "lab entry": "It's still in your notebook, as the lab entry you dictated. The dashboard's Notebook page can take "
                 "it out.",
    # (it goes in by itself as soon as the notebook can be written: notebook.add_kept)
    "unsaved note": "It's still waiting to go into your notebook, as the note you made. Once it's there, the "
                    "dashboard's Notebook page can take it out.",
    "earlier version": "It's still in your notebook, among that day's earlier versions. The dashboard's Notebook page "
                       "can delete it for good.",
    "to-do": "It's still on your to-do list. To take it off, say \"remove\", what it is, and \"from my to-do list\".",
    "wish": "It's still on your wish list. To take it off, say \"take\", what it is, and \"off my wish list\".",
    "bug": "Your report of it is still on the bug list, in your words. To take it off, say \"take the last bug off the list\".",
    "reminder": "It's still among your reminders. To cancel it, say \"cancel the reminder\", and what it is about.",
    "usual amount": "What I learned from it about how strong you make things is still in your notebook, in usual.md. To have it "
                    "gone, say \"forget what you learned about\", and what it is.",
    "routine": "The routine you taught me is still there. To have it gone, say \"forget the\", its name, and "
               "\"routine\".",
}


# A note made of an answer ("Make a note of that.") has no word of what was heard, but of what Puck read back of it when
# it was written down: session._kept_as (a test holds the two together). Of a long one that is only the first sentence,
# and something else may have been asked for in the same breath: so its first words count.
_READ_BACK = re.compile(r"\bNoted(?:, with your question)?: (.+)", re.S)
_MAYBE_CUT = "(maybe cut off)"   # session.MAYBE_CUT: behind what was written as the connection went


def _asked_for(e: Exchange) -> set[str]:
    """Every kind of thing that was asked for in it. The logs name only the first of several said in one breath, and
    none where it was only written down, as the connection had gone (session._write_what_was_said)."""
    from . import commands
    return e.did | {c.kind for t in e.asked() for c in commands.taken_as(t)}


def _mostly_in(text: str, among: Iterable[str]) -> bool:
    """Whether most of these words are in those texts, three in a row (Puck writes a note without the "um" in it)."""
    words, among = _norm(text.replace(_MAYBE_CUT, "")).split(), [f" {_norm(t)} " for t in among]
    runs = [f" {' '.join(words[i:i + SHORTEST])} " for i in range(max(1, len(words) - SHORTEST + 1))]
    return bool(words) and 2 * sum(any(run in t for t in among) for run in runs) >= len(runs)


def _still_yours(gone: list[Exchange]) -> list[dict]:
    """What these exchanges wrote into your notebook and is there now: {"as": "note", "where": "notebook/..."}. It is
    yours and stays, so the answer has to name it: "nothing of it is left" was said with the note in the day's page
    (2026-12-22). Looked for by itself: the check goes by five words in a row, and "Order milk" has two."""
    from .text import speakable
    out: list[dict] = []

    def there(what: str, p: Path) -> None:
        if (found := {"as": what, "where": _shown(p)}) not in out:
            out.append(found)
    unsaved = [x for x in "\n".join(_lines_of(DATA_DIR / UNSAVED)).split("\n\n") if x[:3] != "## "]
    lists = {name: _lines_of(notebook.NOTEBOOK_DIR / name) for _, name, _ in _ON_A_LIST.values()}
    learned = usual.known().lines
    pages: dict[date, tuple[Path, list, list]] = {}   # each day's page: its entries, and the earlier versions of some
    for e in gone:
        heard = {e.heard, *(w for p in e.parts for w in p.words())}
        answers = [speakable(t) for t in (" ".join(e.said), *(a for _, a in e.pairs))]   # ("5 µM" is said in words)
        read_back = [" ".join(_norm(m[1]).split()[:WINDOW]) for t in (*e.said, *answers) if (m := _READ_BACK.search(t))]
        dictated = " ".join(filter(None, (e.begun_with(), e.dictated())))

        def noted_in_it(text: str) -> bool:
            """A note of its own: of what they said, of what Puck answered ("What time is it? Make a note of that."), or
            of the answer before it."""
            as_said = speakable(text)
            return (_mostly_in(text, heard) or _mostly_in(as_said, answers) or
                    any(f" {w} " in f" {_norm(as_said)} " for w in read_back)) and \
                not {"note", "note_that"}.isdisjoint(_asked_for(e))

        def entered_in_it(text: str) -> bool:
            """A lab entry with what it dictated in it, all of the entry or a part. (One that was cut off goes on as the
            next paragraph of the one begun before.)"""
            return bool(dictated) and (_mostly_in(dictated, [text]) or
                                       any(_mostly_in(x, heard) for x in text.split("\n\n")))
        days = {e.at.date(), e.end().date()}
        if dictated and e.at.hour == 0:
            # What is dictated goes into the page of the entry it goes on with, which may be yesterday's: one begun
            # before midnight and gone on with after it was said to be gone while it sat in the notebook (2026-12-23).
            days.add(e.at.date() - timedelta(days=1))
        if any(_mostly_in(x, heard) or noted_in_it(x) or entered_in_it(x) for x in unsaved):
            there("unsaved note", DATA_DIR / UNSAVED)
        for kind, (what, name, word) in _ON_A_LIST.items():
            if any(_mostly_in(line.rpartition("(")[0], heard) for line in lists[name]
                   if any(f"({word} {day}" in line for day in days)) and kind in _asked_for(e):
                there(what, notebook.NOTEBOOK_DIR / name)
        # (what Puck should have done instead, as they told it, stands under the bug it was about: bugs.py)
        if any(_mostly_in(line.partition(": ")[2], heard) for line in lists["bugs.md"] if any(f"- Should {day}: " in line for day in days)):
            there("bug", notebook.NOTEBOOK_DIR / "bugs.md")
        # (and what they answered about a wish stands under the wish: wishes.py)
        if any(_mostly_in(line.partition(": ")[2], heard) for line in lists["wishes.md"] if any(f"- Answered {day}: " in line for day in days)):
            there("wish", notebook.NOTEBOOK_DIR / "wishes.md")
        if any(any(str(day) in x.days for day in days) and (_amount_from(x, heard) if dictated or "note" in _asked_for(e) else
                                                            "entry_fix" in _asked_for(e) and x.value in " ".join(e.said)) for x in learned):
            there("usual amount", usual.path())
        for day in days:
            if day not in pages:
                page = notebook.day_of(day)
                # (their words: what Puck put on top of them is not looked at, notebook.put_on_top)
                entries = [(x.partition("\n")[0], notebook.parted(x.partition("\n")[2].strip())[1]) for x in
                           notebook._ENTRY.split("\n".join(_lines_of(page)))[1:]]
                pages[day] = page, entries, [(v["heading"], notebook.parted(v["text"])[1]) for v in notebook.history(f"{day:%Y-%m-%d}")]
            p, entries, old = pages[day]
            begun = e.at.replace(second=0, microsecond=0)
            for heading, text in [*entries, *old]:
                at = _parse_at(day, f"{heading.strip()}:00")
                if entered_in_it(text) if dictated else (
                        at is not None and begun <= at <= e.end() and noted_in_it(text)):
                    if (heading, text) in entries:
                        there("lab entry" if dictated else "note", p)
                    elif not any(x["where"] == _shown(p) for x in out):
                        there("earlier version", notebook.NOTEBOOK_DIR / notebook.HISTORY / f"{day:%Y-%m-%d}")
    return out


def _amount_from(line, heard: set[str]) -> bool:
    """Was this line of usual.md learned from words of theirs in which that thing is named?"""
    named = which.words(line.what) - {"stock"}
    return bool(named) and any(named <= which.words(t) for t in heard)


def _lines_of(p: Path) -> list[str]:
    try:
        return p.read_text(encoding="utf-8-sig", errors=notebook.AS_SAVED).splitlines()
    except OSError:
        return []


# ── the receipt ──

def _limits(f: Plain, gone: list[Exchange]) -> list[str]:
    short = [e for e, w in zip(gone, f.wins) if not w]
    out = []
    if short:
        out.append(f"{len(short)} of {len(gone)} too short to be looked for by its words (fewer than {SHORTEST}): "
                   "looked for by its id and its recording instead")
    return out


def receipt(gone: list[Exchange], removed: Removed, f: Plain, found: list[Found], read: dict,
            kind: str = "exchanges", asked: int | None = None) -> dict:
    key = _secret()
    left = [x for x in found if not x.kept]
    short = sum(1 for w in f.wins if not w)
    verdict = _unread_verdict("gone" if not left else (IN_JOURNAL if all(x.where == "the system journal" for x in left)
                                                       else "NOT all gone"), read)
    r = {
        "receipt": "puck-forget/2",
        "made": datetime.now().isoformat(timespec="seconds"),
        "deleted": {"kind": kind, "count": len(gone),
                    "which": [{"when": f"{e.at:%Y-%m-%d %H:%M:%S}", "heard": f"{e.heard_at():%Y-%m-%d %H:%M:%S}",
                               "until": f"{e.end():%Y-%m-%d %H:%M:%S}", "device": e.device} for e in gone]},
        "removed": removed.counts,
        "checked": {"places": [str(p) for p in places()], **read},
        "too_short": short,
        "fingerprints": f.keyed(key, removed.keyed_recordings),
        "left_behind": [x.__dict__ for x in left],
        "kept_elsewhere": [x.__dict__ for x in found if x.kept],
        "still_yours": _still_yours(gone),
        "verdict": verdict,
        "limits": _limits(f, gone) + removed.in_code,
        "about": ("Every file Puck keeps was read for these exchanges' ids, recordings and every five words in a row "
                  "of what was heard, said and searched for. A match is left behind unless it is in your own "
                  "notebook, was written before the exchange happened, or is another exchange's own words. The hashes "
                  "below are keyed with data/forget.key, which is not in this file: it holds no words, and "
                  "`python -m puck_server.forget --verify` this file checks again by the same rules -- for as long as "
                  "that key is kept (a factory reset deletes it)."),
    }
    if asked is not None:
        r["asked"] = asked
        if asked > len(gone):
            r["not_found"] = asked - len(gone)
    return r


def write_receipt(r: dict) -> Path:
    RECEIPTS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    while True:
        p = RECEIPTS_DIR / f"{datetime.now():%Y-%m-%dT%H%M%S}-{secrets.token_hex(2)}.json"
        try:
            _replace_text(p, json.dumps(r, indent=1))
            return p
        except FileExistsError:   # (another one of this very second: it was all deleted, and then "forget that" ended in an error)
            continue


def _replace_text(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def upgrade_receipts() -> int:
    """Receipts made before 1.15 hashed the words with a salt written into the receipt itself: with a guess of how a
    sentence began, the rest of it could be read back out. Their hashes go (what was deleted, when, and how many
    stay), and they say they can't be checked again. Returns how many."""
    n = 0
    for p in sorted(RECEIPTS_DIR.glob("*.json")) if RECEIPTS_DIR.exists() else []:
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        fp = r.get("fingerprints") if isinstance(r, dict) else None
        if isinstance(fp, dict) and "salt" in fp:
            r["fingerprints"] = {"taken_out": f"{datetime.now():%Y-%m-%d}", "windows": len(fp.get("windows") or []),
                                 "ids": len(fp.get("ids") or []), "recordings": len(fp.get("recordings") or []),
                                 "too_short": fp.get("too_short", 0)}
            r["can_be_checked_again"] = False
            r["about"] = (f"{r.get('about', '')} -- Its hashes were keyed with a salt written into this file, so with "
                          "a guess the words could be read back out of it: they were taken out, and it can't be "
                          "checked again.").strip(" -")
        elif isinstance(fp, dict) and any(isinstance(e, dict) and "anchors" in e for e in fp.get("exchanges") or []):
            # (1.15 before its release: single words, and runs of five that overlap -- with the key, a guessed start
            # led on to the rest one word at a time. Its ids and recordings can still be checked.)
            for e in fp["exchanges"]:
                if isinstance(e, dict):
                    e["windows_taken_out"] = len(e.pop("windows", None) or [])
                    e.pop("anchors", None)
            r["can_be_checked_again"] = "by its ids and recordings only: the hashes of its words were taken out"
        else:
            continue
        try:
            _replace(p, json.dumps(r, indent=1).encode("utf-8"))
            n += 1
        except OSError:
            continue
    return n


def forget(gone: list[Exchange], journal: bool = True, stripped: int = 0, asked: int | None = None) -> dict:
    """Delete, check, and write the receipt. Returns it. (Off the server's thread: it reads every file.)"""
    upgrade_receipts()
    if not gone:   # (asked for, and none of it found: nothing deleted, and no receipt to pretend otherwise)
        return {"verdict": "nothing found", "removed": {}, "deleted": {"count": 0}, "asked": asked or 0,
                "not_found": asked or 0}
    removed, f = delete(gone, stripped)
    found, read = check(f, Rules.of(gone), journal, since=min((e.at for e in gone), default=None))
    r = receipt(gone, removed, f, found, read, asked=asked)
    r["file"] = str(write_receipt(r))
    log.info("forgot %d exchange%s: %s; checked %s files: %s", len(gone), "" if len(gone) == 1 else "s",
             removed.counts, read["files"], r["verdict"])
    return r


def _cant_check(path: Path, why: str) -> dict:
    return {"receipt": str(path), "verdict": "can't be checked again", "why": why}


def verify(path: Path, journal: bool = True) -> dict:
    """A receipt, checked again: everything Puck keeps now, read for what it fingerprints, by the rules it was made
    with."""
    upgrade_receipts()
    r = json.loads(path.read_text(encoding="utf-8"))
    fp = r.get("fingerprints") or {}
    if "taken_out" in fp:
        return _cant_check(path, "it was made before 1.15, with its hashes' salt inside it: they were taken out")
    if str(r.get("deleted", {}).get("kind", "")).startswith("reset"):
        return _verify_reset(path, r, fp)
    key = _secret(create=False)
    if key is None or fp.get("key_id") != _key_id(key):
        return _cant_check(path, "the key it was made with (data/forget.key) has gone since: a factory reset")
    spans, days = [], []
    for w in r.get("deleted", {}).get("which", []):
        begun, heard, until = (datetime.fromisoformat(w.get(k) or w["when"]) for k in ("when", "heard", "until"))
        spans.append((heard, until))   # (only "when", in a receipt from before 2026-12-22)
        days.append({begun.date(), (until + timedelta(seconds=SPAN_S)).date()})
    finder = Keyed(fp, key, days)
    ids = {h for e in fp.get("exchanges", []) for h in e.get("ids", [])}
    rules = Rules(spans, lambda t: _h(key, t) in ids)
    found, read = check(finder, rules, journal, since=min((s for s, _ in spans), default=None))
    left = [x for x in found if not x.kept]
    out = {"receipt": str(path), "checked": read, "left_behind": [x.__dict__ for x in left],
           "kept_elsewhere": [x.__dict__ for x in found if x.kept],
           "verdict": _unread_verdict("still gone" if not left else "found again: see 'left_behind'", read, "still gone")}
    if any("windows_taken_out" in e for e in fp.get("exchanges", []) if isinstance(e, dict)):
        out["only"] = "its ids and recordings: the hashes of its words were taken out (made before 1.15's release)"
    return out


def _verify_reset(path: Path, r: dict, fp: dict) -> dict:
    files = set(fp.get("files") or [])
    if "key_id" in fp:
        key = _secret(create=False)
        if key is None or fp["key_id"] != _key_id(key):
            return _cant_check(path, "the key it was made with (data/forget.key) has gone since: a factory reset")
        digest = lambda raw: _hb(key, raw)  # noqa: E731
    else:   # (a reset's receipt from 1.13-1.14: plain sha256)
        digest = lambda raw: hashlib.sha256(raw).hexdigest()  # noqa: E731
    found, unreadable = [], []
    for p in _files(unreadable):
        try:
            raw = p.read_bytes()
        except FileNotFoundError:
            continue
        except OSError:
            unreadable.append(_shown(p))
            continue
        if raw and digest(raw) in files:
            found.append(_shown(p))
    return {"receipt": str(path), "found": found, "unreadable": unreadable,
            "verdict": _unread_verdict("still gone" if not found else "found again: see 'found'",
                                       {"unreadable": unreadable}, "still gone")}


def spoken(r: dict) -> str:
    """The answer to "forget what I just said": what was deleted, what the check found, and what stays because it is
    yours, with how to take that out."""
    stays = [_STAYS[what] for what in dict.fromkeys(x["as"] for x in r.get("still_yours") or []) if what in _STAYS]
    return " ".join([_spoken(r, bool(stays)), *stays])


def _spoken(r: dict, stays: bool) -> str:
    n = sum(r["removed"].values()) and len(r["removed"])
    places_ = f"{n} place{'s' if n != 1 else ''}"
    short = r.get("too_short", 0)
    count = r.get("deleted", {}).get("count", 1)
    if r["verdict"] == "gone":
        if not n:
            return "There was nothing of it to delete" + ("." if stays else ", and nothing of it is left.")
        if short and short >= count:
            return (f"Deleted from {places_}. It was too short to look for by its words, so I looked for its "
                    "recording and its id instead, in every file I keep: neither is left.")
        return f"Deleted from {places_}, and I checked every file I keep" + ("." if stays else
                                                                            ": nothing of it is left.")
    if r["verdict"].startswith(UNREAD):
        k = len((r.get("checked") or {}).get("unreadable") or [])
        journal = (" And the system's own log still has it from before; the receipt says how to clear that."
                   if r["verdict"].endswith(JOURNAL_LEFT) else "")
        return (f"Deleted from {places_}, and nothing of it is left in any file I could read. But "
                f"{'one of my files' if k == 1 else f'{k} of my files'} couldn't be read, so I can't say for "
                f"{'that one' if k == 1 else 'those'}: the receipt says which.{journal}")
    if r["verdict"].startswith("gone from Puck's files"):
        return "Deleted from every file I keep. The system's own log still has it from before; the receipt says how to clear that."
    return "I deleted it, but my check still found some of it. The receipt says where."


# ── everything at once ──

BRAIN = {   # what Puck heard, worked out and learned; the rest of the data folder is settings, pairings, the keys of the
            # receipts and tombstones (no words in them), and notes on their way to the notebook
    "data": ["log", "rich", "record", "audio", "memory", "training", "wake-checks", "voices/others", "snapshots",
             "review-flags", "entry-checks.json", "builds",
             "body", "logs", "asr", "archive", "conversations.json", "protocol-runs.json", "voiceprint.json",
             "voiceprint_history.jsonl", "voiceprint.learned-*.json", "server.log"],
    "notebook": ["memory.md", "memory-map.md", "usual.md", cultures.FILE_NAME, recipes.FILE_NAME,
                 "puck-review", "puck-room", "puck-hearing"],
}


DRAFTED_FROM_ALL = "everything Puck had heard and learned was deleted"


@dataclass
class _Drafts:
    """What the nights drafted from what was heard, for a brain reset: it all stayed, sentences and all, and the watch
    went on showing the one that waited (2026-12-22).

    go: what isn't Puck's: fixes that are not in its code, skills waiting for your yes, and what a night that was
    stopped left half-made. (skills: those skills, by name: their wishes are told.)
    undone: fixes out of Puck's code again, which the repository that took them in has yet to hear (fixes.export): they
    stay, without the words.
    code: fixes you approved, which are Puck's own code now: they stay with the copies for undoing them. stays: the
    same, as the receipt says it."""
    go: list[Path] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    undone: list[tuple[Path, dict]] = field(default_factory=list)
    code: list[Path] = field(default_factory=list)
    stays: list[str] = field(default_factory=list)

    @classmethod
    def now(cls) -> "_Drafts":
        from .skills._draft import is_draft
        out, folder, (skills, approvals) = cls(), _fixes_dir(), _skills_dirs()
        for base in sorted(folder.iterdir()) if folder.is_dir() else []:
            if not base.is_dir():
                out.go += [base] if base.name == "told-skills.json" else []
                continue
            try:
                d = json.loads((base / "fix.json").read_text(encoding="utf-8"))
                state = d["state"]
            except (FileNotFoundError, ValueError, TypeError, KeyError):   # (a night's work; one nothing can undo)
                out.go.append(base)
                continue
            except OSError:   # (it may be one you approved: the check names it, as it does all it can't read)
                continue
            if state in _IN_CODE:
                out.code.append(base)
                out.stays.append(f"fix {base.name}, which you approved ({state}), is Puck's own code now, and stays: "
                                 "the sentence it was drafted from is in tests/test_learned.py, and in the copies kept "
                                 "for undoing it")
            elif d.get("pulled") and not d.get("undo_pulled"):
                out.undone.append((base, d))
            else:
                out.go.append(base)
        try:
            approved = json.loads(approvals.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            approved = {}
        for p in sorted(skills.iterdir()) if skills.is_dir() else []:
            if p.name.startswith(".") and p.suffix == ".draft":   # (half-written: skills/_draft.save)
                out.go.append(p)
                continue
            try:
                waits = p.suffix == ".py" and p.stem not in approved and p.is_file() and \
                    is_draft(p.read_text(encoding="utf-8", errors="replace"))
            except OSError:   # (no reason to delete nothing at all: the check names it)
                continue
            if waits:
                out.go.append(p)
                out.skills.append(p.stem)
        return out


def _expand(root: Path, patterns: list[str]) -> list[Path]:
    out = []
    for pat in patterns:
        out.extend(sorted(root.glob(pat)) if any(c in pat for c in "*?[") else [root / pat])
    return [p for p in out if p.exists() or p.is_symlink()]


def _inside(p: Path) -> bool:
    try:
        real = p.resolve()
    except (OSError, RuntimeError):   # (RuntimeError: a link to itself, in Python 3.12)
        return False
    return any(real == r.resolve() or r.resolve() in real.parents for r in places())


def _links_out(targets: list[Path]) -> list[str]:
    """Links among what a reset would delete that lead out of Puck's folders: it deletes nothing outside them, and
    removing only the link would leave what it points to, unchecked."""
    out = []
    for t in targets:
        if t.is_symlink() and not _inside(t):
            out.append(f"{_shown(t)} -> {os.readlink(t)}")
            continue
        if t.is_dir():
            for dirpath, dirnames, filenames in os.walk(t, followlinks=False):
                for name in dirnames + filenames:
                    q = Path(dirpath) / name
                    if q.is_symlink() and not _inside(q):
                        out.append(f"{_shown(q)} -> {os.readlink(q)}")
    return out


def _all_files(t: Path) -> list[Path]:
    if t.is_symlink():
        t = t.resolve()
    if t.is_file():
        return [t]
    if not t.is_dir():
        return []
    out, seen = [], set()
    for dirpath, dirnames, filenames in os.walk(t, followlinks=True):
        here = Path(dirpath).resolve()
        if here in seen:
            dirnames[:] = []
            continue
        seen.add(here)
        out += [Path(dirpath) / n for n in filenames]
    return out


def _remove(t: Path) -> None:
    if t.is_symlink():
        real = t.resolve()
        t.unlink()
        if real.is_dir():
            shutil.rmtree(real)
        elif real.exists():
            real.unlink()
    elif t.is_dir():
        shutil.rmtree(t)
    else:
        t.unlink(missing_ok=True)


_WITH_WORDS = re.compile(r"heard [\d.]+s of speech at -?[\d.]+ dBFS: (?!…)\S|\bsay: (?!…)\S|typed by \S+: (?!…)\S")


def _journal_with_words() -> int | None:
    """How many of Puck's lines in the system journal still have words in them (a Puck before 1.13 wrote them there,
    and so does PUCK_JOURNAL_DETAIL=full). None where there is no journal to read."""
    entries = _journal_entries()
    return None if entries is None else sum(1 for _, msg in entries if _WITH_WORDS.search(msg))


def reset(level: str, journal: bool = True) -> dict:
    """"brain": everything in BRAIN, and what was drafted from it that you haven't approved (_Drafts); "factory":
    everything in the data folder and the notebook. The server must not be running (it would write its memory back).
    Receipts stay: they are the proof, and hold no words. Afterwards a reset mark (privlog.RESET_FILE, no words): the
    nightly jobs read nothing from before it -- else they would write the record back from a journal that still holds
    old lines."""
    if level not in ("brain", "factory"):
        raise ValueError(level)
    if _nightly_job_running():
        return {"verdict": "not done",
                "why": "a nightly job (the review, the memory, the voice) is running: it would write back what it read "
                       "before the reset. Wait for it to finish, or stop it (tools/puck-forget stops them), then reset "
                       "again. Nothing was deleted."}
    upgrade_receipts()
    # A brain reset keeps the key; a factory reset makes a new one, kept for its own receipt only -- every receipt
    # before it was made with the old key, which goes with the rest.
    key = _secret() if level == "brain" else secrets.token_bytes(32)
    if level == "factory":
        targets = [p for root in places() for p in sorted(root.iterdir()) if p.resolve() != RECEIPTS_DIR.resolve()]
        drafts = _Drafts()
    else:
        drafts = _Drafts.now()
        targets = _expand(DATA_DIR, BRAIN["data"]) + _expand(notebook.NOTEBOOK_DIR, BRAIN["notebook"]) + drafts.go
    outside = _links_out(targets)
    if outside:
        return {"verdict": "not done", "links_out": outside,
                "why": "these lead out of Puck's folders, and a reset deletes nothing outside them: move what they "
                       "point to into the data folder (or delete it yourself), then reset again. Nothing was deleted."}

    def prints(those: Iterable[Path]) -> dict[str, str]:
        out: dict[str, str] = {}
        for t in those:
            for p in _all_files(t):
                try:
                    raw = p.read_bytes()
                except OSError:
                    continue
                if raw:   # (an empty file is no copy of anything: every empty file is the same)
                    out[_shown(p)] = _hb(key, raw)
        return out
    before = prints([*targets, *(base for base, _ in drafts.undone)])
    for t in targets:
        _remove(t)
    for base, d in drafts.undone:
        _without_its_words(base, d)
    if drafts.skills:
        from . import wishes
        for name in drafts.skills:
            try:
                if (wish := wishes.draft_of(name)) is not None:
                    wishes.note(wish.key, "Declined", DRAFTED_FROM_ALL)
            except OSError as e:   # (all of it is deleted by now: the check and the receipt come all the same)
                log.warning("the wish list doesn't say that the draft %s is gone: %s", name, e)
    _let_go()
    if level == "factory":
        _write_key(key)
    # (Puck's code, as a fix you approved keeps it: the same file among a waiting one's was no copy of what was said)
    gone_hashes = set(before.values()) - set(prints(drafts.code).values())
    left, kept, unreadable = [], [], []
    for p in _files(unreadable):
        try:
            raw = p.read_bytes()
        except FileNotFoundError:
            continue
        except OSError:
            unreadable.append(_shown(p))
            continue
        name = _shown(p)
        (left if raw and (_hb(key, raw) in gone_hashes) else kept).append(name)
    privlog.RESET_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    record.write_private(privlog.RESET_FILE, json.dumps({"at": datetime.now().isoformat(timespec="seconds"),
                                                         "level": level}))
    with_words = _journal_with_words() if journal else None
    r = {
        "receipt": "puck-forget/2",
        "made": datetime.now().isoformat(timespec="seconds"),
        "deleted": {"kind": f"reset: {level}", "files": len(before)},
        "removed": {"files": len(before)},
        "checked": {"places": [str(p) for p in places()], "files_now": len(kept) + len(left),
                    "journal_lines_with_words": with_words, "unreadable": unreadable},
        "fingerprints": {"key_id": _key_id(key), "files": sorted(gone_hashes)},
        "left_behind": left,
        "kept": sorted(kept),
        **({"limits": drafts.stays} if drafts.stays else {}),
        "verdict": _unread_verdict("gone" if not left else "NOT all gone", {"unreadable": unreadable}),
        "about": ("Every file deleted was fingerprinted first (keyed with data/forget.key); afterwards every file left in "
                  "Puck's folders was read and none is one of them, under any name. 'kept' is everything still there. "
                  "From now on the nightly jobs read nothing from before this reset (data/reset.json)."
                  + (" A factory reset made a new data/forget.key: this receipt can be checked again with it, and no "
                     "receipt made before it can." if level == "factory" else "")
                  + (f" The system journal still holds {with_words} of Puck's lines with words in them, from a Puck "
                     "before 1.13: tools/puck-forget --clear-journal empties it (every service's lines)."
                     if with_words else "")),
    }
    r["file"] = str(write_receipt(r))
    return r


def _nightly_job_running() -> bool:
    """Whether a nightly job holds its lock (privlog.nightly_running): tried, never waited for."""
    import fcntl
    try:
        fd = os.open(privlog.nightly_lock(), os.O_RDWR)   # (no lock file: no nightly job has run since it was made)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(fd)   # (and with it the lock, if it was had)
    return False


def clear_journal() -> int:
    """All of the system journal, every service's: the only way to take Puck's old lines out of it. Needs root."""
    # The pause: --vacuum-time keeps a file whose newest line is younger than the time given, and the file that
    # --rotate has just closed can hold a line from that same second.
    for cmd in (["journalctl", "--rotate"], ["sleep", "2"], ["journalctl", "--vacuum-time=1s"]):
        out = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if out.returncode != 0:
            print(out.stderr.strip(), file=sys.stderr)
            return 1
    return 0


# ── from the command line ──

def _server_running() -> bool:
    import socket
    port = int(os.environ.get("PUCK_PORT") or 8000)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _ask_server(body: dict) -> dict | None:
    """With the server running, it does the deleting itself: its memory of the conversation goes too, and nothing
    it writes meanwhile is lost (privlog.Locked)."""
    import urllib.request
    port = int(os.environ.get("PUCK_PORT") or 8000)
    from .config import own_token
    req = urllib.request.Request(f"http://127.0.0.1:{port}/puck/local/forget", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-Puck-Debug": "1",
                                          "Authorization": f"Bearer {own_token()}"})
    try:
        with urllib.request.urlopen(req, timeout=900) as resp:
            return json.loads(resp.read())
    except OSError as e:
        print(f"the server didn't do it ({e}): doing it here", file=sys.stderr)
        return None


def _a_day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} isn't a day: give it as YYYY-MM-DD, such as 2026-12-20") from None


def _how_many(text: str) -> int:
    try:
        n = int(text)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError(f"{text!r}: how many of the last exchanges, 1 or more")
    return n


def choose(args) -> list[Exchange]:
    if args.last:
        return last(args.last)
    if args.words:
        return with_words(args.words)
    if args.day:
        return exchanges(args.day)
    return []


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m puck_server.forget", description=__doc__.split("\n\n")[0])
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--last", type=_how_many, nargs="?", const=1, help="the last exchange (or the last N)")
    g.add_argument("--words", help="every exchange with these words in what was heard or said")
    g.add_argument("--day", type=_a_day, help="every exchange of a day (YYYY-MM-DD)")
    g.add_argument("--verify", type=Path, help="check a receipt again")
    g.add_argument("--reset", choices=("brain", "factory"), help="everything Puck heard and learned / everything")
    g.add_argument("--clear-journal", action="store_true", help="clear the whole system journal (as root)")
    p.add_argument("--yes", action="store_true", help="don't ask first")
    p.add_argument("--no-journal", action="store_true", help="don't read the system journal while checking")
    args = p.parse_args(argv)
    journal = not args.no_journal
    if args.clear_journal:
        return clear_journal()
    if n := upgrade_receipts():
        print(f"{n} receipt{'s' if n != 1 else ''} from before 1.15 had their hashes taken out (they held a salt that "
              "let the words be read back): those can't be checked again.", file=sys.stderr)
    if args.verify:
        v = verify(args.verify, journal)
        print(json.dumps(v, indent=1))
        return 0 if v["verdict"] == "still gone" else (2 if v["verdict"].startswith("can't") else 1)
    if args.reset:
        if _server_running():
            print("Puck is running: stop it first (on the box `sudo systemctl stop puck`, on a laptop "
                  "`systemctl --user stop puck-server`), then start it again afterwards.", file=sys.stderr)
            return 2
        if not args.yes and input(f"Delete {'everything Puck heard and learned' if args.reset == 'brain' else 'EVERYTHING, notebook and pairings included'}? Type yes: ").strip() != "yes":
            return 1
        r = reset(args.reset, journal)
        print(json.dumps({k: v for k, v in r.items() if k != "fingerprints"}, indent=1))
        return 0 if r["verdict"] == "gone" else 1
    gone = choose(args)
    if not gone:
        print("Nothing like that is kept.")
        return 0
    for e in gone:
        print(f"  {e.label()}: {e.heard[:100]!r}")
    if not args.yes and input(f"Delete {'this' if len(gone) == 1 else f'these {len(gone)}'} for good? Type yes: ").strip() != "yes":
        return 1
    r = None
    if _server_running():
        r = _ask_server({"turns": [{"day": f"{e.day:%Y-%m-%d}", "at": e.at.isoformat(timespec="seconds"),
                                    "heard": e.heard, "turn": e.turn} for e in gone], "journal": journal})
    if r is None:
        r = forget(gone, journal, asked=len(gone))
    print(json.dumps({k: v for k, v in r.items() if k != "fingerprints"}, indent=1))
    if r.get("not_found"):
        print(f"{r['not_found']} of the {len(gone)} weren't found to delete: see the receipt.", file=sys.stderr)
        return 1
    # (some of Puck's files unread is no success, as --reset and --verify say it: "gone" begins that verdict too)
    return 0 if r["verdict"].startswith("gone") and not r["verdict"].startswith(UNREAD) else 1


if __name__ == "__main__":
    # (its own log beside the nightly jobs', not as one of them: a reset waits for no nightly job but itself)
    privlog.setup(logging.Formatter("%(message)s"), stream="forget")
    sys.exit(main())
