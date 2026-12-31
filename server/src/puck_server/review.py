"""What Puck got wrong, day by day: a short report in the lab notebook, written each night from the
server's own log, for a person (or Claude) to turn into fixes and tests.

    ~/puck/notebook/puck-review/2026-12-13.md

systemd/puck-review.timer runs it at 03:30: it writes the day before's report, and any day of the
week before whose report is missing or was written before that day was over (the server was off, or
someone ran it by hand mid-day). By hand, on the server:

    .venv/bin/python -m puck_server.review --date yesterday
    .venv/bin/python -m puck_server.review --date today        # so far today
    .venv/bin/python -m puck_server.review --date 2026-12-13 --stdout

It only reads: the server's journal, and the day's audio index so each finding can name the
recording to listen to. Nothing is sent anywhere and nothing changes but the report. Rules decide
what went wrong, not a model: what Puck said it couldn't do or didn't understand, what someone
had to say again, what its guards caught the model doing, questions about itself that went to the
model or the web, slow answers, errors. It also reports the two things that work by degree rather
than by rule -- what it understood only on a second look (meant.py), and the long answers it gave
to a voice it doesn't know (voiceprint.py) -- because a day of real use is the only way to tell
whether their bars are set right. Each one is parsed again by today's command parser, so what has
been fixed since says so instead of asking for the same fix twice.

The notes search and "read my last note" read only the day files (YYYY/YYYY-MM-DD.md), so these
reports never come back as lab notes.
"""

import argparse
import ast
import difflib
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from statistics import median
from typing import Iterable, Iterator

from . import commands, notebook, voiceprint
from . import privlog
from .config import DATA_DIR

log = logging.getLogger(__name__)

FOLDER = "puck-review"              # in the notebook
AUDIO_DIR = DATA_DIR / "audio"      # audio_archive's, read only
FLAGS_DIR = DATA_DIR / "review-flags"   # exchanges flagged on the dashboard (dash/conversations.py): a file a day
FLAGGED = "## Flagged by you"
# Whose journal Puck's log is in. On a laptop it is the user's own service, puck-server (the default); on the Tiiny
# box it is the system's "puck" (box-install sets PUCK_UNIT=puck and PUCK_JOURNAL=system). With the old defaults on
# the box, every night read a unit that isn't there and found nothing: no record and no report of anything said
# since the move (found 2026-12-20, before the first night's run).
UNIT = os.environ.get("PUCK_UNIT") or "puck-server"
SYSTEM_JOURNAL = os.environ.get("PUCK_JOURNAL", "user").strip().lower() == "system"


def journal_scope() -> list[str]:
    """journalctl's and systemctl's words for where the unit is: [] for the system's, ["--user"] for the user's."""
    return [] if SYSTEM_JOURNAL else ["--user"]


def journal_command() -> str:
    return " ".join(["journalctl", *journal_scope(), "-u", UNIT])
SHOW = 12                           # entries per section; the rest are counted
AGAIN_WITHIN_S = 60                 # said again this soon after the answer...
AGAIN_SIMILAR = 0.6                 # ...in words this close to the first time
SLOW_S = {"command": 3.0, "local": 3.0, "model": 6.0, "search": 10.0}   # end of speech -> first word
ENOUGH_WAITS = 12                   # of a kind in each of two weeks, before one is held against the other...
SLOWER, SLOWER_BY_S = 1.3, 0.4      # ...and called slower: by this much, and by at least this long
LOUD_DB = -35.0                     # speech this loud with no words in it: maybe words that got lost
SHORT_WORDS = 12                    # commands are short; a long question is just a question
STRANGER_WITHIN_S = 120             # a voiceprint line this soon after is about that thing heard
IGNORED_LOGGERS = {"phonemizer"}    # Kokoro's harmless "words count mismatch", hundreds a day
CATCH_UP_DAYS = 7                   # the nightly run fills in missing reports this far back


class ReviewError(Exception):
    pass


# ── the journal ──

_LOG = re.compile(r"\d\d:\d\d:\d\d (DEBUG|INFO|WARNING|ERROR|CRITICAL) +([\w.]+): (.*)", re.S)


@dataclass
class Line:
    at: datetime
    pid: str
    level: str      # "" for lines that aren't log records: systemd's, a traceback's
    logger: str
    text: str
    turn: str = ""  # the exchange it belongs to (Puck's own log, privlog.TURN): how forget.py tells one from another
    device: str = ""  # the device that turn was on, where Puck's own log says (privlog.DEVICE)


def parse_entry(entry: dict) -> Line | None:
    """One `journalctl -o json` record, or None if it isn't usable."""
    msg = entry.get("MESSAGE")
    if isinstance(msg, list):  # journald keeps a message that isn't valid UTF-8 as its bytes
        try:
            msg = bytes(msg).decode("utf-8", "replace")
        except (TypeError, ValueError):
            return None
    if not isinstance(msg, str):
        return None
    try:
        at = datetime.fromtimestamp(int(entry["__REALTIME_TIMESTAMP"]) / 1e6)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    msg = msg.rstrip("\n")
    m = _LOG.fullmatch(msg)
    pid = str(entry.get("_PID", ""))
    turn = entry.get("turn") if isinstance(entry.get("turn"), str) else ""
    device = entry.get("device") if isinstance(entry.get("device"), str) else ""
    return Line(at, pid, m[1], m[2], m[3], turn, device) if m else Line(at, pid, "", "", msg, turn, device)


def parse_json_lines(raw: Iterable[bytes | str]) -> Iterator[Line]:
    for chunk in raw:
        if not chunk.strip():
            continue
        try:
            entry = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(entry, dict) and (line := parse_entry(entry)) is not None:
            yield line


def read_journal(day: date) -> list[Line]:
    """The server's log for the day: Puck's own (privlog), and the system journal for what came before it -- on the
    day the server first wrote its own log, the morning is only in the journal. The journal's lines from then on are
    left out: by default they have no words in them (privlog.WordsFree), and with PUCK_JOURNAL_DETAIL=full they are
    the same lines again.

    Nothing from before Puck's memory was last reset (forget.py --reset, privlog.reset_at): what a journal still
    holds from then is not read again, or the next night would write the record, the memory and the reports back."""
    cut = privlog.reset_at()
    start = datetime.combine(day, dtime.min)
    if cut is not None and cut >= start + timedelta(days=1):
        return []   # all of that day was before the reset
    start = max(start, cut) if cut is not None else start
    own = [line for e in privlog.read_lines(day) if (line := parse_entry(e)) is not None and line.at >= start]
    if own and own[0].at <= start + timedelta(minutes=1) or not _journal_readable():
        return own   # (a machine without systemd has only Puck's own log)
    journal = [line for line in _read_system_journal(day) if line.at >= start]
    if own:
        journal = [line for line in journal if line.at < own[0].at]
    return journal + own


def _journal_readable() -> bool:
    return shutil.which("journalctl") is not None


def _read_system_journal(day: date) -> list[Line]:
    start = datetime.combine(day, dtime.min)
    cmd = ["journalctl", *journal_scope(), "--unit", UNIT, "--no-pager", "--quiet", "--output", "json",
           "--output-fields", "MESSAGE,_PID",
           "--since", f"{start:%Y-%m-%d %H:%M:%S}", "--until", f"{start + timedelta(days=1):%Y-%m-%d %H:%M:%S}"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=300, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        raise ReviewError(f"couldn't read the journal: {e}") from e
    if out.returncode != 0:
        why = out.stderr.decode("utf-8", "replace").strip()[:300]
        raise ReviewError(f"journalctl failed (exit {out.returncode}): {why}")
    return list(parse_json_lines(out.stdout.splitlines()))


# ── turns: one thing heard, and what came of it ──

@dataclass
class Guess:
    """What meant.py made of a sentence no pattern fitted (session's "nothing parsed" line)."""
    why: str                    # "meaning": said another way. "sound": misheard.
    like: str                   # the words it offered to carry out, or the kind when it just answered
    score: float
    kind: str
    phrasing: str = ""          # the example phrasing it sounded like, when it was a mishearing
    next_best: float = 0.0      # the runner-up kind's score: how near a thing it was
    said_yes: bool = False      # it offered, and the next thing said was a yes


@dataclass
class Turn:
    at: datetime
    heard: str
    speech_s: float = 0.0
    level_db: float = -120.0
    device: str = ""
    command: str = ""
    brain: bool = False                 # the model was asked
    searches: list[str] = field(default_factory=list)
    own: bool = False                   # their notes were searched
    search_failed: bool = False
    said: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    latency: float | None = None        # end of speech -> first word heard
    interrupted: bool = False
    cut: str = ""                       # why it never finished
    ended: datetime | None = None
    audio: str = ""
    again: "Turn | None" = None         # what they said next, when it was this again
    objected: bool = False              # ...and it began with "no": what was answered was not what they asked
    now: str = ""                       # what today's parser makes of it, if it differs
    greeting: str = ""                  # what Puck said when this conversation opened
    guess: Guess | None = None          # nothing parsed, so meant.py had a second look
    voice: float | None = None          # a long answer went to a voice it doesn't know
    not_answered: float | None = None   # ...and "only answer me" was on, so it kept quiet
    turn: str = ""                      # its id in Puck's own log and the rich log (forget.py finds it by it)
    device_known: bool = False          # `device` is the one it was said to, not the last one to connect

    @property
    def route(self) -> str:
        if self.command in ("lookup", "lookup_own", "think") or (not self.command and (self.searches or self.own)):
            return "search"
        if self.command:
            return "command"
        return "model" if self.brain else "local"


@dataclass
class Start:
    """A tap on the watch, until it was through to Puck (bodies.start_line)."""
    took: float
    over: str               # "the phone" or "Wi-Fi"
    ready: bool = False     # the way was got ready before the tap (app 1.13.0 on)
    not_ready: str = ""     # ...and why not, if it wasn't. An older app doesn't say


@dataclass
class Day:
    day: date
    turns: list[Turn] = field(default_factory=list)
    empty: list[Turn] = field(default_factory=list)     # speech with no words in it
    errors: dict[str, list] = field(default_factory=dict)    # key -> [first at, text, count, last line]
    warnings: dict[str, list] = field(default_factory=dict)  # outside turns, same shape
    sessions: int = 0
    away: int = 0
    wakes: int = 0
    restarts: int = 0
    noise_ends: int = 0
    stopped_early: int = 0              # stopped before it said anything
    devices: set[str] = field(default_factory=set)
    refused: list[str] = field(default_factory=list)
    installs: list[str] = field(default_factory=list)
    strangers: list[tuple[datetime, float]] = field(default_factory=list)   # every "a voice I don't know"
    starts: list[Start] = field(default_factory=list)   # the watch, from a tap to being through to Puck
    flagged: list[tuple[Turn, str]] = field(default_factory=list)   # of earlier days, on this one (flagged_before)
    weeks: tuple[list[Turn], list[Turn]] | None = None   # what was said in the last seven days, and in the seven before (the_weeks)

    def worth_a_report(self) -> bool:
        return bool(self.turns or self.empty or self.errors or self.refused or self.flagged)


def _key(text: str) -> str:
    """The same message with different numbers is the same message."""
    return re.sub(r"0x[0-9a-fA-F]+|\d+(?:\.\d+)?", "#", text)[:200]


_SECRETS = re.compile(r"\b(code|token|key)( |=|: )[0-9A-Fa-f]{6,}\b")


def _hidden(text: str) -> str:
    """A pairing code or a token in a log line, hidden: the report goes in the notebook."""
    return _SECRETS.sub(r"\1\2[hidden]", text)


def _note(book: dict[str, list], at: datetime, text: str) -> list:
    text = _hidden(text)  # a pairing code in an old warning stays out of the notebook
    item = book.setdefault(_key(text), [at, text, 0, ""])
    item[2] += 1
    return item


def _literal(s: str) -> str:
    """A %r of a string, back to the string."""
    s = s.strip()
    try:
        v = ast.literal_eval(s)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return s.strip("'\"")
    return v if isinstance(v, str) else str(v)


_HEARD = re.compile(r"heard ([\d.]+)s of speech at (-?[\d.]+) dBFS: (.*)", re.S)
# ask.py: a Shortcut's question, an exchange too. Its name in quotes since 1.15 ("typed by 'shortcut:Sam’s iPhone': ..."):
# a name may have spaces and colons in it. Lines from 1.14 have it bare, spaces and all, and the question always quoted.
_TYPED = re.compile(r"""typed by ('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|shortcut:.+?|[^:\s]+(?::[^:\s]+)*): (['"].*)""",
                    re.S)
_COMMAND = re.compile(r"command: Command\(kind='(\w+)'")
_TURN = re.compile(r"turn \([\d.]+s speech\).*?you stopped talking -> first audio ([\d.]+)s")
_TURN_ANY = re.compile(r"turn \([\d.]+s speech\)")  # one with no audio (0 chunks) ends the turn too
# What an error in a turn means: these loggers' errors broke the answer; another puck's or the web
# server's at the same moment did not (audit).
_TURN_LOGGERS = ("puck_server.session", "puck_server.tiiny_brain", "puck_server.brain", "puck_server.lookup",
                 "puck_server.own", "puck_server.speech")
_FIRST_AUDIO = re.compile(r"first audio ([\d.]+)s after end of speech")   # before turn lines existed
_CONNECTED = re.compile(r"puck (\S+) connected( from away)? \(protocol")
_DISCONNECTED = re.compile(r"puck (\S+) disconnected$")
_SEARCHED = re.compile(r"searched \S+ for (.*): (\d+) pages in ", re.S)
_DROPPED_GREETING = re.compile(r"our own greeting leaked in front of what they said; dropped it: (.*)", re.S)
_INSTALLED = re.compile(r"(\S+) installed the update: now running (\w+)")
_THROUGH = re.compile(r"the watch was through ([\d.]+) s after the tap: over (Wi-Fi|the phone), Wi-Fi (up|asleep)"
                      r"(?:.*(got ready) [\d.]+ s before the tap)?(?:.*(none begun since the tap before)|.*the last not taken: ([^)]+)\))?")   # bodies.start_line
# The second look at a sentence nothing parsed (meant.py's own line first, then the session's)
_SOUNDS_LIKE = re.compile(r"(.*) sounds like (.*) \(-?[\d.]+, next (-?[\d.]+)\)", re.S)
_MEANS = re.compile(r"(.*) means '(\w+)' \(-?[\d.]+, next (-?[\d.]+)\)", re.S)
_GUESSED = re.compile(r"nothing parsed; (.*?) (meaning|sound) like (.*) \((-?[\d.]+)\) -> (\w+)", re.S)
_SAID_YES = re.compile(r"they said yes to the guess: (\w+)")
# Whose voice it thought it was (voiceprint.py): the gate kept quiet, or it only wrote it down
_NOT_THEM = re.compile(r"that wasn't the user \((-?[\d.]+), and only answering them is on\)")
_A_STRANGER = re.compile(r"that long answer went to a voice I don't know \((-?[\d.]+)\)")


def without_forgotten(d: "Day", day: date) -> "Day":
    """The day without what was deleted for good (forget.py): a night that read the log before an exchange was
    deleted must not write it down again, in the record or in the report."""
    from . import forget   # (forget reads the log through this module)
    d.turns = [t for t in d.turns if not forget.forgotten(day, t.heard, t.at, t.turn)]
    return d


def assemble(lines: Iterable[Line], day: date) -> Day:
    """The day's turns, from its log lines in order. One server process at a time: a restart ends
    whatever was being answered. Turns of simulated pucks (devsim's "sim:...") are left out."""
    d = Day(day)
    turn: Turn | None = None
    recent: Turn | None = None          # the last thing heard, open or just finished (see _A_STRANGER)
    near: tuple[str, float] | None = None   # meant.py's own line, waiting for the session's
    offer: Turn | None = None           # the last turn that offered a guess and waited for a yes
    connected: list[str] = []           # pucks with a voice session open, newest last
    open_count: dict[str, int] = {}     # connections per puck (a dead one's late "disconnected" ends nothing)
    greeting: dict[str, str] = {}       # each one's greeting, the first thing said
    pid: str | None = None
    error: list | None = None           # the error whose traceback is coming in

    def close(why: str = "") -> None:
        nonlocal turn
        if turn is not None:
            if why and turn.ended is None:
                turn.cut = why
            if not turn.device.startswith("sim:"):
                d.turns.append(turn)
        turn = None

    for line in lines:
        if line.at.date() != day:
            continue
        if not line.level:  # systemd's lines, or the rest of a traceback
            text = line.text.strip()
            if error is not None and line.pid == pid and text and not line.text[:1].isspace() \
                    and not text.startswith(("Traceback", "During handling", "The above exception")):
                # the exception itself: the last unindented line, with a code or a token hidden as in _note (it
                # reached the report whole: "ValueError: token=deadbeefcafe", audit 2026-12-19)
                error[3] = _hidden(text)
            continue
        error = None
        if line.logger in IGNORED_LOGGERS:
            continue
        if line.pid != pid:
            if pid is not None:
                d.restarts += 1
                close("the server restarted")
                connected.clear()
            pid = line.pid
        lg, text = line.logger, line.text
        if line.level in ("ERROR", "CRITICAL"):
            error = _note(d.errors, line.at, f"{lg}: {text}")
            if turn is not None and lg in _TURN_LOGGERS:
                turn.errors.append(text)
            continue

        if lg == "puck":
            if m := _CONNECTED.match(text):
                if m[1] in connected:
                    connected.remove(m[1])
                connected.append(m[1])
                open_count[m[1]] = open_count.get(m[1], 0) + 1
                greeting[m[1]] = ""
                if not m[1].startswith("sim:"):
                    d.sessions += 1
                    d.away += bool(m[2])
                    d.devices.add(m[1])
            elif m := _DISCONNECTED.match(text):
                open_count[m[1]] = max(0, open_count.get(m[1], 1) - 1)
                if open_count[m[1]] == 0:  # its last connection: an old one's late "disconnected" isn't
                    if turn is not None and turn.device == m[1]:
                        close("the puck disconnected")
                    if m[1] in connected:
                        connected.remove(m[1])
            elif m := _INSTALLED.match(text):
                d.installs.append(f"{line.at:%H:%M} {m[1]} -> {m[2][:12]}")
            elif line.level == "WARNING" and "voice connection" in text:
                d.refused.append(f"{line.at:%H:%M:%S} {text}")
            elif line.level == "WARNING":
                _note(d.warnings, line.at, f"{lg}: {text}")
            continue

        if lg == "puck_server.ask" and (m := _TYPED.match(text)):
            close()
            t = Turn(at=line.at, heard=_literal(m[2]), device=_literal(m[1]) if m[1][:1] in "'\"" else m[1], turn=line.turn,
                     device_known=True)   # (the name is in the line itself)
            if t.heard.strip():
                turn = recent = t
            continue
        if lg == "puck_server.session" and (m := _HEARD.match(text)):
            close()
            # Which device: as Puck's own log says (1.15), else the one that connected last -- a guess, and said to be one
            device = line.device or (connected[-1] if connected else "")
            if not line.device and len({c.startswith("sim:") for c in connected}) > 1:
                device = "sim:ambiguous"  # a real puck's and a simulated one's at once: not reported
            t = Turn(at=line.at, heard=_literal(m[3]), speech_s=float(m[1]), level_db=float(m[2]), device=device, turn=line.turn,
                     device_known=bool(line.device),
                     greeting=greeting.get(device, ""))
            near = None     # meant.py's line belongs to the thing heard before this one
            if t.heard.strip():
                turn = recent = t
            elif not device.startswith("sim:"):
                d.empty.append(t)
            continue
        if lg == "puck_server.meant" and (m := _SOUNDS_LIKE.match(text)):
            near = (_literal(m[2]), float(m[3]))        # what it sounded like, and the next kind's score
            continue
        if lg == "puck_server.meant" and (m := _MEANS.match(text)):
            near = ("", float(m[3]))
            continue
        if lg == "puck_server.session" and (m := _A_STRANGER.match(text)):
            # Written from a thread while the answer plays, so it can land after its turn has closed.
            d.strangers.append((line.at, float(m[1])))
            if recent is not None and (line.at - recent.at).total_seconds() <= STRANGER_WITHIN_S:
                recent.voice = float(m[1])
            continue
        if lg == "puck_server.session":
            if text.startswith("wake word:"):
                d.wakes += 1
            elif text.startswith("no words for"):
                d.noise_ends += 1
            elif (m := _THROUGH.match(text)) and not line.device.startswith("sim:"):
                d.starts.append(Start(float(m[1]), m[2], bool(m[4]), "" if m[4] else m[5] or m[6] or ""))
        if turn is None:  # between turns: greetings, timers going off, sessions ending
            if lg == "puck_server.session" and text.startswith("say: ") and connected \
                    and not greeting.get(connected[-1]):
                greeting[connected[-1]] = text[5:]
            if line.level == "WARNING":
                _note(d.warnings, line.at, f"{lg}: {text}")
            continue

        if lg == "puck_server.session":
            if text.startswith("that was our own greeting leaking"):
                turn = None  # its own voice, not something they said
            elif m := _DROPPED_GREETING.match(text):
                turn.heard = _literal(m[1]) or turn.heard
            elif m := _COMMAND.match(text):
                turn.command = m[1]
                if m[1] == "meant_offer":
                    offer = turn        # a yes, if one comes, is in the turn after this one
            elif m := _GUESSED.match(text):
                turn.guess = Guess(why=m[2], like=_literal(m[3]), score=float(m[4]), kind=m[5],
                                   phrasing=near[0] if near else "", next_best=near[1] if near else 0.0)
                near = None
            elif m := _SAID_YES.match(text):
                if offer is not None and offer.guess is not None and offer.guess.kind == m[1]:
                    offer.guess.said_yes = True
                offer = None
            elif m := _NOT_THEM.match(text):
                turn.not_answered = turn.voice = float(m[1])
                d.strangers.append((line.at, float(m[1])))
                turn.ended = line.at    # no reply and no turn line: it kept quiet on purpose
                close()
            elif text.startswith("dictation:"):  # no reply and no turn line: done here (it isn't broken)
                turn.command, turn.ended = turn.command or "dictate", line.at
                close()
            elif text.startswith("alarm conversation: not a stop"):
                turn.command, turn.ended = turn.command or "alarm_ignore", line.at
                close()
            elif text.startswith("say: "):
                turn.said.append(text[5:])
            elif m := _TURN.match(text):
                turn.latency, turn.ended = float(m[1]), line.at
                close()
            elif _TURN_ANY.match(text):
                turn.ended = line.at
                close()
            elif m := _FIRST_AUDIO.match(text):
                turn.latency = float(m[1])
            elif text.startswith("abort"):
                turn.interrupted = True
            elif text.startswith("they kept talking after a pause"):
                turn = None  # the next thing heard is all of it, this included
            elif text.startswith("puck disconnected mid-reply"):
                close("the puck disconnected")
            elif line.level == "WARNING":
                turn.warnings.append(text)
        elif lg == "puck_server.tiiny_brain":
            if text.startswith("Tiiny first text after"):
                turn.brain = True
            elif text.startswith(("searching for their own words", "their own notes for", "nowhere of theirs")):
                turn.own = True
            elif line.level == "WARNING":
                turn.warnings.append(text)
        elif lg == "puck_server.lookup":
            if m := _SEARCHED.match(text):
                query = _literal(m[1])
                if query not in turn.searches:
                    turn.searches.append(query)
                turn.search_failed = False  # one service failed, the next answered: not "the search failed"
            elif line.level == "WARNING":
                turn.search_failed = True
                turn.warnings.append(text)
        elif line.level == "WARNING":
            turn.warnings.append(f"{lg}: {text}")
    close()
    return d


def flags(day: date) -> dict[str, dict]:
    """The exchanges flagged on the dashboard that day: {turn: {"note", "at"}} (the last word on each: a flag taken
    off again is gone)."""
    out: dict[str, dict] = {}
    try:
        lines = (FLAGS_DIR / f"{day:%Y-%m-%d}.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or not isinstance(e.get("turn"), str):
            continue
        if e.get("off"):
            out.pop(e["turn"], None)
        else:
            out[e["turn"]] = {"note": str(e.get("note") or "")[:300], "at": str(e.get("at") or "")}
    return out


def flagged_before(day: date, folder: Path) -> list[tuple[Turn, str]]:
    """What was flagged this day of earlier ones, whose own reports were written by then: those are never written again,
    so a flag was in none, after "Flagged for tonight's review." (2026-12-22)."""
    out = []
    for p in sorted(FLAGS_DIR.glob("*.jsonl")):
        try:
            then = date.fromisoformat(p.stem)
        except ValueError:
            continue
        marked = {tid: f["note"] for tid, f in flags(then).items() if then < day and f["at"][:10] == f"{day:%Y-%m-%d}"}
        if not marked:
            continue
        try:   # (its own report may have it: written since, when the nights before were missed)
            own = (folder / f"{then:%Y-%m-%d}.md").read_text(encoding="utf-8", errors="replace")
        except OSError:
            own = ""
        listed = own.partition(f"\n{FLAGGED}\n")[2]
        d = without_forgotten(assemble(read_journal(then), then), then)
        attach_audio(d, AUDIO_DIR / f"{then:%Y-%m-%d}" / "index.tsv")
        mark_again(d.turns)
        mark_now(d.turns)
        out += [(t, note) for t in d.turns if (note := marked.get(t.turn)) is not None
                and not (f"\n- **{t.at:%H:%M:%S}** " in listed and note[1:] in listed)]
    return out


def set_flag(day: date, turn: str, note: str | None) -> None:
    """Flag an exchange for the night's review (note: why, may be empty), or take the flag off (None)."""
    FLAGS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    entry = {"turn": turn, "at": datetime.now().isoformat(timespec="seconds")}
    entry.update({"off": True} if note is None else {"note": note[:300]})
    # (the folder's lock, which forget._from_flags holds while it writes a day again: appended meanwhile, to the file
    # being replaced, a flag was lost -- 2026-12-21)
    with privlog.Locked(FLAGS_DIR):
        fd = os.open(FLAGS_DIR / f"{day:%Y-%m-%d}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def attach_audio(d: Day, index: Path) -> None:
    """Name each turn's recording, from the audio archive's index (saved the moment it was heard)."""
    try:
        rows = index.read_text(encoding="utf-8", errors="replace").splitlines()[1:]
    except OSError:
        return
    clips = []
    for row in rows:
        cells = row.split("\t")
        if len(cells) < 6:
            continue
        try:
            at = datetime.combine(d.day, dtime.fromisoformat(cells[0]))
        except ValueError:
            continue
        clips.append((at, index.parent / cells[1], " ".join(cells[5].split())))
    home = str(Path.home())
    for t in [*d.turns, *d.empty]:
        heard = " ".join(t.heard.split())
        near = [(text != heard, abs((at - t.at).total_seconds()), path)
                for at, path, text in clips if -2 <= (at - t.at).total_seconds() <= 6]
        if near:
            path = str(min(near, key=lambda c: c[:2])[2])
            t.audio = "~" + path[len(home):] if path.startswith(home + os.sep) else path


# ── what went wrong ──

def _bare(text: str) -> str:
    """What was said without "Hey Puck" in front of it, however the recognizer wrote it: the session's own
    way of taking it off (commands.strip_wake), so the report reads a sentence as the session answered it.
    A pattern of this file's own used to do it, and knew the name only when it was spelled right: "Hey Buck,
    no, how loud is my voice?" was no objection, and "Hey Buck, set a timer" never showed as fixed since
    (found in review, 2026-12-19). A call with nothing after it stays as it was heard."""
    return commands.strip_wake(text) or text


_DIDNT_GET = re.compile(r"\bI'?m not sure what\b.*\bmeans?\b|\bcould you (?:please )?(?:clarify|rephrase|repeat|say (?:that|it) again)"
                        r"|\bI didn'?t (?:catch|understand|get) (?:that|it|what)|\bwhat do you mean\b", re.I)
_CANT = re.compile(r"\bI can'?t (?:do|control|set|change|turn|adjust|access|see|play|open|send|make|switch|dim|brighten|"
                   r"start|stop|show|read|check|reach|connect)\b|\bI can only talk\b|\bthat comes with my next update\b"
                   r"|\bI (?:don'?t|do not) have (?:access|a way|the ability|control)\b|\bI'?m (?:not able|unable) to\b"
                   r"|^Sorry, I couldn'?t\b", re.I)
_EMPTY = re.compile(r"\bI (?:looked|searched online), but I couldn'?t find\b|\bI couldn'?t find that in (?:your notes|our conversations)\b|\bnot sure of the exact\b"
                    r"|\bI can'?t work that one out\b|\bI can'?t get online\b", re.I)
_UNCHECKED = re.compile(r"\bI couldn'?t check this, so don'?t trust it\b", re.I)
# Second person about Puck itself, not any "you ... charge/made" ("could you check the net charge on
# this peptide?" was filed here, and drafted as a battery command, audit)
_ITSELF = re.compile(r"\byour (?:\w+ )?(?:version|firmware|software|build|model|llm|brain|network|wi-?fi|ip|address|"
                     r"battery|location|hardware|chip)\b|"
                     r"\b(?:are|were) you (?:currently |now )?(?:running|using|connected|on|located|made|built|trained)\b|"
                     r"\bwhere are you\b|\bwho (?:made|built|created) you\b|^(?:who|what) are you\W*$", re.I)
# A request in command form: "miss" only for these ("what's a good screen for this mutant?" isn't one)
_COMMANDISH = re.compile(r"^(?:(?:please|can you|could you|would you)\s+)?(?:set|start|turn|make|add|note|remind|"
                         r"change|switch|put|give|use|cancel|stop|dim|brighten|lower|raise|increase|decrease|mute|"
                         r"unmute|calibrate|go)\b", re.I)
_CAN_IT = re.compile(r"^(?:is it possible|how (?:do|can|would|should) (?:i|you|we)|can (?:i|you|we)\b.*\?$)", re.I)
_STOP_WORDS = set("""a an and are be but can could do does for from have how i i'd i'm in is it it's me my of on or
    please puck so that the this to uh um what what's when where which who will with would you you're your""".split())
_GUARDS = [
    (re.compile(r"the model claimed an action \((.*)\): saying (.*) instead", re.S), "said it did something it can't do"),
    (re.compile(r"the model made up a lookup \((.*)\)", re.S), "pretended to look something up"),
    (re.compile(r"the model said (.*), which is (.*); not spoken", re.S), "gave a number it couldn't know"),
    (re.compile(r"the model asked to search the web for something of theirs"), "wanted to search the web for your own things"),
    (re.compile(r"a search was asked for while the pages of the last one are in view"), "tried a new search in the middle of the last one"),
    (re.compile(r"couldn't extract (\S+) inputs"), "couldn't read the numbers for a calculation"),
    (re.compile(r"couldn't get search words"), "couldn't turn the question into a search"),
    (re.compile(r"puck tool (\S+) gave no result"), "the puck didn't answer a tool call"),
    # sums.py: the model wrote a sum for Puck to work out and it wasn't arithmetic, so the sentence went unsaid.
    (re.compile(r"a sum the model (?:wrote can't be worked out|began was never finished)"),
     "wrote a sum that couldn't be worked out"),
    (re.compile(r"the box set up the same amount again"), "changed the units of the wrong amount"),
    (re.compile(r"a sum reached the voice unworked"), "nearly read a sum out as written"),
    # boxcheck.py: another model had the box's memory, so Puck had no brain.
    (re.compile(r"taking the box back"), "had to load its brain back onto the Tiiny box"),
    # tiiny_brain: their notebook answered and the box's vault was still reading, past the point
    # where a sentence is an answer rather than an interruption (FILES_BY_S).
    (re.compile(r"their files hadn't come back"), "answered before your files could be read"),
]
# What a request was probably for, when the model got it instead: (family, words, the command it'd be)
_FAMILIES = [
    ("timer", re.compile(r"\b(?:timers?|alarms?|remind(?:er)?|count ?down|stopwatch)\b", re.I), "timer_set"),
    ("screen", re.compile(r"\b(?:screen|display|brightness|brighter|dimmer|blackout|black out|night mode|"
                          r"flash ?light|torch)\b|\b(?:red|white) light\b", re.I), "screen"),
    ("sound", re.compile(r"\b(?:volume|louder|quieter|softer|mic|mike|microphone)\b", re.I), "sound"),
    ("note", re.compile(r"\b(?:note|notes|notebook|lab entry|write (?:this|that|it) down|jot)\b", re.I), "note"),
    ("to-do", re.compile(r"\b(?:to-?do|todo|task list|my list)\b", re.I), "todo_add"),
    ("time", re.compile(r"\bwhat(?:'?s| is) the time\b|\bwhat time\b|\btime (?:is it )?in\b|\btime ?zone\b", re.I), "time"),
    ("battery", re.compile(r"\bbattery\b|\bpower level\b", re.I), "battery"),
]


def _guess(family: str, text: str) -> str:
    """The command a request in this family most likely meant (a guess, for a draft test)."""
    if family == "timer" and re.search(r"\bremind", text, re.I):
        from . import times
        return "reminder_set" if any(not w.exact for w in times.every(text, datetime.now())) else "timer_set"
    if family == "screen":
        return ("flashlight" if re.search(r"flash|torch|light\b", text, re.I) else
                "screen_mode" if re.search(r"blackout|black out|night|normal", text, re.I) else "screen_brightness")
    if family == "sound":
        return "mic_gain" if re.search(r"\bmic|mike|microphone", text, re.I) else "volume"
    if family == "itself":
        return ("about_firmware" if re.search(r"version|firmware|software|build|update", text, re.I) else
                "about_net" if re.search(r"network|wi-?fi|connect|\bip\b|address", text, re.I) else
                "battery" if re.search(r"battery|charge", text, re.I) else "about")
    if (family == "to-do" and re.search(r"\b(?:what|which|read|show|give me|tell me|how many|anything)\b", text, re.I)
            and not re.search(r"\b(?:add|put|note|write|remind)\b", text, re.I)):
        return "todo_read"   # ("Give me my to-do list." isn't something to put on it)
    return dict((f, k) for f, _, k in _FAMILIES).get(family, "")


def _offered(t: "Turn", kind: str) -> str:
    """', as "flashlight off"': what Puck offered for these words and they said yes to, for a draft test -- the kind of
    command alone didn't say which way, and a fix that switched the light on instead passed for it (2026-12-22). Not an
    offer with a number: that is meant.py's own example ("brightness 50"), whatever number they had said."""
    g = t.guess
    if (g is None or not g.said_yes or g.kind != kind or re.search(r"\d", g.like)
            or getattr(commands.parse(g.like), "kind", None) != kind):
        return ""
    return f", as {json.dumps(g.like, ensure_ascii=False)}"


def family(text: str) -> str:
    text = _bare(text)
    if _ITSELF.search(text):
        return "itself"
    for name, words, _ in _FAMILIES:
        if words.search(text):
            return name
    return ""


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", _bare(text).lower())


def similar(a: str, b: str) -> float:
    """How alike two requests are, in the words that carry them: "what X are you using?" and
    "what Y are you using?" are different questions."""
    wa = [w for w in _words(a) if w not in _STOP_WORDS]
    wb = [w for w in _words(b) if w not in _STOP_WORDS]
    return difflib.SequenceMatcher(None, wa, wb).ratio() if wa and wb else 0.0


def after_greeting(text: str, greeting: str) -> str:
    """The request without our own greeting in front of it, as the session strips it now
    (session._strip_greeting_echo; tests keep the two the same)."""
    said = re.findall(r"[a-z0-9']+", greeting.lower())
    words = list(re.finditer(r"[A-Za-z0-9']+", text))
    if not said or len(words) <= len(said) or [w.group(0).lower() for w in words[:len(said)]] != said:
        return text
    return text[words[len(said) - 1].end():].lstrip(" ,.!?;:-") or text


def _said(t: Turn) -> str:
    return " ".join(t.said)


def trouble(t: Turn) -> bool:
    said = _said(t)
    return bool(_DIDNT_GET.search(said) or _CANT.search(said) or _EMPTY.search(said) or t.warnings or t.errors
                or t.cut or t.interrupted)


# "No, how loud is MY voice?" -- the same words again, and saying so.
_OBJECTS = re.compile(r"^\W*(?:no|nope|not that|that'?s not what i (?:asked|said|meant)|i (?:said|meant|asked))\b", re.I)


def mark_again(turns: list[Turn]) -> None:
    """A turn said again soon after, in nearly the same words, didn't do what they wanted. Two
    commands of the same kind that both worked ("louder", "louder") are just that -- unless the second
    began with "no". Then the first answered something they had not asked, however smoothly: "How
    loud is my voice?" got Puck's own volume, "No, how loud is my voice?" got it again, and this
    report filed both as understood and drafted a test to keep it that way (2026-12-18)."""
    for a, b in zip(turns, turns[1:]):
        if a.device != b.device:
            continue
        if (b.at - (a.ended or a.at)).total_seconds() > AGAIN_WITHIN_S or similar(a.heard, b.heard) < AGAIN_SIMILAR:
            continue
        objected = _OBJECTS.match(_bare(b.heard)) is not None
        if a.command and a.command == b.command and not trouble(a) and not objected:
            continue
        a.again, a.objected = b, objected


def mark_now(turns: list[Turn]) -> None:
    """What today's parser makes of each thing the model got, or meant.py had to work out: a command
    now means fixed since."""
    for t in turns:
        if t.guess is None and (t.route not in ("model", "search") or t.command):
            continue
        try:
            cmd = commands.parse(_bare(after_greeting(t.heard, t.greeting)))
        except Exception as e:  # the review must not die of a parser bug: say so instead
            t.now = f"(the parser fails on it now: {type(e).__name__})"
            continue
        if cmd is not None and cmd.kind not in ("lookup", "lookup_own", "think"):
            t.now = cmd.kind
        elif cmd is None and (skill := _skill_for(t)) is not None:
            t.now = f"the {skill} skill"   # (a skill answers it now: skills/)


_skills = None


def _skill_for(t: Turn) -> str | None:
    """The skill that would answer this now, if any (Puck's own and the approved ones of the user's)."""
    global _skills
    try:
        from . import skills
        if _skills is None:   # (yours too: the review reads what the server would answer with today)
            _skills = skills.Registry(yours=skills.yours_dir(), approved=skills.approved_file())
        found = _skills.match(_bare(after_greeting(t.heard, t.greeting)))
    except Exception:  # noqa: BLE001 -- the review must not die of a skill: it says nothing of them then
        log.exception("couldn't look through the skills")
        return None
    return found.name if found is not None else None


def classify(t: Turn) -> tuple[str, str]:
    """(section, what happened) for a turn that went wrong; ("", "") if it didn't. One section
    each, the one that matters most."""
    said = _said(t)
    if t.errors or (t.cut and not t.interrupted):  # stopped, then hung up: that was them
        return "broke", f"error: {_hidden(t.errors[0])}" if t.errors else t.cut
    for w in t.warnings:
        for pattern, what in _GUARDS:
            if pattern.search(w):
                return "guard", what
    if _UNCHECKED.search(said):
        return "guard", "said something it couldn't check"
    if _DIDNT_GET.search(said):
        return "didnt_get", ""
    if _CANT.search(said):
        return "cant", ""
    if t.route in ("model", "search"):
        if family(t.heard) == "itself" or any(re.search(r"\bpuck\b", q, re.I) for q in t.searches):
            return "itself", "searched the web about itself" if t.searches else "the model answered for itself"
    if _EMPTY.search(said) or t.search_failed:
        return "empty", "the search failed" if t.search_failed else ""
    asked = _bare(after_greeting(t.heard, t.greeting))  # what they said, without our greeting's echo
    if t.route in ("model", "search") and len(_words(asked)) <= SHORT_WORDS and (f := family(asked)) \
            and not _CAN_IT.search(asked) and _COMMANDISH.search(asked):
        return "miss", f"looks like a {f} request"
    if t.warnings:  # a warning no guard explains (a full disk while saving the audio...): shown, not lost
        return "warned", _hidden(t.warnings[0])[:160]
    if t.again is not None and t.objected:
        return "again", "they said no, and asked again"
    if t.again is not None and trouble(t):  # "what's 5 times 7?" then "6 times 7?" is just two questions
        return "again", ""
    return "", ""


# ── the report ──

SECTIONS = [
    ("broke", "Broke mid-answer", "An error, a restart or a lost connection while answering."),
    ("guard", "Caught by its guards", "The model said something the server stopped or corrected."),
    ("didnt_get", "Not understood", "Often a mishearing: listen to the recording. If a lab word was lost, add it to "
                                    "src/puck_server/lab_words.txt."),
    ("cant", "Said it couldn't", "A feature that's missing, or a command said in words the parser doesn't know."),
    ("itself", "Questions about itself", "The model and the web don't know Puck; the about commands do."),
    ("empty", "Came up empty", "Searches that found nothing clear, or failed."),
    ("miss", "Maybe a command", "The model answered something that sounds like a command."),
    ("warned", "Warnings during answers", "Something the server warned about while answering."),
    ("again", "Had to say it again", "Said again soon after, in nearly the same words."),
]
_ROUTE = {"command": "command", "local": "worked out on the spot", "model": "the model", "search": "the model, after a search"}
_FOR = {"command": "for commands", "local": "worked out on the spot", "model": "for the model", "search": "with a search"}


# ---- how it went over ----
# Whether Puck gets any better can't be told from one day's list of faults. Hardly anybody says it (two answers praised and
# five put right in 789, 2026-12-24), so what shows without a word is counted as well, each day against the week before.

_WANTS_MORE = re.compile(r"^\W*(?:(?:yes|yeah|okay|ok|please|puck|and|um|uh)\W+)*(?:go on|keep going|continue|carry on|tell me more|more(?: please)?|"
                         r"what else|(?:read (?:me )?)?the rest|say more|elaborate|in more detail)\W*(?:(?:please|puck|about (?:it|that))\W*)*$", re.I)
_PRAISE = re.compile(
    r"^\W*(?:(?:oh|wow|ah|yes|yeah|okay|ok|puck|that'?s|that is|that was|you'?re|you are|this is|it'?s|a|an|very|really|so|just|absolutely|thanks|"
    r"thank you|the)\W+)*(?:perfect|great|awesome|excellent|amazing|brilliant|fantastic|wonderful|beautiful|impressive|love it|i love (?:it|that)|"
    r"well done|spot on|(?:good|great|nice|excellent|perfect) (?:job|answer|work|one|idea|call)|(?:exactly )?(?:right|correct)|exactly(?: (?:what i (?:needed|wanted|meant)|right|that))?|"
    r"what i (?:needed|wanted)|(?:very |so |really )?(?:helpful|useful|clever|smart))(?:\W+(?:puck|thanks|thank you|indeed|very much|so much|answer))*\W*$", re.I)
SIGNS = ("asked again", "cut off", "put right")   # of trouble; and beside them what isn't: "wanted more", "praised"
A_WEEK = 7


def went_over(exchanges: list[dict]) -> dict[str, int]:
    """How a day's answers went over, as far as it shows (record.exchange)."""
    from . import memory   # (it reads its days with this module)
    n = dict.fromkeys(("exchanges", *SIGNS, "wanted more", "praised"), 0)
    for e in exchanges:
        heard = e.get("heard") or ""
        n["exchanges"] += 1
        n["asked again"] += bool(e.get("said_again"))
        n["cut off"] += bool(e.get("interrupted"))
        n["put right"] += memory.putting_right(heard)
        n["wanted more"] += bool(_WANTS_MORE.match(heard))
        n["praised"] += bool(_PRAISE.match(heard))
    return n


def _in_a_hundred(n: dict[str, int]) -> float:
    return 100 * sum(n[s] for s in SIGNS) / n["exchanges"]


def _went_over(d: "Day") -> list[str]:
    """The day in one line, and the week before it."""
    from . import record
    now = went_over([record.exchange(t) for t in d.turns])
    if not now["exchanges"]:
        return []
    said = [f"{now[k]} {k}" for k in ("asked again", "cut off", "put right", "wanted more", "praised") if now[k]]
    line = f"How it went over: {', '.join(said) or 'nothing asked again, cut off or put right'}."
    before = went_over([e for i in range(1, A_WEEK + 1) for e in record.read(d.day - timedelta(days=i))])
    line += f" That is {_in_a_hundred(now):.0f} signs of trouble in 100 exchanges"
    if before["exchanges"] >= 20:
        line += f"; in the {A_WEEK} days before it was {_in_a_hundred(before):.0f}"
    out = [f"{line}."]
    if asked := _own_questions(d.day):
        wrong, right = asked.count("wrong"), asked.count("right")
        out.append(f"Puck asked {_n(len(asked), 'question')} about lab entries: {wrong} put something right, {right} "
                   f"{'was' if right == 1 else 'were'} about something that was right"
                   + (f", {rest} not answered or left open" if (rest := len(asked) - wrong - right) else "") + ".")
    return out


def _own_questions(day: date) -> list[str]:
    """How the questions Puck asked by itself that day were answered (entries.Checker.answers)."""
    from . import entries
    try:
        answers = json.loads(entries.FILE.read_text(encoding="utf-8")).get("answers", [])
        return [how for on, _, how in answers if on == day.isoformat()]
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def clip(text: str, n: int = 160) -> str:
    text = " ".join(text.split()).replace("`", "'")
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def _entry(t: Turn, note: str = "") -> list[str]:
    who = f"command `{t.command}`" if t.route == "command" and t.command else _ROUTE[t.route]
    said = clip(_said(t), 240)
    lines = [f'- **{t.at:%H:%M:%S}** "{clip(t.heard)}"',
             f'→ {who}: "{said}"' if said else f"→ {who}, said nothing"]
    if note:
        lines.append(note[0].upper() + note[1:] + ".")
    if t.searches:
        lines.append("Searched: " + "; ".join(f"'{clip(q, 80)}'" for q in t.searches[:3]))
    if t.now:
        lines.append(f"Fixed since: now understood as `{t.now}`." if not t.now.startswith("(") else t.now)
    if t.again is not None:
        gap = (t.again.at - (t.ended or t.at)).total_seconds()
        lines.append(f'Said again {max(0, round(gap))} s later: "{clip(t.again.heard)}"')
    if t.audio:
        lines.append(f"Audio: {t.audio}")
    return [lines[0]] + [f"  {x}" for x in lines[1:]]


def _guess_entry(t: Turn) -> list[str]:
    """A thing nothing parsed, and what the second look made of it."""
    g = t.guess
    if g is None:
        return []
    near = f", next {g.next_best:.2f}" if g.next_best else ""
    how = (f'misheard: nearest to "{clip(g.phrasing or g.like, 80)}" ({g.score:.2f}{near})' if g.why == "sound"
           else f"said another way: it means `{g.kind}` ({g.score:.2f}{near})")
    if t.command == "meant_offer":
        did = (f'offered "{clip(g.like, 80)}", and you said yes' if g.said_yes
               else f'offered "{clip(g.like, 80)}", and no yes came, so nothing was done')
    else:
        did = f"answered as `{g.kind}`"
    lines = [f'- **{t.at:%H:%M:%S}** "{clip(t.heard)}"', f"→ {how}; {did}."]
    if said := clip(_said(t), 240):
        lines.append(f'Said: "{said}"')
    if t.objected:
        lines.append("They said no and asked again: this guess was wrong, and is not one to teach the parser.")
    if t.now:
        lines.append(f"Fixed since: the parser knows these words now, as `{t.now}`."
                     if not t.now.startswith("(") else t.now)
    if t.audio:
        lines.append(f"Audio: {t.audio}")
    return [lines[0]] + [f"  {x}" for x in lines[1:]]


def _guessed_wrong(t: Turn, guessed: list[Turn]) -> bool:
    """A guess they said no to, or the same words guessed the same way that day: the objection itself
    ("No, how loud is my voice?") is guessed like the sentence it objects to."""
    return any(o.objected and o.guess is not None and t.guess is not None and o.guess.kind == t.guess.kind
               and (o is t or similar(o.heard, t.heard) >= AGAIN_SIMILAR) for o in guessed)


def _voice_entry(t: Turn) -> str:
    what = "didn't answer" if t.not_answered is not None else "answered"
    return f"- **{t.at:%H:%M:%S}** scored {t.voice:.2f} ({t.speech_s:.1f} s at {t.level_db:.0f} dBFS): " \
           f'{what} "{clip(t.heard)}"' + (f"  \n  Audio: {t.audio}" if t.audio else "")


def _join(lines: list[str]) -> str:
    """Markdown with a hard line break inside each list item (two trailing spaces)."""
    out = []
    for i, x in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        item = x.startswith(("- ", "  ")) and not x.startswith("    ")
        more = nxt.startswith("  ") and not nxt.startswith("    ")   # four spaces: a code block
        out.append(x + "  " if item and more else x)
    return "\n".join(out)


def _waits(turns: list[Turn]) -> str:
    parts = []
    for route in ("command", "local", "model", "search"):
        waits = [t.latency for t in turns if t.route == route and t.latency is not None]
        if waits:
            parts.append(f"{median(waits):.1f} s {_FOR[route]}")
    return ", ".join(parts)


def _against(weeks: tuple[list[Turn], list[Turn]]) -> str:
    """The usual waits of the last seven days beside those of the seven before, and which got slower."""
    parts, slower = [], []
    for route in ("command", "local", "model", "search"):
        now, before = ([t.latency for t in turns if t.route == route and t.latency is not None] for turns in weeks)
        if min(len(now), len(before)) < ENOUGH_WAITS:
            continue   # (a few answers more or less would change it)
        a, b = median(now), median(before)
        parts.append(f"{a:.1f} s {_FOR[route]} (before: {b:.1f} s)")
        if a >= SLOWER * b and a - b >= SLOWER_BY_S:
            slower.append(_FOR[route])
    if not parts:
        return ""
    return f"The last seven days against the seven before: {', '.join(parts)}." + (
        f" **Slower than it was {' and '.join(slower)}: worth a look.**" if slower else "")


def the_weeks(day: date, today: list[Turn]) -> tuple[list[Turn], list[Turn]]:
    """What was said in the seven days up to this one (whose exchanges are `today`), and in the seven before."""
    weeks: tuple[list[Turn], list[Turn]] = (list(today), [])
    for back in range(1, 14):
        that = day - timedelta(days=back)
        try:
            weeks[back >= 7].extend(assemble(read_journal(that), that).turns)
        except (ReviewError, OSError):
            continue
    return weeks


def _starts(d: Day) -> str:
    """How long the watch took to reach Puck after a tap (app 1.10.0 on), and over what."""
    if not d.starts:
        return ""
    took = [s.took for s in d.starts]
    by = [f"{sum(s.over == over for s in d.starts)} over {over}" for over in ("the phone", "Wi-Fi") if any(s.over == over for s in d.starts)]
    longest = f", {max(took):.1f} s at most" if len(took) > 1 else ""
    ready, why = sum(s.ready for s in d.starts), Counter(s.not_ready for s in d.starts if s.not_ready)   # (app 1.13.0 on)
    ahead = f"; the way was got ready before the tap for {ready} of {len(took)}" if ready or why else ""
    if why:
        ahead += "; not for the others: " + ", ".join(f"{w} ({n})" for w, n in why.most_common())
    return f"Typical wait from a tap on the watch until it was through to Puck: {median(took):.1f} s{longest} ({', '.join(by)}{ahead})."


def _bugs_listed() -> str:
    """How the list of what you reported stands (bugs.py), in numbers: what was reported is said there."""
    from . import bugs
    try:
        n = bugs.counted()
    except OSError:
        return ""
    parts = [f"{n[k]} {what}" for k, what in (("tonight", "to be looked at tonight"), ("fix", "with a fix that waits for your yes"),
                                              ("needs", "that need work on Puck's code by hand (tools/puck bugs)")) if n[k]]
    return f"{_n(n['open'], 'bug')} you reported {'is' if n['open'] == 1 else 'are'} open in bugs.md: {', '.join(parts) or 'none decided'}." if n["open"] else ""


def render(d: Day) -> str:
    turns = d.turns
    mark_again(turns)
    mark_now(turns)
    found: dict[str, list[tuple[Turn, str]]] = {key: [] for key, _, _ in SECTIONS}
    for t in turns:
        section, note = classify(t)
        if section:
            found[section].append((t, note))
    slow = sorted((t for t in turns if t.latency is not None and t.latency >= SLOW_S[t.route]),
                  key=lambda t: t.latency / SLOW_S[t.route], reverse=True)
    cut_off = [t for t in turns if t.interrupted and t.said]
    stopped_early = sum(t.interrupted and not t.said for t in turns)
    loud = sorted((t for t in d.empty if t.level_db >= LOUD_DB), key=lambda t: -t.level_db)
    routes = {r: sum(t.route == r for t in turns) for r in _ROUTE}
    guessed = [t for t in turns if t.guess is not None]
    voiced = [t for t in turns if t.voice is not None]       # a voice it couldn't place, and what was asked
    quiet = [t for t in voiced if t.not_answered is not None]
    judged = sum(t.speech_s >= voiceprint.JUDGE_AT_LEAST_S and t.level_db >= voiceprint.JUDGE_ABOVE_DBFS
                 for t in turns)

    out = [f"# What Puck got wrong: {d.day:%A} {d.day.day} {d.day:%B %Y}", ""]
    away = " (all from away)" if d.away and d.away == d.sessions else f" ({d.away} from away)" if d.away else ""
    by = [f"{routes['command']} commands", f"{routes['local']} worked out on the spot",
          f"{routes['model'] + routes['search']} for the model ({routes['search']} with a web search)"]
    out.append(f"{len(turns)} things heard in {d.sessions} conversations{away}: {', '.join(by)}.")
    if waits := _waits(turns):
        out.append(f"Typical wait from the end of speech to the first word: {waits}.")
    if d.weeks is not None and (against := _against(d.weeks)):
        out.append(against)
    if starts := _starts(d):
        out.append(starts)
    if guessed:
        reworded = sum(t.guess.why == "meaning" for t in guessed if t.guess)
        offers = [t for t in guessed if t.command == "meant_offer"]
        yeses = sum(bool(t.guess and t.guess.said_yes) for t in offers)
        out.append(f"{_n(len(guessed), 'thing')} needed a second look to understand "
                   f"({reworded} said another way, {len(guessed) - reworded} misheard)"
                   + (f"; {yeses} of {_n(len(offers), 'offer')} taken up" if offers else "") + ".")
    out += _went_over(d)
    counts = [f"{len(found[key])} {title.lower()}" for key, title, _ in SECTIONS if found[key]]
    counts += [f"{len(slow)} slow"] if slow else []
    counts += [f"{len(quiet)} not answered (a voice it didn't know)"] if quiet else []
    counts += [_n(len(d.errors), "error")] if d.errors else []
    fixed = sum(bool(t.now) and not t.now.startswith("(") for items in found.values() for t, _ in items)
    out.append("")
    out.append(("To look at: " + " · ".join(counts) + "."
                + (f" {fixed} of these are fixed since (marked)." if fixed else "")) if counts
               else "Nothing went wrong that the log can show.")

    for key, title, about in SECTIONS:
        items = found[key]
        if not items:
            continue
        out += ["", f"## {title}", "", about, ""]
        for t, note in items[:SHOW]:
            out += _entry(t, note)
        if len(items) > SHOW:
            out.append(f"- …and {len(items) - SHOW} more.")

    if guessed:
        out += ["", "## Worked out what you meant", "",
                "Nothing in the parser fitted these, so Puck looked again at what they sounded like and what "
                "they meant (meant.py). A question it answers on its own; anything that would change "
                "something it offers first and waits for a yes, so a mishearing can't buy an action.", ""]
        for t in guessed[:SHOW]:
            out += _guess_entry(t)
        if len(guessed) > SHOW:
            out.append(f"- …and {len(guessed) - SHOW} more.")
        learn = [t for t in guessed if t.guess and t.guess.why == "meaning" and not t.now
                 and not _guessed_wrong(t, guessed)]
        if learn:
            out += ["", "These were said another way, not misheard, so the parser could learn the words and "
                    "they would need no second look at all. (Never teach it a mishearing.)", ""]
            out += [f'    ({json.dumps(_bare(t.heard), ensure_ascii=False)}, "{t.guess.kind}"),   '
                    f"# {t.at:%H:%M}" for t in learn[:SHOW] if t.guess]

    if slow:
        out += ["", "## Slow", "", "From the end of speech to the first word, over "
                + ", ".join(f"{s:g} s {_FOR[r]}" for r, s in SLOW_S.items()) + ".", ""]
        for t in slow[:SHOW]:
            out.append(f'- **{t.at:%H:%M:%S}** {t.latency:.1f} s, {_ROUTE[t.route]}: "{clip(t.heard)}"')
        if len(slow) > SHOW:
            out.append(f"- …and {len(slow) - SHOW} more.")
    if cut_off or stopped_early:
        out += ["", "## Cut off mid-answer", "", "Stopped while it was talking: too long, or not what they wanted.", ""]
        for t in cut_off[:SHOW]:
            out.append(f'- **{t.at:%H:%M:%S}** "{clip(t.heard)}" → was saying: "{clip(_said(t), 200)}"')
        if stopped_early:
            out.append(f"- {_n(stopped_early, 'more time')} it was stopped before it said anything.")
    if loud:
        out += ["", "## Speech with no words", "",
                f"{_n(len(d.empty), 'time')} speech came with no words; these were loud enough to have been words:", ""]
        for t in loud[:SHOW]:
            out += [f"- **{t.at:%H:%M:%S}** {t.speech_s:.1f} s at {t.level_db:.0f} dBFS"
                    + (f"  \n  Audio: {t.audio}" if t.audio else "")]
    if voiced:
        kept_quiet = (f"{_n(len(quiet), 'time')} it kept quiet, because only answering you is on."
                      if quiet else "It is answering anyone, so these were only written down.")
        out += ["", "## A voice it didn't know", "",
                f"{len(voiced)} of the {_n(judged, 'thing')} heard that were long and clear enough to "
                f"judge scored under the line your voiceprint draws (never under {voiceprint.KNOWN:.2f}). "
                "This measures how often it calls you a stranger; how often it lets someone else through "
                'is measured only by a voice check ("test my voiceprint with a friend"), and a far-off '
                'recording scores low on its own: see "Whose voice it is" in the README before trusting '
                f"these. {kept_quiet}", ""]
        for t in sorted(voiced, key=lambda t: (t.not_answered is None, t.at))[:SHOW]:
            out.append(_voice_entry(t))
        if len(d.strangers) > len(voiced):
            out.append(f"- …and {len(d.strangers) - len(voiced)} more, with no request to tie them to.")
    if d.errors:
        out += ["", "## Errors", ""]
        for at, text, n, last in sorted(d.errors.values(), key=lambda e: e[0])[:SHOW]:
            out.append(f"- **{at:%H:%M:%S}** {clip(text, 200)}" + (f" ({clip(last, 160)})" if last else "")
                       + (f", {n} times" if n > 1 else ""))
    if d.warnings:
        out += ["", "## Other warnings", ""]
        for at, text, n, _ in sorted(d.warnings.values(), key=lambda e: e[0])[:SHOW]:
            out.append(f"- **{at:%H:%M:%S}** {clip(text, 200)}" + (f", {n} times" if n > 1 else ""))

    out += ["", "## Connections", ""]
    out.append(f"- {d.sessions} conversations{away}, {d.wakes} by wake word"
               + (f"; {d.noise_ends} ended on noise alone" if d.noise_ends else "") + ".")
    if len(d.devices) > 1:
        out.append(f"- Pucks: {', '.join(sorted(d.devices))}.")
    if d.restarts:
        out.append(f"- The server restarted {_n(d.restarts, 'time')} (deploys, or crashes: "
                   f"`{journal_command()}` says which).")
    for x in d.installs:
        out.append(f"- Update installed: {x}.")
    for x in d.refused[:SHOW]:
        out.append(f"- {clip(x, 200)}")

    # (not what they said no to, nor the no itself: the command it was taken for is the one thing known to
    # be wrong, and its family would only be guessed at again from the same words: found in review,
    # 2026-12-19, and the "no" half of it in the review of that fix)
    drafts = [(t, _guess(family(t.heard), t.heard)) for key in ("cant", "itself", "miss", "again")
              for t, _ in found[key] if not t.now and not t.objected and not _OBJECTS.match(_bare(t.heard))
              and family(t.heard)]
    drafts = [(t, kind) for t, kind in drafts if kind]
    # And what was said another way and understood -- answered and not put right, or offered and taken up -- so that its
    # words are taught too (fixes/_night.py drafts from this section): the review of 2026-12-20 listed eight such
    # sentences under "Worked out what you meant", and the night drafted none of them, for being in another section. An
    # offer nobody said yes to is no evidence of what was meant: "slow down your voice by 2%" was offered as "talk
    # slower", which isn't it.
    drafts += [(t, t.guess.kind) for t in guessed
               if t.guess and t.guess.why == "meaning" and t.guess.kind and not t.now and not t.objected
               and not _guessed_wrong(t, guessed) and (t.command != "meant_offer" or t.guess.said_yes)
               and all(t is not d for d, _ in drafts)]
    if drafts:
        out += ["", "## Drafted fixes", "",
                "Test cases for what's still open, each with a guess at the command it should be. Check the "
                "guess, add them to tests/test_commands.py, then teach commands.py the words:", ""]
        out += [f'    ({json.dumps(_bare(t.heard), ensure_ascii=False)}, "{kind}"),   # {t.at:%H:%M}{_offered(t, kind)}'
                for t, kind in drafts[:SHOW * 2]]
    marked = flags(d.day)
    flagged = [(t, marked[t.turn]["note"]) for t in turns if t.turn in marked]   # (deleted since: not here)
    if flagged:
        out += ["", FLAGGED, "", "Marked on the dashboard as worth a look, with why when you said:", ""]
        for t, note in flagged:
            out += _entry(t, note)
    if d.flagged:
        out += ["", f"{FLAGGED}, of earlier days", "",
                "Marked on the dashboard this day, after the report of their own day was written:", ""]
        for t, note in d.flagged:
            # (with its id, which forget.py finds the entry by: its time is of another day than this report's)
            out += [f'- **{t.at:%Y-%m-%d %H:%M:%S}** "{clip(t.heard)}" ({t.turn})', *_entry(t, note)[1:]]
    if (listed := _bugs_listed()):
        out += ["", "## Bug list", "", listed]
    out += ["", "---", f"Written {datetime.now():%Y-%m-%d %H:%M} by puck_server.review from the server's log. "
            "Claude can work through it: ask it to fix what's open in this file.", ""]
    return _join(out)


def write(text: str, folder: Path, day: date) -> Path:
    """Atomically: a report being read is never half there."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day:%Y-%m-%d}.md"
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())  # a power cut must not leave an empty report that counts as written
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
        notebook._fsync_dir(folder)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def due(folder: Path, today: date) -> list[date]:
    """The days of the past week without a finished report: none yet, or one written before the
    day was over. Quiet days never get one, so they're looked at again (a quick journal read)."""
    days = []
    for back in range(CATCH_UP_DAYS, 0, -1):
        day = today - timedelta(days=back)
        report = folder / f"{day:%Y-%m-%d}.md"
        try:
            finished = report.stat().st_mtime >= datetime.combine(day + timedelta(days=1), dtime.min).timestamp() \
                and report.read_text(encoding="utf-8", errors="replace").startswith("# What Puck got wrong")
        except OSError:
            finished = False
        if not finished:
            days.append(day)
    return days


def notebook_dir() -> Path:
    """The server's notebook: its own setting when it has one (`systemctl --user edit puck-server`),
    so the reports stay beside the notes when the notebook moves."""
    if not os.environ.get("PUCK_NOTEBOOK_DIR"):
        try:
            out = subprocess.run(["systemctl", *journal_scope(), "show", UNIT, "--property", "Environment", "--value"],
                                 capture_output=True, text=True, timeout=10, check=False)
            for item in shlex.split(out.stdout if isinstance(out.stdout, str) and out.returncode == 0 else ""):
                if item.startswith("PUCK_NOTEBOOK_DIR=") and item[18:]:
                    return Path(item[18:]).expanduser()
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return notebook.NOTEBOOK_DIR


def parse_day(text: str, today: date | None = None) -> date:
    today = today or date.today()
    if text == "today":
        return today
    if text == "yesterday":
        return today - timedelta(days=1)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{text!r} isn't today, yesterday or a date like 2026-12-13") from None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m puck_server.review",
                                description="Write the day's 'what Puck got wrong' report into the lab notebook.")
    p.add_argument("--date", help="yesterday, today or YYYY-MM-DD (default: every day of the past week "
                                   "still without a finished report, as the nightly timer does)")
    p.add_argument("--out", type=Path, help=f"folder for the reports (default: the notebook's {FOLDER}/)")
    p.add_argument("--journal", type=Path, help="read `journalctl -o json` output from this file instead")
    p.add_argument("--stdout", action="store_true", help="print the report instead of writing it")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    folder = args.out or notebook_dir() / FOLDER
    try:
        days = [parse_day(args.date)] if args.date else \
            [parse_day("yesterday")] if args.stdout or args.journal else due(folder, date.today())
    except ValueError as e:
        p.error(str(e))
    failed = False
    for day in days:
        try:
            lines = list(parse_json_lines(args.journal.read_bytes().splitlines())) if args.journal else read_journal(day)
        except (ReviewError, OSError) as e:
            log.error("%s: %s", day, e)
            failed = True
            continue
        d = without_forgotten(assemble(lines, day), day)
        attach_audio(d, AUDIO_DIR / f"{day:%Y-%m-%d}" / "index.tsv")
        try:
            d.flagged = flagged_before(day, folder)
        except (ReviewError, OSError) as e:   # (the day's own report is worth having without them)
            log.error("%s: what was flagged of earlier days: %s", day, e)
            failed = True
        if not d.worth_a_report():
            log.info("nothing heard on %s: no report", day)
            continue
        if not args.journal:
            d.weeks = the_weeks(day, d.turns)
        text = render(d)
        if args.stdout:
            sys.stdout.write(text)
            continue
        try:
            log.info("wrote %s", write(text, folder, day))
        except OSError as e:
            log.error("couldn't write the report for %s: %s", day, e)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    # Puck's own log as well (privlog): what the night did, with the words in it, and the journal without them.
    privlog.setup(logging.Formatter("%(levelname)s %(message)s"), stream="nightly")
    sys.exit(main())
